"""데이터 백업/복구 — 서비스별 DB(테이블 JSON) + 첨부파일.

관리자 화면이 6개 서비스의 export 를 ZIP 으로 묶고, 복구는 서비스별 import(전체 대체)
+ 첨부 복구(저장명 보존).
"""
from __future__ import annotations

import datetime
import os
from typing import Any

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status
from sqlalchemy import Date, DateTime, delete, select
from sqlalchemy.orm import Session

from .audit import record
from .config import settings
from .uploads import ALLOWED_EXT
from .db import Base, get_db
from .deps import CurrentUser, require_roles


def _ser(v: Any) -> Any:
    if isinstance(v, (datetime.date, datetime.datetime)):
        return v.isoformat()
    return v


def _coerce(table, row: dict) -> dict:
    """JSON 문자열 날짜를 컬럼 타입에 맞게 date/datetime 으로 복원."""
    out: dict = {}
    for col in table.columns:
        if col.name not in row:
            continue
        v = row[col.name]
        if isinstance(v, str) and v:
            if isinstance(col.type, DateTime):
                v = datetime.datetime.fromisoformat(v)
            elif isinstance(col.type, Date):
                v = datetime.date.fromisoformat(v)
        out[col.name] = v
    return out


def _resync_sequences(db: Session, tables) -> None:
    """자동 증가 기본키의 시퀀스를 복구된 최댓값으로 맞춘다(Postgres).

    복구는 id 값을 그대로 넣는데 시퀀스는 그대로라, 새 서버나 make reset 뒤 복구하면 다음 삽입이
    이미 있는 id 를 받아 기본키 충돌이 난다(로그인마다 쓰는 감사로그·이벤트 outbox 가 500).
    """
    if db.get_bind().dialect.name != "postgresql":
        return
    from sqlalchemy import text
    for t in tables:
        for c in t.primary_key.columns:
            if c.autoincrement is True or (c.autoincrement == "auto" and str(c.type).upper() in ("INTEGER", "BIGINT")):
                db.execute(text(
                    f"SELECT setval(pg_get_serial_sequence(:t, :c), COALESCE((SELECT MAX(\"{c.name}\") FROM \"{t.name}\"), 0) + 1, false)"
                ), {"t": t.name, "c": c.name})


def make_data_admin_router(service_name: str, after_import=None) -> APIRouter:
    """after_import(db): 복구 직후 같은 트랜잭션에서 돌릴 보정(예: members 는 세션 무효화)."""
    r = APIRouter(prefix="/admin/data", tags=["admin-data"])

    @r.get("/export")
    def export_data(_: CurrentUser = Depends(require_roles("admin")), db: Session = Depends(get_db)) -> dict:
        out: dict = {"service": service_name, "tables": {}}
        for t in Base.metadata.sorted_tables:
            rows = [dict(row._mapping) for row in db.execute(select(t))]
            out["tables"][t.name] = [{k: _ser(v) for k, v in row.items()} for row in rows]
        record(db, _, "데이터 내보내기", service_name, f"{sum(len(v) for v in out['tables'].values())}건")
        db.commit()
        return out

    @r.post("/import")
    def import_data(payload: dict, _: CurrentUser = Depends(require_roles("admin")), db: Session = Depends(get_db)) -> dict:
        tables = payload.get("tables")
        if not isinstance(tables, dict):
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "백업 형식이 올바르지 않습니다(tables 누락)")
        known = {t.name: t for t in Base.metadata.sorted_tables}
        unknown = [n for n in tables if n not in known]
        if unknown:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, f"알 수 없는 테이블: {unknown}")
        try:
            # FK 역순으로 비우고, 정순으로 채운다.
            for t in reversed(Base.metadata.sorted_tables):
                if t.name in tables:
                    db.execute(delete(t))
            for t in Base.metadata.sorted_tables:
                rows = tables.get(t.name)
                if rows:
                    db.execute(t.insert(), [_coerce(t, row) for row in rows])
            _resync_sequences(db, [t for t in Base.metadata.sorted_tables if t.name in tables])
            if "event_outbox" in tables:
                # 백업 시점의 미발송 이벤트를 복구 뒤 다시 내보내지 않는다(옛 상태가 지금을 덮지 않게)
                from sqlalchemy import text as _t
                db.execute(_t("UPDATE event_outbox SET sent = true"))
            if after_import:
                after_import(db)
            record(db, _, "데이터 복구", service_name, f"{sum(len(v) for v in tables.values())}건")
            db.commit()
        except Exception as e:  # noqa: BLE001
            db.rollback()
            raise HTTPException(status.HTTP_400_BAD_REQUEST, f"복구 실패: {e}")
        return {"detail": f"{service_name} 복구 완료", "restored": {n: len(v) for n, v in tables.items()}}

    @r.get("/files")
    def list_files(_: CurrentUser = Depends(require_roles("admin"))) -> dict:
        """이 서비스 첨부파일(uploads) 목록 — 완전 백업용."""
        d = settings.upload_dir
        names = [f for f in os.listdir(d) if os.path.isfile(os.path.join(d, f))] if os.path.isdir(d) else []
        return {"service": service_name, "files": names}

    @r.post("/files")
    async def restore_files(files: list[UploadFile] = File(default=[]), _: CurrentUser = Depends(require_roles("admin"))) -> dict:
        """첨부파일 복구 — 저장명 그대로 기록(DB url 참조 보존). 백업에 없는 기존 파일은 격리 폴더로 이동(보존)."""
        d = settings.upload_dir
        os.makedirs(d, exist_ok=True)
        incoming: set[str] = set()
        skipped: list[str] = []
        for f in files:
            name = os.path.basename(f.filename or "")
            if not name:
                continue
            # 백업 파일이라고 무조건 받지 않는다 — 손댄 백업으로 .html/.svg 를 심으면
            # 같은 출처에서 스크립트가 도는 첨부가 된다. 허용 형식만 복구하고 나머지는 건너뛴다.
            if os.path.splitext(name)[1].lower() not in ALLOWED_EXT:
                skipped.append(name)
                continue
            with open(os.path.join(d, name), "wb") as w:
                while chunk := await f.read(1 << 20):
                    w.write(chunk)
            incoming.add(name)
        orphans = [f for f in os.listdir(d) if f not in incoming and os.path.isfile(os.path.join(d, f))]
        if orphans:   # 삭제 대신 _orphan-<시각>/ 로 이동
            qdir = os.path.join(d, "_orphan-" + datetime.datetime.now().strftime("%Y%m%d-%H%M%S"))
            os.makedirs(qdir, exist_ok=True)
            for f in orphans:
                os.replace(os.path.join(d, f), os.path.join(qdir, f))
        return {"restored": len(incoming), "quarantined": len(orphans), "skipped": len(skipped)}

    return r
