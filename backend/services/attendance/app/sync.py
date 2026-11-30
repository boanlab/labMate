"""전자결재 → 휴가 동기화.

boards 가 결재 문서 상태가 바뀔 때마다 보내는 이벤트(labmate_common.events)를 받아,
연결된 휴가(source_ref = "leave:<id>")를 그 상태에 맞춘다.

  문서 상태        휴가
  진행·임시저장·회수 → 대기
  승인             → 승인(최종 결재자가 지도교수·행정·위임일 때만, 잔여 차감)
  반려             → 반려
  삭제             → 취소

· 같은 이벤트가 다시 와도 결과가 같다(상태가 같으면 아무것도 안 함).
· seq 가 이미 반영한 것보다 작거나 같으면 버린다(늦게 도착한 옛 이벤트).
· 본인이 취소한 휴가는 되살리지 않는다.
"""
from __future__ import annotations

import logging

from sqlalchemy import select
from sqlalchemy.orm import Session

from labmate_common.audit import record
from labmate_common.deps import CurrentUser

from .models import Leave
from .routers import HR_ADMIN, _ensure_balance, _leave_rule

log = logging.getLogger("labmate.attendance.sync")

TARGET = {"진행": "대기", "임시저장": "대기", "회수": "대기", "반려": "반려", "승인": "승인", "삭제": "취소"}


def _authorized(decider: dict | None, lv: Leave) -> bool:
    """최종 승인 권한 — 지도교수·행정·위임. 행정·위임 학생은 본인 휴가를 승인할 수 없다."""
    if not decider:
        return False
    role = decider.get("role", "")
    if not (role in HR_ADMIN or decider.get("delegated")):
        return False
    return decider.get("id") != lv.uid or role == "prof"


def _over_balance(db: Session, lv: Leave) -> bool:
    if not _leave_rule(db, lv.type).get("deduct", True):
        return False
    bal = _ensure_balance(db, lv.uid)
    pending = sum(x.days for x in db.scalars(select(Leave).where(Leave.uid == lv.uid, Leave.status == "대기", Leave.id != lv.id))
                  if _leave_rule(db, x.type).get("deduct", True))
    return bal.used + pending + lv.days > bal.granted


def _overlaps_other(db: Session, lv: Leave) -> bool:
    others = db.scalars(select(Leave).where(Leave.uid == lv.uid, Leave.id != lv.id, Leave.status.in_(("대기", "승인"))))
    return any(not (lv.end_date < o.start_date or lv.start_date > o.end_date) for o in others)


def on_request(db: Session, ev: dict) -> None:
    """출장 품의 최종 승인 → 기안자 근태에 '출장'(비차감, 승인)을 넣는다. 승인이 취소되면 그 출장을 취소한다.
    같은 기간에 이미 신청한 휴가·출장이 있으면 겹쳐 넣지 않는다(본인이 따로 신청한 것이 우선)."""
    from datetime import date
    if ev.get("doc_type") != "출장 품의" or not (ev.get("period_start") and ev.get("period_end")):
        return
    aid, uid = ev.get("approval_id", ""), ev.get("drafter_id", "")
    lv = db.scalar(select(Leave).where(Leave.approval_id == aid, Leave.uid == uid, Leave.type == "출장"))
    if ev.get("status") != "승인":
        if lv and lv.status == "승인":
            lv.status = "취소"
            log.info("출장 품의 %s 승인 취소 — 출장 근태 취소", ev.get("doc_no"))
        return
    if lv:
        if lv.status != "승인":
            lv.status = "승인"                    # 승인취소 뒤 다시 승인
        return
    s, e = date.fromisoformat(ev["period_start"]), date.fromisoformat(ev["period_end"])
    clash = db.scalar(select(Leave).where(Leave.uid == uid, Leave.status.in_(("대기", "승인")),
                                          Leave.start_date <= e, Leave.end_date >= s))
    if clash:
        log.warning("출장 품의 %s: 같은 기간 신청(%s~%s)이 있어 출장 근태를 넣지 않음", ev.get("doc_no"), clash.start_date, clash.end_date)
        return
    db.add(Leave(uid=uid, type="출장", start_date=s, end_date=e, days=float((e - s).days + 1), status="승인",
                 reason=f"출장 품의 {ev.get('doc_no', '')} — {ev.get('title', '')}"[:500], approval_id=aid))
    record(db, CurrentUser(id=uid, role="", name="전자결재", org=ev.get("org") or "lab1"), "출장 근태(품의)", ev.get("doc_no", ""), f"{s}~{e}")


def on_approval(db: Session, ev: dict) -> None:
    if ev.get("type") == "request":
        on_request(db, ev)
        return
    kind, _, ref = (ev.get("source_ref") or "").partition(":")
    if kind != "leave" or not ref:
        return
    lv = db.get(Leave, ref)
    if not lv:
        return
    if lv.uid != ev.get("drafter_id"):
        log.warning("휴가 %s: 기안자(%s)가 신청자가 아니라 무시", ref, ev.get("drafter_id"))
        return
    seq, aid = int(ev.get("seq") or 0), ev.get("approval_id", "")
    if seq and seq <= (lv.approval_seq or 0):        # seq 는 전역 단조 증가 — 문서가 달라도 옛 이벤트는 버린다
        return
    if lv.approval_id and lv.approval_id != aid:
        # 다른 문서 — 새로 올린 문서(진행)가 대기·반려 휴가를 다시 가져가는 경우만 받는다
        if not (ev.get("status") == "진행" and lv.status in ("대기", "반려")):
            return
    target = TARGET.get(ev.get("status", ""))
    decider = ev.get("decider")
    change = bool(target) and lv.status != "취소" and target != lv.status
    if change and lv.status == "반려" and target in ("대기", "승인") and _overlaps_other(db, lv):
        # 반려된 뒤 같은 기간으로 새로 신청한 휴가가 있으면, 옛 신청을 되살려 같은 날을 두 번 쓰지 않는다
        log.warning("휴가 %s: 같은 기간의 다른 신청이 있어 반려 건을 되살리지 않음", ref)
        change = False
    if change and lv.status == "반려" and target in ("대기", "승인") and _over_balance(db, lv):
        # 되살리면 잔여(대기 포함)를 넘는다 — 반려 뒤 다른 휴가를 쓴 경우
        log.warning("휴가 %s: 되살리면 잔여 연차를 넘어 반려 상태로 둠", ref)
        change = False
    if change and target == "승인" and not _authorized(decider, lv):
        log.warning("휴가 %s: 최종 결재자 권한 없음(%s) — 승인 반영 안 함", ref, decider)
        change = False
    deduct = change and _leave_rule(db, lv.type).get("deduct", True)
    bal = _ensure_balance(db, lv.uid) if deduct else None   # (없으면 만들며 commit 하므로 다른 변경보다 먼저)
    lv.approval_id, lv.approval_seq = aid, seq
    if not change:
        return
    if bal and lv.status == "승인":                 # 승인 해제 → 잔여 복원
        bal.used = max(0, bal.used - lv.days)
    if bal and target == "승인":                    # 새 승인 → 잔여 차감
        bal.used += lv.days
    before, lv.status = lv.status, target
    lv.approver_id = (decider or {}).get("id", "") if target in ("승인", "반려") else ""
    actor = CurrentUser(id=(decider or {}).get("id") or lv.uid, role=(decider or {}).get("role", ""),
                        name=(decider or {}).get("name") or "전자결재", org=ev.get("org") or "lab1")
    record(db, actor, f"휴가 {before}→{target}", lv.type,
           f"{lv.start_date}~{lv.end_date} ({lv.days}일) · 결재문서 {aid}")
