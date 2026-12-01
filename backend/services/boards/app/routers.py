"""소통 라우터 — 공지·게시판·회의록·캘린더·전자결재."""
from __future__ import annotations

import base64
import os
from datetime import date, datetime, timedelta, timezone

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from sqlalchemy import select, text, update
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from labmate_common.configstore import get_setting
from labmate_common.db import get_db
from labmate_common.audit import record
from labmate_common.deps import CurrentUser, get_current_user, require_roles
from labmate_common.uploads import IMAGE_EXT
from labmate_common.notifications import notify
from labmate_common.events import APPROVAL_STREAM, emit

from . import schemas
from .masters import DEFAULTS
from .models import Approval, AwaySetting, Event, Meeting, Notice, Post

MAX_LOGO_BYTES = 200 * 1024      # 설정에 담기므로 작아야 한다(로그인 화면이 매번 받는다)

router = APIRouter()


def _away_target(db: Session, uid: str, a: Approval) -> str:
    """uid 가 오늘 부재 중이고 대결자가 이 문서를 받을 수 있으면 대결자 id."""
    s = db.get(AwaySetting, uid)
    today = datetime.now(KST).date()
    if not s or not (s.start <= today <= s.end) or not s.to_uid:
        return ""
    if s.to_uid == a.by_id or any(x.get("uid") == s.to_uid for x in a.steps):
        return ""                                  # 기안자이거나 이미 결재선에 있으면 넘기지 않는다(결재자 변경과 같은 규칙)
    return s.to_uid


def _notify_current_approver(db: Session, a: Approval, user: CurrentUser, _depth: int = 0) -> None:
    """진행 중 결재에서 지금 차례인 결재자에게 '결재 요청' 알림. 그 사람이 부재 중이면 대결자에게 넘긴다."""
    idx = _current_index(a.steps)
    if idx is None:
        return
    uid = a.steps[idx].get("uid")
    if uid and _depth < 3 and (to := _away_target(db, uid, a)):
        _reassign(db, a, idx=idx, to_uid=to, user=CurrentUser(id=uid, role="", name="부재 대결"), comment="부재 대결",
                  _depth=_depth + 1)
        return
    if uid:
        notify(db, recipients=[uid], kind="approval", title="결재 요청",
               body=f"'{a.title}' 문서의 결재 차례입니다 ({a.doc_no})", link="/approvals",
               actor=user, ref_id=a.id)
MANAGER = ("prof", "staff")

KST = timezone(timedelta(hours=9))


def _is_manager(u: CurrentUser) -> bool:
    return u.role in MANAGER or u.delegated_admin


def _can_moderate(u: CurrentUser) -> bool:
    """게시판 관리 삭제(부적절한 글·댓글 내리기) — 교수·행정·위임·관리자. 기록·작성자 알림이 남는다. 남의 글 수정은 그대로 교수·관리자."""
    return _is_manager(u) or u.role == "admin"


# 게시판 공개 범위(직급 이상): 학사<석사<박사<교수, 관리자 전체
ROLE_RANK = {"under": 1, "master": 2, "phd": 3, "prof": 4, "staff": 0, "admin": 5}
VALID_MIN_ROLE = ("", "under", "master", "phd", "prof")


def _can_see_post(user: CurrentUser, p: Post) -> bool:
    if not p.min_role or p.by_id == user.id:
        return True
    return ROLE_RANK.get(user.role, 0) >= ROLE_RANK.get(p.min_role, 0)


def _kst_now() -> datetime:
    return datetime.now(KST)


def _today() -> str:
    return _kst_now().strftime("%Y-%m-%d")


# ── 공개 브랜딩 (로그인 화면용 — 인증 불필요) ──
def _josa(word: str, with_batchim: str, without: str) -> str:
    """받침 유무에 맞는 조사를 고른다 — '공지을(를)' 같은 어색한 문구를 피한다."""
    if not word:
        return without
    code = ord(word[-1])
    if 0xAC00 <= code <= 0xD7A3:
        return with_batchim if (code - 0xAC00) % 28 else without
    return without


def _check_stale(row, base_updated_at, what: str) -> None:
    """낙관적 잠금 — 불러온 시점(base_updated_at)과 현재 저장본 시각이 다르면 409.

    직렬화 오차를 감안해 1초 여유.
    """
    if not base_updated_at or not row.updated_at:
        return
    cur = row.updated_at
    if cur.tzinfo is None:
        cur = cur.replace(tzinfo=timezone.utc)
    base = base_updated_at
    if base.tzinfo is None:
        base = base.replace(tzinfo=timezone.utc)
    if abs((cur - base).total_seconds()) > 1:
        raise HTTPException(409, f"다른 사용자가 이 {what}{_josa(what, '을', '를')} 먼저 수정했습니다. 새로고침 후 다시 시도하세요")


@router.get("/branding")
def public_branding(db: Session = Depends(get_db)):
    return {
        "brand_logo": get_setting(db, "brand_logo", ""),
        "lab_name": get_setting(db, "lab_name", ""),
        "login_logo": get_setting(db, "login_logo", ""),
        "login_subtitle": get_setting(db, "login_subtitle", ""),
    }


# ── 공지 ──
@router.get("/notices", response_model=list[schemas.NoticeOut])
def list_notices(user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    rows = list(db.scalars(select(Notice).order_by(Notice.created_at.desc())))
    today = _kst_now().date()
    # 필독은 위로 — 단 마감이 지난 필독은 일반 공지처럼 내려간다(지난 필독이 계속 맨 위를 차지하던 문제)
    rows.sort(key=lambda n: 0 if (n.required and (n.due is None or n.due >= today)) else 1)
    if _is_manager(user):             # 교수·행정·위임은 전체
        return rows
    uid = user.id                     # 그 외는 대상 미지정 공지 또는 본인 대상/작성
    return [n for n in rows if not (n.target_user_ids or []) or uid in (n.target_user_ids or []) or n.by_id == uid]


@router.post("/notices", response_model=schemas.NoticeOut, status_code=201)
def create_notice(body: schemas.NoticeIn, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    # 공지는 구성원 누구나(세미나 담당·랩 행사 등). 수정·삭제는 작성자와 교수·행정·위임.
    n = Notice(by_id=user.id, acked_user_ids=[user.id], **body.model_dump(exclude={"notify_uids", "base_updated_at"}))
    db.add(n); db.flush()
    # 대상 지정 공지는 대상자에게, 전체 공지는 프론트가 넘긴 전 구성원(notify_uids)에게 발송
    recipients = n.target_user_ids or body.notify_uids
    notify(db, recipients=recipients, kind="notice", title="새 공지",
           body=f"{user.name}님이 공지 '{n.title}'을(를) 등록했습니다", link=f"/notices?open={n.id}",
           actor=user, ref_id=n.id)
    db.commit(); db.refresh(n)
    return n


@router.patch("/notices/{nid}", response_model=schemas.NoticeOut)
def update_notice(nid: str, body: schemas.NoticeIn, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    n = db.get(Notice, nid)
    if not n:
        raise HTTPException(404, "공지 없음")
    if not (_is_manager(user) or n.by_id == user.id):
        raise HTTPException(403, "수정 권한이 없습니다")
    _check_stale(n, body.base_updated_at, "공지")
    before = set(n.target_user_ids or [])
    # 필독 공지의 내용·마감이 바뀌면 확인을 다시 받는다 — 바뀌기 전 내용을 확인한 것이므로
    content_changed = (n.title, n.body, n.due, n.link) != (body.title, body.body, body.due, body.link)
    for k, v in body.model_dump(exclude={"notify_uids", "base_updated_at"}).items():
        setattr(n, k, v)
    n.updated_by = user.id
    after = set(n.target_user_ids or [])
    if n.required and content_changed and n.acked_user_ids:
        notify(db, recipients=[u for u in n.acked_user_ids if u != user.id],
               kind="notice", title="필독 공지 변경",
               body=f"{user.name}님이 필독 공지 '{n.title}'을(를) 고쳤습니다 — 다시 확인해 주세요", link=f"/notices?open={n.id}",
               actor=user, ref_id=n.id)
        n.acked_user_ids = []
    notify(db, recipients=[u for u in after if u not in before], kind="notice", title="새 공지",
           body=f"{user.name}님이 공지 '{n.title}'의 확인 대상으로 회원님을 지정했습니다", link=f"/notices?open={n.id}",
           actor=user, ref_id=n.id)
    if after:   # '전체'로 바꾸면(대상 없음 = 모두) 기존 대상은 빠진 게 아니라 그대로 대상이다
        notify(db, recipients=[u for u in before if u not in after], kind="notice", title="공지 대상 제외",
               body=f"{user.name}님이 공지 '{n.title}' 확인 대상에서 회원님을 제외했습니다", link="/notices",
               actor=user, ref_id=n.id)
    db.commit(); db.refresh(n)
    return n


@router.delete("/notices/{nid}", status_code=204)
def delete_notice(nid: str, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    n = db.get(Notice, nid)
    if n and not (_is_manager(user) or n.by_id == user.id):
        raise HTTPException(403, "삭제 권한이 없습니다")
    if n:
        n.deleted_at = datetime.now(timezone.utc)
        db.commit()


@router.post("/notices/{nid}/ack", response_model=schemas.NoticeOut)
def ack_notice(nid: str, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    n = db.get(Notice, nid)
    targets = (n.target_user_ids or []) if n else []
    if not n or (targets and user.id not in targets and n.by_id != user.id and not _is_manager(user)):
        raise HTTPException(404, "공지 없음")          # 대상 지정 공지를 대상 밖에서 확인·열람하지 못하게
    if user.id not in n.acked_user_ids:       # 한 번 확인하면 유지(두 번 누르면 확인이 취소되던 토글)
        n.acked_user_ids = n.acked_user_ids + [user.id]
    db.commit(); db.refresh(n)
    return n


# ── 게시판 ──
@router.get("/posts", response_model=list[schemas.PostOut])
def list_posts(cat: str | None = None, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    q = select(Post).order_by(Post.created_at.desc())
    if cat:
        q = q.where(Post.cat == cat)
    return [p for p in db.scalars(q) if _can_see_post(user, p)]   # 공개 범위(직급) 필터


@router.post("/posts", response_model=schemas.PostOut, status_code=201)
def create_post(body: schemas.PostIn, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    if body.min_role not in VALID_MIN_ROLE:
        raise HTTPException(400, "유효하지 않은 공개 범위")
    p = Post(by_id=user.id, **body.model_dump(exclude={"base_updated_at"}))   # 누구나 작성
    db.add(p); db.commit(); db.refresh(p)
    return p


@router.put("/posts/{pid}", response_model=schemas.PostOut)
def update_post(pid: str, body: schemas.PostIn, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    p = db.get(Post, pid)
    if not p:
        raise HTTPException(404, "글 없음")
    if p.by_id != user.id and user.role not in ("prof", "admin"):
        raise HTTPException(403, "수정 권한이 없습니다")
    if body.min_role not in VALID_MIN_ROLE:
        raise HTTPException(400, "유효하지 않은 공개 범위")
    _check_stale(p, body.base_updated_at, "게시글")
    if p.by_id != user.id:
        record(db, user, "게시글 관리 수정", p.title, f"작성자 {p.by_id}")
    for k, v in body.model_dump(exclude={"base_updated_at"}).items():
        setattr(p, k, v)
    p.updated_by = user.id
    db.commit(); db.refresh(p)
    return p


@router.get("/posts/{pid}", response_model=schemas.PostOut)
def get_post(pid: str, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    p = db.get(Post, pid)
    if not p:
        raise HTTPException(404, "글 없음")
    if not _can_see_post(user, p):
        raise HTTPException(403, "이 글을 볼 권한이 없습니다")
    # 조회수 증가는 수정이 아니다 — updated_at 을 현재값 그대로 넣어 onupdate 를 건너뛴다
    # (건너뛰지 않으면 열람만으로 낙관적 잠금 충돌이 난다).
    db.execute(update(Post).where(Post.id == pid).values(views=Post.views + 1, updated_at=Post.updated_at))
    db.commit(); db.refresh(p)
    return p


def _visible_post(user: CurrentUser, pid: str, db: Session) -> Post:
    """댓글 API 도 글 공개범위를 따른다 — 응답에 본문·댓글 전체가 담기므로."""
    p = db.get(Post, pid)
    if not p or not _can_see_post(user, p):
        raise HTTPException(404, "글 없음")
    return p


@router.post("/posts/{pid}/comments", response_model=schemas.PostOut)
def add_comment(pid: str, body: schemas.CommentIn, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    p = _visible_post(user, pid, db)
    import uuid
    # 댓글은 본문 편집이 아니다 — 누가 댓글을 달았다고 다른 사람의 본문 수정이 막히면 안 된다.
    keep = p.updated_at
    p.comments = p.comments + [{"id": uuid.uuid4().hex[:8], "by": user.id, "name": user.name, "at": _today(), "text": body.text, "parent": body.parent or ""}]
    targets = [p.by_id]                                            # 글 작성자
    if body.parent:                                                # 답글이면 부모 댓글 작성자도
        targets += [c.get("by") for c in p.comments if c.get("id") == body.parent]
    notify(db, recipients=targets, kind="comment", title="새 댓글",
           body=f"{user.name}님이 '{p.title}' 글에 댓글을 남겼습니다", link=f"/board?open={p.id}",
           actor=user, ref_id=p.id)
    p.updated_at = keep; flag_modified(p, "updated_at")            # 같은 값 대입은 무시되므로 강제로 dirty 처리
    db.commit(); db.refresh(p)
    return p


@router.patch("/posts/{pid}/comments/{cid}", response_model=schemas.PostOut)
def edit_comment(pid: str, cid: str, body: schemas.CommentIn, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    p = _visible_post(user, pid, db)
    new, found = [], False
    for c in p.comments:
        if c.get("id") == cid:
            if c.get("by") != user.id:
                raise HTTPException(403, "본인 댓글만 수정할 수 있습니다")
            c = {**c, "text": body.text}
            found = True
        new.append(c)
    if not found:
        raise HTTPException(404, "댓글 없음")
    keep = p.updated_at                                            # 댓글 수정도 본문 편집이 아니다
    p.comments = new
    p.updated_at = keep; flag_modified(p, "updated_at")
    db.commit(); db.refresh(p)
    return p


@router.delete("/posts/{pid}/comments/{cid}", response_model=schemas.PostOut)
def delete_comment(pid: str, cid: str, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    p = _visible_post(user, pid, db)
    target = next((c for c in p.comments if c.get("id") == cid), None)
    if not target:
        raise HTTPException(404, "댓글 없음")
    if target.get("by") != user.id and not _can_moderate(user):
        raise HTTPException(403, "삭제 권한이 없습니다")
    if target.get("by") != user.id:
        record(db, user, "댓글 관리 삭제", p.title, f"작성자 {target.get('by')} · {str(target.get('text', ''))[:80]}")
    # 댓글과 그 대댓글까지 함께 삭제
    keep = p.updated_at                                            # 댓글 삭제도 본문 편집이 아니다
    p.comments = [c for c in p.comments if c.get("id") != cid and c.get("parent") != cid]
    p.updated_at = keep; flag_modified(p, "updated_at")
    db.commit(); db.refresh(p)
    return p


@router.delete("/posts/{pid}", status_code=204)
def delete_post(pid: str, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    p = db.get(Post, pid)
    if p and (p.by_id == user.id or _can_moderate(user)):
        if p.by_id != user.id:                       # 관리 삭제는 기록·작성자 알림
            record(db, user, "게시글 관리 삭제", p.title, f"작성자 {p.by_id}")
            notify(db, recipients=[p.by_id], kind="post", title="게시글 삭제",
                   body=f"{user.name}님이 회원님의 글 '{p.title}'을(를) 삭제했습니다", link="/board", actor=user, ref_id=p.id)
        p.deleted_at = datetime.now(timezone.utc); db.commit()
    elif p:
        raise HTTPException(403, "삭제 권한이 없습니다")


# ── 회의록 ──
def _action_id() -> str:
    import uuid
    return uuid.uuid4().hex[:8]


def _normalize_actions(actions: list[dict]) -> list[dict]:
    out = []
    for a in actions or []:
        out.append({
            "id": a.get("id") or _action_id(),
            "title": a.get("title", a.get("task", "")),
            "assignee_id": a.get("assignee_id", a.get("who", "")),
            "due": a.get("due", ""),
            "done": bool(a.get("done", False)),
            "task_id": a.get("task_id", ""),
        })
    return out


@router.get("/meetings", response_model=list[schemas.MeetingOut])
def list_meetings(user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    rows = list(db.scalars(select(Meeting).order_by(Meeting.date.desc())))
    if _is_manager(user):             # 교수·행정·위임은 전체
        return rows
    uid = user.id                     # 그 외는 작성자·참석자·액션 담당자인 회의록만
    return [m for m in rows if m.by_id == uid or uid in (m.attendees or []) or any(a.get("assignee_id", a.get("who")) == uid for a in (m.actions or []))]


@router.post("/meetings", response_model=schemas.MeetingOut, status_code=201)
def create_meeting(body: schemas.MeetingIn, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    # 누구나 작성. 수정은 작성자·참석자·교수·행정·위임, 삭제는 작성자·교수·관리자
    data = body.model_dump(exclude={"base_updated_at"})
    data["actions"] = _normalize_actions(data.get("actions", []))
    m = Meeting(by_id=user.id, **data)
    db.add(m); db.flush()
    notify(db, recipients=m.attendees or [], kind="meeting", title="회의록 참석자 지정",
           body=f"{user.name}님이 회의록 '{m.title}'에 회원님을 참석자로 지정했습니다", link=f"/meetings?open={m.id}",
           actor=user, ref_id=m.id)
    db.commit(); db.refresh(m)
    return m


def _can_edit_meeting(user: CurrentUser, m: Meeting) -> bool:
    """회의록 수정 — 작성자·참석자(같이 다듬는다)·교수·행정·위임·관리자. 삭제는 작성자·교수·관리자만."""
    return m.by_id == user.id or user.id in (m.attendees or []) or _is_manager(user) or user.role == "admin"


@router.put("/meetings/{mid}", response_model=schemas.MeetingOut)
def update_meeting(mid: str, body: schemas.MeetingIn, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    m = db.get(Meeting, mid)
    if not m:
        raise HTTPException(404, "회의록 없음")
    if not _can_edit_meeting(user, m):
        raise HTTPException(403, "수정 권한이 없습니다(작성자·참석자·교수·행정·위임)")
    _check_stale(m, body.base_updated_at, "회의록")
    data = body.model_dump(exclude={"base_updated_at"})
    before = set(m.attendees or [])
    m.date = data["date"]; m.title = data["title"]; m.attendees = data["attendees"]
    m.project_id = data["project_id"]
    m.decisions = data["decisions"]; m.actions = _normalize_actions(data["actions"])
    m.updated_by = user.id
    after = set(m.attendees or [])
    notify(db, recipients=[u for u in after if u not in before], kind="meeting", title="회의록 참석자 지정",
           body=f"{user.name}님이 회의록 '{m.title}'에 회원님을 참석자로 지정했습니다", link=f"/meetings?open={m.id}",
           actor=user, ref_id=m.id)
    notify(db, recipients=[u for u in before if u not in after], kind="meeting", title="회의록 참석 제외",
           body=f"{user.name}님이 회의록 '{m.title}' 참석자에서 회원님을 제외했습니다", link="/meetings",
           actor=user, ref_id=m.id)
    db.commit(); db.refresh(m)
    return m


@router.delete("/meetings/{mid}", status_code=204)
def delete_meeting(mid: str, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    m = db.get(Meeting, mid)
    if m and (m.by_id == user.id or user.role in ("prof", "admin")):
        if m.by_id != user.id:
            record(db, user, "회의록 관리 삭제", m.title, f"작성자 {m.by_id}")
        notify(db, recipients=m.attendees or [], kind="meeting", title="회의록 삭제",
               body=f"{user.name}님이 회의록 '{m.title}'을(를) 삭제했습니다", link="/meetings",
               actor=user, ref_id=m.id)
        m.deleted_at = datetime.now(timezone.utc); db.commit()
    elif m:
        raise HTTPException(403, "삭제 권한이 없습니다")


@router.post("/meetings/{mid}/actions/{action_id}/toggle", response_model=schemas.MeetingOut)
def toggle_action(mid: str, action_id: str, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    """액션아이템 완료 토글 — 담당자 본인 또는 관리자."""
    m = db.get(Meeting, mid)
    if not m:
        raise HTTPException(404, "회의록 없음")
    new = []
    found = False
    for a in m.actions:
        if a.get("id") == action_id:
            found = True
            if a.get("assignee_id", a.get("who")) not in ("", user.id) and not _is_manager(user) and m.by_id != user.id:
                raise HTTPException(403, "담당자 또는 관리자만 처리할 수 있습니다")
            a = {**a, "done": not a.get("done", False)}
        new.append(a)
    if not found:
        raise HTTPException(404, "액션아이템 없음")
    m.actions = new
    db.commit(); db.refresh(m)
    return m


# ── 캘린더 ──
def _expand_recurrence(e: Event, horizon_days: int = 400) -> list[dict]:
    """반복 일정을 기간 내 인스턴스로 전개. 단일 일정은 그대로 1건."""
    base = {
        "id": e.id, "title": e.title, "time": e.time, "type": e.type,
        "scope": e.scope, "attendees": e.attendees, "detail": e.detail, "link": e.link,
        "end_date": e.end_date.isoformat() if e.end_date else None,
        "repeat": e.repeat, "until": e.until.isoformat() if e.until else None,
        "by_id": e.by_id,
        "series_date": e.date.isoformat(),      # 반복 일정의 첫 날 — 회차를 눌러 고쳐도 시리즈 시작일을 지키려고
    }
    if not e.repeat or e.repeat == "없음":
        return [{**base, "date": e.date.isoformat()}]
    step = {"매주": 7, "격주": 14}.get(e.repeat)
    out, cur = [], e.date
    end = e.until or (e.date + timedelta(days=horizon_days))
    guard = 0
    while cur <= end and guard < 160:
        out.append({**base, "date": cur.isoformat(), "recurring": True})
        if e.repeat == "매월":
            m, y = cur.month, cur.year
            if m == 12:
                y, m = y + 1, 1
            else:
                m += 1
            day = min(cur.day, 28)
            cur = date(y, m, day)
        else:
            cur = cur + timedelta(days=step)
        guard += 1
    return out


@router.get("/events")
def list_events(expand: bool = True, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    rows = list(db.scalars(select(Event).order_by(Event.date)))

    def _visible(e: Event) -> bool:
        # 개인: 작성자 본인만 / 구성원 선택: 작성자 또는 선택된 구성원 / 그 외(전체 구성원): 모두
        if e.scope == "개인":
            return e.by_id == user.id
        if e.scope == "구성원 선택":
            return e.by_id == user.id or user.id in (e.attendees or [])
        return True

    rows = [e for e in rows if _visible(e)]
    if not expand:
        return [schemas.EventOut.model_validate(e).model_dump() for e in rows]
    out: list[dict] = []
    for e in rows:
        out.extend(_expand_recurrence(e))
    return out


@router.post("/events", response_model=schemas.EventOut, status_code=201)
def create_event(body: schemas.EventIn, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    # 전원 등록 가능
    e = Event(by_id=user.id, **body.model_dump())
    db.add(e); db.flush()
    if e.scope == "구성원 선택":                                    # 선택된 참석자에게만 알림(전체/개인 제외)
        notify(db, recipients=e.attendees or [], kind="event", title="일정 공유",
               body=f"{user.name}님이 '{e.title}' 일정에 회원님을 지정했습니다", link="/calendar",
               actor=user, ref_id=e.id)
    db.commit(); db.refresh(e)
    return e


def _can_edit_event(user: CurrentUser, e: Event) -> bool:
    """개인=작성자 / 구성원 선택=참석(담당)자·작성자 / 전체 구성원=관리자만. 교수·행정은 전부 가능."""
    if _is_manager(user):
        return True
    if e.scope == "개인":
        return e.by_id == user.id
    if e.scope == "구성원 선택":
        return user.id in (e.attendees or []) or e.by_id == user.id
    return False


def _can_delete_event(user: CurrentUser, e: Event) -> bool:
    """삭제는 수정 범위 + 만든 사람(전체 구성원 일정도 올린 사람은 거둘 수 있다)."""
    return _can_edit_event(user, e) or e.by_id == user.id


@router.put("/events/{eid}", response_model=schemas.EventOut)
def update_event(eid: str, body: schemas.EventIn, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    e = db.get(Event, eid)
    if not e:
        raise HTTPException(404, "일정 없음")
    if not _can_edit_event(user, e):
        raise HTTPException(403, "수정 권한이 없습니다")
    before = set(e.attendees or []) if e.scope == "구성원 선택" else set()
    when = lambda: (e.date, e.end_date, e.time, e.repeat, e.until)   # noqa: E731
    when_before = when()
    for k, v in body.model_dump().items():
        setattr(e, k, v)
    after = set(e.attendees or []) if e.scope == "구성원 선택" else set()
    if when() != when_before and e.scope == "구성원 선택":
        # 날짜·시간·반복이 바뀜 — 계속 참석하는 사람(과 만든 사람)에게. 새로 지정·제외된 사람은 아래 알림으로 안다.
        new_when = f"{e.date}{'~' + str(e.end_date) if e.end_date else ''}{' ' + e.time if e.time else ''}{' · ' + e.repeat if e.repeat and e.repeat != '없음' else ''}"
        notify(db, recipients=[u for u in (before & after) | {e.by_id}], kind="event", title="일정 변경",
               body=f"{user.name}님이 '{e.title}' 일정을 {new_when}(으)로 바꿨습니다", link="/calendar",
               actor=user, ref_id=e.id)
    notify(db, recipients=[u for u in after if u not in before], kind="event", title="일정 공유",
           body=f"{user.name}님이 '{e.title}' 일정에 회원님을 지정했습니다", link="/calendar",
           actor=user, ref_id=e.id)
    notify(db, recipients=[u for u in before if u not in after], kind="event", title="일정 제외",
           body=f"{user.name}님이 '{e.title}' 일정에서 회원님을 제외했습니다", link="/calendar",
           actor=user, ref_id=e.id)
    db.commit(); db.refresh(e)
    return e


@router.delete("/events/{eid}", status_code=204)
def delete_event(eid: str, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    e = db.get(Event, eid)
    if e and _can_delete_event(user, e):
        if e.scope == "구성원 선택":
            notify(db, recipients=e.attendees or [], kind="event", title="일정 삭제",
                   body=f"{user.name}님이 '{e.title}' 일정을 삭제했습니다", link="/calendar",
                   actor=user, ref_id=e.id)
        e.deleted_at = datetime.now(timezone.utc); db.commit()
    elif e:
        raise HTTPException(403, "삭제 권한이 없습니다")


# ── 전자결재 ──
# ── 참조자(CC) ──
def _clean_cc(cc: list[str], drafter: str, steps: list[dict]) -> list[str]:
    line = {s.get("uid") for s in steps}
    return [u for u in dict.fromkeys(cc or []) if u and u != drafter and u not in line]


def _notify_cc(db: Session, a: Approval, user: CurrentUser, result: str) -> None:
    notify(db, recipients=list(a.cc_uids or []), kind="approval", title=f"참조 문서 {result}",
           body=f"참조로 지정된 '{a.title}'({a.doc_no}) 결재가 {result}되었습니다", link=f"/approvals?open={a.id}",
           actor=user, ref_id=a.id)


@router.get("/approvals/cc", response_model=list[schemas.ApprovalOut])
def approval_cc(user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    """참조 문서함 — 나를 참조자로 넣은 상신 문서."""
    rows = db.scalars(select(Approval).where(Approval.status != "임시저장").order_by(Approval.created_at.desc()))
    return [a for a in rows if user.id in (a.cc_uids or [])]


# ── 부재 설정(대결) ──
@router.get("/approvals/away", response_model=schemas.AwayOut | None)
def get_away(user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    s = db.get(AwaySetting, user.id)
    if not s:
        return None
    today = datetime.now(KST).date()
    return schemas.AwayOut(start=s.start, end=s.end, to_uid=s.to_uid, active=s.start <= today <= s.end)


@router.put("/approvals/away", response_model=schemas.AwayOut)
def set_away(body: schemas.AwayIn, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    """부재 기간과 대결자 — 그 기간에 내 차례가 오는 결재는 대결자에게 자동으로 넘어간다(이미 기다리는 문서 포함)."""
    if body.end < body.start:
        raise HTTPException(400, "부재 종료일이 시작일보다 빠릅니다")
    if not body.to_uid or body.to_uid == user.id:
        raise HTTPException(400, "대결자를 고르세요")
    s = db.get(AwaySetting, user.id)
    if s:
        s.start, s.end, s.to_uid = body.start, body.end, body.to_uid
    else:
        db.add(AwaySetting(uid=user.id, start=body.start, end=body.end, to_uid=body.to_uid))
    db.flush()
    record(db, user, "결재 부재 설정", f"{body.start}~{body.end}", f"대결자 {body.to_uid}")
    today = datetime.now(KST).date()
    if body.start <= today <= body.end:            # 지금 내 차례에서 기다리는 문서도 넘긴다
        for a in db.scalars(select(Approval).where(Approval.status == "진행")):
            i = _current_index(a.steps)
            if i is not None and a.steps[i].get("uid") == user.id:
                _notify_current_approver(db, a, user)
    db.commit()
    return get_away(user, db)


@router.delete("/approvals/away", status_code=204)
def clear_away(user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    s = db.get(AwaySetting, user.id)
    if s:
        db.delete(s); record(db, user, "결재 부재 해제", "", ""); db.commit()


@router.get("/approvals/inbox", response_model=list[schemas.ApprovalOut])
def approval_inbox(user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    """내가 결재할 문서. 결재권자만."""
    rows = list(db.scalars(select(Approval).order_by(Approval.created_at.desc())))
    return [a for a in rows if a.status != "임시저장" and any(s.get("uid") == user.id for s in a.steps)]


@router.get("/approvals/mine", response_model=list[schemas.ApprovalOut])
def approval_mine(user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    return list(db.scalars(select(Approval).where(Approval.by_id == user.id).order_by(Approval.created_at.desc())))


@router.get("/approvals/of/{uid}")
def approvals_of(uid: str, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)) -> dict:
    """구성원 인수인계용 — 그 사람이 올린 진행 문서 수와, 그 사람 차례에서 멈춘 문서 수."""
    if not (user.role in ("prof", "staff", "admin") or user.delegated_admin):
        raise HTTPException(403, "권한이 없습니다")
    rows = list(db.scalars(select(Approval).where(Approval.status == "진행")))
    drafted = [a for a in rows if a.by_id == uid]
    waiting = [a for a in rows if (i := _current_index(a.steps)) is not None and a.steps[i].get("uid") == uid]
    return {"drafted": len(drafted), "waiting": len(waiting),
            "waiting_titles": [a.title for a in waiting[:3]],
            "waiting_ids": [a.id for a in waiting]}


@router.post("/approvals/handover")
def handover(body: schemas.HandoverIn, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)) -> dict:
    """퇴실·교체 인수인계 — 그 사람 차례에서 멈춘 진행 문서를 모두 다른 결재자에게 넘긴다(지도교수·행정·관리자·위임)."""
    if not (user.role in ("prof", "staff", "admin") or user.delegated_admin):
        raise HTTPException(403, "권한이 없습니다")
    if not body.to_uid or body.to_uid == body.from_uid:
        raise HTTPException(400, "넘겨받을 사람을 고르세요")
    moved, skipped = 0, []
    for a in db.scalars(select(Approval).where(Approval.status == "진행")):
        i = _current_index(a.steps)
        if i is None or a.steps[i].get("uid") != body.from_uid:
            continue
        if body.to_uid == a.by_id or any(s.get("uid") == body.to_uid for s in a.steps):
            skipped.append(a.doc_no or a.title)      # 기안자이거나 이미 결재선에 있으면 문서마다 손으로
            continue
        _reassign(db, a, idx=i, to_uid=body.to_uid, user=user, comment="인수인계")
        moved += 1
    db.commit()
    return {"moved": moved, "skipped": skipped,
            "detail": f"{moved}건을 넘겼습니다" + (f" · 직접 처리할 문서 {len(skipped)}건: {', '.join(skipped[:5])}" if skipped else "")}


def _doc_prefix(db: Session, doc_type: str) -> str:
    types = get_setting(db, "approval_types", DEFAULTS["approval_types"])
    for t in types:
        if t.get("name") == doc_type:
            return t.get("prefix", "DOC")
    return "DOC"


def _make_doc_no(db: Session, doc_type: str) -> str:
    """문서번호 = 접두어-연도-순번. 순번은 같은 접두어·연도에서 이미 쓴 가장 큰 번호 + 1.

    예전에는 전체 건수(count)로 매겨, 삭제(소프트삭제는 자동 필터로 빠짐)가 있으면 이미 쓴 번호가
    다시 나왔다. 삭제된 문서까지 포함해 최댓값을 보고, 동시에 두 건이 같은 번호를 받지 않도록
    트랜잭션 잠금을 건다(Postgres).
    """
    year = _kst_now().year
    prefix = _doc_prefix(db, doc_type)
    head = f"{prefix}-{year}-"
    if db.get_bind().dialect.name == "postgresql":
        db.execute(text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": "approval_doc_no:" + head})
    used = db.scalars(select(Approval.doc_no).where(Approval.doc_no.like(head + "%"))
                      .execution_options(include_deleted=True))
    seq = max((int(n[len(head):]) for n in used if n[len(head):].isdigit()), default=0) + 1
    return f"{head}{seq:03d}"


# ── 연동 문서(휴가·연구비 집행) ──
# 결재 결과를 휴가·집행에 넘기는 일은 서버가 한다. 문서 상태가 바뀔 때마다 "지금 이 상태"를
# 이벤트로 남기면(outbox → Redis Stream) attendance·funds 가 받아 자기 데이터에 맞춘다.
# 예전에는 결재 화면이 결과를 직접 넘기고 실패를 삼켜서 회수·삭제·승인취소가 반영되지 않았다.
LINKED_FINAL_APPROVER = {
    "leave": ("prof", "staff"),             # 휴가: 지도교수·행정(+위임) — attendance HR_ADMIN
    "expense": ("prof", "staff", "admin"),  # 연구비 집행: 교수·행정·관리자(+위임) — funds FINANCE_ADMIN
}


def _linked_kind(a: Approval) -> str:
    kind = (a.source_ref or "").split(":", 1)[0]
    return kind if kind in LINKED_FINAL_APPROVER else ""


def _result_link(a: Approval) -> str:
    """기안자에게 가는 결과 알림 링크 — 연동 문서면 그 업무 화면으로."""
    return {"leave": "/leave", "expense": "/expenses"}.get(_linked_kind(a), "/approvals")


def _emit_state(db: Session, a: Approval, decider: CurrentUser | None = None, status: str | None = None) -> None:
    """연동 문서면 현재 상태를 이벤트로 남긴다(같은 트랜잭션)."""
    if not _linked_kind(a):
        return
    emit(db, APPROVAL_STREAM, {
        "org": a.org_id, "approval_id": a.id, "source_ref": a.source_ref,
        "status": status or a.status, "drafter_id": a.by_id, "amount": a.amount,
        "decider": ({"id": decider.id, "name": decider.name, "role": decider.role,
                     "delegated": bool(decider.delegated_admin)} if decider else None),
    })


def _final_decider_of(a: Approval) -> dict | None:
    """재동기화용 — 최종 결재자(마지막 단계). 역할 기록이 없는 옛 문서는 role 이 비어 있어
    소비 측이 새로 승인 처리하지 않는다(이미 승인된 것은 그대로 둔다)."""
    last = a.steps[-1] if a.steps else None
    if not (last and last.get("decision")):
        return None
    return {"id": last.get("uid"), "name": "", "role": last.get("role", ""), "delegated": bool(last.get("delegated"))}


@router.post("/approvals", response_model=schemas.ApprovalOut, status_code=201)
def create_approval(body: schemas.ApprovalIn, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    ids, seen, steps = [uid for uid in body.approver_ids if uid and uid != user.id], set(), []
    for uid in ids:                       # 중복·기안자 제외, 순서 유지
        if uid in seen:
            continue
        seen.add(uid)
        steps.append({"uid": uid, "decision": None, "at": "", "comment": ""})
    if not body.draft and not steps:       # 상신은 결재선 필수, 임시저장은 생략 가능
        raise HTTPException(400, "결재선에 최소 1명의 결재자를 지정하세요")
    if body.source_ref and (body.source_ref.split(":", 1)[0] in LINKED_FINAL_APPROVER):
        # 같은 휴가·집행에 살아 있는 문서가 둘이면 어느 쪽 결과를 따를지 모호해진다(중복 클릭 등)
        # 같은 기안자 것만 본다 — 남이 먼저 문서를 걸어 본인 상신을 막지 못하게(소비 측은 기안자≠신청자 문서를 무시)
        live = db.scalar(select(Approval).where(Approval.source_ref == body.source_ref, Approval.by_id == user.id,
                                                Approval.status.in_(("진행", "임시저장"))))
        if live:
            raise HTTPException(409, f"이미 진행 중인 결재 문서가 있습니다({live.doc_no}) — 그 문서를 회수한 뒤 다시 올리세요")
    a = Approval(
        by_id=user.id, type=body.type, title=body.title, project_id=body.project_id,
        amount=body.amount, deduct_account=body.deduct_account, content=body.content, source_ref=body.source_ref,
        files=body.files, steps=steps, status="임시저장" if body.draft else "진행", doc_no=_make_doc_no(db, body.type),
        cc_uids=_clean_cc(body.cc_uids, user.id, steps), period_start=body.period_start, period_end=body.period_end,
    )
    _check_request(a)
    db.add(a); db.flush()
    if a.status == "진행":
        _notify_current_approver(db, a, user)
    _emit_state(db, a)
    db.commit(); db.refresh(a)
    return a


@router.put("/approvals/{aid}", response_model=schemas.ApprovalOut)
def update_approval(aid: str, body: schemas.ApprovalIn, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    a = db.get(Approval, aid)
    if not a:
        raise HTTPException(404, "문서 없음")
    if a.by_id != user.id:
        raise HTTPException(403, "본인 기안만 수정할 수 있습니다")
    if a.status == "승인" or any(s.get("decision") for s in a.steps):
        raise HTTPException(409, "이미 결재가 시작되어 수정할 수 없습니다")
    content_changed = (a.title, a.content, a.files, a.amount) != (body.title, body.content, body.files, body.amount or a.amount)
    a.type = body.type; a.title = body.title; a.project_id = body.project_id
    # 연동 문서(휴가·집행)는 금액을 화면이 비워 보내면 원래 금액을 지킨다 — 소비 측이 결재 금액과 집행 금액을 대조한다
    a.amount = body.amount or (a.amount if _linked_kind(a) else 0); a.deduct_account = body.deduct_account; a.content = body.content
    a.files = body.files
    a.cc_uids = _clean_cc(body.cc_uids, user.id, a.steps)
    a.period_start, a.period_end = body.period_start, body.period_end
    _check_request(a)
    if content_changed:
        a.version = (a.version or 1) + 1      # 결재자가 옛 판을 보고 결정하면 decide 가 409 로 막는다
    ids = [uid for uid in body.approver_ids if uid and uid != user.id]
    # 결재선 중복 제거(생성·재상신과 같은 규칙)
    _seen: set[str] = set()
    ids = [u for u in ids if not (u in _seen or _seen.add(u))]
    first_before = (a.steps[0].get("uid") if a.steps else "")
    if body.approver_ids:
        a.steps = [{"uid": uid, "decision": None, "at": "", "comment": ""} for uid in ids]
    if body.draft:
        a.status = "임시저장"
    elif a.status == "진행" and a.steps and (a.steps[0].get("uid") != first_before or content_changed):
        # 진행 중 결재선·내용 변경 — 지금 결재자에게 다시 알리고, 결재 요청을 받았다가 빠진 사람에게도 알린다
        # (아직 아무도 결재하지 않은 상태라 요청을 받은 사람은 첫 결재자뿐이다)
        _notify_current_approver(db, a, user)
        if first_before and first_before not in {x.get("uid") for x in a.steps}:
            notify(db, recipients=[first_before], kind="approval", title="결재선 변경",
                   body=f"{user.name}님이 '{a.title}' 결재선에서 회원님을 뺐습니다(결재하지 않아도 됩니다)",
                   link="/approvals", actor=user, ref_id=a.id)
    elif a.status == "임시저장":            # 임시저장 → 상신
        if not a.steps:
            raise HTTPException(400, "결재선에 최소 1명의 결재자를 지정하세요")
        a.status = "진행"
        a.doc_no = a.doc_no or _make_doc_no(db, body.type)
        _notify_current_approver(db, a, user)
    _emit_state(db, a)
    db.commit(); db.refresh(a)
    return a


def _current_index(steps: list[dict]) -> int | None:
    """순차 결재에서 지금 처리해야 할 단계 인덱스(앞 단계가 모두 승인된 첫 미결재)."""
    for i, s in enumerate(steps):
        if not s.get("decision"):
            return i
        if s.get("decision") == "반려":
            return None
    return None


@router.post("/approvals/{aid}/decide", response_model=schemas.ApprovalOut)
def decide_approval(aid: str, body: schemas.DecideIn, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    a = db.get(Approval, aid)
    if not a:
        raise HTTPException(404, "문서 없음")
    if a.status != "진행":
        raise HTTPException(409, "이미 종결된 문서입니다")
    if body.decision not in ("승인", "반려"):
        raise HTTPException(400, "결재 결정은 승인/반려만 가능합니다")
    idx = _current_index(a.steps)
    if idx is None or a.steps[idx].get("uid") != user.id:
        raise HTTPException(403, "결재 차례가 아닙니다")
    if body.decision == "반려" and not body.comment.strip():
        raise HTTPException(400, "반려 시 사유를 입력하세요")
    if body.version is not None and body.version != (a.version or 1):
        raise HTTPException(409, "결재를 여는 사이 기안자가 문서를 고쳤습니다 — 새로 열어 바뀐 내용을 확인하세요")
    kind = _linked_kind(a)
    is_final = all(s.get("decision") == "승인" for i, s in enumerate(a.steps) if i != idx)
    if kind and body.decision == "승인" and is_final:
        allowed = LINKED_FINAL_APPROVER[kind]
        if not (user.role in allowed or user.delegated_admin):
            who = "지도교수·행정·관리자(위임 포함)" if kind == "expense" else "지도교수·행정(위임 포함)"
            raise HTTPException(403, f"이 문서는 {who}만 최종 승인할 수 있습니다 — [결재자 변경]으로 넘기세요")
    new_line = [dict(s) for s in a.steps]
    # 결재 당시 역할도 남긴다 — 재동기화 때 최종 승인 권한을 다시 확인할 수 있게
    new_line[idx] = {**new_line[idx], "decision": body.decision, "at": _today(), "comment": body.comment,
                     "role": user.role, "delegated": bool(user.delegated_admin)}
    a.steps = new_line
    if body.decision == "반려":
        a.status = "반려"
        notify(db, recipients=[a.by_id], kind="approval", title="결재 반려",
               body=f"{user.name}님이 '{a.title}' 결재를 반려했습니다", link=_result_link(a), actor=user, ref_id=a.id)
        _notify_cc(db, a, user, "반려")
    elif all(s.get("decision") == "승인" for s in a.steps):
        a.status = "승인"
        notify(db, recipients=[a.by_id], kind="approval", title="결재 승인 완료",
               body=f"'{a.title}' 결재가 최종 승인되었습니다", link=_result_link(a), actor=user, ref_id=a.id)
        _notify_cc(db, a, user, "승인")
        _emit_request(db, a)
    else:                                                         # 중간 승인 → 다음 차례 결재자 호출
        _notify_current_approver(db, a, user)
    record(db, user, f"결재 {body.decision}", a.doc_no, a.title)
    _emit_state(db, a, decider=user)
    db.commit(); db.refresh(a)
    return a


@router.post("/approvals/{aid}/undo", response_model=schemas.ApprovalOut)
def undo_approval(aid: str, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    """승인/반려 사후 취소 — 본인 결재 단계와 그 이후를 초기화하고 진행 상태로 되돌려 재결재."""
    a = db.get(Approval, aid)
    if not a:
        raise HTTPException(404, "문서 없음")
    idx = next((i for i, s in enumerate(a.steps) if s.get("uid") == user.id and s.get("decision")), None)
    if idx is None:
        raise HTTPException(403, "취소할 본인 결재가 없습니다")
    if any(s.get("decision") for s in a.steps[idx + 1:]):    # 다음 결재자가 이미 결재했으면 취소 불가
        raise HTTPException(409, "다음 결재자가 이미 결재하여 승인취소할 수 없습니다")
    was_final = a.status == "승인"            # 품의 최종 승인을 취소하면 만들어 둔 초안·출장 근태를 거둔다
    new_line = [dict(s) for s in a.steps]
    new_line[idx] = {**new_line[idx], "decision": None, "at": "", "comment": "", "role": "", "delegated": False}    # 본인 단계만 초기화
    a.steps = new_line
    a.status = "진행"
    record(db, user, "결재 승인취소", a.doc_no, a.title)
    notify(db, recipients=[a.by_id], kind="approval", title="결재 승인취소",
           body=f"{user.name}님이 '{a.title}' 결재를 취소해 다시 결재 중입니다", link=_result_link(a), actor=user, ref_id=a.id)
    _emit_state(db, a)
    if was_final:
        _emit_request(db, a)          # 품의 승인이 취소되면 만들어 둔 집행 초안·출장 근태를 거둔다
    db.commit(); db.refresh(a)
    return a


@router.post("/approvals/{aid}/recall", response_model=schemas.ApprovalOut)
def recall_approval(aid: str, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    """기안자가 상신을 회수 — 아직 아무도 결재하지 않은 경우만."""
    a = db.get(Approval, aid)
    if not a:
        raise HTTPException(404, "문서 없음")
    if a.by_id != user.id:
        raise HTTPException(403, "본인 기안만 회수할 수 있습니다")
    if any(s.get("decision") for s in a.steps):
        raise HTTPException(409, "이미 결재가 시작되어 회수할 수 없습니다")
    idx = _current_index(a.steps)
    if idx is not None and a.status == "진행":
        notify(db, recipients=[a.steps[idx].get("uid")], kind="approval", title="결재 회수",
               body=f"{user.name}님이 '{a.title}' 문서를 회수했습니다(결재하지 않아도 됩니다)", link="/approvals",
               actor=user, ref_id=a.id)
    a.status = "회수"
    record(db, user, "결재 회수", a.doc_no, a.title)
    _emit_state(db, a)
    db.commit(); db.refresh(a)
    return a


@router.post("/approvals/{aid}/resubmit", response_model=schemas.ApprovalOut)
def resubmit_approval(aid: str, body: schemas.ApprovalIn, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    """반려·회수된 문서를 보강해 재상신(같은 문서, 결재선 초기화)."""
    a = db.get(Approval, aid)
    if not a:
        raise HTTPException(404, "문서 없음")
    if a.by_id != user.id:
        raise HTTPException(403, "본인 기안만 재상신할 수 있습니다")
    if a.status not in ("반려", "회수"):
        raise HTTPException(409, "반려·회수된 문서만 재상신할 수 있습니다")
    ids = [uid for uid in body.approver_ids if uid and uid != user.id]
    if not ids:
        raise HTTPException(400, "결재선에 최소 1명의 결재자를 지정하세요")
    seen, steps = set(), []
    for uid in ids:
        if uid in seen:
            continue
        seen.add(uid)
        steps.append({"uid": uid, "decision": None, "at": "", "comment": ""})
    a.type = body.type; a.title = body.title; a.project_id = body.project_id
    # 연동 문서(휴가·집행)는 금액을 화면이 비워 보내면 원래 금액을 지킨다 — 소비 측이 결재 금액과 집행 금액을 대조한다
    a.amount = body.amount or (a.amount if _linked_kind(a) else 0); a.deduct_account = body.deduct_account; a.content = body.content
    a.files = body.files
    a.steps = steps; a.status = "진행"; a.version = (a.version or 1) + 1
    a.cc_uids = _clean_cc(body.cc_uids, user.id, steps)
    a.period_start, a.period_end = body.period_start, body.period_end
    _check_request(a)
    _notify_current_approver(db, a, user)
    _emit_state(db, a)
    db.commit(); db.refresh(a)
    return a


@router.delete("/approvals/{aid}", status_code=204)
def delete_approval(aid: str, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    """기안자가 문서 삭제 — 결재선에 아무도 결재하지 않은 경우만(진행 전·회수)."""
    a = db.get(Approval, aid)
    if not a:
        raise HTTPException(404, "문서 없음")
    if a.by_id != user.id:
        raise HTTPException(403, "본인 기안만 삭제할 수 있습니다")
    if any(s.get("decision") for s in a.steps):
        raise HTTPException(409, "이미 결재가 시작되어 삭제할 수 없습니다")
    idx = _current_index(a.steps)
    if a.status == "진행" and idx is not None:   # 결재 요청을 받았던 사람에게 더는 할 일이 없다고 알린다
        notify(db, recipients=[a.steps[idx].get("uid")], kind="approval", title="결재 문서 삭제",
               body=f"{user.name}님이 '{a.title}' 문서를 삭제했습니다(결재하지 않아도 됩니다)", link="/approvals",
               actor=user, ref_id=a.id)
    record(db, user, "결재 문서 삭제", a.doc_no, a.title)
    a.deleted_at = datetime.now(timezone.utc)
    _emit_state(db, a, status="삭제")
    db.commit()


@router.post("/approvals/resync")
def resync_linked(body: schemas.ResyncIn | None = None, _: CurrentUser = Depends(require_roles("admin")), db: Session = Depends(get_db)):
    """연동 문서(휴가·집행)의 현재 상태를 다시 내보낸다 — 예전 방식에서 어긋난 상태를 맞출 때.

    · 같은 휴가·집행에 문서가 여럿이면 가장 최근 문서 하나만 보낸다(옛 반려 문서가 새 승인을 덮지 않게).
    · 예전 문서는 결재자 역할 기록이 없다. 화면이 구성원 역할표(roles)를 함께 보내면 그것으로 채운다
      — 관리자가 직접 실행하는 정리 작업이라 이 표를 믿는다. 없으면 소비 측이 승인을 새로 반영하지 않는다.
    소비 측은 같은 상태가 다시 와도 결과가 같다(멱등).
    """
    # (연결 대상, 기안자)마다 최신 문서 — 남이 같은 대상에 건 문서가 정상 문서를 가리지 않게(소비 측은 기안자≠신청자를 무시)
    latest: dict[tuple[str, str], Approval] = {}
    rows = db.scalars(select(Approval).where(Approval.source_ref != "").order_by(Approval.created_at)
                      .execution_options(include_deleted=True))
    for a in rows:
        if _linked_kind(a):
            latest[(a.source_ref, a.by_id)] = a            # 생성 순으로 덮어 마지막(최신)만 남긴다
    for a in latest.values():
        st = "삭제" if a.deleted_at else a.status
        decider = _final_decider_of(a) if st == "승인" else None
        if decider and not decider.get("role"):
            r = ((body.roles if body else {}) or {}).get(decider["id"]) or {}
            decider = {**decider, "role": r.get("role", ""), "delegated": bool(r.get("delegated"))}
        emit(db, APPROVAL_STREAM, {
            "org": a.org_id, "approval_id": a.id, "source_ref": a.source_ref, "status": st,
            "drafter_id": a.by_id, "amount": a.amount, "decider": decider, "resync": True,
        })
    record(db, _, "전자결재 연동 재동기화", "", f"{len(latest)}건")
    db.commit()
    return {"detail": f"연동 문서 {len(latest)}건의 상태를 다시 보냈습니다"}


@router.post("/approvals/{aid}/reassign", response_model=schemas.ApprovalOut)
def reassign_approver(aid: str, body: schemas.ReassignIn, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    """결재자 변경(대결) — 지금 차례인 결재자를 다른 사람으로 바꾼다.

    결재자가 부재(휴가·출장)이거나 결재 권한이 없는 사람이 마지막 단계에 있어 문서가 멈췄을 때 쓴다.
    기안자, 지금 차례인 결재자 본인, 지도교수가 할 수 있다.
    """
    a = db.get(Approval, aid)
    if not a:
        raise HTTPException(404, "문서 없음")
    if a.status != "진행":
        raise HTTPException(409, "진행 중인 문서만 결재자를 바꿀 수 있습니다")
    idx = _current_index(a.steps)
    if idx is None:
        raise HTTPException(409, "결재할 차례가 없습니다")
    cur = a.steps[idx].get("uid")
    # 기안자·지금 결재자 외에, 인수인계(퇴실자 차례에서 멈춘 문서)를 위해 지도교수·행정·관리자(+위임)도 넘길 수 있다.
    # 넘겨받은 사람이 휴가·집행 문서를 최종 승인하려면 decide 의 최종 결재자 역할 검사를 그대로 거친다.
    if user.id not in (a.by_id, cur) and not (user.role in ("prof", "staff", "admin") or user.delegated_admin):
        raise HTTPException(403, "기안자·현재 결재자·지도교수·행정만 결재자를 바꿀 수 있습니다")
    if not body.uid or body.uid == a.by_id:
        raise HTTPException(400, "기안자는 결재자가 될 수 없습니다")
    if any(s.get("uid") == body.uid for s in a.steps):
        raise HTTPException(400, "이미 결재선에 있는 사람입니다")
    _reassign(db, a, idx=idx, to_uid=body.uid, user=user, comment=body.comment)
    db.commit(); db.refresh(a)
    return a


def _reassign(db: Session, a: Approval, *, idx: int, to_uid: str, user: CurrentUser, comment: str = "", _depth: int = 0) -> None:
    cur = a.steps[idx].get("uid")
    new_line = [dict(s) for s in a.steps]
    new_line[idx] = {"uid": to_uid, "decision": None, "at": "", "comment": "", "proxy_for": cur}
    a.steps = new_line
    record(db, user, "결재자 변경", a.doc_no, f"{cur} → {to_uid} {comment}".strip())
    if a.by_id != user.id:
        notify(db, recipients=[a.by_id], kind="approval", title="결재자 변경",
               body=f"{user.name}님이 '{a.title}' 결재를 다른 결재자에게 넘겼습니다", link=_result_link(a), actor=user, ref_id=a.id)
    if cur and cur != user.id:
        notify(db, recipients=[cur], kind="approval", title="결재자 변경",
               body=f"{user.name}님이 '{a.title}' 결재를 다른 결재자에게 넘겼습니다", link="/approvals",
               actor=user, ref_id=a.id)
    _notify_current_approver(db, a, user, _depth=_depth)


# ── 품의 → 연구비 집행 초안·출장 근태 ──
REQUEST_TYPES = ("구매 품의", "출장 품의")


def _check_request(a: Approval) -> None:
    if a.type == "출장 품의" and a.period_start and a.period_end and a.period_end < a.period_start:
        raise HTTPException(400, "출장 종료일이 시작일보다 빠릅니다")


def _emit_request(db: Session, a: Approval) -> None:
    """구매·출장 품의가 최종 승인(또는 승인취소)되면 알린다 — funds 는 '작성중' 집행 초안을, attendance 는 출장 근태를 만든다/거둔다."""
    if a.type not in REQUEST_TYPES:
        return
    emit(db, APPROVAL_STREAM, {
        "type": "request", "org": a.org_id, "approval_id": a.id, "doc_no": a.doc_no, "doc_type": a.type,
        "status": a.status, "title": a.title, "drafter_id": a.by_id, "project_id": a.project_id,
        "amount": a.amount, "category": a.deduct_account,
        "period_start": a.period_start.isoformat() if a.period_start else "",
        "period_end": a.period_end.isoformat() if a.period_end else "",
    })


# ── 브랜드 이미지(로고) ──
@router.post("/branding/image")
async def upload_branding_image(files: list[UploadFile] = File(...), _: CurrentUser = Depends(require_roles("admin"))):
    """로고 업로드 → data URI.

    첨부는 로그인해야 열리지만 로고는 로그인 화면에도 필요하다. 파일 대신 설정값으로
    보관해 무인증 경로를 만들지 않고, DB 백업만으로 복구되게 한다.
    """
    f = files[0]
    ext = os.path.splitext(f.filename or "")[1].lower()
    if ext not in IMAGE_EXT:
        raise HTTPException(400, "로고는 PNG·JPG·GIF·WEBP 이미지만 올릴 수 있습니다")
    raw = await f.read(MAX_LOGO_BYTES + 1)
    if len(raw) > MAX_LOGO_BYTES:
        raise HTTPException(413, f"로고 이미지는 {MAX_LOGO_BYTES // 1024}KB 이하여야 합니다")
    mime = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
            ".gif": "image/gif", ".webp": "image/webp"}[ext]
    return [{"name": f.filename, "url": f"data:{mime};base64,{base64.b64encode(raw).decode()}"}]
