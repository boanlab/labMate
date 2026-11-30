"""서비스 간 이벤트 — 트랜잭션 outbox + Redis Streams.

서비스는 서로 직접 호출하지 않는다. 대신 한 서비스가 상태를 바꾸면 같은 DB 트랜잭션에
이벤트를 outbox 행으로 남기고(바뀐 상태와 운명을 같이 한다), 백그라운드 relay 가 그것을
Redis Stream 에 옮긴다. 다른 서비스는 consumer group 으로 읽어 자기 데이터에 반영한다.

  상태 변경 ─(같은 트랜잭션)→ outbox ─relay→ Redis Stream ─consumer→ 다른 서비스 DB

· Redis 가 잠시 죽어도 outbox 에 남아 있다가 살아나면 나간다.
· 소비 측이 죽어 있어도 Stream 에 남아 있다가 기동하면 처리한다(처리 후에만 XACK).
· 같은 이벤트가 두 번 와도 되도록, 이벤트는 "무엇이 일어났다"가 아니라
  "원본이 지금 이 상태다"를 싣는다(desired state). 소비 측은 seq 로 오래된 이벤트를 버린다.

운영 서비스는 uvicorn 워커 1개라 순서가 유지된다. 워커를 늘려도 consumer group 이 한 메시지를
한 번만 나눠 주고, seq 비교가 뒤바뀐 순서를 걸러 낸다.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import socket
from collections.abc import Callable
from datetime import datetime
from typing import Any

import redis
from sqlalchemy import JSON, BigInteger, Boolean, DateTime, Integer, String, func, select
from sqlalchemy.orm import Mapped, Session, mapped_column

from .config import settings
from .db import Base, SessionLocal
from .tenancy import current_org

log = logging.getLogger("labmate.events")

APPROVAL_STREAM = "labmate:approvals"
USER_STREAM = "labmate:users"
PROJECT_STREAM = "labmate:projects"   # 연구과제 기간 변경 → funds 가 연차 구간을 맞춘다   # 구성원 비활성화·삭제 → 다른 서비스가 그 사람 데이터(푸시 구독 등)를 정리
MAX_DELIVERIES = 400            # 이만큼 거듭 실패하면 dead-letter 로 옮기고 넘어간다(무한 재시도 방지).
#                                 실패 루프가 약 3초 간격이라 ≈ 20분 — 소비 측 DB 가 잠깐 죽었다 살아나는 정도로는 버리지 않는다
STREAM_MAXLEN = 50_000          # 대략값(~) — 오래된 이벤트는 잘라 낸다(소비 측은 desired state 라 문제없음)


class OutboxEvent(Base):
    """보낼 이벤트. 상태를 바꾼 트랜잭션과 함께 커밋된다."""
    __tablename__ = "event_outbox"

    seq: Mapped[int] = mapped_column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True)
    stream: Mapped[str] = mapped_column(String(80))
    payload: Mapped[dict] = mapped_column(JSON)
    sent: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


def emit(db: Session, stream: str, payload: dict[str, Any]) -> None:
    """outbox 에 이벤트를 추가한다(호출부 commit 에 함께 반영). seq 는 flush 후 payload 에 실린다."""
    ev = OutboxEvent(stream=stream, payload=dict(payload))
    db.add(ev)
    db.flush()
    ev.payload = {**ev.payload, "seq": ev.seq}


def _redis() -> redis.Redis:
    return redis.from_url(settings.redis_url, decode_responses=True)


def relay_once(r: redis.Redis | None = None, batch: int = 200, session_factory=SessionLocal) -> int:
    """미발송 outbox 를 순서대로 Stream 에 옮긴다. 옮긴 건수를 돌려준다."""
    r = r or _redis()
    n = 0
    with session_factory() as db:
        rows = list(db.scalars(select(OutboxEvent).where(OutboxEvent.sent.is_(False))
                               .order_by(OutboxEvent.seq).limit(batch)
                               .execution_options(skip_org=True)))
        for ev in rows:
            r.xadd(ev.stream, {"data": json.dumps(ev.payload, ensure_ascii=False)}, maxlen=STREAM_MAXLEN, approximate=True)
            ev.sent = True
            db.commit()                 # 한 건씩 — 중간에 실패해도 이미 나간 것은 다시 보내지 않는다
            n += 1
    return n


async def run_relay(interval: float = 1.0) -> None:
    """outbox → Stream 백그라운드 루프(lifespan 에서 띄운다)."""
    r = _redis()
    while True:
        try:
            if await asyncio.to_thread(relay_once, r):
                continue                # 밀린 게 있으면 바로 다음 묶음
        except Exception as e:  # noqa: BLE001 — Redis·DB 일시 장애: 다음 주기에 다시
            log.warning("event relay: %s", e)
        await asyncio.sleep(interval)


def _consumer_name() -> str:
    return f"{socket.gethostname()}-{os.getpid()}"


def _deliveries(r: redis.Redis, stream: str, group: str, msg_id: str) -> int:
    try:
        info = r.xpending_range(stream, group, min=msg_id, max=msg_id, count=1)
        return int(info[0]["times_delivered"]) if info else 0
    except (redis.ResponseError, KeyError, IndexError):
        return 0


def _handle(stream: str, group: str, handler, r: redis.Redis, entries, session_factory) -> tuple[int, int]:
    ok = bad = 0
    for msg_id, fields in entries:
        if not fields:                  # 이미 잘려 나간 pending
            r.xack(stream, group, msg_id)
            continue
        if _deliveries(r, stream, group, msg_id) > MAX_DELIVERIES:
            # 계속 실패하는 이벤트 — 따로 남겨 두고(운영자가 확인) 뒤의 이벤트를 막지 않게 넘어간다
            r.xadd(f"{stream}:dead:{group}", {**fields, "id": msg_id}, maxlen=10_000, approximate=True)
            r.xack(stream, group, msg_id)
            log.error("event %s %s: %d회 실패 — dead-letter(%s:dead:%s)로 옮김", stream, msg_id, MAX_DELIVERIES, stream, group)
            continue
        payload = json.loads(fields.get("data") or "{}")
        token = current_org.set(payload.get("org") or None)
        try:
            with session_factory() as db:
                handler(db, payload)
                db.commit()
            r.xack(stream, group, msg_id)
            ok += 1
        except Exception as e:  # noqa: BLE001 — 남겨 두고 다음에 재시도
            log.warning("event %s %s 처리 실패: %s", stream, msg_id, e)
            bad += 1
        finally:
            current_org.reset(token)
    return ok, bad


def consume_once(stream: str, group: str, handler: Callable[[Session, dict], None],
                 r: redis.Redis | None = None, block_ms: int = 5000, session_factory=SessionLocal) -> tuple[int, int]:
    """Stream 에서 이벤트를 읽어 handler 로 반영한다. (처리, 실패) 건수를 돌려준다.

    handler 는 (db, payload) 를 받아 반영만 하고, commit 은 여기서 한다. 예외가 나면 그 이벤트는
    XACK 하지 않아 다음에 다시 처리된다(같은 이벤트가 와도 되도록 handler 를 짠다).
    실패한 이벤트가 있어도 뒤의 새 이벤트는 계속 처리한다.
    """
    r = r or _redis()
    me = _consumer_name()
    try:
        r.xgroup_create(stream, group, id="0", mkstream=True)
    except redis.ResponseError as e:
        if "BUSYGROUP" not in str(e):
            raise
    try:                                # 죽은 소비자가 오래 들고 있던 것을 가져온다
        r.xautoclaim(stream, group, me, min_idle_time=60_000, start_id="0-0", count=100)
    except redis.ResponseError:
        pass
    ok = bad = 0
    pending = r.xreadgroup(group, me, {stream: "0"}, count=500) or []
    had_pending = False
    for _s, entries in pending:         # 받아 놓고 처리 못 한 것 먼저
        had_pending = had_pending or bool(entries)
        a, b = _handle(stream, group, handler, r, entries, session_factory)
        ok += a; bad += b
    fresh = r.xreadgroup(group, me, {stream: ">"}, count=100, block=None if had_pending else block_ms) or []
    for _s, entries in fresh:
        a, b = _handle(stream, group, handler, r, entries, session_factory)
        ok += a; bad += b
    return ok, bad


async def run_consumer(stream: str, group: str, handler: Callable[[Session, dict], None]) -> None:
    """Stream 소비 백그라운드 루프(lifespan 에서 띄운다)."""
    r = _redis()
    while True:
        try:
            _ok, bad = await asyncio.to_thread(consume_once, stream, group, handler, r)
            if bad:                     # 계속 실패하는 이벤트가 있으면 잠깐 쉬었다 재시도(헛돌지 않게)
                await asyncio.sleep(3)
        except Exception as e:  # noqa: BLE001 — Redis 일시 장애
            log.warning("event consumer %s: %s", group, e)
            await asyncio.sleep(3)


def start_background(*coros) -> list[asyncio.Task]:
    """lifespan 에서 백그라운드 루프를 띄운다. 테스트(LM_EVENTS_OFF=1)에서는 띄우지 않는다."""
    if os.environ.get("LM_EVENTS_OFF"):
        return []
    return [asyncio.create_task(c) for c in coros]


def redrive(stream: str, group: str, r: redis.Redis | None = None, limit: int = 10_000) -> int:
    """dead-letter 로 옮긴 이벤트를 원래 스트림 끝에 다시 넣는다(원인을 고친 뒤 운영자가 실행).

    소비 측은 desired state + seq 비교라, 그사이 더 새 이벤트가 반영됐으면 옛 이벤트는 자연히 버려진다.
      docker compose exec funds-service python -c "from labmate_common.events import redrive; print(redrive('labmate:approvals','funds'))"
    """
    r = r or _redis()
    dead = f"{stream}:dead:{group}"
    n = 0
    for msg_id, fields in r.xrange(dead, count=limit):
        r.xadd(stream, {"data": fields.get("data", "{}")}, maxlen=STREAM_MAXLEN, approximate=True)
        r.xdel(dead, msg_id)
        n += 1
    return n
