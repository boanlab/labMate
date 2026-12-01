"""members-service 엔트리포인트."""
from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from labmate_common.friction import install as install_friction, make_friction_router

from labmate_common.db import Base, engine, wait_for_db
from labmate_common.migrate import rename_columns, add_columns

from . import models  # noqa: F401  (모델 등록)
from labmate_common.audit import make_audit_router
from labmate_common.tenancy import OrgMiddleware
from labmate_common.dataadmin import make_data_admin_router
from .models import UserPref  # noqa: F401 — create_all 대상 등록
from .routers import router
from .oauth import router as oauth_router
from labmate_common.events import OutboxEvent, run_relay, start_background  # noqa: F401 — create_all 대상


@asynccontextmanager
async def lifespan(app: FastAPI):
    # 개발 편의: 테이블 자동 생성(운영은 Alembic)
    wait_for_db()                          # 첫 기동 때 postgres init 이 끝날 때까지
    Base.metadata.create_all(bind=engine)
    add_columns(engine, [
        ("users", "infra_manager", "BOOLEAN DEFAULT FALSE"),   # 인프라 관리 위임
        ("users", "master_start", "DATE"),                     # 석사과정 입학일
        ("users", "phd_start", "DATE"),                        # 박사과정 입학일
        ("users", "token_version", "INTEGER DEFAULT 0"),       # 비밀번호 변경 시 기존 세션 무효화
    ])
    rename_columns(engine, [
        ("users", "student_no", "researcher_no"),
        ("users", "account", "bank_account"),
        ("users", "joined", "join_date"),
        ("users", "rank", "position"),
    ])
    from .seed import ensure_admin                     # 첫 배포 자동 관리자 시드(.env)
    ensure_admin()
    tasks = start_background(run_relay())      # 구성원 이벤트 outbox → Redis Stream
    yield
    for t in tasks:
        t.cancel()


app = FastAPI(title="LabMate Members Service", version="0.1.0", lifespan=lifespan)
install_friction(app, "members")    # 거절·입력 오류 집계(감사로그 > 막힌 요청)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.add_middleware(OrgMiddleware)


@app.get("/health")
def health():
    return {"status": "ok", "service": "members"}


app.include_router(router)
app.include_router(oauth_router)
def _after_restore(db):
    """복구로 users 행이 옛 값이 되면 끊었던 세션(토큰 버전)이 되살아날 수 있다 — 전원 다시 로그인하게 한다.

    백업 이후 올라간 버전보다 확실히 크도록 넉넉히 더한다(백업 뒤 한 사람이 1000번 넘게 비밀번호를
    바꾸지 않는 한 안전)."""
    from sqlalchemy import update as _update
    db.execute(_update(models.User).values(token_version=models.User.token_version + 1000))


app.include_router(make_data_admin_router("members", after_import=_after_restore))
app.include_router(make_audit_router("members"))
app.include_router(make_friction_router())
