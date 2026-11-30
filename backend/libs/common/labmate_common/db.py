"""SQLAlchemy 엔진/세션/Base. 서비스마다 자신의 DATABASE_URL을 사용한다."""
from __future__ import annotations

from collections.abc import Iterator

from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from .config import settings

engine = create_engine(settings.database_url, pool_pre_ping=True, future=True)
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, future=True)


class Base(DeclarativeBase):
    """모든 서비스 모델의 공통 베이스."""


def wait_for_db(timeout: float = 60.0, interval: float = 2.0) -> None:
    """DB 가 연결을 받을 때까지 기다린다(기동 시 1회).

    첫 배포에는 postgres 가 init 스크립트(서비스별 DB 생성)를 도는 동안 TCP 를 받지 않다가
    재시작한다. 그 사이에 기동한 서비스는 연결 거부로 죽고, 개발 모드(uvicorn --reload)에서는
    컨테이너가 살아 있는 채로 앱만 멈춰 재시작도 되지 않았다. 잠깐 기다렸다 붙는다.
    """
    import logging
    import time

    from sqlalchemy import text
    from sqlalchemy.exc import OperationalError

    log = logging.getLogger("labmate.db")
    deadline = time.monotonic() + timeout
    while True:
        try:
            with engine.connect() as conn:
                conn.execute(text("SELECT 1"))
            return
        except OperationalError as e:
            if time.monotonic() >= deadline:
                raise
            log.warning("DB 연결 대기 중: %s", str(e).splitlines()[0])
            time.sleep(interval)


def get_db() -> Iterator[Session]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
