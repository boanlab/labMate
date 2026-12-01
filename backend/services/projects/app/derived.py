"""조회 시점에 계산하는 알림 항목(과제) — 과제 종료 D-N, 업무 마감 임박·초과.

남은 일수는 매일 바뀌므로 저장하지 않고 매번 계산한다.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from labmate_common.deps import CurrentUser
from labmate_common.notifications import Derived

from .models import Milestone, Project, Publication, Task

KST = timezone(timedelta(hours=9))
# 과제 종료 알림을 받을 사람. 관리자는 /grants 화면에 들어갈 수 없어(App.tsx 의 라우트 권한)
# 알림을 줘도 열지 못하고 지우지도 못한다. 근태 서비스의 HR_ADMIN 과 같은 기준으로 뺀다.
MANAGER = ("prof", "staff")
NOTICE_DAYS = 60            # 이 일수 안으로 들어온 과제만 알린다
TASK_DUE_DAYS = 7           # 마감이 이 일수 안으로 들어온 내 업무를 알린다
MS_DUE_DAYS = 14            # 마일스톤은 조금 더 일찍


def _parse(v) -> date | None:
    if isinstance(v, date):
        return v
    try:
        return date.fromisoformat(str(v)[:10])
    except (TypeError, ValueError):
        return None


def _stage(left: int, near: int) -> str:
    """리마인더 단계 — 알림 id 에 붙여 단계가 바뀌면 종에 다시 '안 읽음'으로 뜨게 한다.

    id 가 고정이면 종을 한 번 연 뒤로는 마감이 다가오거나 지나도 다시 뜨지 않았다(종을 열면 모두 읽음 처리).
    날마다 바뀌는 D-n 을 그대로 쓰면 매일 새로 뜨므로 단계로 묶는다: 다가옴 → 임박(near 일 이내) → 지남.
    """
    return "over" if left < 0 else ("near" if left <= near else "soon")


def derive(user: CurrentUser, db: Session) -> list[Derived]:
    today = datetime.now(KST).date()
    out: list[Derived] = []

    # 내가 맡은 세부업무의 마감. 회의록 액션아이템은 알려주는데 정작 업무는 조용해서
    # 마감을 지나고서야 알게 되는 일이 있었다.
    # 삭제·종료한 과제의 업무는 알리지 않는다(종료 과제는 읽기 전용이라 고칠 수도 없다)
    live = {p.id: p.kind for p in db.scalars(select(Project)) if p.status != "종료"}
    for t in db.scalars(select(Task).where(
        Task.assignee_id == user.id, Task.status != "완료", Task.deleted_at.is_(None), Task.due.isnot(None)
    )):
        if t.project_id not in live:
            continue
        left = (t.due - today).days
        if left > TASK_DUE_DAYS:
            continue
        title = f"업무 마감 D-{left}" if left >= 0 else f"업무 마감 {-left}일 지남"
        out.append(Derived(id=f"td-{t.id}-{_stage(left, 1)}", kind="task", title=title,
                           body=t.title, link=f"{'/grants' if live[t.project_id] == 'grant' else '/projects'}?open={t.project_id}", ref_id=t.id))

    # 내가 책임자·실무담당·참여자인 과제의 마일스톤 마감 — 과제 일정의 큰 마디라 업무보다 조금 일찍(14일) 알린다.
    # 내가 참여하는, 아직 끝나지 않은 과제만(끝난 과제의 미완료 마일스톤을 계속 '지남'으로 알리지 않게).
    # 마일스톤은 한 번에 읽는다(과제마다 따로 조회하던 N+1 제거)
    mine = {p.id: p for p in db.scalars(select(Project))
            if (user.id in (p.lead_id, p.pm_id) or user.id in (p.members or [])) and not (p.end and p.end < today)
            and p.status != "종료" and (p.meta or {}).get("manual_status") != "완료"}
    ms_rows = list(db.scalars(select(Milestone).where(Milestone.project_id.in_(list(mine)), Milestone.done.is_(False),
                                                      Milestone.due.isnot(None)))) if mine else []
    for m in ms_rows:
        p = mine[m.project_id]
        left = (m.due - today).days
        if left > MS_DUE_DAYS:
            continue
        title = f"마일스톤 D-{left}" if left >= 0 else f"마일스톤 {-left}일 지남"
        out.append(Derived(id=f"ms-{m.id}-{_stage(left, 3)}", kind="project", title=title, body=f"{p.code} · {m.name}",
                           link=f"{'/grants' if p.kind == 'grant' else '/projects'}?open={p.id}", ref_id=m.id))

    if user.role not in MANAGER and not user.delegated_admin:
        return out
    for p in db.scalars(select(Project).where(Project.kind == "grant", Project.deleted_at.is_(None), Project.status != "종료")):
        end = p.end or _parse((p.meta or {}).get("year_end"))       # 총 과제기간 종료(연차 종료는 예산 화면에서)
        if not end:
            continue
        left = (end - today).days
        if left < 0:
            # 기간이 끝났는데 종료 처리를 안 한 과제 — 정산·연차 마감·종료를 잊지 않게
            out.append(Derived(id=f"gx-{p.id}", kind="project", title="연구과제 종료 처리 필요",
                               body=f"{p.code} · 과제 기간이 {-left}일 전에 끝났습니다 — 정산 후 '과제 종료'를 누르세요",
                               link=f"/grants?open={p.id}", ref_id=p.id))
            continue
        if left > NOTICE_DAYS:
            continue
        out.append(Derived(id=f"gd-{p.id}-{_stage(left, 7)}", kind="project", title=f"연구과제 종료 D-{left}",
                           body=f"{p.code} · {p.name}", link=f"/grants?open={p.id}", ref_id=p.id))
    # 학생이 올린 실적 중 확인을 기다리는 것
    waiting = list(db.scalars(select(Publication).where(Publication.confirmed.is_(False))))
    if waiting:                                     # (위에서 교수·행정·위임만 남았다)
        # 건수를 id 에 — 새 실적이 올라오면 다시 뜬다
        out.append(Derived(id=f"pub-wait-{len(waiting)}", kind="project", title=f"실적 확인 대기 {len(waiting)}건",
                           body=", ".join(w.title for w in waiting[:2]) + (" 외" if len(waiting) > 2 else ""),
                           link="/publications?filter=wait", ref_id="pub-wait"))
    return out
