"""조회 시점에 계산하는 알림 항목(게시판) — 미확인 필독 공지, 회의록 내 할 일.

상태가 바뀌면 사라져야 하므로 저장하지 않고 매번 계산한다.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from labmate_common.deps import CurrentUser
from labmate_common.notifications import Derived

from .models import Meeting, Notice

KST = timezone(timedelta(hours=9))


def derive(user: CurrentUser, db: Session) -> list[Derived]:
    out: list[Derived] = []
    today = datetime.now(KST).date()

    # 필독인데 아직 확인하지 않은 공지.
    # 관리자는 연구실 업무 공지의 수신자가 아니다(화면도 '확인 대상이 아닙니다'로 막는다).
    # 여기서 걸러 주지 않으면 확인 버튼이 없는데 알림만 남아 지울 방법이 없다.
    required = [] if user.role == "admin" else db.scalars(
        select(Notice).where(Notice.required.is_(True), Notice.deleted_at.is_(None)))
    for n in required:
        targets = n.target_user_ids or []
        if targets and user.id not in targets:
            continue                                   # 대상 지정 공지인데 나는 대상이 아님
        if user.id in (n.acked_user_ids or []):
            continue
        # 확인 기한이 하루 안으로 다가오면(지나도) 한 번 더 '안 읽음'으로 뜨게 단계를 id 에 넣는다
        near = bool(n.due) and (n.due - today).days <= 1
        out.append(Derived(id=f"nt-{n.id}-{'near' if near else 'open'}", kind="notice", title="필독 공지 미확인",
                           body=n.title, link=f"/notices?open={n.id}", ref_id=n.id))

    # 회의록 액션아이템 중 내가 담당이고 아직 끝내지 않은 것
    for m in db.scalars(select(Meeting).where(Meeting.deleted_at.is_(None))):
        for a in m.actions or []:
            # 세부업무로 넘어간 액션은 업무 쪽 마감 알림이 맡는다(여기선 완료 여부를 알 수 없어 계속 남았다)
            if a.get("assignee_id") != user.id or a.get("done") or a.get("task_id"):
                continue
            out.append(Derived(id=f"act-{a.get('id', '')}", kind="meeting", title="내 할 일",
                               body=a.get("title", ""), link=f"/meetings?open={m.id}", ref_id=m.id))
    return out
