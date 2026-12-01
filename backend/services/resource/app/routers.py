"""연구실 자원 라우터 — 자산·인프라·예약·자료실·LMS."""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone


from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from labmate_common.audit import record
from labmate_common.configstore import get_setting
from labmate_common.db import get_db
from labmate_common.deps import CurrentUser, get_current_user
from labmate_common.notifications import notify

from . import schemas
from .masters import DEFAULTS
from .models import Asset, Booking, Device, LibFile, Rack, Video

KST = timezone(timedelta(hours=9))

router = APIRouter()
ASSET_ADMIN = ("prof", "staff", "admin")     # 자산·인프라 등록
LIB_MNG = ("prof", "phd", "staff", "admin")  # 파일·영상 관리


def _has(u: CurrentUser, roles) -> bool:
    # 인프라담당은 자산·인프라(ASSET_ADMIN) 관리 허용
    return u.role in roles or (u.delegated_admin and roles in (ASSET_ADMIN, LIB_MNG)) or (u.infra_manager and roles == ASSET_ADMIN)


# ── 자산 ──
@router.get("/assets", response_model=list[schemas.AssetOut])
def list_assets(_: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    return list(db.scalars(select(Asset)))


@router.post("/assets", response_model=schemas.AssetOut, status_code=201)
def create_asset(body: schemas.AssetIn, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    if not _has(user, ASSET_ADMIN):
        raise HTTPException(403, "자산 등록 권한이 없습니다")
    a = Asset(**body.model_dump())
    db.add(a); db.commit(); db.refresh(a)
    return a


@router.patch("/assets/{aid}", response_model=schemas.AssetOut)
def update_asset(aid: str, body: schemas.AssetIn, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    if not _has(user, ASSET_ADMIN):
        raise HTTPException(403, "자산 수정 권한이 없습니다")
    a = db.get(Asset, aid)
    if not a:
        raise HTTPException(404, "자산 없음")
    for k, v in body.model_dump(exclude_unset=True).items():   # 보낸 필드만 — 시트 재업로드가 시트에 없는 항목을 지우지 않게
        setattr(a, k, v)
    db.commit(); db.refresh(a)
    return a


@router.delete("/assets/{aid}", status_code=204)
def delete_asset(aid: str, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    if not _has(user, ASSET_ADMIN):
        raise HTTPException(403, "자산 삭제 권한이 없습니다")
    a = db.get(Asset, aid)
    if a:
        a.deleted_at = datetime.now(timezone.utc); db.commit()


# ── 인프라(랙 장비) ──
@router.get("/devices", response_model=list[schemas.DeviceOut])
def list_devices(_: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    return list(db.scalars(select(Device)))


@router.post("/devices", response_model=schemas.DeviceOut, status_code=201)
def create_device(body: schemas.DeviceIn, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    if not _has(user, ASSET_ADMIN):
        raise HTTPException(403, "장비 등록 권한이 없습니다")
    if body.size < 1:
        raise HTTPException(400, "장비 크기는 1U 이상이어야 합니다")
    if db.scalar(select(Rack)) and not db.scalar(select(Rack).where(Rack.name == body.rack)):
        raise HTTPException(400, f"랙 '{body.rack}' 이(가) 없습니다 — 먼저 랙을 만드세요")   # 화면에 안 보이는 장비가 생기지 않게
    max_u = _rack_u(db, body.rack)          # 랙마다 높이가 다르다(수정 때와 같은 기준)
    top = body.pos + body.size - 1
    if body.pos < 1 or top > max_u:
        raise HTTPException(400, f"위치+크기가 랙 범위(1~{max_u}U)를 벗어납니다")
    for d in db.scalars(select(Device).where(Device.rack == body.rack)):
        if not (d.pos + d.size - 1 < body.pos or d.pos > top):
            raise HTTPException(400, f"{d.name}와 위치가 겹칩니다")
    dev = Device(**body.model_dump())
    db.add(dev); db.commit(); db.refresh(dev)
    return dev


@router.delete("/devices/{did}", status_code=204)
def delete_device(did: str, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    if not _has(user, ASSET_ADMIN):
        raise HTTPException(403, "장비 삭제 권한이 없습니다")
    d = db.get(Device, did)
    if d:
        d.deleted_at = datetime.now(timezone.utc); db.commit()


def _rack_u(db: Session, name: str) -> int:
    r = db.scalar(select(Rack).where(Rack.name == name, Rack.deleted_at.is_(None)))
    if r:
        return r.u_height
    return int(get_setting(db, "rack_max_u", DEFAULTS["rack_max_u"]))


@router.patch("/devices/{did}", response_model=schemas.DeviceOut)
def update_device(did: str, body: schemas.DevicePatch, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    """장비 이동/수정 — 드래그앤드롭으로 랙·위치 변경 시 사용."""
    if not _has(user, ASSET_ADMIN):
        raise HTTPException(403, "장비 수정 권한이 없습니다")
    d = db.get(Device, did)
    if not d or d.deleted_at:
        raise HTTPException(404, "장비 없음")
    data = body.model_dump(exclude_none=True)
    rack = data.get("rack", d.rack); pos = data.get("pos", d.pos); size = data.get("size", d.size)
    max_u = _rack_u(db, rack)
    top = pos + size - 1
    if pos < 1 or top > max_u:
        raise HTTPException(400, f"위치+크기가 랙 범위(1~{max_u}U)를 벗어납니다")
    for o in db.scalars(select(Device).where(Device.rack == rack, Device.deleted_at.is_(None))):
        if o.id == did:
            continue
        if not (o.pos + o.size - 1 < pos or o.pos > top):
            raise HTTPException(400, f"{o.name}와 위치가 겹칩니다")
    for k, v in data.items():
        setattr(d, k, v)
    db.commit(); db.refresh(d)
    return d


# ── 랙(Rack) ──
_DEFAULT_RACKS = ["R1", "R2", "R3", "R4"]


@router.get("/racks", response_model=list[schemas.RackOut])
def list_racks(_: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    rows = list(db.scalars(select(Rack).where(Rack.deleted_at.is_(None)).order_by(Rack.order)))
    if not rows:   # 최초 진입 시 기본 랙 4개 시드
        du = int(get_setting(db, "rack_max_u", DEFAULTS["rack_max_u"]))
        for i, nm in enumerate(_DEFAULT_RACKS):
            db.add(Rack(name=nm, u_height=du, order=i))
        db.commit()
        rows = list(db.scalars(select(Rack).where(Rack.deleted_at.is_(None)).order_by(Rack.order)))
    return rows


@router.post("/racks", response_model=schemas.RackOut, status_code=201)
def create_rack(body: schemas.RackIn, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    if not _has(user, ASSET_ADMIN):
        raise HTTPException(403, "랙 추가 권한이 없습니다")
    if not body.name.strip():
        raise HTTPException(400, "랙 이름을 입력하세요")
    if db.scalar(select(Rack).where(Rack.name == body.name, Rack.deleted_at.is_(None))):
        raise HTTPException(409, "같은 이름의 랙이 있습니다")
    mx = max([r.order for r in db.scalars(select(Rack).where(Rack.deleted_at.is_(None)))] or [-1])
    r = Rack(name=body.name.strip(), u_height=max(1, body.u_height), order=mx + 1)
    db.add(r); db.commit(); db.refresh(r)
    return r


@router.patch("/racks/{rid}", response_model=schemas.RackOut)
def update_rack(rid: str, body: schemas.RackPatch, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    if not _has(user, ASSET_ADMIN):
        raise HTTPException(403, "랙 수정 권한이 없습니다")
    r = db.get(Rack, rid)
    if not r or r.deleted_at:
        raise HTTPException(404, "랙 없음")
    data = body.model_dump(exclude_none=True)
    if "u_height" in data:
        nu = max(1, data["u_height"])
        over = [d.name for d in db.scalars(select(Device).where(Device.rack == r.name, Device.deleted_at.is_(None))) if d.pos + d.size - 1 > nu]
        if over:
            raise HTTPException(400, f"해당 크기를 벗어나는 장비가 있습니다: {', '.join(over)}")
        r.u_height = nu
    if data.get("name"):
        old = r.name
        if db.scalar(select(Rack).where(Rack.name == data["name"], Rack.id != rid, Rack.deleted_at.is_(None))):
            raise HTTPException(409, "같은 이름의 랙이 있습니다")
        r.name = data["name"].strip()
        for d in db.scalars(select(Device).where(Device.rack == old, Device.deleted_at.is_(None))):
            d.rack = r.name
    db.commit(); db.refresh(r)
    return r


@router.delete("/racks/{rid}", status_code=204)
def delete_rack(rid: str, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    if not _has(user, ASSET_ADMIN):
        raise HTTPException(403, "랙 삭제 권한이 없습니다")
    r = db.get(Rack, rid)
    if not r or r.deleted_at:
        raise HTTPException(404, "랙 없음")
    if db.scalar(select(Device).where(Device.rack == r.name, Device.deleted_at.is_(None))):
        raise HTTPException(409, "장비가 있는 랙은 삭제할 수 없습니다 (장비를 먼저 이동/삭제)")
    r.deleted_at = datetime.now(timezone.utc); db.commit()


# ── 자원 예약 ──
@router.get("/bookings", response_model=list[schemas.BookingOut])
def list_bookings(_: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    return list(db.scalars(select(Booking).order_by(Booking.date.desc())))


def _clash(db: Session, body: schemas.BookingIn, skip_id: str = "") -> str:
    """겹치는 예약이 있으면 사람이 읽을 사유를, 없으면 빈 문자열을 돌려준다.

    날짜 구간이 안 겹치면 볼 것도 없다. 겹칠 때, 양쪽 다 하루짜리이고 시간이 적혀 있으면
    시간까지 따진다. 한쪽이라도 여러 날이면 그 기간은 통째로 잡힌 것으로 본다
    (장비를 사흘 빌려 갔는데 둘째 날 오후만 비어 있을 리 없다).
    """
    b_end = body.end_date or body.date
    if b_end < body.date:
        raise HTTPException(400, "종료일이 시작일보다 빠릅니다")
    for b in db.scalars(select(Booking).where(Booking.resource == body.resource)):
        if b.id == skip_id:
            continue
        o_end = b.end_date or b.date
        if b_end < b.date or body.date > o_end:      # 날짜가 안 겹친다
            continue
        one_day = body.end_date is None and b.end_date is None
        if one_day and body.start and b.start and (body.end <= b.start or body.start >= b.end):
            continue                                  # 같은 날이지만 시간대가 안 겹친다
        when = f"{b.date}~{o_end}" if b.end_date else f"{b.date}"
        return f"예약 충돌: {when}" + (f" {b.start}~{b.end}" if b.start and not b.end_date else "")
    return ""


_HHMM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
NO_BOOKING_ROLES = ("admin",)              # 화면 /booking 과 같은 범위 — 행정은 세미나실·장비 예약을 대신 잡는다


def _bookable(db: Session) -> set[str]:
    """예약 가능한 자원 — 설정의 예약 자원 + 자산에서 '예약 대상'으로 표시한 장비(화면과 같은 목록)."""
    names = set(get_setting(db, "booking_resources", DEFAULTS["booking_resources"]) or [])
    names |= {a.name for a in db.scalars(select(Asset).where(Asset.bookable.is_(True)))}
    return names


def _validate_booking(db: Session, body: schemas.BookingIn, *, check_resource: bool) -> None:
    """화면 검증을 서버에서도 한다 — API 로 직접 보내면 충돌 검사를 피해 갈 수 있었다.

    시간은 둘 다 비우거나(종일) 둘 다 HH:MM 이고 끝이 시작보다 늦어야 한다. 시작만 있고 끝이
    비어 있으면 _clash 의 문자열 비교("" <= "09:00")가 참이 되어 겹침을 놓친다.
    """
    if bool(body.start) != bool(body.end):
        raise HTTPException(400, "시작·종료 시각을 함께 입력하거나 둘 다 비우세요")
    if body.start:
        if not (_HHMM.match(body.start) and _HHMM.match(body.end)):
            raise HTTPException(400, "시각은 HH:MM 형식이어야 합니다")
        if body.end <= body.start:
            raise HTTPException(400, "종료 시각이 시작 시각보다 늦어야 합니다")
    if check_resource and body.resource not in _bookable(db):
        raise HTTPException(400, f"예약할 수 없는 자원입니다: {body.resource}")


@router.post("/bookings", response_model=schemas.BookingOut, status_code=201)
def create_booking(body: schemas.BookingIn, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    if user.role in NO_BOOKING_ROLES:
        raise HTTPException(403, "자원예약 권한이 없습니다")
    if body.date < datetime.now(KST).date():
        raise HTTPException(400, "지난 날짜는 예약할 수 없습니다")
    _validate_booking(db, body, check_resource=True)
    if (why := _clash(db, body)):
        raise HTTPException(400, why)
    bk = Booking(by_id=user.id, **body.model_dump())
    db.add(bk); db.commit(); db.refresh(bk)
    return bk


def _when(bk: Booking) -> str:
    if bk.end_date and bk.end_date > bk.date:
        return f"{bk.date}~{bk.end_date}"
    return f"{bk.date} {bk.start}~{bk.end}" if bk.start else f"{bk.date} 종일"


def _can_edit_booking(user: CurrentUser, bk: Booking) -> bool:
    """예약은 본인 또는 조정 권한자(지도교수·행정·위임)만 수정·삭제 — 세미나실 겹침 조정은 행정·랩장이 맡는다."""
    return bk.by_id == user.id or user.role in ("prof", "staff") or bool(user.delegated_admin)


@router.patch("/bookings/{bid}", response_model=schemas.BookingOut)
def update_booking(bid: str, body: schemas.BookingIn, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    bk = db.get(Booking, bid)
    if not bk:
        raise HTTPException(404, "예약을 찾을 수 없습니다")
    if not _can_edit_booking(user, bk):
        raise HTTPException(403, "본인 예약 또는 지도교수·행정·위임 연구원만 수정할 수 있습니다")
    today = datetime.now(KST).date()
    if body.date != bk.date and body.date < today:
        raise HTTPException(400, "예약을 지난 날짜로 옮길 수 없습니다")
    if (bk.end_date or bk.date) < today and user.role != "prof":
        raise HTTPException(409, "이미 끝난 예약은 고칠 수 없습니다")
    _validate_booking(db, body, check_resource=body.resource != bk.resource)   # 기존 자원은 목록에서 빠졌어도 유지 허용
    if (why := _clash(db, body, skip_id=bid)):
        raise HTTPException(400, why)
    was = _when(bk)
    for k, v in body.model_dump().items():
        setattr(bk, k, v)
    if bk.by_id != user.id:
        record(db, user, "남의 예약 수정", bk.resource, f"{bk.date} {bk.start}~{bk.end} · 예약자 {bk.by_id}")
        # 조정 권한자(교수·행정·위임)가 남의 예약을 옮기면 예약자에게 — 모르면 당일에야 자리가 없는 것을 안다
        notify(db, recipients=[bk.by_id], kind="booking", title="예약 변경",
               body=f"{user.name}님이 {bk.resource} 예약을 {was} → {_when(bk)}(으)로 바꿨습니다", link="/booking",
               actor=user, ref_id=bk.id)
    db.commit(); db.refresh(bk)
    return bk


@router.delete("/bookings/{bid}", status_code=204)
def delete_booking(bid: str, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    bk = db.get(Booking, bid)
    if not bk:
        return
    if not _can_edit_booking(user, bk):
        raise HTTPException(403, "본인 예약 또는 지도교수·행정·위임 연구원만 삭제할 수 있습니다")
    if (bk.end_date or bk.date) < datetime.now(KST).date() and user.role not in ("prof", "staff"):
        raise HTTPException(409, "이미 끝난 예약은 지울 수 없습니다(사용 이력)")
    if bk.by_id != user.id:
        record(db, user, "남의 예약 삭제", bk.resource, f"{bk.date} {bk.start}~{bk.end} · 예약자 {bk.by_id}")
        notify(db, recipients=[bk.by_id], kind="booking", title="예약 취소",
               body=f"{user.name}님이 {bk.resource} 예약({_when(bk)})을 취소했습니다", link="/booking",
               actor=user, ref_id=bk.id)
    bk.deleted_at = datetime.now(timezone.utc)     # 다른 데이터처럼 소프트삭제(이력 보존)
    db.commit()


# ── 자료실: 파일 ──
@router.get("/files", response_model=list[schemas.FileOut])
def list_files(_: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    return list(db.scalars(select(LibFile).order_by(LibFile.created_at.desc())))


@router.post("/files", response_model=schemas.FileOut, status_code=201)
def create_file(body: schemas.FileIn, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    if not _has(user, LIB_MNG):
        raise HTTPException(403, "파일 등록 권한이 없습니다")
    f = LibFile(by_id=user.id, **body.model_dump())
    db.add(f); db.commit(); db.refresh(f)
    return f


@router.delete("/files/{fid}", status_code=204)
def delete_file(fid: str, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    f = db.get(LibFile, fid)
    if f and (f.by_id == user.id or user.role in ("prof", "admin")):
        f.deleted_at = datetime.now(timezone.utc); db.commit()
    elif f:
        raise HTTPException(403, "삭제 권한이 없습니다")


# ── 자료실: 영상 ──
@router.get("/videos", response_model=list[schemas.VideoOut])
def list_videos(_: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    return list(db.scalars(select(Video)))


@router.post("/videos", response_model=schemas.VideoOut, status_code=201)
def create_video(body: schemas.VideoIn, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    if not _has(user, LIB_MNG):
        raise HTTPException(403, "영상 등록 권한이 없습니다")
    v = Video(by_id=user.id, **body.model_dump())
    db.add(v); db.commit(); db.refresh(v)
    return v


@router.delete("/videos/{vid}", status_code=204)
def delete_video(vid: str, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    v = db.get(Video, vid)
    if v and (v.by_id == user.id or user.role in ("prof", "admin")):
        v.deleted_at = datetime.now(timezone.utc); db.commit()
    elif v:
        raise HTTPException(403, "삭제 권한이 없습니다")
