from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from labmate_common.friction import install as install_friction
from sqlalchemy import text

from labmate_common.db import Base, engine, wait_for_db
from labmate_common.migrate import rename_columns

from . import models  # noqa: F401
from labmate_common.configstore import make_config_router

from .masters import DEFAULTS
from labmate_common.audit import make_audit_router
from labmate_common.tenancy import OrgMiddleware
from labmate_common.dataadmin import make_data_admin_router
from labmate_common.notifications import Notification, make_notifications_router  # noqa: F401
from labmate_common.push import PushSubscription, make_push_router, on_user_event  # noqa: F401
from .routers import router
from labmate_common.events import USER_STREAM, OutboxEvent, run_consumer, run_relay, start_background  # noqa: F401 — create_all 대상


@asynccontextmanager
async def lifespan(app: FastAPI):
    wait_for_db()                          # 첫 기동 때 postgres init 이 끝날 때까지
    Base.metadata.create_all(bind=engine)
    # 멱등 컬럼 보강
    with engine.begin() as conn:
        conn.execute(text("ALTER TABLE tasks ADD COLUMN IF NOT EXISTS by_id VARCHAR(32) DEFAULT ''"))
        conn.execute(text("ALTER TABLE tasks ADD COLUMN IF NOT EXISTS done_date DATE"))
        conn.execute(text("ALTER TABLE note_pages ADD COLUMN IF NOT EXISTS share_uids JSON DEFAULT '[]'::json"))
        conn.execute(text("ALTER TABLE archive_pages ADD COLUMN IF NOT EXISTS updated_by VARCHAR(32) DEFAULT ''"))
        conn.execute(text("ALTER TABLE note_pages ADD COLUMN IF NOT EXISTS updated_by VARCHAR(32) DEFAULT ''"))
        # 연구노트 확인(잠금) — 확인된 노트는 풀기 전까지 고칠 수 없다
        conn.execute(text("ALTER TABLE note_pages ADD COLUMN IF NOT EXISTS locked_by VARCHAR(32) DEFAULT ''"))
        conn.execute(text("ALTER TABLE note_pages ADD COLUMN IF NOT EXISTS locked_at TIMESTAMPTZ"))
        # 실적 확인 흐름 — 예전 실적은 관리 측이 넣은 것이라 확인된 것으로 둔다
        conn.execute(text("ALTER TABLE publications ADD COLUMN IF NOT EXISTS by_id VARCHAR(32) DEFAULT ''"))
        conn.execute(text("ALTER TABLE publications ADD COLUMN IF NOT EXISTS author_uids JSON DEFAULT '[]'::json"))
        conn.execute(text("ALTER TABLE publications ADD COLUMN IF NOT EXISTS funding_ids JSON DEFAULT '[]'::json"))
        conn.execute(text("ALTER TABLE publications ADD COLUMN IF NOT EXISTS confirmed BOOLEAN DEFAULT TRUE"))
        conn.execute(text("ALTER TABLE publications ADD COLUMN IF NOT EXISTS confirmed_by VARCHAR(32) DEFAULT ''"))
        conn.execute(text("UPDATE tasks SET status='진행 중' WHERE status='진행'"))   # 세부업무 상태를 프로젝트와 통일(진행→진행 중)
    rename_columns(engine, [
        ("publications", "sub", "index_type"),
    ])
    _migrate_goal_keys(engine)
    _snapshot_grants()
    from .departure import on_user_event as on_departure
    tasks = start_background(run_consumer(USER_STREAM, "projects-push", on_departure),    # 퇴실: 푸시·업무 담당 정리, 노트 보존
                             run_relay())                                                 # 연구과제 기간 → funds
    yield
    for t in tasks:
        t.cancel()


def _snapshot_grants() -> None:
    """기동 때 모든 연구과제 기간을 한 번 보낸다 — funds 가 연차 구간을 처음 갖추거나, 예전에 놓친 변경을 맞춘다.
    소비 측은 '지금 이 기간'으로 덮어쓰므로 여러 번 와도 결과가 같다."""
    from labmate_common.db import SessionLocal
    from sqlalchemy import select as _select
    from .models import Project
    from .routers import _emit_grant
    with SessionLocal() as db:
        for p in db.scalars(_select(Project).where(Project.kind == "grant").execution_options(skip_org=True)):
            _emit_grant(db, p)
        db.commit()


def _migrate_goal_keys(engine) -> None:
    """과제 목표 지표 키를 실적 분류 어휘로 통일(멱등) — SCI→국제논문지·KCI→국내논문지·국외특허→국제특허."""
    import json
    remap = {"SCI": "국제논문지", "KCI": "국내논문지", "국외특허": "국제특허"}
    with engine.begin() as conn:
        rows = conn.execute(text("SELECT id, goals FROM projects WHERE goals::text ~ 'SCI|KCI|국외특허'")).fetchall()
        for rid, goals in rows:
            if not goals:
                continue
            new: dict = {}
            for k, v in goals.items():
                nk = remap.get(k, k)
                new[nk] = (new.get(nk, 0) or 0) + (v or 0)   # 대상 키 이미 있으면 합산
            conn.execute(text("UPDATE projects SET goals = CAST(:g AS json) WHERE id = :id"),
                         {"g": json.dumps(new, ensure_ascii=False), "id": rid})


app = FastAPI(title="LabMate Projects Service", version="0.1.0", lifespan=lifespan)
install_friction(app, "projects")    # 거절·입력 오류 집계(감사로그 > 막힌 요청)
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_credentials=False, allow_methods=["*"], allow_headers=["*"])
app.add_middleware(OrgMiddleware)


@app.get("/health")
def health():
    return {"status": "ok", "service": "projects"}


app.include_router(router)
from .derived import derive as _derive   # noqa: E402
app.include_router(make_notifications_router(_derive))
app.include_router(make_push_router())
app.include_router(make_data_admin_router("projects"))
app.include_router(make_audit_router("projects"))
app.include_router(make_config_router(DEFAULTS))
