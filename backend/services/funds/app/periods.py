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

from .models import Budget, Expense, GrantPeriod, Payslip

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
    cur = anchor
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


def on_project(db: Session, ev: dict) -> None:
    """projects 이벤트 소비 — 연차 구간을 '지금 이 기간'으로 덮어쓰고, 연차가 없던 예산·집행을 자리 잡아 준다."""
    if ev.get("type") != "grant" or not ev.get("project_id"):
        return
    pid = ev["project_id"]
    db.execute(delete(GrantPeriod).where(GrantPeriod.project_id == pid))
    if ev.get("deleted"):
        return
    d = lambda k: date.fromisoformat(ev[k]) if ev.get(k) else None    # noqa: E731
    for no, s, e in compute_periods(d("start"), d("end"), d("year_start"), d("year_end")):
        db.add(GrantPeriod(project_id=pid, year_no=no, start=s, end=e))
    db.flush()
    # 연차를 넣기 전에 쌓인 데이터(year_no=0) — 예산은 지금 연차로, 집행은 집행일이 속한 연차로 옮긴다
    cur = current_year(db, pid)
    if not cur:
        return
    legacy = list(db.scalars(select(Budget).where(Budget.project_id == pid, Budget.year_no == 0)))
    for b in legacy:
        clash = db.scalar(select(Budget).where(Budget.project_id == pid, Budget.category == b.category, Budget.year_no == cur))
        if clash:                           # 같은 연차·비목이 이미 있으면 합친다
            clash.allocated += b.allocated; clash.spent += b.spent
            clash.carry_in += b.carry_in; clash.carry_out += b.carry_out
            b.deleted_at = datetime.now(timezone.utc)
        else:
            b.year_no = cur
    for e in db.scalars(select(Expense).where(Expense.project_id == pid, Expense.year_no == 0)):
        e.year_no = year_of(db, pid, e.claim_date or (e.created_at.date() if e.created_at else None))
    if legacy:
        db.flush()
        recompute_spent(db, pid)            # 예전 통합 집행액을 실제 집행·지급 기록으로 연차별로 다시 나눈다
    log.info("과제 %s 연차 구간 갱신 — 지금 %d차", pid, cur)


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
