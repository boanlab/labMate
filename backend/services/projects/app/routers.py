"""연구 도메인 라우터 — 프로젝트/세부업무/마일스톤/실적 CRUD."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import io
import os
import re
import secrets
import string
import zipfile

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status
from fastapi.responses import StreamingResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from labmate_common.config import settings
from labmate_common.audit import record
from labmate_common.events import PROJECT_STREAM, emit
from labmate_common.uploads import save_uploads
from labmate_common.db import get_db
from labmate_common.deps import CurrentUser, get_current_user
from labmate_common.notifications import notify

from . import schemas
from .models import (ArchivePage, ArchiveRevision, DepartedUser, DailyLog, KeyResult, Milestone, NotePage, Objective, Project,
                     Publication, Task)

router = APIRouter()


def _project_members(p: Project) -> list[str]:
    """과제 참여 대상 uid 모음(책임자·실무담당·참여자)."""
    return [x for x in [p.lead_id, p.pm_id, *(p.members or [])] if x]


def _gen_code(db: Session) -> str:
    """관리코드 미입력 시 랜덤 XXXX-XXXX(영문 대문자+숫자) 생성, org 내 중복 회피."""
    alphabet = string.ascii_uppercase + string.digits
    code = ""
    for _ in range(10):
        code = "-".join("".join(secrets.choice(alphabet) for _ in range(4)) for _ in range(2))
        if not db.scalar(select(Project.id).where(Project.code == code)):
            break
    return code
MANAGER_ROLES = ("prof", "staff")


def _can_manage(user: CurrentUser) -> bool:
    return user.role in MANAGER_ROLES


def _can_manage_project(user: CurrentUser) -> bool:
    """연구과제 추가/수정/삭제 — 교수·행정(협약·참여연구원 관리)·위임 연구원, 또는 시스템관리자(일괄 데이터 관리)."""
    return user.role in ("prof", "staff", "admin") or bool(user.delegated_admin)


PERIOD_KEYS = ("year_start", "year_end")


def _can_edit_pj(user: CurrentUser, p: Project) -> bool:
    """연구과제·프로젝트 모두 교수·위임 또는 책임자·담당자가 수정·삭제(생성은 grant만 교수·위임).
    프로젝트는 만든 사람도 — 담당자를 다른 사람으로 정하면 만든 학생이 고치지 못하던 문제."""
    return (_can_manage_project(user) or user.id in (p.lead_id, p.pm_id)
            or (p.kind == "activity" and (p.meta or {}).get("created_by") == user.id))


def _can_edit_project(user: CurrentUser, p: Project) -> bool:
    """과제 PI/PM/참여자 또는 관리자만 과제 산출물을 편집."""
    return _can_manage(user) or user.id in (p.lead_id, p.pm_id) or user.id in (p.members or [])


def _is_work_admin(user: CurrentUser) -> bool:
    """세부업무 관리자급 — 교수·행정·위임·시스템관리자(일괄 데이터 관리)."""
    return user.role in ("prof", "staff", "admin") or bool(user.delegated_admin)


def _open_activity(user: CurrentUser, p: Project) -> bool:
    """활동 프로젝트(논문·스터디 등)는 연구실 구성원 누구나 보고 업무를 더하고 맡는다.
    연구과제(grant)는 참여율·인건비와 묶여 있어 참여자만 그대로."""
    return p.kind == "activity" and user.role != "admin"


def _can_add_task(user: CurrentUser, p: Project) -> bool:
    """세부업무 추가 — 교수·행정·위임 + 책임자·담당자 + 참여 연구원(활동 프로젝트는 구성원 누구나)."""
    return _is_work_admin(user) or user.id in (p.lead_id, p.pm_id) or user.id in (p.members or []) or _open_activity(user, p)


def _can_manage_task(user: CurrentUser, p: Project, t: Task) -> bool:
    """세부업무 수정·삭제 — 교수·행정·위임·책임자·담당자, 참여 연구원은 본인이 추가하거나 담당인 업무."""
    if _is_work_admin(user) or user.id in (p.lead_id, p.pm_id):
        return True
    return t.by_id == user.id or t.assignee_id == user.id


# ── 프로젝트 ──
@router.get("/projects", response_model=list[schemas.ProjectOut])
def list_projects(kind: str | None = None, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    q = select(Project).order_by(Project.created_at)
    if kind:
        q = q.where(Project.kind == kind)
    rows = list(db.scalars(q))
    if _is_work_admin(user):          # 교수·행정·위임은 연구실 전체
        return rows
    uid = user.id                     # 그 외는 참여(책임자·담당자·참여 연구원) 과제 + 활동 프로젝트
    return [p for p in rows if uid in (p.lead_id, p.pm_id) or uid in (p.members or []) or _open_activity(user, p)]


@router.post("/projects", response_model=schemas.ProjectOut, status_code=201)
def create_project(body: schemas.ProjectIn, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    # 연구과제(grant)는 교수·위임 연구원만 / 프로젝트(activity)는 구성원 누구나 등록
    if body.kind == "grant" and not _can_manage_project(user):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "연구과제 생성 권한이 없습니다 (교수·위임 연구원만)")
    p = Project(**body.model_dump())
    if p.status == CLOSED:
        p.status = "진행 중"                 # 종료는 '과제 종료' 절차로만(연차 마감이 함께 돈다)
    if p.kind == "activity":
        p.meta = {**(p.meta or {}), "created_by": user.id}
    if not (p.code or "").strip():        # 관리코드 미입력 시 랜덤 코드 자동 부여
        p.code = _gen_code(db)
    # 활동 프로젝트: 생성자를 참여자로 자동 포함(가시성 보장)
    if p.kind == "activity" and user.id not in (p.lead_id, p.pm_id) and user.id not in (p.members or []):
        p.members = list(p.members or []) + [user.id]
    db.add(p)
    db.flush()
    _label = "연구과제" if p.kind == "grant" else "프로젝트"
    notify(db, recipients=_project_members(p), kind="project", title=f"{_label} 배정",
           body=f"{user.name}님이 '{p.name}' {_label}에 회원님을 참여자로 지정했습니다",
           link="/grants" if p.kind == "grant" else "/projects", actor=user, ref_id=p.id)
    _emit_grant(db, p)
    db.commit()
    db.refresh(p)
    return p


def _task_link(p: Project | None) -> str:
    """업무 알림 링크 — 연구과제는 /grants, 프로젝트는 /projects 로(예전엔 /projects 고정이라 과제 업무가 안 열렸다)."""
    if not p:
        return "/tasks"
    return f"{'/grants' if p.kind == 'grant' else '/projects'}?open={p.id}"


def _check_assignee(p: Project, uid: str) -> None:
    """연구과제 담당자는 과제 참여자여야 한다 — 참여율·인건비와 맞물린다. 활동 프로젝트는 누구나 볼 수 있어 제한하지 않는다."""
    if uid and p.kind == "grant" and uid not in _project_members(p):
        raise HTTPException(400, "담당자는 과제 참여자(책임자·실무담당·참여 연구원)여야 합니다 — 먼저 참여자로 추가하세요")


def _emit_grant(db: Session, p: Project, deleted: bool = False, by: CurrentUser | None = None) -> None:
    """연구과제 기간을 funds 에 알린다(연차별 예산·집행 구간). 프로젝트(activity)는 예산이 없어 보내지 않는다."""
    if p.kind != "grant":
        return
    m = p.meta or {}
    emit(db, PROJECT_STREAM, {
        "type": "grant", "org": p.org_id, "project_id": p.id, "deleted": deleted,
        "start": p.start.isoformat() if p.start else "", "end": p.end.isoformat() if p.end else "",
        "year_start": m.get("year_start") or "", "year_end": m.get("year_end") or "",
        "closed": p.status == CLOSED,          # 과제 종료 → funds 가 모든 연차를 마감한다
        "by": {"id": by.id, "name": by.name} if by else None,   # 기간 변경으로 연차 마감이 풀리면 funds 가 기록·알림
    })


CLOSED = "종료"


def _guard_closed(p: Project | None, what: str = "수정") -> None:
    """종료한 연구과제는 읽기 전용 — 지도교수가 다시 열어야 고칠 수 있다."""
    if p is not None and p.kind == "grant" and p.status == CLOSED:
        raise HTTPException(409, f"종료한 연구과제라 {what}할 수 없습니다 — 지도교수가 과제를 다시 열어야 합니다")


def _in_project(user: CurrentUser, p: Project) -> bool:
    """과제 내용을 볼 수 있는가 — 목록(/projects)과 같은 기준."""
    return _is_work_admin(user) or user.id in _project_members(p) or _open_activity(user, p)


@router.get("/projects/{pid}", response_model=schemas.ProjectOut)
def get_project(pid: str, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    p = db.get(Project, pid)
    if not p or not _in_project(user, p):
        raise HTTPException(404, "과제 없음")
    return p


@router.patch("/projects/{pid}", response_model=schemas.ProjectOut)
def update_project(pid: str, body: schemas.ProjectIn, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    p = db.get(Project, pid)
    if not p:
        raise HTTPException(404, "과제 없음")
    if not _can_edit_pj(user, p):
        raise HTTPException(403, "수정 권한이 없습니다")
    _guard_closed(p)
    if body.kind != p.kind and "kind" in body.model_fields_set:
        # 프로젝트 → 연구과제로 바꾸면 '연구과제는 교수·위임만 만든다'를 우회하고, 반대는 예산 연차 구간이 남는다
        raise HTTPException(400, "연구과제·프로젝트 구분은 바꿀 수 없습니다 — 새로 만드세요")
    if p.kind == "grant" and not _can_manage_project(user):
        # 과제 기간은 연차 구간·연차 마감을 정한다 — 책임자·실무담당 학생이 바꾸면 교수 전용인 마감 해제를 우회한다
        sent = body.model_dump(exclude_unset=True)
        new_meta = sent.get("meta") or {}
        if (("start" in sent and sent["start"] != p.start) or ("end" in sent and sent["end"] != p.end)
                or ("meta" in sent and any((new_meta.get(k) or "") != ((p.meta or {}).get(k) or "") for k in PERIOD_KEYS))):
            raise HTTPException(403, "연구과제 기간은 지도교수·행정·위임 연구원만 바꿀 수 있습니다")
    before = set(_project_members(p))
    for k, v in body.model_dump(exclude_unset=True).items():       # 보낸 필드만 갱신(미입력 필드 보존)
        if k == "status" and v == CLOSED:
            continue                         # 종료는 '과제 종료' 절차로만
        if k == "meta" and (p.meta or {}).get("created_by"):
            v = {**(v or {}), "created_by": p.meta["created_by"]}   # 만든 사람 기록은 화면이 덮지 못하게
        setattr(p, k, v)
    after = set(_project_members(p))
    _label = "연구과제" if p.kind == "grant" else "프로젝트"
    _link = "/grants" if p.kind == "grant" else "/projects"
    # 참여자에서 빠진 사람이 맡던 업무는 담당을 비운다 — 과제를 못 보는 사람에게 업무·마감 알림만 남지 않게.
    # 책임자·실무담당에게 다시 배정하라고 알린다
    gone = before - after
    orphaned = [t for t in db.scalars(select(Task).where(Task.project_id == p.id, Task.status != "완료")) if t.assignee_id in gone]
    for t in orphaned:
        t.assignee_id = ""
    if orphaned:
        notify(db, recipients=[u for u in {p.lead_id, p.pm_id} if u and u != user.id], kind="task", title="담당자 없는 업무",
               body=f"'{p.name}' 참여자 변경으로 업무 {len(orphaned)}건의 담당자가 비었습니다 — 다시 배정하세요",
               link=_task_link(p), actor=user, ref_id=p.id)
        record(db, user, "참여자 제외로 업무 담당 해제", p.code, f"{len(orphaned)}건")
    notify(db, recipients=[u for u in after if u not in before], kind="project", title=f"{_label} 배정",
           body=f"{user.name}님이 '{p.name}' {_label}에 회원님을 참여자로 지정했습니다", link=_link, actor=user, ref_id=p.id)
    notify(db, recipients=[u for u in before if u not in after], kind="project", title=f"{_label} 제외",
           body=f"{user.name}님이 '{p.name}' {_label}에서 회원님을 제외했습니다", link=_link, actor=user, ref_id=p.id)
    _emit_grant(db, p, by=user)
    db.commit()
    db.refresh(p)
    return p


@router.delete("/projects/{pid}", status_code=204)
def delete_project(pid: str, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    p = db.get(Project, pid)
    if p and not _can_edit_pj(user, p):
        raise HTTPException(403, "삭제 권한이 없습니다")
    _guard_closed(p, "삭제")              # 종료 과제를 지우면 연차 마감·정산 기록까지 사라진다 — 다시 연 뒤에만
    if p and p.kind == "grant" and not _can_manage_project(user):
        # 연구과제 삭제는 만들 수 있는 사람(교수·위임)만 — 실무담당 학생이 과제·업무·예산 연차를 통째로 지우지 못하게
        raise HTTPException(403, "연구과제 삭제는 지도교수·위임 연구원만 할 수 있습니다")
    if p:
        _label = "연구과제" if p.kind == "grant" else "프로젝트"
        notify(db, recipients=_project_members(p), kind="project", title=f"{_label} 삭제",
               body=f"{user.name}님이 '{p.name}' {_label}을(를) 삭제했습니다",
               link="/grants" if p.kind == "grant" else "/projects", actor=user, ref_id=p.id)
        now = datetime.now(timezone.utc)
        record(db, user, f"{_label} 삭제", p.code, p.name)
        p.deleted_at = now
        # 소프트삭제라 ORM cascade 가 돌지 않는다 — 딸린 업무·마일스톤도 함께 지운다
        # (안 지우면 아무도 고칠 수 없는 업무와 지울 수 없는 마감 알림이 남았다)
        for t in db.scalars(select(Task).where(Task.project_id == p.id)):
            t.deleted_at = now
        for m in db.scalars(select(Milestone).where(Milestone.project_id == p.id)):
            m.deleted_at = now
        _emit_grant(db, p, deleted=True)
        db.commit()


@router.post("/projects/{pid}/close", response_model=schemas.ProjectOut)
def close_project(pid: str, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    """연구과제 종료 — 읽기 전용으로 바꾸고 모든 연차를 마감한다(지도교수·행정·위임).
    남은 업무·마일스톤은 그대로 기록으로 남는다(지우지 않는다)."""
    p = db.get(Project, pid)
    if not p or p.kind != "grant":
        raise HTTPException(404, "연구과제 없음")
    if user.role not in ("prof", "staff"):
        # 모든 연차를 마감하는 일이라 연차 마감 권한(교수·행정)과 같게 — 위임 연구원은 교수만 풀 수 있는 잠금을 걸 수 없다
        raise HTTPException(403, "과제 종료는 지도교수·행정만 할 수 있습니다")
    if p.status == CLOSED:
        raise HTTPException(409, "이미 종료한 과제입니다")
    p.status = CLOSED
    open_tasks = db.scalar(select(func.count()).select_from(Task).where(Task.project_id == p.id, Task.status != "완료")) or 0
    notify(db, recipients=_project_members(p), kind="project", title="연구과제 종료",
           body=f"{user.name}님이 '{p.name}' 과제를 종료했습니다(읽기 전용)", link=f"/grants?open={p.id}", actor=user, ref_id=p.id)
    record(db, user, "연구과제 종료", p.code, f"{p.name} · 미완료 업무 {open_tasks}건")
    _emit_grant(db, p, by=user)
    db.commit(); db.refresh(p)
    return p


@router.post("/projects/{pid}/reopen", response_model=schemas.ProjectOut)
def reopen_project(pid: str, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    """종료한 과제를 다시 연다(지도교수만). 마감한 연차는 그대로 두므로 필요한 연차만 예산 화면에서 마감을 푼다."""
    p = db.get(Project, pid)
    if not p or p.kind != "grant":
        raise HTTPException(404, "연구과제 없음")
    if user.role != "prof":
        raise HTTPException(403, "종료한 과제는 지도교수만 다시 열 수 있습니다")
    if p.status != CLOSED:
        raise HTTPException(409, "종료한 과제가 아닙니다")
    p.status = "진행 중"
    record(db, user, "연구과제 다시 열기", p.code, p.name)
    _emit_grant(db, p, by=user)
    db.commit(); db.refresh(p)
    return p


# ── 세부업무 ──
@router.get("/projects/{pid}/tasks", response_model=list[schemas.TaskOut])
def list_tasks(pid: str, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    p = db.get(Project, pid)
    if not p or not _in_project(user, p):
        raise HTTPException(404, "과제 없음")
    return list(db.scalars(select(Task).where(Task.project_id == pid)))


def _fix_done_date(t: Task) -> None:
    """실제 마감일은 완료일 때만 — 완료에서 되돌리면 지우고, 완료인데 비었으면 오늘(KST)."""
    if t.status != "완료":
        t.done_date = None
    elif not t.done_date:
        t.done_date = datetime.now(timezone(timedelta(hours=9))).date()


@router.post("/projects/{pid}/tasks", response_model=schemas.TaskOut, status_code=201)
def create_task(pid: str, body: schemas.TaskIn, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    p = db.get(Project, pid)
    if not p:
        raise HTTPException(404, "과제 없음")
    if not _can_add_task(user, p):
        raise HTTPException(403, "과제 참여자만 업무를 등록할 수 있습니다")
    _guard_closed(p, "업무를 추가")
    _check_assignee(p, body.assignee_id)
    t = Task(project_id=pid, by_id=user.id, **body.model_dump())
    _fix_done_date(t)
    db.add(t)
    db.flush()
    if t.assignee_id:
        notify(db, recipients=[t.assignee_id], kind="task", title="세부업무 배정",
               body=f"{user.name}님이 '{t.title}' 업무를 회원님에게 배정했습니다", link=_task_link(p),
               actor=user, ref_id=t.id)
    db.commit()
    db.refresh(t)
    return t


@router.patch("/tasks/{tid}", response_model=schemas.TaskOut)
def update_task(tid: str, body: schemas.TaskIn, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    t = db.get(Task, tid)
    if not t:
        raise HTTPException(404, "업무 없음")
    p = db.get(Project, t.project_id)
    if not (p and _can_manage_task(user, p, t)):
        raise HTTPException(403, "수정 권한이 없습니다")
    _guard_closed(p, "업무를 수정")
    prev_assignee = t.assignee_id
    prev_due = t.due
    if body.assignee_id != prev_assignee:
        _check_assignee(p, body.assignee_id)
    for k, v in body.model_dump().items():
        setattr(t, k, v)
    _fix_done_date(t)
    if t.assignee_id != prev_assignee:                        # 담당자 변경
        if t.assignee_id:
            notify(db, recipients=[t.assignee_id], kind="task", title="세부업무 배정",
                   body=f"{user.name}님이 '{t.title}' 업무를 회원님에게 배정했습니다", link=_task_link(p),
                   actor=user, ref_id=t.id)
        if prev_assignee:                                     # 기존 담당자에게 해제 통지
            notify(db, recipients=[prev_assignee], kind="task", title="세부업무 담당 해제",
                   body=f"{user.name}님이 '{t.title}' 업무 담당에서 회원님을 해제했습니다", link=_task_link(p),
                   actor=user, ref_id=t.id)
    elif t.assignee_id and t.due != prev_due:                 # 같은 담당자인데 남이 마감일을 바꿈 — 담당자가 모르면 일정이 어긋난다
        notify(db, recipients=[t.assignee_id], kind="task", title="세부업무 마감 변경",
               body=f"{user.name}님이 '{t.title}' 마감을 {prev_due or '없음'} → {t.due or '없음'}(으)로 바꿨습니다", link=_task_link(p),
               actor=user, ref_id=t.id)
    db.commit()
    db.refresh(t)
    return t


@router.delete("/tasks/{tid}", status_code=204)
def delete_task(tid: str, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    t = db.get(Task, tid)
    if not t:
        return
    p = db.get(Project, t.project_id)
    if not (p and _can_manage_task(user, p, t)):
        raise HTTPException(403, "삭제 권한이 없습니다")
    _guard_closed(p, "업무를 삭제")
    if t.assignee_id:
        notify(db, recipients=[t.assignee_id], kind="task", title="세부업무 삭제",
               body=f"{user.name}님이 회원님 담당 업무 '{t.title}'을(를) 삭제했습니다", link=_task_link(p),
               actor=user, ref_id=t.id)
    t.deleted_at = datetime.now(timezone.utc)
    db.commit()


@router.get("/tasks", response_model=list[schemas.TaskOut])
def list_all_tasks(user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    """대시보드용 세부 업무. 교수·행정·위임은 연구실 전체, 그 외는 참여 과제 업무 + 본인 담당·작성 업무."""
    projects = {p.id: p for p in db.scalars(select(Project))}          # 삭제된 과제는 자동으로 빠진다
    rows = [t for t in db.scalars(select(Task).order_by(Task.due)) if t.project_id in projects]
    for t in rows:
        t.project_kind = projects[t.project_id].kind                    # 화면이 /grants·/projects 링크를 고르게
    if _is_work_admin(user):
        return rows
    mine = {pid for pid, p in projects.items() if _in_project(user, p)}
    return [t for t in rows if t.project_id in mine or user.id in (t.assignee_id, t.by_id)]


@router.get("/tasks/status")
def task_status(ids: str = "", _: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)) -> list[dict]:
    """업무 상태만 — 회의록이 연결 액션의 완료 여부를 보여 줄 때(참여하지 않은 과제 업무여도 상태는 안다)."""
    want = [x for x in ids.split(",") if x][:200]
    if not want:
        return []
    return [{"id": t.id, "status": t.status} for t in db.scalars(select(Task).where(Task.id.in_(want)))]


# ── 마일스톤 ──
def _ms_order(q):
    """마감일 순(마감 없는 것은 뒤로), 같은 날은 이름 순."""
    return q.order_by(Milestone.due.is_(None), Milestone.due, Milestone.name)


def _check_ms_due(p: Project, due) -> None:
    """마일스톤 마감은 과제 기간 안이어야 한다 — 기간 밖이면 오타일 가능성이 높다."""
    if due and ((p.start and due < p.start) or (p.end and due > p.end)):
        raise HTTPException(400, f"마감일이 과제 기간({p.start or '—'} ~ {p.end or '—'}) 밖입니다")


@router.get("/projects/{pid}/milestones", response_model=list[schemas.MilestoneOut])
def list_ms(pid: str, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    p = db.get(Project, pid)
    if not p or not _in_project(user, p):
        raise HTTPException(404, "과제 없음")
    return list(db.scalars(_ms_order(select(Milestone).where(Milestone.project_id == pid))))


@router.get("/milestones", response_model=list[schemas.MilestoneOut])
def list_my_ms(user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    """캘린더·대시보드용 — 내가 볼 수 있는 과제(참여 과제, 교수·행정·위임은 전체)의 마일스톤."""
    projects = {p.id: p for p in db.scalars(select(Project))}          # 삭제된 과제는 자동으로 빠진다
    visible = {pid for pid, p in projects.items() if _in_project(user, p)}
    rows = [m for m in db.scalars(_ms_order(select(Milestone))) if m.project_id in visible]
    for m in rows:
        m.project_kind = projects[m.project_id].kind
        m.project_code = projects[m.project_id].code
    return rows


@router.post("/projects/{pid}/milestones", response_model=schemas.MilestoneOut, status_code=201)
def create_ms(pid: str, body: schemas.MilestoneIn, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    p = db.get(Project, pid)
    if not p:
        raise HTTPException(404, "과제 없음")
    if not _can_add_task(user, p):          # 세부업무와 같은 범위(교수·행정·위임 + 과제 참여자)
        raise HTTPException(403, "과제 참여자만 마일스톤을 등록할 수 있습니다")
    _guard_closed(p, "마일스톤을 추가")
    if not body.name.strip():
        raise HTTPException(400, "마일스톤 이름을 입력하세요")
    _check_ms_due(p, body.due)
    m = Milestone(project_id=pid, **body.model_dump())
    db.add(m)
    db.commit()
    db.refresh(m)
    return m


@router.patch("/milestones/{mid}", response_model=schemas.MilestoneOut)
def update_ms(mid: str, body: schemas.MilestonePatch, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    """이름·마감·완료 수정 — 보낸 항목만 바꾼다(완료 체크만 보내도 이름·마감이 지워지지 않게)."""
    m = db.get(Milestone, mid)
    if not m:
        raise HTTPException(404, "마일스톤 없음")
    p = db.get(Project, m.project_id)
    if not (p and _can_add_task(user, p)):
        raise HTTPException(403, "수정 권한이 없습니다")
    _guard_closed(p, "마일스톤을 수정")
    data = body.model_dump(exclude_unset=True)
    if "name" in data and not (data["name"] or "").strip():
        raise HTTPException(400, "마일스톤 이름을 입력하세요")
    if "due" in data:
        _check_ms_due(p, data["due"])
    for k, v in data.items():
        setattr(m, k, v)
    db.commit()
    db.refresh(m)
    return m


@router.delete("/milestones/{mid}", status_code=204)
def delete_ms(mid: str, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    m = db.get(Milestone, mid)
    if not m:
        return
    p = db.get(Project, m.project_id)
    if not (p and _can_add_task(user, p)):
        raise HTTPException(403, "삭제 권한이 없습니다")
    _guard_closed(p, "마일스톤을 삭제")
    record(db, user, "마일스톤 삭제", p.code, m.name)
    m.deleted_at = datetime.now(timezone.utc)
    db.commit()


# ── 파일 업로드(첨부) ──
@router.post("/uploads")
async def upload_files(files: list[UploadFile] = File(...), _: CurrentUser = Depends(get_current_user)):
    """다중 파일 업로드 → [{name,url}]. 정적 서빙 경로(/uploads/<service>/...)를 반환."""
    return await save_uploads(files, dest_dir=settings.upload_dir, url_prefix=f"/uploads/{settings.service_name}")


# ── 실적 ──
@router.get("/publications", response_model=list[schemas.PublicationOut])
def list_pubs(_: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    return list(db.scalars(select(Publication).order_by(Publication.created_at.desc())))


def _can_pub(user: CurrentUser) -> bool:
    """실적 확인·관리 — 교수·행정·위임·관리자(화면의 canAdd 와 같은 범위)."""
    return _can_manage(user) or bool(user.delegated_admin) or user.role == "admin"


def _own_pub(user: CurrentUser, p: Publication) -> bool:
    return p.by_id == user.id or user.id in (p.author_uids or [])


@router.post("/publications", response_model=schemas.PublicationOut, status_code=201)
def create_pub(body: schemas.PublicationIn, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    """실적 등록 — 저자인 학생도 직접 올린다(작성중·투고·심사중·게재확정·게재완료).
    관리 측이 올린 실적은 바로 확인된 것으로, 학생이 올린 실적은 교수·행정이 확인해야 과제 성과에 잡힌다."""
    if not body.scope:
        raise HTTPException(400, "국내/국외 구분은 필수입니다")
    p = Publication(**body.model_dump(), by_id=user.id)
    if user.id not in (p.author_uids or []) and not _can_pub(user):
        p.author_uids = list(p.author_uids or []) + [user.id]          # 학생이 올리면 본인이 저자
    if _can_pub(user):
        p.confirmed, p.confirmed_by = True, user.id
    db.add(p)
    record(db, user, "실적 등록", p.kind, f"{p.title} ({p.status}{'' if p.confirmed else ' · 확인 대기'})")
    db.commit()
    db.refresh(p)
    return p


@router.patch("/publications/{uid}", response_model=schemas.PublicationOut)
def update_pub(uid: str, body: schemas.PublicationIn, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    p = db.get(Publication, uid)
    if not p:
        raise HTTPException(404, "실적 없음")
    if not (_can_pub(user) or _own_pub(user, p)):
        raise HTTPException(403, "실적은 등록자·저자 또는 교수·행정·위임만 고칠 수 있습니다")
    data = body.model_dump(exclude_unset=True)
    for k, v in data.items():   # 보낸 필드만 — 안 보낸 첨부(files) 등이 기본값으로 지워지지 않게
        setattr(p, k, v)
    if not _can_pub(user) and p.confirmed:
        # 학생이 확인된 실적을 고치면(상태 진행 등) 다시 확인받는다 — 확인 뒤 내용이 조용히 바뀌지 않게
        p.confirmed, p.confirmed_by = False, ""
    db.commit()
    db.refresh(p)
    return p


@router.post("/publications/{uid}/confirm", response_model=schemas.PublicationOut)
def confirm_pub(uid: str, ok: bool = True, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    """실적 확인(교수·행정·위임) — 확인된 게재 실적만 과제 성과지표에 센다."""
    if not _can_pub(user):
        raise HTTPException(403, "실적 확인은 교수·행정·위임만 할 수 있습니다")
    p = db.get(Publication, uid)
    if not p:
        raise HTTPException(404, "실적 없음")
    p.confirmed, p.confirmed_by = ok, (user.id if ok else "")
    record(db, user, "실적 확인" if ok else "실적 확인 취소", p.kind, p.title)
    notify(db, recipients=[u for u in {p.by_id, *(p.author_uids or [])} if u], kind="project",
           title="실적 확인" if ok else "실적 확인 취소",
           body=f"{user.name}님이 실적 '{p.title}'을(를) {'확인했습니다' if ok else '확인 취소했습니다'}",
           link=f"/publications?open={p.id}", actor=user, ref_id=p.id)
    db.commit(); db.refresh(p)
    return p


@router.delete("/publications/{uid}", status_code=204)
def delete_pub(uid: str, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    p = db.get(Publication, uid)
    if p and not (_can_pub(user) or (_own_pub(user, p) and not p.confirmed)):
        raise HTTPException(403, "확인된 실적은 교수·행정·위임만 지울 수 있습니다")
    if p:
        record(db, user, "실적 삭제", p.kind, p.title)
        p.deleted_at = datetime.now(timezone.utc)
        db.commit()


# ── 연구노트(트리형 문서) ──
def _note_visible(user: CurrentUser, p: NotePage, departed: frozenset[str] | set[str] = frozenset()) -> bool:
    """소유자 또는 공유 대상 사용자만 열람. 퇴실한 구성원의 노트는 지도교수가 열람(읽기)할 수 있다 — 연구노트 보존."""
    return (p.owner_id == user.id or user.id in (p.share_uids or [])
            or (user.role == "prof" and p.owner_id in departed))


def _departed(db: Session, user: CurrentUser) -> set[str]:
    if user.role != "prof":
        return set()
    return {d.uid for d in db.scalars(select(DepartedUser))}


def _note_can_edit(user: CurrentUser, p: NotePage) -> bool:
    """소유자, 또는 그 노트를 볼 수 있는(공유받은) 교수·관리자. 위임 학생은 남의 노트를 고치지 못한다."""
    return p.owner_id == user.id or (user.role in ("prof", "admin") and _note_visible(user, p))


@router.get("/notes", response_model=list[schemas.NotePageOut])
def list_notes(user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    """열람 가능한 전체 노트(트리는 프론트에서 parent_id로 구성)."""
    gone = _departed(db, user)
    return [p for p in db.scalars(select(NotePage).order_by(NotePage.sort)) if _note_visible(user, p, gone)]


@router.post("/notes", response_model=schemas.NotePageOut, status_code=201)
def create_note(body: schemas.NotePageIn, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    data = body.model_dump()
    parent = None
    if data.get("parent_id"):                                      # 남의 노트 밑에 몰래 붙이지 못하게
        parent = db.get(NotePage, data["parent_id"])
        if not parent or not _note_visible(user, parent):
            raise HTTPException(404, "상위 노트 없음")
    if data.get("sort") is None:                                   # 형제 마지막에 배치
        sibs = list(db.scalars(select(NotePage).where(NotePage.parent_id == data["parent_id"])))
        data["sort"] = (max((s.sort for s in sibs), default=0) + 1)
    p = NotePage(owner_id=user.id, updated_by=user.id, **data)
    db.add(p); db.flush()
    # 상위 노트에서 이미 공유받던 사람에게는 하위 페이지마다 다시 알리지 않는다(날짜별 실험 기록이 매일 알림이 되지 않게)
    already = set(parent.share_uids or []) if parent else set()
    notify(db, recipients=[u for u in (p.share_uids or []) if u not in already], kind="note", title="연구노트 공유",
           body=f"{user.name}님이 연구노트 '{p.title}'을(를) 회원님과 공유했습니다", link=f"/notes?open={p.id}",
           actor=user, ref_id=p.id)
    db.commit(); db.refresh(p)
    return p


@router.patch("/notes/{nid}", response_model=schemas.NotePageOut)
def update_note(nid: str, body: schemas.NotePagePatch, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    p = db.get(NotePage, nid)
    if not p:
        raise HTTPException(404, "노트 없음")
    if not _note_can_edit(user, p):
        raise HTTPException(403, "수정 권한이 없습니다")
    data = body.model_dump(exclude_unset=True)
    if p.locked_at and set(data) - {"sort", "share_uids"}:   # 공유 대상은 내용이 아니라 잠겨도 바꿀 수 있다(확인받으려면 공유해야 함)
        raise HTTPException(409, "확인(잠금)된 노트입니다 — 잠금을 푼 뒤 고치세요")
    if p.owner_id != user.id and ({"share_uids", "parent_id"} & set(data)):
        # 공유받은 교수가 학생 노트를 다른 사람에게 다시 공유하거나 옮기지 못하게
        raise HTTPException(403, "공유 대상·위치는 작성자만 바꿀 수 있습니다")
    before = set(p.share_uids or [])
    for k, v in data.items():
        setattr(p, k, v)
    p.updated_by = user.id
    after = set(p.share_uids or [])
    notify(db, recipients=[u for u in after if u not in before], kind="note", title="연구노트 공유",
           body=f"{user.name}님이 연구노트 '{p.title}'을(를) 회원님과 공유했습니다", link=f"/notes?open={p.id}",
           actor=user, ref_id=p.id)
    notify(db, recipients=[u for u in before if u not in after], kind="note", title="연구노트 공유 해제",
           body=f"{user.name}님이 연구노트 '{p.title}' 공유에서 회원님을 제외했습니다", link="/notes",
           actor=user, ref_id=p.id)
    db.commit(); db.refresh(p)
    return p


@router.delete("/notes/{nid}", status_code=204)
def delete_note(nid: str, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    p = db.get(NotePage, nid)
    if not p:
        return
    if not _note_can_edit(user, p):
        raise HTTPException(403, "삭제 권한이 없습니다")
    if p.locked_at:
        raise HTTPException(409, "확인(잠금)된 노트는 삭제할 수 없습니다 — 잠금을 푼 뒤 삭제하세요")
    notify(db, recipients=[u for u in (p.share_uids or []) if u != user.id] + ([p.owner_id] if p.owner_id != user.id else []),
           kind="note", title="연구노트 삭제",
           body=f"{user.name}님이 연구노트 '{p.title}'을(를) 삭제했습니다", link="/notes", actor=user, ref_id=p.id)
    record(db, user, "연구노트 삭제", p.title, f"작성자 {p.owner_id}")
    now = datetime.now(timezone.utc)
    # 하위 트리는 "내 노트"만 함께 지운다. 작성자가 아니면(공유받은 교수) 그 노트 하나만.
    # 남이 쓴 하위 노트·잠긴 하위 노트는 지우지 않고 한 단계 위로 올린다.
    ids, frontier = {nid}, [nid]
    while frontier and p.owner_id == user.id:
        children = list(db.scalars(select(NotePage).where(NotePage.parent_id.in_(frontier))))
        frontier = []
        for c in children:
            if c.id in ids:
                continue
            if c.owner_id == user.id and not c.locked_at:
                ids.add(c.id); frontier.append(c.id)
    for c in db.scalars(select(NotePage).where(NotePage.parent_id.in_(ids))):
        if c.id not in ids:
            c.parent_id = p.parent_id                               # 고아가 되지 않게 위로
    for x in db.scalars(select(NotePage).where(NotePage.id.in_(ids))):
        x.deleted_at = now
    db.commit()


@router.post("/notes/{nid}/lock", response_model=schemas.NotePageOut)
def lock_note(nid: str, lock: bool = True, share: str = "", user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    """연구노트 확인(잠금)·해제.

    잠금: 작성자(제출) 또는 그 노트를 볼 수 있는 지도교수(확인). 해제: 지도교수·관리자, 또는 잠근 본인.
    잠긴 노트는 내용·제목을 고치거나 지울 수 없다 — 기록의 사후 변경을 막는다(연구노트 확인 절차).
    """
    p = db.get(NotePage, nid)
    if not p or not _note_visible(user, p, _departed(db, user)):
        raise HTTPException(404, "노트 없음")
    if lock:
        if not (p.owner_id == user.id or user.role == "prof"):
            raise HTTPException(403, "작성자나 지도교수만 확인(잠금)할 수 있습니다")
        now = datetime.now(timezone.utc)
        if not p.locked_at and user.id == p.owner_id:
            # 제출할 때 확인할 사람(지도교수)을 함께 공유한다 — 공유 없이 제출하면 아무도 보지·확인하지 못했다
            extra = [u for u in share.split(",") if u and u != user.id]
            if extra:
                p.share_uids = list(dict.fromkeys(list(p.share_uids or []) + extra))
            if not p.share_uids:
                raise HTTPException(409, "확인받을 사람(지도교수)에게 공유한 뒤 제출하세요")
        if not p.locked_at:
            p.locked_by, p.locked_at = user.id, now
            if user.id == p.owner_id:         # 작성자 제출 — 공유받은 사람(지도교수 등)에게 알린다
                record(db, user, "연구노트 제출", p.title, "")
                notify(db, recipients=[u for u in (p.share_uids or []) if u != user.id], kind="note", title="연구노트 제출",
                       body=f"{user.name}님이 연구노트 '{p.title}'을(를) 제출했습니다 — 확인해 주세요", link=f"/notes?open={p.id}", actor=user, ref_id=p.id)
            else:
                record(db, user, "연구노트 확인", p.title, f"작성자 {p.owner_id}")
                notify(db, recipients=[p.owner_id], kind="note", title="연구노트 확인",
                       body=f"{user.name}님이 연구노트 '{p.title}'을(를) 확인했습니다", link=f"/notes?open={p.id}", actor=user, ref_id=p.id)
        elif user.role == "prof" and p.locked_by == p.owner_id and user.id != p.owner_id:
            # 학생이 제출해 잠긴 노트를 지도교수가 확인 — 확인자로 바꿔 기록한다(이후 학생은 혼자 풀 수 없다)
            p.locked_by, p.locked_at = user.id, now
            record(db, user, "연구노트 확인", p.title, f"작성자 {p.owner_id}(제출본)")
            notify(db, recipients=[p.owner_id], kind="note", title="연구노트 확인",
                   body=f"{user.name}님이 제출한 연구노트 '{p.title}'을(를) 확인했습니다", link=f"/notes?open={p.id}", actor=user, ref_id=p.id)
    else:
        # 해제: 지도교수·관리자는 언제나, 작성자는 '제출'만 하고 아직 확인받지 않은 자기 노트만
        own_submit = p.locked_by == user.id == p.owner_id
        if not (user.role in ("prof", "admin") or own_submit):
            raise HTTPException(403, "확인된 노트는 지도교수·관리자만 잠금을 풀 수 있습니다")
        if p.locked_at:
            record(db, user, "연구노트 확인 해제" if not own_submit else "연구노트 제출 취소", p.title, f"작성자 {p.owner_id}")
            p.locked_by, p.locked_at = "", None
    db.commit(); db.refresh(p)
    return p


# ── 자료실(트리형 문서) ── 전 구성원 열람·작성·수정, 삭제는 작성자·교수
def _arch_can_delete(user: CurrentUser, p: ArchivePage) -> bool:
    return p.owner_id == user.id or user.role in ("prof", "admin") or bool(user.delegated_admin)


@router.get("/archive", response_model=list[schemas.ArchiveOut])
def list_archive(_: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    return list(db.scalars(select(ArchivePage).order_by(ArchivePage.sort)))


@router.post("/archive", response_model=schemas.ArchiveOut, status_code=201)
def create_archive(body: schemas.ArchiveIn, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    data = body.model_dump()
    if data.get("sort") is None:                                   # 형제 마지막에 배치
        sibs = list(db.scalars(select(ArchivePage).where(ArchivePage.parent_id == data["parent_id"])))
        data["sort"] = (max((s.sort for s in sibs), default=0) + 1)
    p = ArchivePage(owner_id=user.id, updated_by=user.id, **data)
    db.add(p); db.commit(); db.refresh(p)
    return p


@router.patch("/archive/{aid}", response_model=schemas.ArchiveOut)
def update_archive(aid: str, body: schemas.ArchivePatch, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    p = db.get(ArchivePage, aid)
    if not p:
        raise HTTPException(404, "자료 없음")
    data = body.model_dump(exclude_unset=True)
    mine = _arch_can_delete(user, p)          # 작성자·교수·관리자·위임
    if not mine:
        # 내용은 누구나 고친다(위키). 첨부를 빼거나 다른 폴더로 옮기는 건 삭제와 같은 효과라 작성자·관리 측만
        if "parent_id" in data and data["parent_id"] != p.parent_id:
            raise HTTPException(403, "남의 자료는 옮길 수 없습니다(작성자·교수·위임만)")
        if "files" in data:
            kept = {f.get("url") for f in (data["files"] or [])}
            if any(f.get("url") not in kept for f in (p.files or [])):
                raise HTTPException(403, "남의 자료에서 첨부를 뺄 수 없습니다(작성자·교수·위임만)")
    if any(k in data and data[k] != getattr(p, k) for k in ("title", "content", "files")):
        # 고치기 전 판을 남긴다 — 누구나 고칠 수 있는 문서라 잘못 지운 내용을 되돌릴 수 있게
        db.add(ArchiveRevision(page_id=p.id, title=p.title, content=p.content, files=list(p.files or []),
                               by_id=p.updated_by or p.owner_id))
    for k, v in data.items():
        setattr(p, k, v)
    p.updated_by = user.id
    db.commit(); db.refresh(p)
    return p


@router.get("/archive/{aid}/revisions", response_model=list[schemas.ArchiveRevisionOut])
def archive_revisions(aid: str, _: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    return list(db.scalars(select(ArchiveRevision).where(ArchiveRevision.page_id == aid).order_by(ArchiveRevision.at.desc()).limit(30)))


@router.post("/archive/{aid}/restore/{rid}", response_model=schemas.ArchiveOut)
def archive_restore(aid: str, rid: str, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    """이전 판으로 되돌린다(지금 내용도 한 판으로 남긴다)."""
    p, r = db.get(ArchivePage, aid), db.get(ArchiveRevision, rid)
    if not p or not r or r.page_id != aid:
        raise HTTPException(404, "판 없음")
    db.add(ArchiveRevision(page_id=p.id, title=p.title, content=p.content, files=list(p.files or []), by_id=p.updated_by or p.owner_id))
    p.title, p.content, p.files, p.updated_by = r.title, r.content, list(r.files or []), user.id
    record(db, user, "자료실 이전 판 복원", p.title, rid)
    db.commit(); db.refresh(p)
    return p


@router.delete("/archive/{aid}", status_code=204)
def delete_archive(aid: str, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    p = db.get(ArchivePage, aid)
    if not p:
        return
    if not _arch_can_delete(user, p):
        raise HTTPException(403, "삭제 권한이 없습니다 (작성자·교수·위임만)")
    now = datetime.now(timezone.utc)
    # 하위 트리 중 내가 지울 수 있는 것(내 문서, 또는 교수·위임이면 전부)만 함께 지우고,
    # 남이 쓴 하위 문서는 한 단계 위로 올린다 — 폴더를 지우다 남의 자료까지 사라지지 않게(연구노트 삭제와 같은 규칙)
    manager = user.role in ("prof", "admin") or bool(user.delegated_admin)
    ids, frontier = {aid}, [aid]
    while frontier:
        children = list(db.scalars(select(ArchivePage).where(ArchivePage.parent_id.in_(frontier))))
        frontier = []
        for c in children:
            if c.id not in ids and (manager or c.owner_id == user.id):
                ids.add(c.id); frontier.append(c.id)
    for c in db.scalars(select(ArchivePage).where(ArchivePage.parent_id.in_(ids))):
        if c.id not in ids:
            c.parent_id = p.parent_id
    record(db, user, "자료실 삭제", p.title, f"{len(ids)}건")
    for x in db.scalars(select(ArchivePage).where(ArchivePage.id.in_(ids))):
        x.deleted_at = now
    db.commit()


# ── 문서 ZIP 내보내기 ── 트리=폴더, 페이지=<제목>.html, 자료실은 첨부 포함
def _safe_name(name: str) -> str:
    n = re.sub(r'[\\/:*?"<>|\r\n]+', "_", (name or "").strip())
    return n or "무제"


def _tree_path(page, by_id: dict) -> str:
    parts, c, seen = [], page, set()
    while c and c.parent_id and c.parent_id in by_id and c.id not in seen:
        seen.add(c.id)
        c = by_id[c.parent_id]
        parts.append(_safe_name(c.title))
    return "/".join(reversed(parts))


def _docs_zip(pages, with_files: bool) -> io.BytesIO:
    by_id = {p.id: p for p in pages}
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        used: set[str] = set()
        for p in pages:
            folder = _tree_path(p, by_id)
            base = (folder + "/" if folder else "") + _safe_name(p.title)
            name = base + ".html"; i = 2
            while name in used:
                name = f"{base} ({i}).html"; i += 1
            used.add(name)
            z.writestr(name, f"<!doctype html><html><head><meta charset=\"utf-8\"><title>{p.title}</title></head><body>{p.content or ''}</body></html>")
            for f in (getattr(p, "files", None) or []) if with_files else []:
                url, fn = f.get("url", ""), _safe_name(f.get("name", "file"))
                local = os.path.join(settings.upload_dir, os.path.basename(url))
                if url and os.path.isfile(local):
                    z.write(local, base + "_첨부/" + fn)
    buf.seek(0)
    return buf


@router.get("/notes/export")
def export_notes(user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    """연구실 전체 연구노트 → ZIP. 교수·관리자만(비공개 노트까지 담기므로 행정·위임 학생 제외)."""
    if user.role not in ("prof", "admin"):
        raise HTTPException(403, "권한이 없습니다")
    record(db, user, "연구노트 전체 내보내기", "ZIP", "")
    db.commit()
    buf = _docs_zip(list(db.scalars(select(NotePage).order_by(NotePage.sort))), with_files=False)
    return StreamingResponse(buf, media_type="application/zip", headers={"Content-Disposition": "attachment; filename=labmate-notes.zip"})


@router.get("/archive/export")
def export_archive(user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    """연구실 전체 자료실 → ZIP(첨부 포함). 교수·행정·위임·관리자."""
    if not _is_work_admin(user):
        raise HTTPException(403, "권한이 없습니다")
    buf = _docs_zip(list(db.scalars(select(ArchivePage).order_by(ArchivePage.sort))), with_files=True)
    return StreamingResponse(buf, media_type="application/zip", headers={"Content-Disposition": "attachment; filename=labmate-archive.zip"})


# ── 목표(OKR) ──
# 학생은 자기 목표만, 교수·행정은 연구실 전체를 본다(지도에 쓸 기반 데이터).
def _okr_visible(user: CurrentUser, owner_id: str) -> bool:
    return _can_manage(user) or user.role == "admin" or owner_id == user.id   # 관리자도 지도 현황에서 OKR 을 본다


def _okr_editable(user: CurrentUser, owner_id: str) -> bool:
    """목표 수정·삭제는 본인과 지도교수만 — 행정·관리자는 지도 현황에서 보기만 한다."""
    return owner_id == user.id or user.role == "prof"


@router.get("/objectives", response_model=list[schemas.ObjectiveOut])
def list_objectives(period: str = "", owner_id: str = "",
                    user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    stmt = select(Objective).order_by(Objective.period.desc(), Objective.order)
    if period:
        stmt = stmt.where(Objective.period == period)
    if not (_can_manage(user) or user.role == "admin"):
        stmt = stmt.where(Objective.owner_id == user.id)      # 학생은 자기 것만
    elif owner_id:
        stmt = stmt.where(Objective.owner_id == owner_id)
    objs = list(db.scalars(stmt))
    krs: dict[str, list] = {}
    if objs:
        for k in db.scalars(select(KeyResult).where(KeyResult.objective_id.in_([o.id for o in objs])).order_by(KeyResult.order)):
            krs.setdefault(k.objective_id, []).append(k)
    return [schemas.ObjectiveOut(
        id=o.id, owner_id=o.owner_id, period=o.period, title=o.title, note=o.note, order=o.order,
        key_results=[schemas.KeyResultOut.model_validate(k) for k in krs.get(o.id, [])],
    ) for o in objs]


@router.post("/objectives", response_model=schemas.ObjectiveOut, status_code=201)
def create_objective(body: schemas.ObjectiveIn, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    owner = body.owner_id or user.id
    if owner != user.id and user.role != "prof":
        raise HTTPException(403, "다른 사람의 목표는 만들 수 없습니다")
    n = db.scalar(select(func.count(Objective.id)).where(Objective.owner_id == owner, Objective.period == body.period)) or 0
    o = Objective(owner_id=owner, period=body.period, title=body.title, note=body.note, order=n)
    db.add(o); db.commit(); db.refresh(o)
    return schemas.ObjectiveOut(id=o.id, owner_id=o.owner_id, period=o.period, title=o.title, note=o.note, order=o.order)


@router.patch("/objectives/{oid}", response_model=schemas.ObjectiveOut)
def update_objective(oid: str, body: schemas.ObjectivePatch, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    o = db.get(Objective, oid)
    if not o:
        raise HTTPException(404, "목표를 찾을 수 없습니다")
    if not _okr_editable(user, o.owner_id):
        raise HTTPException(403, "목표는 본인과 지도교수만 고칠 수 있습니다")
    for k, v in body.model_dump(exclude_unset=True).items():
        if v is not None:
            setattr(o, k, v)
    db.commit(); db.refresh(o)
    return schemas.ObjectiveOut(id=o.id, owner_id=o.owner_id, period=o.period, title=o.title, note=o.note, order=o.order)


@router.delete("/objectives/{oid}", status_code=204)
def delete_objective(oid: str, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    o = db.get(Objective, oid)
    if not o:
        return
    if not _okr_editable(user, o.owner_id):
        raise HTTPException(403, "목표는 본인과 지도교수만 지울 수 있습니다")
    for k in db.scalars(select(KeyResult).where(KeyResult.objective_id == oid)):
        db.delete(k)
    db.delete(o); db.commit()


@router.post("/objectives/{oid}/key-results", response_model=schemas.KeyResultOut, status_code=201)
def add_kr(oid: str, body: schemas.KeyResultIn, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    o = db.get(Objective, oid)
    if not o:
        raise HTTPException(404, "목표를 찾을 수 없습니다")
    if not _okr_editable(user, o.owner_id):
        raise HTTPException(403, "목표는 본인과 지도교수만 고칠 수 있습니다")
    n = db.scalar(select(func.count(KeyResult.id)).where(KeyResult.objective_id == oid)) or 0
    k = KeyResult(objective_id=oid, **body.model_dump(exclude={"order"}), order=n)
    db.add(k); db.commit(); db.refresh(k)
    return k


@router.patch("/key-results/{kid}", response_model=schemas.KeyResultOut)
def update_kr(kid: str, body: schemas.KeyResultPatch, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    k = db.get(KeyResult, kid)
    if not k:
        raise HTTPException(404, "결과지표를 찾을 수 없습니다")
    o = db.get(Objective, k.objective_id)
    if not o or not _okr_editable(user, o.owner_id):
        raise HTTPException(403, "목표는 본인과 지도교수만 고칠 수 있습니다")
    for f, v in body.model_dump(exclude_unset=True).items():
        if v is not None:
            setattr(k, f, v)
    db.commit(); db.refresh(k)
    return k


@router.delete("/key-results/{kid}", status_code=204)
def delete_kr(kid: str, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    k = db.get(KeyResult, kid)
    if not k:
        return
    o = db.get(Objective, k.objective_id)
    if not o or not _okr_editable(user, o.owner_id):
        raise HTTPException(403, "목표는 본인과 지도교수만 고칠 수 있습니다")
    db.delete(k); db.commit()


# ── 개인 업무일지 ──
# 남에게 보이지 않는 기록이다. 모든 질의에 uid 조건을 걸고, 남의 줄은 404 로 막는다
# (403 으로 답하면 그 날짜에 남의 기록이 있다는 사실이 새어 나간다).
def _my_log(db: Session, lid: str, user: CurrentUser) -> DailyLog:
    row = db.get(DailyLog, lid)
    if not row or row.uid != user.id:
        raise HTTPException(404, "일지 없음")
    return row


@router.get("/dailylogs", response_model=list[schemas.DailyLogOut])
def list_daily(start: date | None = None, end: date | None = None,
               user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    """기간(포함)에 걸치는 내 일지. 기간을 주지 않으면 오늘 하루만.

    한 줄이 여러 날에 걸친다(적은 날 ~ 끝낸 날). 그래서 '기간 안에 적은 것'이 아니라
    '기간과 겹치는 것'을 준다 — 지난주에 적어 아직 못 끝낸 일도 오늘 화면과 이번 주 보고에 나와야 한다.
    """
    if not start and not end:
        start = end = _today_kst()
    lo, hi = start or date.min, end or date.max
    q = select(DailyLog).where(
        DailyLog.uid == user.id,
        DailyLog.date <= hi,
        DailyLog.done_date.is_(None) | (DailyLog.done_date >= lo),
    )
    return list(db.scalars(q.order_by(DailyLog.date, DailyLog.order, DailyLog.created_at)))


def _today_kst() -> date:
    # 기본 '오늘'은 KST — 컨테이너가 UTC 라 09시 전엔 어제가 되어 방금 쓴 일지가 안 보였다
    return datetime.now(timezone(timedelta(hours=9))).date()


@router.post("/dailylogs", response_model=schemas.DailyLogOut, status_code=201)
def create_daily(body: schemas.DailyLogIn, user: CurrentUser = Depends(get_current_user),
                 db: Session = Depends(get_db)):
    if not body.title.strip():
        raise HTTPException(400, "할 일을 입력하세요")
    data = body.model_dump()
    if data["done"] and not data.get("done_date"):
        data["done_date"] = data["date"]          # 적자마자 끝낸 일 — 그날 하루만
    if not data["done"]:
        data["done_date"] = None
    row = DailyLog(uid=user.id, **data)
    db.add(row); db.commit(); db.refresh(row)
    return row


@router.patch("/dailylogs/{lid}", response_model=schemas.DailyLogOut)
def update_daily(lid: str, body: schemas.DailyLogPatch, user: CurrentUser = Depends(get_current_user),
                 db: Session = Depends(get_db)):
    row = _my_log(db, lid, user)
    data = body.model_dump(exclude_unset=True)
    done_on = data.pop("done_date", None)
    for k, v in data.items():
        setattr(row, k, v)
    # 완료로 바꾸면 그날이 끝낸 날 — 다음 날부터 따라오지 않는다. 풀면 다시 따라온다.
    if "done" in data:
        row.done_date = max(done_on or _today_kst(), row.date) if row.done else None
    elif done_on and row.done:
        row.done_date = max(done_on, row.date)
    db.commit(); db.refresh(row)
    return row


@router.delete("/dailylogs/{lid}", status_code=204)
def delete_daily(lid: str, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    row = _my_log(db, lid, user)
    db.delete(row); db.commit()
