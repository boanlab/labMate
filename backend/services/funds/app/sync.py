"""전자결재 → 연구비 집행 동기화.

boards 가 결재 문서 상태가 바뀔 때마다 보내는 이벤트(labmate_common.events)를 받아,
연결된 집행 건(source_ref = "expense:<id>")을 그 상태에 맞춘다.

  문서 상태          집행 건
  진행              → 상신
  임시저장·회수·삭제  → 작성중(고쳐서 다시 올릴 수 있게)
  승인              → 승인(최종 결재자가 교수·행정·관리자·위임일 때만, 예산 차감)
  반려              → 반려

· 승인에서 벗어나면 예산 차감을 되돌린다(승인취소 포함 — 예전에는 남아 있었다).
· 같은 이벤트가 다시 와도 결과가 같고, seq 가 이미 반영한 것 이하이면 버린다.
· 이미 '지급'된 건은 바꾸지 않는다(돈이 나간 뒤에는 결재 상태로 되돌릴 수 없다).
"""
from __future__ import annotations

import logging

from sqlalchemy.orm import Session

from labmate_common.audit import record
from labmate_common.deps import CurrentUser

from labmate_common.notifications import notify

from .models import Expense
from .periods import is_closed
from .routers import FINANCE_ADMIN, _apply_budget_spend, _approval_on

log = logging.getLogger("labmate.funds.sync")

TARGET = {"진행": "상신", "임시저장": "작성중", "회수": "작성중", "삭제": "작성중", "반려": "반려", "승인": "승인"}


def _authorized(decider: dict | None) -> bool:
    return bool(decider) and (decider.get("role", "") in FINANCE_ADMIN or bool(decider.get("delegated")))


def on_request(db: Session, ev: dict) -> None:
    """구매·출장 품의 최종 승인 → 행정 집행 화면에 '작성중' 초안(청구자 비어 있음 — 처리하는 행정이 맡는다).
    승인이 취소되면 아직 아무도 맡지 않은 초안은 거둔다. 같은 이벤트가 다시 와도 초안은 하나."""
    from datetime import datetime, timezone

    from sqlalchemy import select

    from .periods import today_kst, year_of
    aid = ev.get("approval_id", "")
    ref = f"request:{aid}"
    e = db.scalar(select(Expense).where(Expense.source_ref == ref).execution_options(include_deleted=True))
    if ev.get("status") != "승인":
        if e and not e.deleted_at and e.by_id == "" and e.status == "작성중":
            e.deleted_at = datetime.now(timezone.utc)
            log.info("품의 %s 승인 취소 — 집행 초안 거둠", ev.get("doc_no"))
        return
    if e or not ev.get("project_id") or int(ev.get("amount") or 0) <= 0:
        return                                    # 이미 만들었거나, 과제·금액이 없는 품의(집행으로 이어지지 않음)
    db.add(Expense(project_id=ev["project_id"], category=ev.get("category") or "", title=f"[{ev.get('doc_no', '')}] {ev.get('title', '')}"[:200],
                   amount=int(ev["amount"]), by_id="", status="작성중", source_ref=ref,
                   year_no=year_of(db, ev["project_id"], today_kst()),
                   body=f"{ev.get('doc_type', '품의')} {ev.get('doc_no', '')} 승인 — 기안자 {ev.get('drafter_id', '')}. 증빙을 붙여 처리하세요."))
    record(db, CurrentUser(id=ev.get("drafter_id") or "", role="", name="전자결재", org=ev.get("org") or "lab1"),
           "품의 집행 초안", ev.get("doc_no", ""), f"{int(ev['amount']):,}원")


def on_approval(db: Session, ev: dict) -> None:
    if ev.get("type") == "request":
        on_request(db, ev)
        return
    kind, _, ref = (ev.get("source_ref") or "").partition(":")
    if kind != "expense" or not ref:
        return
    e = db.get(Expense, ref)
    if not e:
        return
    if e.by_id != ev.get("drafter_id"):
        log.warning("집행 %s: 기안자(%s)가 청구자가 아니라 무시", ref, ev.get("drafter_id"))
        return
    if not _approval_on(db):
        # 결재를 끈 뒤에는 집행이 등록·수정 즉시 반영된다. 남은 결재 문서 결과까지 반영하면 이중 차감된다.
        log.warning("집행 %s: 결재 미사용 설정이라 결재 이벤트(%s)를 반영하지 않음", ref, ev.get("status"))
        return
    seq, aid = int(ev.get("seq") or 0), ev.get("approval_id", "")
    if seq and seq <= (e.approval_seq or 0):        # seq 는 전역 단조 증가 — 문서가 달라도 옛 이벤트는 버린다
        return
    if e.approval_id and e.approval_id != aid:
        # 다른 문서 — 고친 뒤 새로 올린 문서(진행)가 작성중·반려 건을 가져가는 경우만 받는다
        if not (ev.get("status") == "진행" and e.status in ("작성중", "반려")):
            return
    target = TARGET.get(ev.get("status", ""))
    amount = ev.get("amount")
    # 금액 0 은 "적지 않음"으로 본다 — 이 버전 전에 만든 문서는 금액 칸이 비어 있다(제목에만 있음)
    if target in ("상신", "승인") and amount and int(amount) != e.amount:
        # 결재자가 본 금액과 지금 집행 금액이 다르면 반영하지 않는다(반려 후 금액을 바꾼 경우 등)
        log.warning("집행 %s: 결재 문서 금액(%s)과 집행 금액(%s)이 달라 반영하지 않음", ref, amount, e.amount)
        record(db, CurrentUser(id=e.by_id, role="", name="전자결재", org=ev.get("org") or "lab1"),
               "청구 결재 불일치", e.title, f"문서 {amount:,}원 ≠ 집행 {e.amount:,}원 · 결재문서 {aid}")
        return
    e.approval_id, e.approval_seq = aid, seq
    if not target or target == e.status:
        return
    if e.status == "지급":
        log.warning("집행 %s: 이미 지급된 건이라 결재 상태(%s)를 반영하지 않음", ref, ev.get("status"))
        return
    decider = ev.get("decider")
    if target == "승인" and not _authorized(decider):
        log.warning("집행 %s: 최종 결재자 권한 없음(%s) — 승인 반영 안 함", ref, decider)
        return
    if (e.status == "승인" or target == "승인") and is_closed(db, e.project_id, e.year_no):
        # 마감한 연차의 집행액을 결재 결과로 바꾸면 정산이 끝난 숫자가 조용히 바뀐다 — 반영을 보류하고 알린다
        who = CurrentUser(id=(decider or {}).get("id") or "", role="", name=(decider or {}).get("name") or "전자결재",
                          org=ev.get("org") or "lab1")
        record(db, who, "마감 연차 결재 반영 보류", e.title, f"{e.status}→{target} · {e.year_no}차 · 결재문서 {aid}")
        notify(db, recipients=[e.by_id], kind="expense", title="마감 연차 결재 반영 보류",
               body=f"'{e.title}' 결재 결과({target})가 마감된 {e.year_no}차라 집행에 반영되지 않았습니다 — 지도교수가 마감을 풀고 다시 동기화하세요",
               link="/expenses", actor=who, ref_id=e.id)
        return
    if e.status == "승인":                          # 승인 해제(승인취소·반려 등) → 집행액 복원
        _apply_budget_spend(db, e.project_id, e.category, -e.amount, e.year_no)
    if target == "승인":                            # 새 승인 → 집행액 증가
        _apply_budget_spend(db, e.project_id, e.category, e.amount, e.year_no)
    before, e.status = e.status, target
    actor = CurrentUser(id=(decider or {}).get("id") or e.by_id, role=(decider or {}).get("role", ""),
                        name=(decider or {}).get("name") or "전자결재", org=ev.get("org") or "lab1")
    record(db, actor, f"청구 {before}→{target}", e.title, f"{e.amount:,}원 · 결재문서 {aid}")
