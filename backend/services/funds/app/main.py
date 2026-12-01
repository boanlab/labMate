from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from labmate_common.friction import install as install_friction

from sqlalchemy import text

from labmate_common.db import Base, engine, wait_for_db
from labmate_common.migrate import add_columns, rename_columns

from . import models  # noqa: F401
from labmate_common.notifications import Notification, make_notifications_router  # noqa: F401
from labmate_common.configstore import make_config_router

from .masters import DEFAULTS
from labmate_common.audit import make_audit_router
from labmate_common.tenancy import OrgMiddleware
from labmate_common.dataadmin import make_data_admin_router
from .routers import router
from labmate_common.events import APPROVAL_STREAM, PROJECT_STREAM, run_consumer, start_background


@asynccontextmanager
async def lifespan(app: FastAPI):
    wait_for_db()                          # 첫 기동 때 postgres init 이 끝날 때까지
    Base.metadata.create_all(bind=engine)
    rename_columns(engine, [
        ("budgets", "cat", "category"),
        ("budgets", "alloc", "allocated"),
        ("budget_logs", "cat", "category"),
        ("expenses", "cat", "category"),
        ("expenses", "use", "subcategory"),
        ("expenses", "ev_checked", "evidence_checked"),
        ("participations", "ratio", "rate_pct"),
    ])
    # 참여율 소수 허용: rate_pct double
    with engine.begin() as conn:
        conn.execute(text("ALTER TABLE participations ALTER COLUMN rate_pct TYPE double precision"))
    add_columns(engine, [
        ("expenses", "approval_id", "VARCHAR(32) DEFAULT ''"),   # 연결 결재 문서
        ("expenses", "approval_seq", "INTEGER DEFAULT 0"),       # 마지막 반영 이벤트 순번
        # 연차별 예산(0 = 연차 미지정 — 과제 기간 이벤트가 오면 periods.on_project 가 자리 잡아 준다)
        ("budgets", "year_no", "INTEGER DEFAULT 0"),
        ("budgets", "carry_in", "INTEGER DEFAULT 0"),
        ("budgets", "carry_out", "INTEGER DEFAULT 0"),
        ("budget_logs", "year_no", "INTEGER DEFAULT 0"),
        ("expenses", "year_no", "INTEGER DEFAULT 0"),
        ("expenses", "source_ref", "VARCHAR(60) DEFAULT ''"),   # 품의에서 만든 집행 초안
    ])
    from .sync import on_approval
    from .periods import on_project
    tasks = start_background(run_consumer(APPROVAL_STREAM, "funds", on_approval),   # 전자결재 → 연구비 집행
                             run_consumer(PROJECT_STREAM, "funds-periods", on_project))   # 과제 기간 → 연차 구간
    yield
    for t in tasks:
        t.cancel()


app = FastAPI(title="LabMate Funds Service", version="0.1.0", lifespan=lifespan)
install_friction(app, "funds")    # 거절·입력 오류 집계(감사로그 > 막힌 요청)
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_credentials=False, allow_methods=["*"], allow_headers=["*"])
app.add_middleware(OrgMiddleware)


@app.get("/health")
def health():
    return {"status": "ok", "service": "funds"}


app.include_router(router)
from .derived import derive as _derive   # noqa: E402
app.include_router(make_notifications_router(_derive))   # 마감 해제·결재 보류·지급확정 알림 + 품의 집행 초안
app.include_router(make_data_admin_router("funds"))
app.include_router(make_audit_router("funds"))
app.include_router(make_config_router(DEFAULTS))
