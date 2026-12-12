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
    _migrate_daily_runs(engine)            # 업무일지: 날마다 복사하던 줄 → 끝낼 때까지 이어지는 한 줄(한 번만)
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


def _migrate_daily_runs(eng) -> None:
    """업무일지를 '하루 한 줄 + 남은 일 복사'에서 '끝낼 때까지 이어지는 한 줄'로 바꾼다.

    done_date 컬럼이 없을 때(= 아직 옮기지 않았을 때) 한 번만 돈다. 같은 사람·같은 제목의 줄을
    날짜순으로 이어 붙여, 완료한 날에서 끊는다 — 그 사이 날마다 복사해 둔 줄은 하나로 합치고
    나머지는 소프트 삭제한다(되살릴 수 있게). 끝내지 않은 채 일주일 넘게 손대지 않은 일은
    마지막으로 적은 날에서 닫아 둔다 — 예전 화면에서도 그날 뒤로는 보이지 않던 일이 갑자기
    오늘 목록에 쏟아지지 않도록.
    """
    from datetime import date as _d, datetime as _dt, timedelta as _td, timezone as _tz
    with eng.begin() as conn:
        has = conn.execute(text("SELECT 1 FROM information_schema.columns WHERE table_name='daily_logs' AND column_name='done_date'")).first()
        if has:
            return
        conn.execute(text("ALTER TABLE daily_logs ADD COLUMN done_date DATE"))
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_daily_logs_done_date ON daily_logs (done_date)"))
        rows = conn.execute(text(
            "SELECT id, uid, date, title, done, note, project_id FROM daily_logs "
            "WHERE deleted_at IS NULL ORDER BY uid, btrim(title), date, created_at")).mappings().all()
        today = _dt.now(_tz(_td(hours=9))).date()
        stale = today - _td(days=7)
        now = _dt.now(_tz.utc)
        runs: dict[tuple, dict] = {}
        drop: list[str] = []
        keep: dict[str, dict] = {}                     # id → 바꿀 값

        def close(key):
            r = runs.pop(key, None)
            if r and not r["done"]:
                # 끝내지 않은 일 — 최근에 적었으면 계속 따라오고, 오래 손 놓은 것은 마지막 날에서 닫는다
                keep[r["id"]]["done_date"] = None if r["last"] >= stale else r["last"]

        for row in rows:
            key = (row["uid"], (row["title"] or "").strip())
            r = runs.get(key)
            if r is None:
                r = runs[key] = {"id": row["id"], "last": row["date"], "done": False}
                keep[row["id"]] = {"done": False, "done_date": None, "note": row["note"] or "", "project_id": row["project_id"] or ""}
            else:
                drop.append(row["id"])
                k = keep[r["id"]]
                r["last"] = row["date"]
                if row["note"]:
                    k["note"] = row["note"]            # 가장 나중에 적은 결과를 남긴다
                if not k["project_id"] and row["project_id"]:
                    k["project_id"] = row["project_id"]
            if row["done"]:
                r["done"] = True
                keep[r["id"]].update(done=True, done_date=row["date"])
                runs.pop(key)                          # 끝낸 날에서 끊는다 — 같은 제목이 또 나오면 새 일
        for key in list(runs):
            close(key)
        for rid, v in keep.items():
            conn.execute(text("UPDATE daily_logs SET done=:done, done_date=:dd, note=:note, project_id=:pid WHERE id=:id"),
                         {"done": v["done"], "dd": v["done_date"], "note": v["note"], "pid": v["project_id"], "id": rid})
        for rid in drop:
            conn.execute(text("UPDATE daily_logs SET deleted_at=:t WHERE id=:id"), {"t": now, "id": rid})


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
