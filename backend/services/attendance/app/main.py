from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from labmate_common.friction import install as install_friction

from labmate_common.db import Base, engine, wait_for_db
from labmate_common.migrate import add_columns, rename_columns

from . import models  # noqa: F401
from labmate_common.configstore import make_config_router

from .masters import DEFAULTS
from labmate_common.audit import make_audit_router
from labmate_common.tenancy import OrgMiddleware
from labmate_common.dataadmin import make_data_admin_router
from labmate_common.notifications import Notification, make_notifications_router  # noqa: F401
from labmate_common.push import PushSubscription, make_push_router, on_user_event  # noqa: F401
from .routers import router
from labmate_common.events import APPROVAL_STREAM, USER_STREAM, run_consumer, start_background


@asynccontextmanager
async def lifespan(app: FastAPI):
    wait_for_db()                          # 첫 기동 때 postgres init 이 끝날 때까지
    Base.metadata.create_all(bind=engine)
    rename_columns(engine, [
        ("att_correction_reqs", "status_req", "requested_status"),
        ("att_correction_reqs", "state", "status"),
        ("leaves", "start", "start_date"),
        ("leaves", "end", "end_date"),
    ])
    add_columns(engine, [
        ("attendance", "work_min", "INTEGER DEFAULT 0"),
        ("attendance", "session_start", "VARCHAR(5) DEFAULT ''"),
        ("leaves", "approval_id", "VARCHAR(32) DEFAULT ''"),     # 연결 결재 문서
        ("leaves", "approval_seq", "INTEGER DEFAULT 0"),         # 마지막 반영 이벤트 순번
    ])
    from .sync import on_approval
    tasks = start_background(run_consumer(APPROVAL_STREAM, "attendance", on_approval),   # 전자결재 → 휴가
                             run_consumer(USER_STREAM, "attendance-push", on_user_event))  # 퇴실자 푸시 구독 정리
    yield
    for t in tasks:
        t.cancel()


app = FastAPI(title="LabMate Attendance Service", version="0.1.0", lifespan=lifespan)
install_friction(app, "attendance")    # 거절·입력 오류 집계(감사로그 > 막힌 요청)
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_credentials=False, allow_methods=["*"], allow_headers=["*"])
app.add_middleware(OrgMiddleware)


@app.get("/health")
def health():
    return {"status": "ok", "service": "attendance"}


app.include_router(router)
from .derived import derive as _derive   # noqa: E402
app.include_router(make_notifications_router(_derive))
app.include_router(make_push_router())
app.include_router(make_data_admin_router("attendance"))
app.include_router(make_audit_router("attendance"))
app.include_router(make_config_router(DEFAULTS))
