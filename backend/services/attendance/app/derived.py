"""조회 시점에 계산하는 알림 항목(근태) — 결재 없이 남은 휴가 승인 대기, 근태 정정 요청.

역할로 대상이 정해지고 처리되면 사라져야 하므로 저장하지 않고 매번 계산한다.
"""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from labmate_common.deps import CurrentUser
from labmate_common.notifications import Derived

from .models import CorrectionReq, Leave
from .routers import _hr_admin


def derive(user: CurrentUser, db: Session) -> list[Derived]:
    if not _hr_admin(user):
        return []
    out: list[Derived] = []
    for l in db.scalars(select(Leave).where(Leave.status == "대기", Leave.deleted_at.is_(None))):
        # 결재 문서로 올라간 휴가는 결재가 맡는다 — 그 차례인 결재자만 '결재 요청'을 받는다.
        # 여기서 또 띄우면 결재자가 아닌 교수·행정에게도 가고, 결재자에게는 같은 건이 두 번 보였다.
        if l.approval_id:
            continue
        out.append(Derived(id=f"lv-{l.id}", kind="leave", title="휴가 승인 요청",
                           body=f"{l.type} {l.start_date}~{l.end_date}", link="/approvals", ref_id=l.id))
    for r in db.scalars(select(CorrectionReq).where(CorrectionReq.status == "대기", CorrectionReq.deleted_at.is_(None))):
        out.append(Derived(id=f"cr-{r.id}", kind="attendance", title="근태 정정 요청",
                           body=f"{r.date} · {r.reason or ''}", link="/att-admin", ref_id=r.id))
    return out
