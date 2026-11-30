"""연구비 라우터 — 예산·연구비집행·월별 인건비."""
from __future__ import annotations

from datetime import date, datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from labmate_common.configstore import get_setting
from labmate_common.db import get_db
from labmate_common.audit import record
from labmate_common.notifications import notify
from labmate_common.deps import CurrentUser, get_current_user

from . import schemas
from .masters import DEFAULTS
from .models import Budget, BudgetLog, Expense, Participation, Payslip, YearClose
from .periods import COUNTED, STUDENT_PAYROLL_CAT, closes_of, current_year, is_closed, periods_of, year_of

router = APIRouter()
FINANCE_ADMIN = ("prof", "staff", "admin")   # 예산·인건비 관리·승인 권한


def _fin_admin(user: CurrentUser) -> bool:
    return user.role in FINANCE_ADMIN or user.delegated_admin


def _grade_rates(db: Session) -> dict[str, int]:
    return get_setting(db, "grade_rates", DEFAULTS["grade_rates"])


def _budget_cat_names(db: Session) -> list[str]:
    """설정 비목(budget_types)의 비목명 목록 — 예산 자동생성 기준."""
    rows = get_setting(db, "budget_types", DEFAULTS["budget_types"]) or []
    return [(c.get("name") if isinstance(c, dict) else c) for c in rows]


# ── 예산(과제 · 비목 · 연차) ──
def _budget_row(db: Session, project_id: str, category: str, year_no: int, lock: bool = False) -> Budget:
    """그 연차·비목 예산 행(없으면 0원으로 만든다)."""
    q = select(Budget).where(Budget.project_id == project_id, Budget.category == category, Budget.year_no == year_no)
    b = db.scalar(q.with_for_update() if lock else q)   # 행 잠금 — 백그라운드 결재 반영과 화면 요청의 동시 갱신 대비
    if not b:
        b = Budget(project_id=project_id, category=category, year_no=year_no, allocated=0, spent=0)
        db.add(b); db.flush()
    return b


def _valid_year(db: Session, project_id: str, year_no: int) -> int:
    """연차 값 검사 — 연차 구간을 아는 과제면 그 안의 연차만(시트·API 로 99차 같은 고아 행이 생기지 않게)."""
    ps = periods_of(db, project_id)
    if ps and year_no not in {p.year_no for p in ps}:
        raise HTTPException(400, f"{year_no}차는 이 과제에 없는 연차입니다(1~{ps[-1].year_no}차)")
    return year_no


def _guard_open(db: Session, project_id: str, year_no: int, what: str) -> None:
    """마감한 연차는 고치지 못한다 — 정산이 끝난 숫자가 바뀌지 않게."""
    if is_closed(db, project_id, year_no):
        raise HTTPException(409, f"{year_no}차는 마감된 연차라 {what}할 수 없습니다 — 지도교수가 마감을 풀어야 합니다")


def _available(b: Budget) -> int:
    return (b.allocated or 0) + (b.carry_in or 0) - (b.carry_out or 0) - (b.spent or 0)


@router.get("/budgets", response_model=list[schemas.BudgetOut])
def list_budgets(project_id: str = "", year_no: int | None = None, current: bool = False,
                 user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    """예산 목록. current=true 면 과제마다 지금 연차 행만(대시보드·집행·인건비 화면의 잔액 표시용)."""
    if not _fin_admin(user):
        raise HTTPException(403, "예산 조회 권한이 없습니다")
    q = select(Budget).order_by(Budget.project_id, Budget.year_no, Budget.category)
    if project_id:
        q = q.where(Budget.project_id == project_id)
    if year_no is not None:
        q = q.where(Budget.year_no == year_no)
    rows = list(db.scalars(q))
    if current:
        cur = {}
        rows = [r for r in rows if r.year_no == cur.setdefault(r.project_id, current_year(db, r.project_id))]
    return rows


@router.get("/budgets/periods", response_model=list[schemas.PeriodOut])
def list_periods(project_id: str, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    """과제 연차 구간(1차년도…)과 지금 연차 표시."""
    if not _fin_admin(user):
        raise HTTPException(403, "예산 조회 권한이 없습니다")
    cur = current_year(db, project_id)
    cl = closes_of(db, project_id)
    return [schemas.PeriodOut(year_no=p.year_no, start=p.start, end=p.end, current=p.year_no == cur,
                              closed=p.year_no in cl, closed_by=cl[p.year_no].by_id if p.year_no in cl else "",
                              closed_at=cl[p.year_no].at if p.year_no in cl else None,
                              closed_reason=cl[p.year_no].reason if p.year_no in cl else "")
            for p in periods_of(db, project_id)]


@router.post("/budgets/set", response_model=schemas.BudgetOut)
def set_budget(body: schemas.BudgetSetIn, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    """과제·비목·연차 편성액 upsert(없으면 생성, 있으면 갱신+이력). 연차를 비우면 지금 연차."""
    if not _fin_admin(user):
        raise HTTPException(403, "예산 편성 권한이 없습니다")
    yr = _valid_year(db, body.project_id, body.year_no if body.year_no is not None else current_year(db, body.project_id))
    b = _budget_row(db, body.project_id, body.category, yr)
    if b.allocated != body.allocated:
        _guard_open(db, body.project_id, yr, "편성을 바꿀")
        reason = body.reason or "시트 일괄 편성"
        db.add(BudgetLog(budget_id=b.id, project_id=b.project_id, category=b.category, year_no=yr,
                         before=b.allocated, after=body.allocated, reason=reason, by_id=user.id))
        record(db, user, "예산 편성", f"{b.category} {yr}차", f"{b.allocated:,}→{body.allocated:,} ({reason})")
        b.allocated = body.allocated
    db.commit(); db.refresh(b)
    return b


@router.post("/budgets/ensure/{project_id}", response_model=list[schemas.BudgetOut])
def ensure_budget(project_id: str, year_no: int | None = None, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    """그 연차(기본: 지금 연차)의 표준 예산 비목 중 누락분만 0원으로 생성."""
    if not _fin_admin(user):
        raise HTTPException(403, "예산 편성 권한이 없습니다")
    yr = _valid_year(db, project_id, year_no if year_no is not None else current_year(db, project_id))
    existing = {b.category for b in db.scalars(select(Budget).where(Budget.project_id == project_id, Budget.year_no == yr))}
    for c in _budget_cat_names(db):
        if c not in existing:
            db.add(Budget(project_id=project_id, category=c, year_no=yr, allocated=0, spent=0))
    db.commit()
    return list(db.scalars(select(Budget).where(Budget.project_id == project_id, Budget.year_no == yr)))


@router.patch("/budgets/{bid}", response_model=schemas.BudgetOut)
def update_budget(bid: str, body: schemas.BudgetIn, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    """편성액 변경(사유 필수). 과제·비목·연차는 바꾸지 않는다 — 집행액·이월이 그 행에 묶여 있다."""
    if not _fin_admin(user):
        raise HTTPException(403, "예산 수정 권한이 없습니다")
    b = db.get(Budget, bid)
    if not b:
        raise HTTPException(404, "예산 없음")
    before = b.allocated
    if body.allocated != before:
        _guard_open(db, b.project_id, b.year_no, "편성을 바꿀")
    if body.allocated != before:        # 편성액 변경 시 사유 이력 기록
        if not body.reason.strip():
            raise HTTPException(400, "편성액 변경 시 사유를 입력하세요")
        db.add(BudgetLog(budget_id=b.id, project_id=b.project_id, category=b.category, year_no=b.year_no,
                         before=before, after=body.allocated, reason=body.reason, by_id=user.id))
        record(db, user, "예산 변경", f"{b.category} {b.year_no}차", f"{before:,}→{body.allocated:,} ({body.reason})")
    # 집행액(spent)은 집행·인건비 확정이 서버에서 쌓는 값이다. 화면이 열 때 받아 둔 값을 되돌려 보내면
    # 그사이 반영된 집행이 지워지므로 여기서는 받지 않는다.
    b.allocated = body.allocated
    db.commit(); db.refresh(b)
    return b


@router.post("/budgets/carryover", response_model=list[schemas.BudgetOut])
def carryover(body: schemas.CarryoverIn, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    """연차 이월 — from_year 잔액에서 amount 를 다음 연차로 넘긴다(교수·행정). 음수면 이월 취소.

    전담기관마다 이월 규정이 달라 자동으로 넘기지 않는다. 넘긴 금액은 편성액을 고치지 않고
    이월보냄/이월받음으로 따로 남겨, 편성과 이월을 구분해 볼 수 있게 한다.
    """
    if user.role not in ("prof", "staff"):
        raise HTTPException(403, "이월은 지도교수·행정만 할 수 있습니다")
    if body.category == "간접비":
        raise HTTPException(400, "간접비는 편성액 전액을 집행으로 보아 이월하지 않습니다")
    if not body.amount:
        raise HTTPException(400, "이월 금액을 입력하세요")
    if not body.reason.strip():
        raise HTTPException(400, "이월 사유를 입력하세요")
    to_year = body.from_year + 1
    if not any(p.year_no == to_year for p in periods_of(db, body.project_id)):
        raise HTTPException(400, f"{to_year}차 연차가 없습니다 — 마지막 연차는 이월할 곳이 없습니다")
    _guard_open(db, body.project_id, body.from_year, "이월")
    _guard_open(db, body.project_id, to_year, "이월")
    src = _budget_row(db, body.project_id, body.category, body.from_year, lock=True)
    dst = _budget_row(db, body.project_id, body.category, to_year, lock=True)
    if body.amount > 0:
        free = _available(src) - _reserved(db, body.project_id, body.category, body.from_year)
        if body.amount > free:
            raise HTTPException(409, f"{body.from_year}차 {body.category} 잔액({free:,}원, 결재 중 금액 제외)보다 많이 이월할 수 없습니다")
    if body.amount < 0:
        back = -body.amount
        if back > (src.carry_out or 0) or back > (dst.carry_in or 0):
            raise HTTPException(409, f"되돌릴 이월 금액({min(src.carry_out or 0, dst.carry_in or 0):,}원)보다 큽니다")
        if back > _available(dst):
            raise HTTPException(409, f"{to_year}차에서 이미 쓴 금액이 있어 {back:,}원을 되돌릴 수 없습니다(잔액 {_available(dst):,}원)")
    src.carry_out = (src.carry_out or 0) + body.amount
    dst.carry_in = (dst.carry_in or 0) + body.amount
    word = "이월" if body.amount > 0 else "이월 취소"
    db.add(BudgetLog(budget_id=src.id, project_id=src.project_id, category=src.category, year_no=body.from_year,
                     before=0, after=body.amount, reason=f"[{word} {body.from_year}차→{to_year}차] {body.reason}", by_id=user.id))
    record(db, user, f"예산 {word}", f"{body.category} {body.from_year}차→{to_year}차", f"{abs(body.amount):,}원 ({body.reason})")
    db.commit(); db.refresh(src); db.refresh(dst)
    return [src, dst]


@router.get("/budgets/logs", response_model=list[schemas.BudgetLogOut])
def budget_logs(user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    if not _fin_admin(user):
        raise HTTPException(403, "예산 조회 권한이 없습니다")
    return list(db.scalars(select(BudgetLog).order_by(BudgetLog.at.desc())))


# ── 연구비집행: 교수·행정·위임만 등록(화면 /expenses 와 같은 범위) ──
# ── 연차 마감·정산 ──
def _settlement(db: Session, project_id: str, year_no: int) -> schemas.SettlementOut:
    per = next((p for p in periods_of(db, project_id) if p.year_no == year_no), None)
    cl = closes_of(db, project_id).get(year_no)
    rows = []
    for b in db.scalars(select(Budget).where(Budget.project_id == project_id, Budget.year_no == year_no).order_by(Budget.category)):
        spent = b.allocated if b.category == "간접비" else (b.spent or 0)      # 간접비는 편성 전액을 집행으로 본다
        rows.append(schemas.SettlementRow(category=b.category, allocated=b.allocated or 0, carry_in=b.carry_in or 0,
                                          carry_out=b.carry_out or 0, spent=spent,
                                          balance=(b.allocated or 0) + (b.carry_in or 0) - (b.carry_out or 0) - spent))
    exps = list(db.scalars(select(Expense).where(Expense.project_id == project_id, Expense.year_no == year_no)
                           .order_by(Expense.claim_date, Expense.created_at)))
    pay: dict[str, int] = {}
    unpaid: set[str] = set()
    for sl in db.scalars(select(Payslip).where(Payslip.project_id == project_id, Payslip.status.in_(("지급", "예정")))):
        if year_of(db, project_id, date(int(sl.month[:4]), int(sl.month[5:7]), 1)) != year_no:
            continue
        if sl.status == "지급":
            pay[sl.month] = pay.get(sl.month, 0) + (sl.amount or 0)
        elif per is None or sl.month <= per.end.isoformat()[:7]:
            unpaid.add(sl.month)          # 연차가 끝난 뒤 달(구간 밖 끝 연차로 잡힌 미래 달)은 빼고
    return schemas.SettlementOut(
        project_id=project_id, year_no=year_no, start=per.start if per else None, end=per.end if per else None,
        closed=cl is not None, closed_at=cl.at if cl else None, rows=rows,
        expenses=[{"id": e.id, "claim_date": e.claim_date.isoformat() if e.claim_date else "", "category": e.category,
                   "subcategory": e.subcategory, "title": e.title, "amount": e.amount, "status": e.status}
                  for e in exps if e.status in COUNTED or e.status in ("작성중", "상신")],
        payroll=[{"month": m, "amount": a} for m, a in sorted(pay.items())],
        pending=sum(1 for e in exps if e.status in ("작성중", "상신")),
        pending_payroll=sorted(unpaid))


@router.get("/budgets/settlement", response_model=schemas.SettlementOut)
def settlement(project_id: str, year_no: int, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    """연차 정산 — 비목별 편성·이월·집행·잔액, 그 연차 집행 내역과 월별 인건비 지급."""
    if not _fin_admin(user):
        raise HTTPException(403, "예산 조회 권한이 없습니다")
    return _settlement(db, project_id, _valid_year(db, project_id, year_no))


@router.post("/budgets/close", response_model=list[schemas.PeriodOut])
def close_year(body: schemas.YearCloseIn, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    """연차 마감(지도교수·행정) — 결재 중 집행이 남아 있으면 먼저 끝내야 한다."""
    if user.role not in ("prof", "staff"):
        raise HTTPException(403, "연차 마감은 지도교수·행정만 할 수 있습니다")
    per = next((p for p in periods_of(db, body.project_id) if p.year_no == body.year_no), None)
    if not per:
        raise HTTPException(400, "그 연차가 없습니다 — 과제 기간을 먼저 넣으세요")
    if is_closed(db, body.project_id, body.year_no):
        raise HTTPException(409, f"{body.year_no}차는 이미 마감했습니다")
    st = _settlement(db, body.project_id, body.year_no)
    if st.pending:
        raise HTTPException(409, f"{body.year_no}차에 결재 중(작성중·상신) 집행이 {st.pending}건 있습니다 — 승인·반려·삭제한 뒤 마감하세요")
    db.add(YearClose(project_id=body.project_id, year_no=body.year_no, start=per.start, end=per.end,
                     by_id=user.id, reason=body.reason.strip()))
    left = sum(r.balance for r in st.rows)
    record(db, user, "연차 마감", f"{body.project_id} {body.year_no}차", f"잔액 {left:,}원 {body.reason}".strip())
    db.commit()
    return list_periods(body.project_id, user, db)


@router.post("/budgets/reopen", response_model=list[schemas.PeriodOut])
def reopen_year(body: schemas.YearCloseIn, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    """연차 마감 해제 — 지도교수만, 사유 필수(감사로그)."""
    if user.role != "prof":
        raise HTTPException(403, "마감 해제는 지도교수만 할 수 있습니다")
    if not body.reason.strip():
        raise HTTPException(400, "마감 해제 사유를 입력하세요")
    c = closes_of(db, body.project_id).get(body.year_no)
    if not c:
        raise HTTPException(409, f"{body.year_no}차는 마감되어 있지 않습니다")
    db.delete(c)
    record(db, user, "연차 마감 해제", f"{body.project_id} {body.year_no}차", body.reason.strip())
    db.commit()
    return list_periods(body.project_id, user, db)


@router.get("/expenses", response_model=list[schemas.ExpenseOut])
def list_expenses(user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    q = select(Expense).order_by(Expense.created_at.desc())
    rows = list(db.scalars(q))
    if not _fin_admin(user):
        rows = [e for e in rows if e.by_id == user.id]   # 본인 청구만
    return rows


def _approval_on(db: Session) -> bool:
    """집행이 결재를 거치는지(마스터데이터 expense_approval)."""
    return bool(get_setting(db, "expense_approval", DEFAULTS["expense_approval"]))


@router.post("/expenses", response_model=schemas.ExpenseOut, status_code=201)
def create_expense(body: schemas.ExpenseIn, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    """집행 내역 등록.

    결재 사용 시 '작성중'(예산 차감은 승인 시점), 미사용 시 등록 즉시 '집행'.
    등록 권한이 없으면 결재 미사용 설정에서 학생이 API 로 바로 예산을 차감할 수 있으므로 막는다.
    """
    if not _fin_admin(user):
        raise HTTPException(403, "연구비 집행 등록 권한이 없습니다")
    approval = _approval_on(db)
    yr = year_of(db, body.project_id, body.claim_date)          # 집행일이 속한 연차 예산에서 쓴다
    _guard_open(db, body.project_id, yr, "집행을 등록")
    _check_budget(db, body.project_id, body.category, body.amount, yr)
    e = Expense(by_id=user.id, status="작성중" if approval else "집행", year_no=yr, **body.model_dump())
    db.add(e); db.flush()
    if not approval:
        _apply_budget_spend(db, e.project_id, e.category, e.amount, e.year_no)
    record(db, user, "집행 등록", e.title, f"{e.category} {e.amount:,}원 ({e.status})")
    db.commit(); db.refresh(e)
    return e


def _check_budget(db: Session, project_id: str, category: str, amount: int, year_no: int, exclude_id: str | None = None) -> None:
    """그 연차 잔액을 넘는 집행은 막는다(화면 경고만으로는 API·시트 등록을 막지 못했다).

    한 번도 편성·이월된 적 없는 행(편성·이월받음·이월보냄이 모두 0)만 미편성으로 보고 넘긴다.
    예전엔 '편성+이월받음−이월보냄 ≤ 0' 을 미편성으로 봐서, 잔액을 다음 연차로 모두 이월한 연차에
    늦게 들어온 집행이 검사 없이 통과했다(같은 돈을 두 번 쓰게 됨)."""
    b = db.scalar(select(Budget).where(Budget.project_id == project_id, Budget.category == category, Budget.year_no == year_no))
    budgeted = b is not None and bool(b.allocated or b.carry_in or b.carry_out)
    if budgeted:
        free = _available(b) - _reserved(db, project_id, category, year_no, exclude_id)
        if amount > free:
            raise HTTPException(409, f"{year_no}차 {category} 잔액({free:,}원, 결재 중 금액 제외)을 넘는 집행입니다 — 예산을 먼저 변경하세요")


def _reserved(db: Session, project_id: str, category: str, year_no: int, exclude_id: str | None = None) -> int:
    """결재 중(작성중·상신)이라 아직 차감되지 않았지만 곧 쓸 금액 — 잔액 검사·이월에서 미리 뺀다.
    빼지 않으면 잔액 안쪽 청구 여러 건이 각자 통과한 뒤 모두 승인돼 초과 집행이 된다."""
    if not _approval_on(db):
        return 0
    q = select(Expense).where(Expense.project_id == project_id, Expense.category == category,
                              Expense.year_no == year_no, Expense.status.in_(("작성중", "상신")))
    return sum(e.amount or 0 for e in db.scalars(q) if e.id != exclude_id)


def _guard_in_approval(db: Session, e: Expense, what: str) -> None:
    """결재가 걸려 있는 동안은 고치지 못한다 — 고치면 결재 문서와 내용·상태가 어긋난다."""
    if _approval_on(db) and e.status in ("상신", "승인", "지급"):
        how = "전자결재에서 회수한 뒤" if e.status == "상신" else "결재자가 승인취소·반려한 뒤"
        raise HTTPException(409, f"결재 중이거나 승인된 건은 {what}할 수 없습니다 — {how} {what}하세요")


@router.put("/expenses/{eid}", response_model=schemas.ExpenseOut)
def update_expense(eid: str, body: schemas.ExpenseIn, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    e = db.get(Expense, eid)
    if not e or e.deleted_at:
        raise HTTPException(404, "집행 내역 없음")
    if e.by_id != user.id and not _fin_admin(user):
        raise HTTPException(403, "수정 권한이 없습니다")
    if not e.by_id:
        e.by_id = user.id          # 품의에서 온 초안 — 처리하는 행정이 맡는다(이후 상신은 이 사람이)
    _guard_in_approval(db, e, "수정")
    _guard_open(db, e.project_id, e.year_no, "집행을 수정")
    counted = e.status in ("집행", "승인", "지급")                       # 예산에 이미 반영된 상태인가
    if counted:
        _apply_budget_spend(db, e.project_id, e.category, -e.amount, e.year_no)    # 기존 집행액 되돌림
    before = f"{e.category} {e.amount:,}원"
    for k, v in body.model_dump(exclude_unset=True).items():       # 보낸 필드만 갱신
        setattr(e, k, v)
    e.year_no = year_of(db, e.project_id, e.claim_date)            # 집행일을 바꾸면 연차도 따라간다
    _guard_open(db, e.project_id, e.year_no, "집행을 옮길")
    db.flush()
    _check_budget(db, e.project_id, e.category, e.amount, e.year_no, exclude_id=e.id)
    record(db, user, "집행 수정", e.title, f"{before} → {e.category} {e.amount:,}원")
    if _approval_on(db):
        e.status = "작성중"                                             # 고치면 다시 상신해야 한다
    else:
        e.status = "집행"
        _apply_budget_spend(db, e.project_id, e.category, e.amount, e.year_no)     # 변경분 반영
    db.commit(); db.refresh(e)
    return e


@router.delete("/expenses/{eid}", status_code=204)
def delete_expense(eid: str, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    e = db.get(Expense, eid)
    if not e:
        raise HTTPException(404, "집행 내역 없음")
    if e.by_id != user.id and not _fin_admin(user):
        raise HTTPException(403, "삭제 권한이 없습니다")
    _guard_in_approval(db, e, "삭제")
    if e.status in COUNTED:      # 예산에 반영되지 않은 작성중·반려 건은 마감 뒤에도 지울 수 있다(영구히 남지 않게)
        _guard_open(db, e.project_id, e.year_no, "집행을 삭제")
    if e.status in ("집행", "승인", "지급"):                             # 예산에 반영된 건만 되돌린다
        _apply_budget_spend(db, e.project_id, e.category, -e.amount, e.year_no)
    record(db, user, "집행 삭제", e.title, f"{e.category} {e.amount:,}원 ({e.status})")
    e.deleted_at = datetime.now(timezone.utc)
    db.commit()


@router.post("/expenses/{eid}/submit", response_model=schemas.ExpenseOut)
def submit_expense(eid: str, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    """상신 가능 여부만 확인한다(상태는 바꾸지 않는다).

    화면은 이 확인을 통과하면 전자결재 문서를 만들고, 문서가 '진행'이 되면 app/sync.py 가
    이 건을 '상신'으로 바꾼다. 상태를 여기서 먼저 바꾸면 결재 문서 생성이 실패했을 때
    문서 없는 '상신'으로 고착된다.
    """
    e = db.get(Expense, eid)
    if not e or e.by_id != user.id:
        raise HTTPException(404, "청구 없음")
    if e.status not in ("작성중", "반려"):
        raise HTTPException(409, "작성중이거나 반려된 건만 상신할 수 있습니다")
    _guard_open(db, e.project_id, e.year_no, "상신")
    if e.amount > 0 and not e.files:              # 증빙 미첨부 시 상신 차단
        raise HTTPException(400, "증빙 파일을 첨부해야 상신할 수 있습니다")
    return e


def _apply_budget_spend(db: Session, project_id: str, category: str, delta: int, year_no: int) -> None:
    """그 연차·비목 예산 집행액 가감. 예산 행이 없으면 생성."""
    b = _budget_row(db, project_id, category, year_no, lock=True)
    b.spent = max(0, (b.spent or 0) + delta)


def _month_year(db: Session, project_id: str, month: str) -> int:
    """인건비 달(YYYY-MM)이 속한 연차 — 그 달 1일 기준."""
    return year_of(db, project_id, date(int(month[:4]), int(month[5:7]), 1))


# 결재 승인·반려·회수는 전자결재 문서 상태를 따른다 — app/sync.py 가 결재 이벤트를 받아 반영한다.
# (예전 /expenses/{id}/decide 는 결재 화면이 직접 부르고 실패를 삼켜 상태가 어긋났다)


@router.post("/expenses/{eid}/pay", response_model=schemas.ExpenseOut)
def pay_expense(eid: str, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    if not _fin_admin(user):
        raise HTTPException(403, "지급 권한이 없습니다")
    e = db.get(Expense, eid)
    if not e:
        raise HTTPException(404, "청구 없음")
    if e.status != "승인":
        raise HTTPException(409, "승인된 청구만 지급할 수 있습니다")
    e.status = "지급"
    record(db, user, "집행 지급 처리", e.title, f"{e.category} {e.amount:,}원")
    notify(db, recipients=[e.by_id], kind="expense", title="연구비 지급 완료",
           body=f"'{e.title}' {e.amount:,}원을 지급 처리했습니다", link="/expenses", actor=user, ref_id=e.id)
    db.commit(); db.refresh(e)
    return e


# ── 인건비(월별) ──
@router.get("/payslips", response_model=list[schemas.PayslipOut])
def list_payslips(month: str | None = None, year: str | None = None, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    q = select(Payslip)
    if month:
        q = q.where(Payslip.month == month)
    elif year:
        q = q.where(Payslip.month.like(f"{year}-%"))
    rows = list(db.scalars(q))
    if not _fin_admin(user):
        rows = [p for p in rows if p.uid == user.id]
    return rows


@router.get("/participations", response_model=list[schemas.ParticipationIn])
def list_parts(month: str, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    return _own_parts(user, select(Participation).where(Participation.month == month), db)


def _own_parts(user: CurrentUser, q, db: Session) -> list:
    """참여율은 단가와 곱하면 곧 남의 인건비 — 관리 권한이 없으면 본인 것만."""
    if not _fin_admin(user):
        q = q.where(Participation.uid == user.id)
    return list(db.scalars(q))


@router.post("/payroll/matrix")
def save_matrix(body: schemas.MatrixSaveIn, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    """월별 참여율 매트릭스 저장 → 인건비 자동 산정. 행 합계 100% 초과 차단."""
    if not _fin_admin(user):
        raise HTTPException(403, "인건비 관리 권한이 없습니다")
    for r in body.rows:
        if sum(r.ratios.values()) > 100:
            raise HTTPException(400, f"참여율 합계 100% 초과: {r.uid}")
    for pid in {pid for r in body.rows for pid in r.ratios}:
        _guard_open(db, pid, _month_year(db, pid, body.month), f"{body.month} 참여율을 바꿀")
    rates = _grade_rates(db)                     # 등급단가 출처: 설정
    rates = {**rates, **(body.grade_rates or {})}  # 호출 측 오버라이드 허용
    db.execute(delete(Participation).where(Participation.month == body.month))
    db.execute(delete(Payslip).where(Payslip.month == body.month, Payslip.status == "예정"))
    for r in body.rows:
        for pid, rate_pct in r.ratios.items():
            if rate_pct <= 0:
                continue
            db.add(Participation(uid=r.uid, project_id=pid, rate_pct=rate_pct, month=body.month))
            amt = round(rates.get(r.grade, 0) * rate_pct / 100)
            db.add(Payslip(uid=r.uid, project_id=pid, month=body.month, amount=amt, status="예정"))
    db.commit()
    return {"detail": f"{body.month} 인건비 저장됨"}


@router.get("/participations/year", response_model=list[schemas.ParticipationIn])
def list_parts_year(year: str, project_id: str = "", user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    q = select(Participation).where(Participation.month.like(f"{year}-%"))
    if project_id:
        q = q.where(Participation.project_id == project_id)
    return _own_parts(user, q, db)


@router.get("/participations/all", response_model=list[schemas.ParticipationIn])
def list_parts_all(user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    return _own_parts(user, select(Participation), db)


@router.post("/participations/set")
def set_participation(body: schemas.ParticipationSetIn, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    """단건 참여율 upsert — 참여율·예정 인건비 갱신, 지급확정 명세 보호."""
    if not _fin_admin(user):
        raise HTTPException(403, "인건비 관리 권한이 없습니다")
    if body.rate_pct < 0 or body.rate_pct > 100:
        raise HTTPException(400, "참여율은 0~100%")
    _guard_open(db, body.project_id, _month_year(db, body.project_id, body.month), f"{body.month} 참여율을 바꿀")
    _check_total_rate(db, body.uid, body.project_id, body.month, body.rate_pct)
    p = db.scalar(select(Participation).where(Participation.uid == body.uid, Participation.project_id == body.project_id, Participation.month == body.month))
    if not p:
        db.add(Participation(uid=body.uid, project_id=body.project_id, rate_pct=body.rate_pct, month=body.month))
    else:
        p.rate_pct = body.rate_pct
    ps = db.scalar(select(Payslip).where(Payslip.uid == body.uid, Payslip.project_id == body.project_id, Payslip.month == body.month))
    if ps and ps.status == "지급":
        pass  # 지급확정 명세 보호
    elif ps:
        ps.amount = body.amount; ps.status = "예정"
    else:
        db.add(Payslip(uid=body.uid, project_id=body.project_id, month=body.month, amount=body.amount, status="예정"))
    db.commit()
    return {"detail": "ok"}


def _check_total_rate(db: Session, uid: str, project_id: str, month: str, rate_pct: float, who: str = "") -> None:
    """한 학생의 같은 달 과제 합계 참여율은 100% 를 넘을 수 없다."""
    if rate_pct <= 0:
        return
    other = sum(p.rate_pct for p in db.scalars(select(Participation).where(
        Participation.uid == uid, Participation.month == month, Participation.project_id != project_id)))
    if other + rate_pct > 100:
        raise HTTPException(400, f"{who or uid} {month} 참여율 합계 {other + rate_pct:g}%가 100%를 넘습니다(다른 과제 {other:g}%)")


@router.post("/payroll/year-matrix")
def save_year_matrix(body: schemas.YearMatrixSaveIn, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    """연 단위 · 학생별 월 단위 참여율 저장(과제별) → 월별 인건비 자동 산정.

    보낸 학생·보낸 달만 바꾼다. 화면 목록에 없는 학생(비활성 등)이나 보내지 않은 달(잠긴 달)의
    참여율은 그대로 둔다 — 통째로 지우고 다시 쓰면 그 학생의 참여율이 사라지고, 다음 지급확정이
    이미 지급된 명세까지 지운다.
    """
    if not _fin_admin(user):
        raise HTTPException(403, "인건비 관리 권한이 없습니다")
    for r in body.rows:
        for mm, rate_pct in r.monthly.items():
            if rate_pct < 0 or rate_pct > 100:
                raise HTTPException(400, f"참여율은 0~100% ({r.name or r.uid}, {mm}월={rate_pct})")
    rates = _grade_rates(db)       # 단가는 서버 설정만 따른다(화면 폴백 값이 서버 단가를 덮지 않도록)
    # 마감한 연차의 달은 건드리지 않는다(정산 뒤 예정 명세가 다시 생기지 않게) — 나머지 달만 저장하고 알려 준다
    closed_mm = {mm for mm in {m for r in body.rows for m in r.monthly}
                 if is_closed(db, body.project_id, _month_year(db, body.project_id, f"{body.year}-{int(mm):02d}"))}
    for r in body.rows:
        for mm in closed_mm:
            r.monthly.pop(mm, None)
    for r in body.rows:
        months = [f"{body.year}-{int(mm):02d}" for mm in r.monthly]
        if not months:
            continue
        db.execute(delete(Participation).where(Participation.project_id == body.project_id,
                                               Participation.uid == r.uid, Participation.month.in_(months)))
        db.execute(delete(Payslip).where(Payslip.project_id == body.project_id, Payslip.uid == r.uid,
                                         Payslip.month.in_(months), Payslip.status == "예정"))
    db.flush()
    for r in body.rows:
        for mm, rate_pct in r.monthly.items():
            if rate_pct <= 0:
                continue
            month_str = f"{body.year}-{int(mm):02d}"
            _check_total_rate(db, r.uid, body.project_id, month_str, rate_pct, r.name)
            db.add(Participation(uid=r.uid, project_id=body.project_id, rate_pct=rate_pct, month=month_str))
            grade_mm = r.grades.get(mm, r.grade)   # 월별 등급(진급 반영), 없으면 기본 등급
            amt = round(rates.get(grade_mm, 0) * rate_pct / 100)
            paid = db.scalar(select(Payslip).where(Payslip.uid == r.uid, Payslip.project_id == body.project_id,
                                                  Payslip.month == month_str, Payslip.status == "지급"))
            if paid and paid.amount == amt:
                continue       # 이미 같은 금액으로 지급된 달은 '예정'을 다시 만들지 않는다(저장할 때마다 미확정이 생기던 문제)
            db.add(Payslip(uid=r.uid, project_id=body.project_id, month=month_str, amount=amt, status="예정"))
    record(db, user, "참여율 저장", body.project_id, f"{body.year}년 {len(body.rows)}명")
    db.commit()
    skipped = f" (마감 연차 {', '.join(sorted(f'{int(m)}월' for m in closed_mm))}은 그대로 둠)" if closed_mm else ""
    return {"detail": f"{body.year}년 {len(body.rows)}명 참여율 저장됨{skipped}"}


@router.get("/payroll/rates")
def payroll_rates(_: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    """학력등급별 기준단가(설정값)."""
    return _grade_rates(db)


@router.post("/payroll/confirm")
def confirm_month(month: str, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    """월 인건비 확정 — 최신 예정 명세 채택, 예산은 과제별 delta 반영."""
    if not _fin_admin(user):
        raise HTTPException(403, "권한 없음")
    slips = list(db.scalars(select(Payslip).where(Payslip.month == month)))
    # 그 달이 마감 연차인 과제는 건너뛴다 — 한 과제의 마감 때문에 연구실 전체 확정이 막히지 않게
    closed_p = {pid for pid in {s.project_id for s in slips} if is_closed(db, pid, _month_year(db, pid, month))}
    slips = [s for s in slips if s.project_id not in closed_p]
    part_keys = {(p.uid, p.project_id) for p in db.scalars(select(Participation).where(Participation.month == month))}
    # 과제별 기존 확정 합
    prev_by_proj: dict[str, int] = {}
    for s in slips:
        if s.status == "지급":
            prev_by_proj[s.project_id] = prev_by_proj.get(s.project_id, 0) + (s.amount or 0)
    # (구성원, 과제)별 그룹핑
    groups: dict[tuple, list] = {}
    for s in slips:
        groups.setdefault((s.uid, s.project_id), []).append(s)
    new_by_proj: dict[str, int] = {}
    over: list[str] = []
    confirmed_uids: set[str] = set()
    confirmed = 0
    for (uid, pid), arr in groups.items():
        pend = [s for s in arr if s.status == "예정"]
        paid = [s for s in arr if s.status == "지급"]
        if pend:                                  # 최신 예정 → 확정 채택, 나머지 제거
            keep = pend[-1]
            keep.status = "지급"
            for s in arr:
                if s is not keep:
                    db.delete(s)
            new_by_proj[pid] = new_by_proj.get(pid, 0) + (keep.amount or 0)
            confirmed += 1
            confirmed_uids.add(uid)   # 이번에 새로 확정된 학생에게만 알린다
        elif paid and (uid, pid) in part_keys:    # 예정 없음+참여율 유지 → 기존 확정 1건만 유지
            keep = paid[0]
            for s in paid[1:]:
                db.delete(s)
            new_by_proj[pid] = new_by_proj.get(pid, 0) + (keep.amount or 0)
        else:                                     # 참여율 삭제된 확정 → 제거
            for s in arr:
                db.delete(s)
    # 예산(학생인건비) 과제별 delta 반영
    for pid in set(list(prev_by_proj.keys()) + list(new_by_proj.keys())):
        delta = new_by_proj.get(pid, 0) - prev_by_proj.get(pid, 0)
        if delta:
            yr = _month_year(db, pid, month)
            _apply_budget_spend(db, pid, STUDENT_PAYROLL_CAT, delta, yr)
            b = _budget_row(db, pid, STUDENT_PAYROLL_CAT, yr)
            if delta > 0 and (b.allocated or b.carry_in or b.carry_out) and _available(b) < 0:
                over.append(f"{pid}: {yr}차 학생인건비 {-_available(b):,}원 초과")   # 지급은 막지 않되 알린다
    record(db, user, "인건비 지급확정", month, f"{confirmed}건")
    notify(db, recipients=list(confirmed_uids), kind="payroll", title="학생인건비 지급확정",
           body=f"{month} 학생인건비가 지급확정되었습니다", link="/payroll", actor=user, ref_id=month)
    db.commit()
    extra = (f" · 마감 연차라 건너뛴 과제 {len(closed_p)}개" if closed_p else "") + (f" · ⚠ 예산 초과: {'; '.join(over)}" if over else "")
    return {"detail": f"{month} {confirmed}건 지급확정(재계산){extra}"}


@router.post("/payroll/unconfirm")
def unconfirm_month(month: str, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    """지급확정 취소 — 그 달의 '지급' 명세를 '예정'으로 되돌리고 학생인건비 집행액을 복원한다.

    잘못 확정했을 때 참여율을 0으로 저장하는 우회 대신 쓴다. 교수·행정만.
    """
    if user.role not in ("prof", "staff"):
        raise HTTPException(403, "지급확정 취소는 지도교수·행정만 할 수 있습니다")
    by_proj: dict[str, int] = {}
    n = 0
    skipped: set[str] = set()
    for sl in db.scalars(select(Payslip).where(Payslip.month == month, Payslip.status == "지급")):
        if is_closed(db, sl.project_id, _month_year(db, sl.project_id, month)):
            skipped.add(sl.project_id)   # 마감 연차의 지급 기록은 그대로 둔다
            continue
        # 같은 (학생, 과제, 달)에 새 '예정'이 이미 있으면 확정분은 지우고, 없으면 예정으로 돌린다
        pend = db.scalar(select(Payslip).where(Payslip.uid == sl.uid, Payslip.project_id == sl.project_id,
                                              Payslip.month == month, Payslip.status == "예정"))
        by_proj[sl.project_id] = by_proj.get(sl.project_id, 0) + (sl.amount or 0)
        if pend:
            db.delete(sl)
        else:
            sl.status = "예정"
        n += 1
    for pid, amt in by_proj.items():
        _apply_budget_spend(db, pid, STUDENT_PAYROLL_CAT, -amt, _month_year(db, pid, month))
    record(db, user, "인건비 지급확정 취소", month, f"{n}건")
    db.commit()
    extra = f" · 마감 연차라 그대로 둔 과제 {len(skipped)}개" if skipped else ""
    return {"detail": f"{month} 지급확정 {n}건을 취소했습니다{extra}"}
