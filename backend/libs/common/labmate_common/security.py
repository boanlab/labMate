"""JWT 발급·검증 및 비밀번호 해시. (HS256 공유 시크릿)"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

import bcrypt
import jwt

from .config import settings


def _to72(raw: str) -> bytes:
    # bcrypt 는 72바이트까지만 사용한다(초과분 절단).
    return raw.encode("utf-8")[:72]


def hash_password(raw: str) -> str:
    return bcrypt.hashpw(_to72(raw), bcrypt.gensalt()).decode("utf-8")


def verify_password(raw: str, hashed: str) -> bool:
    try:
        return bcrypt.checkpw(_to72(raw), hashed.encode("utf-8"))
    except (ValueError, TypeError):
        return False


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _encode(claims: dict[str, Any], expires: timedelta, token_type: str) -> str:
    payload = {
        **claims,
        "type": token_type,
        "iat": _now(),
        "exp": _now() + expires,
        "jti": uuid.uuid4().hex,
    }
    return jwt.encode(payload, settings.jwt_secret, algorithm=settings.jwt_algorithm)


def create_access_token(*, sub: str, role: str, name: str, delegated: bool = False, infra: bool = False, org: str = "lab1", must_change: bool = False, tv: int = 0) -> str:
    # pwc: 비밀번호 변경 전 토큰 — 모든 서비스가 거절한다(deps.get_current_user). 화면 리다이렉트만으로는
    # API 를 직접 부르는 것을 막을 수 없기 때문이다.
    return _encode(
        {"sub": sub, "role": role, "name": name, "delegated_admin": delegated, "infra_manager": infra, "org": org, "pwc": must_change, "tv": tv},
        timedelta(minutes=settings.access_token_minutes),
        "access",
    )


def create_download_token(*, sub: str, tv: int = 0) -> str:
    """첨부 다운로드 전용 토큰.

    <a href>/<img src> 는 Authorization 헤더를 붙일 수 없어 httpOnly 쿠키로 보낸다.
    쿠키가 새더라도 API 는 열리지 않도록 접근 토큰과 분리한다.
    """
    return _encode({"sub": sub, "tv": tv}, timedelta(hours=settings.download_token_hours), "download")


def create_refresh_token(*, sub: str, tv: int = 0) -> str:
    # tv: 사용자의 토큰 버전. 비밀번호 변경·초기화·비활성화 때 올려 그 전 토큰을 한꺼번에 무효로 만든다.
    return _encode({"sub": sub, "tv": tv}, timedelta(days=settings.refresh_token_days), "refresh")


def decode_token(token: str) -> dict[str, Any]:
    """검증 실패 시 jwt 예외를 던진다(호출부에서 401 처리)."""
    return jwt.decode(token, settings.jwt_secret, algorithms=[settings.jwt_algorithm])


# ── Claude 연결(MCP) 토큰 ──
# MCP 서버만 받는 접근 토큰. aud 가 붙어 있어 다른 서비스(decode_token 은 audience 를 주지 않는다)는
# 이 토큰을 거절한다 — Claude 에 준 토큰이 그대로 일반 API 에 쓰이지 않게(MCP 스펙의 토큰 통과 금지).
MCP_AUDIENCE = "labmate-mcp"


def create_mcp_access_token(*, sub: str, role: str, name: str, delegated: bool, infra: bool, org: str, tv: int, gid: str) -> str:
    return _encode(
        {"sub": sub, "role": role, "name": name, "delegated_admin": delegated, "infra_manager": infra,
         "org": org, "tv": tv, "gid": gid, "aud": MCP_AUDIENCE},
        timedelta(minutes=settings.access_token_minutes),
        "access",
    )


def create_mcp_refresh_token(*, sub: str, tv: int, gid: str) -> str:
    # 일반 refresh 와 type 이 달라 /members/refresh 로는 쓸 수 없다(연결별 해제·재사용 감지를 거치게)
    return _encode({"sub": sub, "tv": tv, "gid": gid, "aud": MCP_AUDIENCE}, timedelta(days=settings.refresh_token_days * 2), "mcp_refresh")


def decode_mcp_token(token: str) -> dict[str, Any]:
    return jwt.decode(token, settings.jwt_secret, algorithms=[settings.jwt_algorithm], audience=MCP_AUDIENCE)


def public_base_url(headers) -> str:
    """외부 접속 주소. PUBLIC_URL 이 있으면 그것, 없으면 게이트웨이가 넘긴 헤더로 짐작한다."""
    if settings.public_url:
        return settings.public_url.rstrip("/")
    proto = (headers.get("x-forwarded-proto") or "http").split(",")[0].strip()
    host = (headers.get("x-forwarded-host") or headers.get("host") or "localhost").split(",")[0].strip()
    return f"{proto}://{host}"
