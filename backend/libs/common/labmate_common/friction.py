"""막힌 요청 집계 — 구성원이 업무 중에 어디서 거절(403)·입력 오류(400·409·422)를 받는지 모은다.

권한·규칙이 실제 업무를 막는 곳을 감이 아니라 데이터로 찾기 위한 것이다. 화면은 감사로그의 '막힌 요청' 탭.

- 각 서비스의 HTTPException·검증 오류 응답을 가로채 기록한 뒤 원래 응답을 그대로 돌려준다(동작 변화 없음).
- 저장은 Redis(서비스 공용, AOF 영속) — 날짜별 해시, 보관 FRICTION_DAYS 일.
  필드 = 서비스·메서드·경로 틀(/tasks/{tid})·상태·사유(숫자는 #)·역할·사용자. 값 = 횟수.
- 화면에는 누가 막혔는지 이름을 보이지 않는다(사람 수·역할만) — 감시가 아니라 불편을 찾는 용도.
- 기록 실패(Redis 장애 등)는 본 요청에 영향을 주지 않는다.
"""
from __future__ import annotations

import re
from collections import defaultdict
from datetime import datetime, timedelta, timezone

import redis
from fastapi import APIRouter, Depends, FastAPI, Request
from fastapi.exception_handlers import http_exception_handler, request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException

from .config import settings
from .deps import CurrentUser, require_roles
from .security import decode_token

TRACKED = {400, 403, 409, 422}
FRICTION_DAYS = 40
PREFIX = "friction:"
SEP = "\x1f"
KST = timezone(timedelta(hours=9))

_r: redis.Redis | None = None


def _redis() -> redis.Redis:
    global _r
    if _r is None:
        _r = redis.from_url(settings.redis_url, decode_responses=True, socket_timeout=0.5, socket_connect_timeout=0.5)
    return _r


def _normalize(detail) -> str:
    if isinstance(detail, list):        # 422: [{loc, type}] → "입력 형식: 필드들"
        fields = sorted({str((x.get("loc") or ["?"])[-1]) for x in detail if isinstance(x, dict)})
        return "입력 형식 오류: " + ", ".join(fields[:6])
    if not isinstance(detail, str):
        return "요청을 처리하지 못했습니다"
    s = re.sub(r"\d[\d,.:\-]*", "#", detail)     # 날짜·금액·번호가 달라도 같은 사유로 묶는다
    return s[:200]


def _who(request: Request) -> tuple[str, str, str]:
    """(uid, role, org) — 토큰을 못 읽으면 빈 값. 여기서는 CSRF 검사로 예외를 내지 않는다."""
    try:
        auth = request.headers.get("authorization", "")
        raw = auth[7:] if auth.startswith("Bearer ") else request.cookies.get("lm_at", "")
        if not raw:
            return "", "", ""
        c = decode_token(raw)
        return str(c.get("sub", "")), str(c.get("role", "")), str(c.get("org", "") or "lab1")
    except Exception:  # noqa: BLE001
        return "", "", ""


def note(request: Request, service: str, status: int, detail) -> None:
    if status not in TRACKED:
        return
    try:
        route = getattr(request.scope.get("route"), "path", "") or request.url.path
        uid, role, org = _who(request)
        field = SEP.join([service, request.method, route, str(status), _normalize(detail), role, uid])
        key = f"{PREFIX}{org or 'lab1'}:{datetime.now(KST):%Y%m%d}"
        r = _redis()
        pipe = r.pipeline()
        pipe.hincrby(key, field, 1)
        pipe.expire(key, FRICTION_DAYS * 86400)
        pipe.execute()
    except Exception:  # noqa: BLE001 — 집계 실패가 본 요청을 막지 않게
        pass


def install(app: FastAPI, service: str) -> None:
    """서비스 앱에 거절·입력 오류 기록을 붙인다. 응답은 FastAPI 기본 처리 그대로."""

    @app.exception_handler(StarletteHTTPException)
    async def _http(request: Request, exc: StarletteHTTPException):
        note(request, service, exc.status_code, exc.detail)
        return await http_exception_handler(request, exc)

    @app.exception_handler(RequestValidationError)
    async def _invalid(request: Request, exc: RequestValidationError):
        note(request, service, 422, exc.errors())
        return await request_validation_exception_handler(request, exc)


def summarize(org: str, days: int, r: redis.Redis | None = None) -> dict:
    """최근 days 일을 (서비스·경로·상태·사유)로 묶는다 — 횟수·사람 수·역할별 횟수·마지막 날짜."""
    r = r or _redis()
    days = max(1, min(days, FRICTION_DAYS))
    today = datetime.now(KST).date()
    groups: dict[tuple, dict] = {}
    people: dict[tuple, set] = defaultdict(set)
    for i in range(days):
        d = today - timedelta(days=i)
        for field, cnt in (r.hgetall(f"{PREFIX}{org}:{d:%Y%m%d}") or {}).items():
            parts = field.split(SEP)
            if len(parts) != 7:
                continue
            svc, method, route, status, detail, role, uid = parts
            k = (svc, method, route, int(status), detail)
            g = groups.setdefault(k, {"service": svc, "method": method, "route": route, "status": int(status),
                                      "detail": detail, "count": 0, "roles": {}, "last": d.isoformat()})
            g["count"] += int(cnt)
            g["roles"][role or "-"] = g["roles"].get(role or "-", 0) + int(cnt)
            if d.isoformat() > g["last"]:
                g["last"] = d.isoformat()
            if uid:
                people[k].add(uid)
    items = []
    for k, g in groups.items():
        g["people"] = len(people[k])
        items.append(g)
    items.sort(key=lambda g: (-g["people"], -g["count"]))
    return {"days": days, "total": sum(g["count"] for g in items), "items": items}


def make_friction_router() -> APIRouter:
    """집계 조회 — 감사로그와 같은 범위(지도교수·관리자). Redis 를 함께 쓰므로 한 서비스(members)에만 붙인다."""
    rt = APIRouter(prefix="/admin/friction", tags=["admin-friction"])

    @rt.get("")
    def friction(days: int = 30, user: CurrentUser = Depends(require_roles("admin", "prof"))) -> dict:
        try:
            return summarize(user.org or "lab1", days)
        except redis.RedisError:
            return {"days": days, "total": 0, "items": [], "error": "집계 저장소(Redis)에 연결하지 못했습니다"}

    return rt


__all__ = ["install", "note", "summarize", "make_friction_router"]
