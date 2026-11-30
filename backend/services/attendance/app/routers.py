"""근태 라우터 — 근태(출퇴근·현황)·휴가(신청·승인)."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from labmate_common.configstore import get_setting
from labmate_common.db import get_db
from labmate_common.audit import record
from labmate_common.deps import CurrentUser, get_current_user
from labmate_common.notifications import notify

from . import schemas
from .masters import DEFAULTS
from .models import AttLog, Attendance, CorrectionReq, Leave, LeaveBalance

router = APIRouter()
HR_ADMIN = ("prof", "staff")
KST = timezone(timedelta(hours=9))


def _hr_admin(u: CurrentUser) -> bool:
    return u.role in HR_ADMIN or u.delegated_admin


def _kst_now() -> datetime:
    return datetime.now(KST)


# 근무일의 시작 시각. 자정을 기준으로 하면 새벽까지 일하는 사람의 근무가 0시에 끊겨
# 다음 날 '미체크'로 넘어간다. 새벽 6시를 하루의 경계로 삼아 그때까지는 전날 근무로 본다.
DAY_START_HOUR = 6


def _today() -> date:
    """지금이 속한 '근무일'. 새벽 6시 전이면 전날이다."""
    now = _kst_now()
    return (now - timedelta(days=1)).date() if now.hour < DAY_START_HOUR else now.date()


def _now_hm() -> str:
    return _kst_now().strftime("%H:%M")


def _annual_default(db: Session) -> int:
    return int(get_setting(db, "annual_leave_default", DEFAULTS["annual_leave_default"]))


def _leave_rule(db: Session, type_name: str) -> dict:
    types = get_setting(db, "leave_types", DEFAULTS["leave_types"])
    for t in types:
        if t.get("name") == type_name:
            return t
    return {"name": type_name, "deduct": True, "fraction": 1.0}


def _ensure_balance(db: Session, uid: str) -> LeaveBalance:
    b = db.get(LeaveBalance, uid)
    if not b:
        b = LeaveBalance(uid=uid, granted=_annual_default(db), used=0)
        db.add(b); db.commit(); db.refresh(b)
    return b


# ── 근태 ──
AUTO_CLOSED = "퇴근 미기록"


def _close_stale(db: Session, uid: str | None = None) -> None:
    """지난 근무일에 퇴근을 안 찍어 열려 있는 세션을 닫는다.

    닫지 않으면 화면이 지금 시각까지 근무시간을 계속 늘려 보여 주고, 다음 날 퇴근도 꼬인다.
    퇴근 시각을 알 수 없으니 열린 세션 시간은 근무로 치지 않고 '퇴근 미기록'으로 남겨
    정정 요청으로 바로잡게 한다.
    """
    q = select(Attendance).where(Attendance.date < _today(), Attendance.session_start != "")
    if uid:
        q = q.where(Attendance.uid == uid)
    changed = False
    for a in db.scalars(q):
        a.session_start = ""
        if not a.check_out:
            a.status = AUTO_CLOSED
            a.note = (a.note + " · " if a.note else "") + "퇴근 미체크 — 정정 요청으로 퇴근 시각을 넣으세요"
        changed = True
    if changed:
        db.commit()


@router.get("/attendance/me", response_model=list[schemas.AttendanceOut])
def my_attendance(user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    _close_stale(db, user.id)
    return list(db.scalars(select(Attendance).where(Attendance.uid == user.id).order_by(Attendance.date.desc())))


@router.get("/attendance/today", response_model=list[schemas.AttendanceOut])
def today_all(user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    """구성원 오늘 근태 현황 — 관리자/위임만 전체, 그 외 본인."""
    _close_stale(db, None if _hr_admin(user) else user.id)
    rows = list(db.scalars(select(Attendance).where(Attendance.date == _today())))
    if not _hr_admin(user):
        rows = [r for r in rows if r.uid == user.id]
    return rows


@router.get("/attendance/all", response_model=list[schemas.AttendanceOut])
def list_all_attendance(uid: str = "", date_from: str = "", date_to: str = "", user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    """구성원 근태 현황·이력 조회(관리자·위임) — 구성원·기간 필터."""
    if not _hr_admin(user):
        raise HTTPException(403, "권한이 없습니다")
    _close_stale(db)
    q = select(Attendance)
    if uid:
        q = q.where(Attendance.uid == uid)
    rows = list(db.scalars(q.order_by(Attendance.date.desc())))
    if date_from:
        rows = [a for a in rows if a.date.isoformat() >= date_from]
    if date_to:
        rows = [a for a in rows if a.date.isoformat() <= date_to]
    return rows


@router.post("/attendance/check-in", response_model=schemas.AttendanceOut)
def check_in(body: schemas.CheckIn, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    today = _today()
    a = db.scalar(select(Attendance).where(Attendance.uid == user.id, Attendance.date == today))
    if not a:
        a = Attendance(uid=user.id, date=today)
        db.add(a)
    a.check_in = a.check_in or _now_hm()   # 최초 출근 시각 유지
    a.session_start = _now_hm()             # 현재 근무 세션 시작
    a.check_out = ""                        # 재출근 시 퇴근 시각 해제(하루 1레코드)
    a.status = body.status
    a.note = body.note
    db.commit(); db.refresh(a)
    return a


def _minutes_between(start: str, end: str) -> int:
    """HH:MM 두 시각의 분 차이.

    끝이 시작보다 앞서면 자정을 넘긴 것으로 보고 24시간을 더한다
    (23:00 에 앉아 01:00 까지 일했으면 120분이다. 예전에는 0분으로 사라졌다).
    """
    if not start or not end:
        return 0
    d = (int(end[:2]) * 60 + int(end[3:5])) - (int(start[:2]) * 60 + int(start[3:5]))
    if d < 0:
        d += 24 * 60
    return d


@router.post("/attendance/away", response_model=schemas.AttendanceOut)
def away(user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    """자리비움 — 근무 세션을 멈춘다(퇴근이 아니므로 퇴근 시각은 남기지 않는다)."""
    a = db.scalar(select(Attendance).where(Attendance.uid == user.id, Attendance.date == _today()))
    if not a or not a.check_in:
        raise HTTPException(400, "출근 기록이 없습니다")
    if a.status == "퇴근":
        raise HTTPException(409, "이미 퇴근했습니다")
    if a.status == "자리비움":
        raise HTTPException(409, "이미 자리비움입니다")
    if a.session_start:                     # 지금까지 앉아 있던 시간만 실근무로 누적
        a.work_min = (a.work_min or 0) + _minutes_between(a.session_start, _now_hm())
        a.session_start = ""
    a.status = "자리비움"
    db.commit(); db.refresh(a)
    return a


@router.post("/attendance/back", response_model=schemas.AttendanceOut)
def back(user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    """복귀 — 멈춘 근무 세션을 다시 시작한다."""
    a = db.scalar(select(Attendance).where(Attendance.uid == user.id, Attendance.date == _today()))
    if not a or a.status != "자리비움":
        raise HTTPException(409, "자리비움 상태가 아닙니다")
    a.session_start = _now_hm()
    a.status = "업무 중"
    db.commit(); db.refresh(a)
    return a


@router.post("/attendance/check-out", response_model=schemas.AttendanceOut)
def check_out(user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    a = db.scalar(select(Attendance).where(Attendance.uid == user.id, Attendance.date == _today()))
    if not a:
        raise HTTPException(400, "출근 기록이 없습니다")
    now = _now_hm()
    if a.session_start:                     # 현재 세션 경과분을 실근무에 누적(휴게 제외)
        a.work_min = (a.work_min or 0) + _minutes_between(a.session_start, now)
        a.session_start = ""
    a.check_out = now
    a.status = "퇴근"
    db.commit(); db.refresh(a)
    return a


def _apply_correction(db, by_id, uid, date, check_in, check_out, status, note, reason):
    """출퇴근 보정 적용 및 전/후 이력 기록(직접 보정·정정 승인 공용)."""
    a = db.scalar(select(Attendance).where(Attendance.uid == uid, Attendance.date == date))
    before = ({"check_in": a.check_in, "check_out": a.check_out, "status": a.status, "note": a.note} if a else {})
    if not a:
        a = Attendance(uid=uid, date=date)
        db.add(a)
        db.flush()
    a.check_in = check_in
    a.check_out = check_out
    a.status = status
    a.note = note
    if not check_out and date == _today() and check_in:
        # 오늘 출근 시각만 고친 경우(아직 근무 중) — 고친 출근 시각부터 세션이 이어지는 것으로 본다.
        # 예전엔 세션을 끊고 근무분을 0으로 만들어, 이후 퇴근 때 오후 근무만 남았다.
        a.work_min = 0
        a.session_start = check_in
    else:
        a.work_min = _minutes_between(check_in, check_out)   # 보정 근무분 = 출근~퇴근 구간(단일 세션)
        a.session_start = ""
    a.corrected = True
    a.corrected_by = by_id
    a.corrected_at = _kst_now().strftime("%Y-%m-%d %H:%M")
    a.corrected_reason = reason
    after = {"check_in": a.check_in, "check_out": a.check_out, "status": a.status, "note": a.note}
    db.add(AttLog(att_id=a.id, target_uid=uid, by_id=by_id, before=before, after=after, reason=reason))
    return a


@router.post("/attendance/correct", response_model=schemas.AttendanceOut)
def correct_attendance(body: schemas.CorrectionIn, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    """근태 보정 — 전/후 이력 기록."""
    if not _hr_admin(user):
        raise HTTPException(403, "근태 보정 권한이 없습니다")
    if not body.reason.strip():
        raise HTTPException(400, "보정 사유는 필수입니다")
    if body.uid == user.id and user.role != "prof":
        raise HTTPException(403, "본인 근태는 직접 보정할 수 없습니다 — 정정 요청을 올리세요")
    a = _apply_correction(db, user.id, body.uid, body.date, body.check_in, body.check_out, body.status, body.note, body.reason)
    record(db, user, "근태 보정", body.date.isoformat(), body.reason)
    db.commit(); db.refresh(a)
    return a


@router.post("/attendance/correct-requests", response_model=schemas.CorrectionReqOut, status_code=201)
def create_correct_request(body: schemas.CorrectionReqIn, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    """본인 출퇴근 시간 정정 요청(누구나, 본인 건만)."""
    if not body.reason.strip():
        raise HTTPException(400, "정정 사유는 필수입니다")
    if db.scalar(select(CorrectionReq).where(CorrectionReq.uid == user.id, CorrectionReq.date == body.date,
                                             CorrectionReq.status == "대기")):
        raise HTTPException(409, "같은 날짜에 처리 대기 중인 정정 요청이 있습니다 — 그 요청을 철회한 뒤 다시 올리세요")
    r = CorrectionReq(uid=user.id, date=body.date, check_in=body.check_in, check_out=body.check_out,
                      requested_status=body.requested_status, reason=body.reason, status="대기")
    db.add(r); db.commit(); db.refresh(r)
    return r


@router.delete("/attendance/correct-requests/{rid}", status_code=204)
def withdraw_correct_request(rid: str, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    """본인 정정 요청 철회 — 처리 대기 중인 것만."""
    r = db.get(CorrectionReq, rid)
    if not r:
        return
    if r.uid != user.id:
        raise HTTPException(403, "본인 요청만 철회할 수 있습니다")
    if r.status != "대기":
        raise HTTPException(409, "이미 처리된 요청은 철회할 수 없습니다")
    r.deleted_at = datetime.now(timezone.utc)
    db.commit()


@router.get("/attendance/correct-requests", response_model=list[schemas.CorrectionReqOut])
def list_correct_requests(user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    """관리자는 전체, 일반 사용자는 본인 요청만 — 최신순."""
    q = select(CorrectionReq).order_by(CorrectionReq.created_at.desc())
    rows = list(db.scalars(q))
    if not _hr_admin(user):
        rows = [r for r in rows if r.uid == user.id]
    return rows


@router.post("/attendance/correct-requests/{rid}/decide", response_model=schemas.CorrectionReqOut)
def decide_correct_request(rid: str, decision: str, note: str = "", user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    """정정 요청 승인/반려 — 승인 시 보정 적용."""
    if not _hr_admin(user):
        raise HTTPException(403, "정정 요청 처리 권한이 없습니다")
    r = db.get(CorrectionReq, rid)
    if not r or r.deleted_at:
        raise HTTPException(404, "요청 없음")
    if r.uid == user.id and user.role != "prof":      # 행정·위임 학생의 본인 건 자가 승인 차단
        raise HTTPException(403, "본인 요청은 직접 처리할 수 없습니다")
    if r.status != "대기":
        raise HTTPException(409, "이미 처리된 요청입니다")
    if decision not in ("승인", "반려"):
        raise HTTPException(400, "decision은 승인/반려")
    r.status = decision
    r.decided_by = user.id
    r.decided_at = _kst_now().strftime("%Y-%m-%d %H:%M")
    r.decide_note = note
    if decision == "승인":
        _apply_correction(db, user.id, r.uid, r.date, r.check_in, r.check_out, r.requested_status, "정정 요청 승인", r.reason)
    record(db, user, f"근태 정정 요청 {decision}", r.date.isoformat(), r.reason)
    notify(db, recipients=[r.uid], kind="attendance", title=f"근태 정정 {decision}",
           body=f"{user.name}님이 {r.date.isoformat()} 근태 정정 요청을 {decision}했습니다", link="/attendance",
           actor=user, ref_id=r.id)
    db.commit(); db.refresh(r)
    return r


@router.get("/attendance/at", response_model=schemas.AttendanceOut | None)
def attendance_at(uid: str, date: date, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    """특정 구성원·일자의 근태 레코드 조회(근태 보정 자동 채움용) — 없으면 null."""
    if not _hr_admin(user):
        raise HTTPException(403, "권한이 없습니다")
    return db.scalar(select(Attendance).where(Attendance.uid == uid, Attendance.date == date))


@router.get("/attendance/logs", response_model=list[schemas.AttLogOut])
def attendance_logs(user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    if not _hr_admin(user):
        raise HTTPException(403, "조회 권한이 없습니다")
    return list(db.scalars(select(AttLog).order_by(AttLog.at.desc())))


# ── 휴가 ──
@router.get("/leaves/me", response_model=list[schemas.LeaveOut])
def my_leaves(user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    return list(db.scalars(select(Leave).where(Leave.uid == user.id).order_by(Leave.created_at.desc())))


@router.get("/leaves/inbox", response_model=list[schemas.LeaveOut])
def leave_inbox(user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    if not _hr_admin(user):
        return []
    return list(db.scalars(select(Leave).where(Leave.status == "대기")))


def _work_days(db: Session, start: date, end: date) -> float:
    """휴가 일수 = 기간 중 근무일 수(주말·설정된 공휴일 제외). 화면 calcDays 와 같은 규칙."""
    holidays = set(get_setting(db, "holidays", DEFAULTS.get("holidays", [])) or [])
    n, d = 0, start
    while d <= end:
        if d.weekday() < 5 and d.isoformat() not in holidays:
            n += 1
        d += timedelta(days=1)
    return float(n)


# ── 연차 잔여 관리(지도교수·행정) ──
@router.get("/leaves/balances", response_model=list[schemas.LeaveBalanceOut])
def list_balances(user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    if not _hr_admin(user):
        raise HTTPException(403, "권한이 없습니다")
    return list(db.scalars(select(LeaveBalance)))


@router.patch("/leaves/balances/{uid}", response_model=schemas.LeaveBalanceOut)
def set_balance(uid: str, body: schemas.BalanceSetIn, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    """부여 일수·사용 일수 조정 — 입사 시점 비례 부여, 잘못 차감된 연차 정정 등. 사유 필수."""
    if not _hr_admin(user):
        raise HTTPException(403, "권한이 없습니다")
    if not body.reason.strip():
        raise HTTPException(400, "조정 사유를 입력하세요")
    if uid == user.id and user.role != "prof":
        raise HTTPException(403, "본인 연차는 직접 조정할 수 없습니다 — 지도교수에게 요청하세요")
    b = _ensure_balance(db, uid)
    before = f"부여 {b.granted} · 사용 {b.used:g}"
    if body.granted is not None:
        b.granted = body.granted
    if body.used is not None:
        b.used = max(0, body.used)
    record(db, user, "연차 조정", uid, f"{before} → 부여 {b.granted} · 사용 {b.used:g} ({body.reason})")
    notify(db, recipients=[uid], kind="leave", title="연차 조정",
           body=f"{user.name}님이 연차를 조정했습니다(부여 {b.granted}일 · 사용 {b.used:g}일) — {body.reason}", link="/leave",
           actor=user, ref_id=uid)
    db.commit(); db.refresh(b)
    return b


@router.post("/leaves/balances/reset-year")
def reset_year(granted: int | None = None, year: int | None = None, keep_granted: bool = False,
               user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    """새해 연차 초기화 — 대상 연도의 사용분만 남기고, 부여는 지정값(없으면 기본 부여 일수).

    · year: 대상 연도. 비우면 12월에는 다음 해, 그 외에는 올해(12월에 미리 누르는 경우가 많다)
    · 사용분 = 대상 연도에 걸친 승인 휴가(차감 종류)의 그 해 안쪽 근무일 — 12/30~1/2 같은 휴가는 새해 몫만 남는다
    · keep_granted: 개인별로 조정한 부여 일수(입사 비례·학부생 0일 등)를 그대로 둔다
    """
    if user.role not in ("prof", "staff"):
        raise HTTPException(403, "지도교수·행정만 초기화할 수 있습니다")
    t = _today()
    yr = year or (t.year + 1 if t.month == 12 else t.year)
    g = granted if granted is not None else _annual_default(db)
    y0, y1 = date(yr, 1, 1), date(yr, 12, 31)
    carried: dict[str, float] = {}
    for lv in db.scalars(select(Leave).where(Leave.status == "승인", Leave.end_date >= y0, Leave.start_date <= y1)):
        rule = _leave_rule(db, lv.type)
        if not rule.get("deduct", True):
            continue
        if lv.start_date >= y0 and lv.end_date <= y1:
            days = lv.days                                    # 그 해 안쪽 휴가는 신청 때 정한 일수 그대로(반차 포함)
        else:
            days = _work_days(db, max(lv.start_date, y0), min(lv.end_date, y1)) * float(rule.get("fraction", 1.0) or 1.0)
        carried[lv.uid] = carried.get(lv.uid, 0) + days
    n = 0
    for b in db.scalars(select(LeaveBalance)):
        b.used = carried.get(b.uid, 0)
        if not keep_granted:
            b.granted = g
        n += 1
    how = "개별 부여 유지" if keep_granted else f"부여 {g}일"
    record(db, user, "연차 연도 초기화", str(yr), f"{n}명 · {how} · {yr}년 승인분 {sum(carried.values()):g}일 반영")
    db.commit()
    return {"detail": f"{yr}년 기준으로 {n}명의 연차를 초기화했습니다({how})"}


@router.get("/leaves/balance", response_model=schemas.LeaveBalanceOut)
def my_balance(user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    return _ensure_balance(db, user.id)


@router.post("/leaves", response_model=schemas.LeaveOut, status_code=201)
def apply_leave(body: schemas.LeaveIn, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    if body.end_date < body.start_date:
        raise HTTPException(400, "종료일이 시작일보다 빠릅니다")
    # 기간 중복(대기/승인) 방지
    existing = db.scalars(
        select(Leave).where(Leave.uid == user.id, Leave.status.in_(("대기", "승인")))
    ).all()
    for ex in existing:
        if not (body.end_date < ex.start_date or body.start_date > ex.end_date):
            raise HTTPException(409, f"이미 신청한 휴가와 기간이 겹칩니다({ex.start_date}~{ex.end_date})")
    rule = _leave_rule(db, body.type)
    # 일수는 서버가 기간으로 정한다 — 클라이언트 값을 믿으면 0·음수로 연차를 늘릴 수 있다.
    # (화면 계산과 같은 규칙: 시작~종료 달력일 수. 반차/반반차는 환산값)
    if rule.get("fraction", 1.0) in (0.5, 0.25):
        # 반차·반반차는 하루짜리, 근무일에만(주말·공휴일에 반차를 내면 0.5일이 그냥 빠졌다)
        if body.end_date != body.start_date:
            raise HTTPException(400, f"{body.type}는 하루만 신청할 수 있습니다 — 시작일과 종료일을 같게 하세요")
        if rule.get("deduct", True) and _work_days(db, body.start_date, body.start_date) == 0:
            raise HTTPException(400, f"{body.start_date} 는 근무일이 아닙니다(주말·공휴일)")
        days = rule["fraction"]
    elif rule.get("deduct", True):
        # 연차처럼 잔여에서 빼는 휴가는 근무일만 센다(주말·공휴일 제외)
        days = _work_days(db, body.start_date, body.end_date)
        if days <= 0:
            raise HTTPException(400, "기간에 근무일이 없습니다(주말·공휴일만 포함) — 차감되지 않는 종류(학회·출장 등)를 고르세요")
    else:
        # 병가·공가·학회·출장 등 차감되지 않는 종류는 주말에도 있을 수 있다 — 달력일로 센다
        days = float((body.end_date - body.start_date).days + 1)
    # 연차 차감형이면 잔여 확인
    if rule.get("deduct", True):
        bal = _ensure_balance(db, user.id)
        # 대기 중인 신청도 잔여에서 뺀다 — 빼지 않으면 대기 건을 여러 개 쌓아 잔여를 넘길 수 있다
        pending = sum(x.days for x in existing if x.status == "대기" and _leave_rule(db, x.type).get("deduct", True))
        if bal.used + pending + days > bal.granted:
            left = bal.granted - bal.used - pending
            raise HTTPException(409, f"잔여 연차({left:g}일, 대기 {pending:g}일 제외)를 초과합니다")
    data = body.model_dump()
    data["days"] = days
    lv = Leave(uid=user.id, status="대기", approver_id="", **data)
    db.add(lv); db.commit(); db.refresh(lv)
    return lv


# 휴가 승인·반려·대기 복귀는 전자결재 문서 상태를 따른다 — app/sync.py 가 결재 이벤트를 받아 반영한다.
# (예전 /leaves/{id}/decide·/reopen 은 결재 화면이 직접 부르고 실패를 삼켜 상태가 어긋났다)


@router.post("/leaves/{lid}/cancel", response_model=schemas.LeaveOut)
def cancel_leave(lid: str, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    """휴가 취소 — 승인분은 차감 복원.

    본인은 대기 중인 휴가와, 아직 시작하지 않은 승인 휴가만 취소할 수 있다(다녀온 휴가를 취소해
    연차를 돌려받지 못하게). 이미 시작·종료된 승인 휴가는 지도교수·행정이 정정한다.
    """
    lv = db.get(Leave, lid)
    if not lv:
        raise HTTPException(404, "휴가 없음")
    hr = _hr_admin(user) and lv.uid != user.id
    if lv.uid != user.id and not hr:
        raise HTTPException(403, "취소 권한이 없습니다")
    if lv.status not in ("대기", "승인"):
        raise HTTPException(409, f"{lv.status} 상태의 휴가는 취소할 수 없습니다")
    if not hr and lv.status == "승인" and lv.start_date <= _today():
        raise HTTPException(409, "이미 시작한 휴가는 직접 취소할 수 없습니다 — 지도교수·행정에게 정정을 요청하세요")
    if lv.status == "승인" and _leave_rule(db, lv.type).get("deduct", True):
        bal = _ensure_balance(db, lv.uid)
        bal.used = max(0, bal.used - lv.days)
    before, lv.status = lv.status, "취소"
    record(db, user, "휴가 취소", lv.type, f"{lv.start_date}~{lv.end_date} ({lv.days}일, {before}→취소)")
    if hr:
        notify(db, recipients=[lv.uid], kind="leave", title="휴가 취소",
               body=f"{user.name}님이 {lv.type}({lv.start_date}~{lv.end_date})를 취소했습니다", link="/leave",
               actor=user, ref_id=lv.id)
    db.commit(); db.refresh(lv)
    return lv


@router.get("/leaves/approved", response_model=list[schemas.LeaveOut])
def approved_leaves(user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    """캘린더 통합용 — 승인된 휴가 전체."""
    hr = _hr_admin(user)
    out: list[schemas.LeaveOut] = []
    for lv in db.scalars(select(Leave).where(Leave.status == "승인").order_by(Leave.start_date)):
        item = schemas.LeaveOut.model_validate(lv)
        if not hr and lv.uid != user.id:
            item.reason = ""
        out.append(item)
    return out
