"""연구비 알림(조회 시점 계산) — 승인된 품의에서 만든 집행 초안이 처리를 기다린다."""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from labmate_common.deps import CurrentUser
from labmate_common.notifications import Derived

from .models import Expense


def derive(user: CurrentUser, db: Session) -> list[Derived]:
    if user.role not in ("prof", "staff"):
        return []
    rows = list(db.scalars(select(Expense).where(Expense.by_id == "", Expense.source_ref.like("request:%"),
                                                 Expense.status == "작성중")))
    if not rows:
        return []
    # 건수를 id 에 — 새 초안이 들어오면 종에 다시 뜬다
    return [Derived(id=f"exp-req-{len(rows)}", kind="expense", title=f"품의 집행 초안 {len(rows)}건",
                    body=", ".join(r.title for r in rows[:2]) + (" 외" if len(rows) > 2 else "") + " — 증빙을 붙여 처리하세요",
                    link="/expenses?filter=request", ref_id="exp-req")]
