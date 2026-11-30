from __future__ import annotations

from datetime import date, datetime

from pydantic import BaseModel, Field
from labmate_common.uploads import SafeFiles  # 첨부는 /uploads/… 만, 링크는 http(s)·앱 경로만


class BudgetSetIn(BaseModel):
    project_id: str
    category: str
    allocated: int = Field(default=0, ge=0)
    year_no: int | None = None       # 비우면 지금 연차
    reason: str = ""


class ParticipationSetIn(BaseModel):
    uid: str
    project_id: str
    month: str            # YYYY-MM
    rate_pct: float = 0
    amount: int = 0


class BudgetIn(BaseModel):
    project_id: str
    category: str
    allocated: int = Field(default=0, ge=0)
    spent: int = 0
    reason: str = ""        # 편성액 변경 사유(수정 시)


class BudgetOut(BaseModel):
    id: str
    project_id: str
    category: str
    year_no: int = 0
    allocated: int
    carry_in: int = 0
    carry_out: int = 0
    spent: int
    model_config = {"from_attributes": True}


class BudgetLogOut(BaseModel):
    id: str
    budget_id: str
    project_id: str
    category: str
    year_no: int = 0
    before: int
    after: int
    reason: str
    by_id: str
    model_config = {"from_attributes": True}


class ExpenseIn(BaseModel):
    project_id: str
    category: str
    subcategory: str = ""
    title: str
    claim_date: date | None = None
    amount: int = Field(default=0, ge=0)   # 음수 집행은 삭제 때 집행액을 부풀린다
    evidence: str = ""
    evidence_checked: list[str] = Field(default_factory=list)
    body: str = ""
    files: SafeFiles = Field(default_factory=list)


class ExpenseOut(ExpenseIn):
    id: str
    by_id: str
    status: str
    year_no: int = 0                 # 집행일이 속한 연차
    approval_id: str = ""            # 연결된 전자결재 문서
    source_ref: str = ""             # request:<품의 id> — 품의에서 만든 초안
    model_config = {"from_attributes": True}


class ParticipationIn(BaseModel):
    uid: str
    project_id: str
    rate_pct: float
    month: str


class PayslipOut(BaseModel):
    id: str
    uid: str
    project_id: str
    month: str
    amount: int
    status: str
    model_config = {"from_attributes": True}


class MatrixRow(BaseModel):
    uid: str
    grade: str = ""
    ratios: dict[str, float] = Field(default_factory=dict)  # project_id -> rate_pct


class MatrixSaveIn(BaseModel):
    month: str
    rows: list[MatrixRow]
    grade_rates: dict[str, int] = Field(default_factory=dict)  # grade -> 월단가


class YearMatrixRow(BaseModel):
    uid: str
    name: str = ""                                           # 오류 메시지 표시용
    grade: str = ""
    monthly: dict[str, float] = Field(default_factory=dict)  # "01".."12" -> rate_pct
    grades: dict[str, str] = Field(default_factory=dict)     # "01".."12" -> 등급(진급 반영), 없으면 grade


class YearMatrixSaveIn(BaseModel):
    year: str
    project_id: str
    rows: list[YearMatrixRow]
    grade_rates: dict[str, int] = Field(default_factory=dict)   # 더는 쓰지 않음(단가는 서버 설정) — 구버전 화면 호환


class PeriodOut(BaseModel):
    year_no: int
    start: date
    end: date
    current: bool = False
    closed: bool = False
    closed_by: str = ""
    closed_at: datetime | None = None
    closed_reason: str = ""
    model_config = {"from_attributes": True}


class CarryoverIn(BaseModel):
    """연차 이월 — from_year 의 잔액에서 amount 를 다음 연차로. 음수면 이월 취소(되돌리기)."""
    project_id: str
    category: str
    from_year: int
    amount: int
    reason: str = ""


class YearCloseIn(BaseModel):
    project_id: str
    year_no: int
    reason: str = ""


class SettlementRow(BaseModel):
    category: str
    allocated: int = 0
    carry_in: int = 0
    carry_out: int = 0
    spent: int = 0
    balance: int = 0


class SettlementOut(BaseModel):
    project_id: str
    year_no: int
    start: date | None = None
    end: date | None = None
    closed: bool = False
    closed_at: datetime | None = None
    rows: list[SettlementRow] = []
    expenses: list[dict] = []
    payroll: list[dict] = []
    pending: int = 0                 # 결재 중(작성중·상신) 집행 건수 — 남아 있으면 마감할 수 없다
    pending_payroll: list[str] = []  # 지급확정하지 않은 인건비가 남은 달(마감 전 확인용 — 막지는 않는다)
