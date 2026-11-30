"""연구과제 연차 구간 — 예산·집행·인건비를 협약 연차(1차년도·2차년도…) 단위로 나눈다.

과제 기간은 projects 서비스에 있다. 서비스끼리 직접 부르지 않으므로 projects 가 과제를 만들고 고칠 때
보내는 이벤트(labmate:projects)를 받아 여기 grant_periods 에 연차 구간을 적어 둔다.

연차 경계는 '해당 연도 기간' 시작일을 기준으로 1년씩 앞뒤로 나누고 총 과제기간으로 자른다.
  총 2025-03-01 ~ 2027-12-31, 해당 연도 시작 2025-06-01
  → 1차 2025-03-01~2025-05-31(짧은 첫 연차), 2차 2025-06-01~2026-05-31, 3차 2026-06-01~2027-05-31, 4차 2027-06-01~2027-12-31
해당 연도 기간이 없으면 총 과제기간 시작일이 기준이다.
"""
from __future__ import annotations

import logging
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from .models import Budget, Expense, GrantPeriod, GrantSync, Payslip, YearClose

STUDENT_PAYROLL_CAT = "학생인건비"
COUNTED = ("집행", "승인", "지급")          # 예산에 반영된 집행 상태

log = logging.getLogger("labmate.funds.periods")
KST = timezone(timedelta(hours=9))


def today_kst() -> date:
    return datetime.now(KST).date()


def _add_years(d: date, n: int) -> date:
    try:
        return d.replace(year=d.year + n)
    except ValueError:                      # 2월 29일 → 평년엔 2월 28일
        return d.replace(year=d.year + n, day=28)


def compute_periods(start: date | None, end: date | None, year_start: date | None, year_end: date | None) -> list[tuple[int, date, date]]:
    """[(연차, 시작, 종료)] — 총 과제기간이 없으면 해당 연도 기간 하나만."""
    if not (start and end):
        return [(1, year_start, year_end)] if (year_start and year_end and year_start <= year_end) else []
    if end < start:
        return []
    anchor = year_start if (year_start and start <= year_start <= end) else start
    while anchor > start:                   # 기준일을 1년씩 당겨 총 기간 시작 이전의 첫 경계를 찾는다
        prev = _add_years(anchor, -1)
        if prev <= start:
            break
        anchor = prev
    bounds = [start] + ([anchor] if anchor > start else [])
    # 해당 연도 종료일이 있으면 그 연차의 끝으로 쓴다(6개월짜리 연차 등) — 다음 연차는 그 다음 날부터 1년씩
    cur = anchor
    if year_start and anchor == year_start and year_end and year_start <= year_end < end:
        cur = year_end + timedelta(days=1)
        bounds.append(cur)
    while True:
        cur = _add_years(cur, 1)
        if cur > end:
            break
        bounds.append(cur)
    out = []
    for i, s in enumerate(bounds):
        e = (bounds[i + 1] - timedelta(days=1)) if i + 1 < len(bounds) else end
        out.append((i + 1, s, e))
    return out


def periods_of(db: Session, project_id: str) -> list[GrantPeriod]:
    return list(db.scalars(select(GrantPeriod).where(GrantPeriod.project_id == project_id).order_by(GrantPeriod.year_no)))


def year_of(db: Session, project_id: str, d: date | None) -> int:
    """그 날이 속한 연차. 구간 밖이면 가까운 쪽 끝 연차, 구간을 모르면 0(연차 미지정)."""
    ps = periods_of(db, project_id)
    if not ps:
        return 0
    d = d or today_kst()
    for p in ps:
        if p.start <= d <= p.end:
            return p.year_no
    return ps[0].year_no if d < ps[0].start else ps[-1].year_no


def current_year(db: Session, project_id: str) -> int:
    return year_of(db, project_id, today_kst())


def closes_of(db: Session, project_id: str) -> dict[int, YearClose]:
    """마감한 연차 {연차: 마감 기록}."""
    return {c.year_no: c for c in db.scalars(select(YearClose).where(YearClose.project_id == project_id))}


def is_closed(db: Session, project_id: str, year_no: int) -> bool:
    return bool(year_no) and db.scalar(select(YearClose.id).where(YearClose.project_id == project_id,
                                                                  YearClose.year_no == year_no)) is not None


def _remap_closes(db: Session, pid: str, new: list[tuple[int, date, date]], close_all: bool, by: dict | None = None) -> None:
    """기간이 바뀐 뒤 마감 기록을 같은 구간의 새 연차로 옮긴다. 구간이 달라진 연차는 마감이 풀린다.
    과제 종료(close_all)면 아직 마감하지 않은 연차를 모두 마감한다."""
    by_range = {(s, e): no for no, s, e in new}
    kept: set[int] = set()
    for c in db.scalars(select(YearClose).where(YearClose.project_id == pid)):
        no = by_range.get((c.start, c.end))
        if no is None:
            log.warning("과제 %s 기간 변경으로 %d차 마감이 풀렸습니다(%s~%s)", pid, c.year_no, c.start, c.end)
            # 조용히 풀리면 정산이 끝난 연차를 다시 고칠 수 있게 된다 — 감사로그와 마감한 사람에게 알림
            from labmate_common.audit import record
            from labmate_common.deps import CurrentUser
            from labmate_common.notifications import notify
            who = CurrentUser(id=(by or {}).get("id") or "", role="", name=(by or {}).get("name") or "과제 기간 변경")
            record(db, who, "연차 마감 해제(기간 변경)", f"{pid} {c.year_no}차", f"{c.start}~{c.end} 구간이 바뀜")
            notify(db, recipients=[c.by_id], kind="budget", title="연차 마감이 풀렸습니다",
                   body=f"과제 기간이 바뀌어 마감했던 {c.year_no}차({c.start}~{c.end})의 마감이 풀렸습니다 — 다시 확인하고 마감하세요",
                   link="/budget", actor=who, ref_id=pid)
            db.delete(c)
        else:
            c.year_no = no
            kept.add(no)
    if close_all:
        for no, s, e in new:
            if no not in kept:
                db.add(YearClose(project_id=pid, year_no=no, start=s, end=e, by_id="", reason="과제 종료"))


def on_project(db: Session, ev: dict) -> None:
    """projects 이벤트 소비 — 연차 구간을 '지금 이 기간'으로 덮어쓰고, 예산·집행을 새 구간에 맞춘다.

    · 연차 미지정(year_no=0) 예전 데이터: 편성은 지금 연차로, 집행은 집행일 연차로
    · 기간이 바뀌어 연차 경계가 달라지면: 예산 행은 옛 연차 시작일이 속한 새 연차로 옮기고(같은 곳으로
      모이면 합침), 집행은 집행일로 다시 정한 뒤, 집행액을 실제 기록으로 다시 계산한다.
      연차 번호는 순번이라 경계 하나만 생겨도 뒤가 모두 밀리기 때문이다.
    """
    if ev.get("type") != "grant" or not ev.get("project_id"):
        return
    pid = ev["project_id"]
    seq = int(ev.get("seq") or 0)
    sync = db.get(GrantSync, pid)
    if sync and seq and seq <= sync.seq:
        return                               # 재시도로 늦게 온 옛 기간 이벤트
    if not sync:
        sync = GrantSync(project_id=pid, seq=0)
        db.add(sync)
    sync.seq = max(sync.seq or 0, seq)
    old = {p.year_no: (p.start, p.end) for p in periods_of(db, pid)}
    db.execute(delete(GrantPeriod).where(GrantPeriod.project_id == pid))
    if ev.get("deleted"):
        db.execute(delete(YearClose).where(YearClose.project_id == pid))
        return
    d = lambda k: date.fromisoformat(ev[k]) if ev.get(k) else None    # noqa: E731
    new = compute_periods(d("start"), d("end"), d("year_start"), d("year_end"))
    for no, s, e in new:
        db.add(GrantPeriod(project_id=pid, year_no=no, start=s, end=e))
    _remap_closes(db, pid, new, close_all=bool(ev.get("closed")), by=ev.get("by"))
    db.flush()
    cur = current_year(db, pid)
    if not cur:
        return
    changed = bool(old) and old != {no: (s, e) for no, s, e in new}
    # 예산 행의 새 연차 — 연차 미지정은 지금 연차, 옛 연차는 그 시작일이 속한 새 연차
    target = {0: cur}
    if changed:
        target.update({no: year_of(db, pid, s) for no, (s, _e) in old.items()})
    rows = list(db.scalars(select(Budget).where(Budget.project_id == pid)))
    moved = False
    keep: dict[tuple[str, int], Budget] = {}
    for b in sorted(rows, key=lambda r: (r.year_no != target.get(r.year_no, r.year_no), r.year_no)):
        ny = target.get(b.year_no, b.year_no)
        k = (b.category, ny)
        if k in keep:                        # 같은 새 연차·비목으로 모이면 합친다
            t = keep[k]
            t.allocated += b.allocated; t.carry_in += b.carry_in; t.carry_out += b.carry_out
            b.deleted_at = datetime.now(timezone.utc)
            moved = True
        else:
            if b.year_no != ny:
                b.year_no = ny
                moved = True
            keep[k] = b
    exp_q = select(Expense).where(Expense.project_id == pid)
    if not changed:
        exp_q = exp_q.where(Expense.year_no == 0)
    for e in db.scalars(exp_q):
        ny = year_of(db, pid, e.claim_date or (e.created_at.date() if e.created_at else None))
        if e.year_no != ny:
            e.year_no = ny
            moved = True
    if moved or changed:
        db.flush()
        recompute_spent(db, pid)            # 집행액을 실제 집행·지급 기록으로 연차별로 다시 나눈다
    log.info("과제 %s 연차 구간 갱신 — 지금 %d차%s", pid, cur, " (경계 변경 → 재배치)" if changed else "")


def recompute_spent(db: Session, pid: str) -> None:
    """연차·비목별 집행액 = 그 연차에 속한 반영 상태 집행 + 그 연차 달의 학생인건비 지급."""
    totals: dict[tuple[str, int], int] = {}
    for e in db.scalars(select(Expense).where(Expense.project_id == pid, Expense.status.in_(COUNTED))):
        totals[(e.category, e.year_no)] = totals.get((e.category, e.year_no), 0) + (e.amount or 0)
    for sl in db.scalars(select(Payslip).where(Payslip.project_id == pid, Payslip.status == "지급")):
        y, m = int(sl.month[:4]), int(sl.month[5:7])
        k = (STUDENT_PAYROLL_CAT, year_of(db, pid, date(y, m, 1)))
        totals[k] = totals.get(k, 0) + (sl.amount or 0)
    for b in db.scalars(select(Budget).where(Budget.project_id == pid)):
        b.spent = totals.pop((b.category, b.year_no), 0)
    for (cat, yr), amt in totals.items():   # 예산 행이 없던 집행도 행을 만들어 드러나게
        db.add(Budget(project_id=pid, category=cat, year_no=yr, allocated=0, spent=amt))
