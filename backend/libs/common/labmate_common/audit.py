"""감사 로그 — 서비스별 audit_logs 기록 + 관리자 화면의 6개 서비스 집계."""
from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends
from sqlalchemy import DateTime, Integer, String, Text, func, select
from sqlalchemy.orm import Mapped, Session, mapped_column

from .db import Base, get_db
from .deps import CurrentUser, require_roles


class AuditLog(Base):
    __tablename__ = "audit_logs"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    actor_id: Mapped[str] = mapped_column(String(32), default="")
    actor_name: Mapped[str] = mapped_column(String(100), default="")
    action: Mapped[str] = mapped_column(String(60))          # 예: 결재 승인, 예산 변경
    entity: Mapped[str] = mapped_column(String(120), default="")
    detail: Mapped[str] = mapped_column(Text, default="")
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), index=True)


def record(db: Session, user: CurrentUser, action: str, entity: str = "", detail: str = "") -> None:
    """감사 항목 기록(호출부 세션에 추가). 호출부의 commit 에 함께 반영된다."""
    try:
        db.add(AuditLog(actor_id=(user.id or "")[:32], actor_name=(user.name or "")[:100], action=action[:60],
                        entity=(entity or "")[:120], detail=(detail or "")[:500]))   # 길이 초과로 본 동작이 500 나지 않게
    except Exception:  # noqa: BLE001 — 감사 기록 실패가 본 동작을 막지 않도록
        pass


def make_audit_router(service_name: str) -> APIRouter:
    r = APIRouter(prefix="/admin/audit", tags=["admin-audit"])

    @r.get("")
    def list_audit(skip: int = 0, limit: int = 100, date_from: str = "", date_to: str = "",
                   _: CurrentUser = Depends(require_roles("admin", "prof")), db: Session = Depends(get_db)) -> dict:
        """기간(KST 날짜, 포함)으로 서버에서 거른다 — 화면이 최근 몇 건만 받아 거르면 옛 기간이 비어 보인다."""
        from datetime import datetime, timedelta, timezone
        kst = timezone(timedelta(hours=9))
        limit = max(1, min(limit, 500))
        q = select(AuditLog)
        if date_from:
            q = q.where(AuditLog.at >= datetime.fromisoformat(date_from).replace(tzinfo=kst))
        if date_to:
            q = q.where(AuditLog.at < datetime.fromisoformat(date_to).replace(tzinfo=kst) + timedelta(days=1))
        total = db.scalar(select(func.count()).select_from(q.subquery())) or 0
        rows = db.scalars(q.order_by(AuditLog.at.desc()).offset(skip).limit(limit)).all()
        return {"service": service_name, "total": total, "skip": skip, "limit": limit,
                "items": [{"service": service_name, "actor": a.actor_name or a.actor_id[:6], "action": a.action,
                           "entity": a.entity, "detail": a.detail,
                           "at": a.at.isoformat() if a.at else ""} for a in rows]}

    return r
