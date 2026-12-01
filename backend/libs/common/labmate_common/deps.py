"""공통 의존성 — JWT 에서 현재 사용자 추출, 역할 검사.

서비스 간 호출 없이 공유 시크릿으로 서명을 직접 검증.

토큰은 두 곳에서 받는다.
 · 화면(브라우저): httpOnly 쿠키(ACCESS_COOKIE). 스크립트가 읽을 수 없어 XSS 가 나도 토큰을 빼 가지 못한다.
 · API 클라이언트(스크립트·QA·Claude 연결 등): Authorization: Bearer.
쿠키는 브라우저가 알아서 붙이므로, 쿠키로 들어온 쓰기 요청은 화면이 붙이는 헤더(CLIENT_HEADER)를
함께 요구한다 — 다른 사이트가 폼·이미지로 쓰기 요청을 보내게 만드는 CSRF 를 막는다
(SameSite=Strict 와 이중 방어. 사용자 지정 헤더는 다른 출처에서 CORS 허락 없이 붙일 수 없다).
"""
from __future__ import annotations

from dataclasses import dataclass

import jwt
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from .security import decode_token

_bearer = HTTPBearer(auto_error=False)

ACCESS_COOKIE = "lm_at"          # 접근 토큰(path=/api)
REFRESH_COOKIE = "lm_rt"         # 갱신 토큰(path=/api/members — 갱신·로그아웃에만 실린다)
CLIENT_HEADER = "x-lm-client"    # 화면이 모든 API 요청에 붙인다: "web"
_SAFE = {"GET", "HEAD", "OPTIONS"}


def is_web(request: Request) -> bool:
    return request.headers.get(CLIENT_HEADER, "") == "web"


def request_token(request: Request, creds: HTTPAuthorizationCredentials | None = None) -> str | None:
    """Bearer 가 있으면 그것, 없으면 접근 쿠키. 쿠키로 쓰기 요청이면 화면 헤더가 있어야 한다."""
    if creds and creds.credentials:
        return creds.credentials
    raw = request.cookies.get(ACCESS_COOKIE)
    if not raw:
        return None
    if request.method not in _SAFE and not is_web(request):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "요청 출처를 확인할 수 없습니다")
    return raw


def _token_of(request: Request, creds: HTTPAuthorizationCredentials | None) -> str:
    t = request_token(request, creds)
    if not t:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "로그인이 필요합니다", headers={"WWW-Authenticate": "Bearer"})
    return t


@dataclass
class CurrentUser:
    id: str
    role: str
    name: str
    delegated_admin: bool = False
    infra_manager: bool = False
    org: str = "lab1"
    tv: int = 0              # 토큰 버전(members 가 세션 무효화 여부를 확인할 때만 씀)


def _user_from(token: str) -> tuple[CurrentUser, dict]:
    try:
        claims = decode_token(token)
    except jwt.PyJWTError:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "유효하지 않은 토큰입니다")
    if claims.get("type") != "access":
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "access 토큰이 필요합니다")
    user = CurrentUser(id=claims["sub"], role=claims.get("role", ""), name=claims.get("name", ""), delegated_admin=bool(claims.get("delegated_admin", False)), infra_manager=bool(claims.get("infra_manager", False)), org=claims.get("org", "lab1"), tv=int(claims.get("tv", 0) or 0))
    return user, claims


def get_current_user(
    request: Request,
    creds: HTTPAuthorizationCredentials | None = Depends(_bearer),
) -> CurrentUser:
    user, claims = _user_from(_token_of(request, creds))
    # 임시 비밀번호 상태(첫 로그인·초기화 직후)에서는 비밀번호 변경 외에 아무것도 못 한다.
    if claims.get("pwc"):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "비밀번호를 먼저 변경하세요")
    return user


def get_current_user_pending(
    request: Request,
    creds: HTTPAuthorizationCredentials | None = Depends(_bearer),
) -> CurrentUser:
    """비밀번호 변경 전 토큰도 받는다 — /members/me, /members/change-password 전용."""
    return _user_from(_token_of(request, creds))[0]


def require_roles(*roles: str):
    """특정 역할만 허용하는 의존성 팩토리. 예: Depends(require_roles('prof','admin'))"""

    def _checker(user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
        if roles and user.role not in roles:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "권한이 없습니다")
        return user

    return _checker
