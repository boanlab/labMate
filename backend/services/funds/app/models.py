"""연구비 도메인 — 예산·연구비집행·인건비(월별)."""
from __future__ import annotations

import uuid
from datetime import date, datetime

from sqlalchemy import JSON, Date, DateTime, Float, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from labmate_common.db import Base
from labmate_common.tenancy import OrgScoped, SoftDelete


def _uuid() -> str:
    return uuid.uuid4().hex


class Budget(OrgScoped, SoftDelete, Base):
    """과제 · 비목 · 연차별 예산. 잔액 = 편성 + 이월받음 − 이월보냄 − 집행."""
    __tablename__ = "budgets"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    project_id: Mapped[str] = mapped_column(String(32), index=True)
    category: Mapped[str] = mapped_column(String(40))           # 비목
    year_no: Mapped[int] = mapped_column(Integer, default=0, index=True)   # 협약 연차(1,2,…) · 0 = 연차 미지정(예전 데이터)
    allocated: Mapped[int] = mapped_column(Integer, default=0)  # 편성액
    carry_in: Mapped[int] = mapped_column(Integer, default=0)   # 전 연차에서 이월받은 금액
    carry_out: Mapped[int] = mapped_column(Integer, default=0)  # 다음 연차로 이월한 금액
    spent: Mapped[int] = mapped_column(Integer, default=0)  # 집행액


class GrantSync(OrgScoped, Base):
    """과제별 마지막으로 반영한 기간 이벤트 순번 — 재시도로 늦게 온 옛 기간이 새 기간을 덮지 않게."""
    __tablename__ = "grant_sync"
    project_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    seq: Mapped[int] = mapped_column(Integer, default=0)


class GrantPeriod(OrgScoped, Base):
    """연구과제 연차 구간 — projects 이벤트로 채운다(periods.py)."""
    __tablename__ = "grant_periods"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    project_id: Mapped[str] = mapped_column(String(32), index=True)
    year_no: Mapped[int] = mapped_column(Integer)
    start: Mapped[date] = mapped_column(Date)
    end: Mapped[date] = mapped_column(Date)


class YearClose(OrgScoped, Base):
    """연차 마감 — 마감한 연차는 편성·집행·이월·인건비 확정을 막는다(지도교수만 풀 수 있다).

    연차 번호는 순번이라 과제 기간이 바뀌면 밀린다. 그래서 마감할 때의 구간(시작·종료)도 적어 두고,
    기간이 바뀌면 같은 구간을 가진 새 연차로 옮긴다(구간이 달라지면 마감이 풀린다 — periods.py)."""
    __tablename__ = "year_closes"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    project_id: Mapped[str] = mapped_column(String(32), index=True)
    year_no: Mapped[int] = mapped_column(Integer)
    start: Mapped[date] = mapped_column(Date)
    end: Mapped[date] = mapped_column(Date)
    by_id: Mapped[str] = mapped_column(String(32), default="")     # 빈 값 = 과제 종료로 자동 마감
    reason: Mapped[str] = mapped_column(String(200), default="")
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Expense(OrgScoped, SoftDelete, Base):
    __tablename__ = "expenses"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    project_id: Mapped[str] = mapped_column(String(32), index=True)
    category: Mapped[str] = mapped_column(String(40))            # 비목
    subcategory: Mapped[str] = mapped_column(String(80), default="")  # 세목
    title: Mapped[str] = mapped_column(String(200))
    claim_date: Mapped[date | None] = mapped_column(Date, nullable=True)   # 청구일자
    amount: Mapped[int] = mapped_column(Integer, default=0)
    by_id: Mapped[str] = mapped_column(String(32), index=True)  # 청구자
    evidence: Mapped[str] = mapped_column(String(60), default="")
    evidence_checked: Mapped[list] = mapped_column(JSON, default=list)
    status: Mapped[str] = mapped_column(String(20), default="작성중")  # 작성중/상신/승인/지급/반려
    body: Mapped[str] = mapped_column(Text, default="")
    files: Mapped[list] = mapped_column(JSON, default=list)   # 증빙 첨부 [{name,url}]
    year_no: Mapped[int] = mapped_column(Integer, default=0)   # 집행일이 속한 연차(예산 차감 대상)
    # 연결된 전자결재 문서와 마지막으로 반영한 이벤트 순번(app/sync.py) — 늦게 온 옛 이벤트를 버린다
    approval_id: Mapped[str] = mapped_column(String(32), default="")
    approval_seq: Mapped[int] = mapped_column(Integer, default=0)
    source_ref: Mapped[str] = mapped_column(String(60), default="")   # request:<품의 문서 id> — 승인된 품의에서 만든 초안
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class BudgetLog(OrgScoped, SoftDelete, Base):
    """예산 편성 변경 이력."""
    __tablename__ = "budget_logs"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    budget_id: Mapped[str] = mapped_column(String(32), index=True)
    project_id: Mapped[str] = mapped_column(String(32))
    category: Mapped[str] = mapped_column(String(40))
    year_no: Mapped[int] = mapped_column(Integer, default=0)
    before: Mapped[int] = mapped_column(Integer, default=0)
    after: Mapped[int] = mapped_column(Integer, default=0)
    reason: Mapped[str] = mapped_column(String(200), default="")
    by_id: Mapped[str] = mapped_column(String(32))
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Participation(OrgScoped, SoftDelete, Base):
    __tablename__ = "participations"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    uid: Mapped[str] = mapped_column(String(32), index=True)
    project_id: Mapped[str] = mapped_column(String(32))
    rate_pct: Mapped[float] = mapped_column(Float, default=0)   # 참여율(%) — 소수 허용
    month: Mapped[str] = mapped_column(String(7), index=True)   # YYYY-MM


class Payslip(OrgScoped, SoftDelete, Base):
    __tablename__ = "payslips"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    uid: Mapped[str] = mapped_column(String(32), index=True)
    project_id: Mapped[str] = mapped_column(String(32))
    month: Mapped[str] = mapped_column(String(7), index=True)
    amount: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(10), default="예정")  # 예정/지급
