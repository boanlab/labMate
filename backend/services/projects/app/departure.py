"""구성원 퇴실·복귀 이벤트(labmate:users) → 과제 쪽 정리.

· 퇴실(deactivated): 맡던 미완료 업무의 담당을 비우고 과제 책임자·실무담당에게 다시 배정하라고 알린다.
  과제 참여 기록(members)은 남긴다(참여 이력). 그 사람의 연구노트는 지도교수가 열람할 수 있게 표시한다.
· 복귀(reactivated): 표시를 지운다(업무 담당은 되돌리지 않는다 — 그사이 다른 사람이 맡았을 수 있다).
· 푸시 구독 정리는 labmate_common.push 가 같은 이벤트로 따로 한다.
"""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from labmate_common.audit import record
from labmate_common.deps import CurrentUser
from labmate_common.notifications import notify
from labmate_common.push import on_user_event as _push_cleanup

from .models import DepartedUser, Project, Task


def on_user_event(db: Session, ev: dict) -> None:
    _push_cleanup(db, ev)
    uid, kind = ev.get("user_id"), ev.get("type")
    if not uid:
        return
    if kind == "reactivated":
        row = db.get(DepartedUser, uid)
        if row:
            db.delete(row)
        return
    if kind not in ("deactivated", "deleted"):
        return
    if not db.get(DepartedUser, uid):
        db.add(DepartedUser(uid=uid))
    sysu = CurrentUser(id="", role="", name="퇴실 처리")
    by_proj: dict[str, list[Task]] = {}
    for t in db.scalars(select(Task).where(Task.assignee_id == uid, Task.status != "완료")):
        t.assignee_id = ""
        by_proj.setdefault(t.project_id, []).append(t)
    for pid, ts in by_proj.items():
        p = db.get(Project, pid)
        if not p:
            continue
        link = f"{'/grants' if p.kind == 'grant' else '/projects'}?open={p.id}"
        notify(db, recipients=[u for u in {p.lead_id, p.pm_id} if u and u != uid], kind="task", title="담당자 없는 업무",
               body=f"구성원 퇴실로 '{p.name}' 업무 {len(ts)}건의 담당자가 비었습니다 — 다시 배정하세요",
               link=link, actor=sysu, ref_id=p.id)
        record(db, sysu, "퇴실로 업무 담당 해제", p.code, f"{len(ts)}건")
