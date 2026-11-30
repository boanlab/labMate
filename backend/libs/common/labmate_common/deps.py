"""공통 의존성 — JWT 에서 현재 사용자 추출, 역할 검사.

서비스 간 호출 없이 공유 시크릿으로 서명을 직접 검증.
"""
from __future__ import annotations

from dataclasses import dataclass

import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from .security import decode_token

_bearer = HTTPBearer(auto_error=True)


@dataclass
class CurrentUser:
    id: str
    role: str
    name: str
    delegated_admin: bool = False
    infra_manager: bool = False
    org: str = "lab1"
    tv: int = 0              # 토큰 버전(members 가 세션 무효화 여부를 확인할 때만 씀)


def _user_from(creds: HTTPAuthorizationCredentials) -> tuple[CurrentUser, dict]:
    try:
        claims = decode_token(creds.credentials)
    except jwt.PyJWTError:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "유효하지 않은 토큰입니다")
    if claims.get("type") != "access":
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "access 토큰이 필요합니다")
    user = CurrentUser(id=claims["sub"], role=claims.get("role", ""), name=claims.get("name", ""), delegated_admin=bool(claims.get("delegated_admin", False)), infra_manager=bool(claims.get("infra_manager", False)), org=claims.get("org", "lab1"), tv=int(claims.get("tv", 0) or 0))
    return user, claims


def get_current_user(
    creds: HTTPAuthorizationCredentials = Depends(_bearer),
) -> CurrentUser:
    user, claims = _user_from(creds)
    # 임시 비밀번호 상태(첫 로그인·초기화 직후)에서는 비밀번호 변경 외에 아무것도 못 한다.
    if claims.get("pwc"):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "비밀번호를 먼저 변경하세요")
    return user


def get_current_user_pending(
    creds: HTTPAuthorizationCredentials = Depends(_bearer),
) -> CurrentUser:
    """비밀번호 변경 전 토큰도 받는다 — /members/me, /members/change-password 전용."""
    return _user_from(creds)[0]


def require_roles(*roles: str):
    """특정 역할만 허용하는 의존성 팩토리. 예: Depends(require_roles('prof','admin'))"""

    def _checker(user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
        if roles and user.role not in roles:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "권한이 없습니다")
        return user

    return _checker
