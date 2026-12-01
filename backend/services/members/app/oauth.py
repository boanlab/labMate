"""Claude 연결 — MCP 서버용 OAuth 2.1 인가 서버(동적 클라이언트 등록 + PKCE + refresh 회전).

흐름
  1. Claude 가 /oauth/register 로 자기를 클라이언트로 등록한다(RFC 7591, 공개 클라이언트).
  2. 사용자를 /oauth/authorize(프론트 화면)로 보낸다. 사용자는 평소처럼 LabMate 에 로그인한 상태에서
     '허용'을 누르고, 화면이 /oauth/approve 를 불러 1회용 코드를 받아 Claude 로 되돌려 보낸다.
  3. Claude 가 /oauth/token 에 코드 + code_verifier 를 내고 MCP 전용 토큰을 받는다.

토큰은 사용자 본인의 권한 그대로다(역할·위임 포함). 다만 aud 가 붙은 MCP 전용 토큰이라 일반 API 에는
통하지 않고, MCP 서버가 요청마다 짧은 내부 토큰으로 바꿔 각 서비스를 부른다.
연결은 사용자별·클라이언트별로 남아(마이페이지) 언제든 끊을 수 있고, 비밀번호 변경·초기화·비활성화
때는 다른 세션과 함께 끊긴다(tv).
"""
from __future__ import annotations

import base64
import hashlib
import json
import secrets
import time
from datetime import datetime, timezone
from urllib.parse import urlencode, urlparse

import jwt
import redis
from fastapi import APIRouter, Depends, Form, HTTPException, Request, status
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from labmate_common.audit import record
from labmate_common.config import settings
from labmate_common.db import get_db
from labmate_common.deps import CurrentUser, get_current_user
from labmate_common.tenancy import current_org
from labmate_common.security import (
    create_mcp_access_token,
    create_mcp_refresh_token,
    decode_mcp_token,
    public_base_url,
)

from .models import OAuthClient, OAuthGrant, User

router = APIRouter(prefix="/oauth", tags=["oauth"])
_redis = redis.from_url(settings.redis_url, decode_responses=True)

SCOPE = "labmate"
CODE_PREFIX = "oauth:code:"
CODE_TTL = 120                      # 인가 코드는 2분 안에, 한 번만
REVOKED_PREFIX = "oauth:revoked:"   # 끊은 연결 — MCP 서버가 접근 토큰이 끝나기 전에도 바로 거절하게
USED_PREFIX = "oauth:used:"         # 회전으로 이미 쓴 refresh(jti) — 다시 오면 탈취로 보고 연결을 끊는다
REG_PREFIX = "oauth:reg:"
MAX_REG_PER_HOUR = 30               # 동적 등록은 인증이 없다 — IP 당 시간 상한
LOCAL_HOSTS = {"localhost", "127.0.0.1", "[::1]", "::1"}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _oauth_error(code: str, desc: str, status_code: int = 400) -> JSONResponse:
    return JSONResponse({"error": code, "error_description": desc}, status_code=status_code,
                        headers={"Cache-Control": "no-store"})


def _valid_redirect(uri: str) -> bool:
    """https 이거나, 사용자 PC 에서 도는 클라이언트(Claude Code 등)의 localhost http 만."""
    try:
        u = urlparse(uri)
    except ValueError:
        return False
    if u.fragment or not u.netloc:
        return False
    if u.scheme == "https":
        return True
    return u.scheme == "http" and (u.hostname or "") in LOCAL_HOSTS


def _redirect_ok(client: OAuthClient, uri: str) -> bool:
    if uri in (client.redirect_uris or []):
        return True
    # localhost 는 포트가 매번 바뀐다(RFC 8252 §7.3) — 포트만 다르면 같은 주소로 본다
    u = urlparse(uri)
    if u.scheme != "http" or (u.hostname or "") not in LOCAL_HOSTS:
        return False
    for r in client.redirect_uris or []:
        v = urlparse(r)
        if v.scheme == "http" and v.hostname == u.hostname and v.path == u.path:
            return True
    return False


def _revoke_grant_keys(gid: str) -> None:
    try:
        _redis.setex(REVOKED_PREFIX + gid, settings.access_token_minutes * 60 + 60, "1")
    except redis.RedisError:
        pass


# ───────────────────────── 메타데이터 ─────────────────────────
@router.get("/metadata")
def metadata(request: Request) -> dict:
    """RFC 8414 — 게이트웨이가 /.well-known/oauth-authorization-server 를 여기로 보낸다."""
    base = public_base_url(request.headers)
    return {
        "issuer": base,
        "authorization_endpoint": f"{base}/oauth/authorize",
        "token_endpoint": f"{base}/api/members/oauth/token",
        "registration_endpoint": f"{base}/api/members/oauth/register",
        "revocation_endpoint": f"{base}/api/members/oauth/revoke",
        "response_types_supported": ["code"],
        "grant_types_supported": ["authorization_code", "refresh_token"],
        "code_challenge_methods_supported": ["S256"],
        "token_endpoint_auth_methods_supported": ["none"],
        "scopes_supported": [SCOPE],
    }


# ───────────────────────── 동적 클라이언트 등록 ─────────────────────────
class RegisterIn(BaseModel):
    redirect_uris: list[str] = Field(min_length=1, max_length=10)
    client_name: str = Field(default="", max_length=100)
    grant_types: list[str] | None = None
    response_types: list[str] | None = None
    token_endpoint_auth_method: str | None = None
    scope: str | None = None


@router.post("/register", status_code=201)
def register(body: RegisterIn, request: Request, db: Session = Depends(get_db)):
    ip = request.headers.get("x-real-ip") or (request.client.host if request.client else "-")
    try:
        n = _redis.incr(REG_PREFIX + ip)
        if n == 1:
            _redis.expire(REG_PREFIX + ip, 3600)
        if n > MAX_REG_PER_HOUR:
            return _oauth_error("invalid_request", "등록 요청이 너무 많습니다", 429)
    except redis.RedisError:
        pass
    bad = [u for u in body.redirect_uris if not _valid_redirect(u) or len(u) > 500]
    if bad:
        return _oauth_error("invalid_redirect_uri", f"https 또는 localhost 주소만 쓸 수 있습니다: {bad[0][:100]}")
    # 비밀을 받는 클라이언트는 두지 않는다 — 다른 방식을 요청해도 공개 클라이언트(none + PKCE)로 등록하고
    # 응답에 그렇게 알린다(RFC 7591 §3.2.1: 서버가 값을 바꿔 돌려줄 수 있다).
    if body.grant_types and not set(body.grant_types) <= {"authorization_code", "refresh_token"}:
        return _oauth_error("invalid_client_metadata", "지원하지 않는 grant_type 입니다")
    c = OAuthClient(client_id="lmc_" + secrets.token_urlsafe(18), name=(body.client_name or "MCP 클라이언트").strip()[:100],
                    redirect_uris=body.redirect_uris)
    db.add(c)
    db.commit()
    return {
        "client_id": c.client_id,
        "client_id_issued_at": int(time.time()),
        "client_name": c.name,
        "redirect_uris": c.redirect_uris,
        "grant_types": ["authorization_code", "refresh_token"],
        "response_types": ["code"],
        "token_endpoint_auth_method": "none",
        "scope": SCOPE,
    }


# ───────────────────────── 동의(프론트 화면이 부른다) ─────────────────────────
@router.get("/clients/{client_id}")
def client_info(client_id: str, redirect_uri: str, _: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    c = db.get(OAuthClient, client_id)
    if not c:
        raise HTTPException(404, "등록되지 않은 클라이언트입니다 — Claude 에서 연결을 다시 시작하세요")
    if not _redirect_ok(c, redirect_uri):
        raise HTTPException(400, "등록된 주소와 다른 곳으로 돌려보내려 합니다 — 연결을 허용하지 마세요")
    return {"client_id": c.client_id, "name": c.name, "redirect_host": urlparse(redirect_uri).netloc}


class ApproveIn(BaseModel):
    client_id: str = Field(max_length=64)
    redirect_uri: str = Field(max_length=500)
    code_challenge: str = Field(min_length=43, max_length=128)
    code_challenge_method: str = "S256"
    state: str = Field(default="", max_length=500)
    scope: str = Field(default="", max_length=200)
    resource: str = Field(default="", max_length=500)
    deny: bool = False


@router.post("/approve")
def approve(body: ApproveIn, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)) -> dict:
    c = db.get(OAuthClient, body.client_id)
    if not c or not _redirect_ok(c, body.redirect_uri):
        raise HTTPException(400, "잘못된 연결 요청입니다")
    sep = "&" if "?" in body.redirect_uri else "?"
    if body.deny:
        q = {"error": "access_denied", "error_description": "사용자가 거절했습니다"}
        if body.state:
            q["state"] = body.state
        return {"redirect": body.redirect_uri + sep + urlencode(q)}
    if body.code_challenge_method != "S256":
        raise HTTPException(400, "PKCE(S256)가 필요합니다")
    if body.resource and not urlparse(body.resource).path.rstrip("/").endswith("/mcp"):
        raise HTTPException(400, "LabMate MCP 서버가 아닌 곳의 토큰을 요청했습니다")
    code = secrets.token_urlsafe(32)
    try:
        _redis.setex(CODE_PREFIX + code, CODE_TTL, json.dumps({
            "uid": user.id, "client_id": c.client_id, "redirect_uri": body.redirect_uri,
            "challenge": body.code_challenge,
        }))
    except redis.RedisError:
        raise HTTPException(503, "잠시 후 다시 시도하세요")
    q = {"code": code}
    if body.state:
        q["state"] = body.state
    return {"redirect": body.redirect_uri + sep + urlencode(q)}


# ───────────────────────── 토큰 ─────────────────────────
def _tokens_for(db: Session, u: User, g: OAuthGrant) -> dict:
    g.last_used_at = _now()
    db.commit()
    return {
        "access_token": create_mcp_access_token(sub=u.id, role=u.role, name=u.name, delegated=u.delegated_admin,
                                                infra=u.infra_manager, org=u.org_id, tv=u.token_version or 0, gid=g.id),
        "token_type": "Bearer",
        "expires_in": settings.access_token_minutes * 60,
        "refresh_token": create_mcp_refresh_token(sub=u.id, tv=u.token_version or 0, gid=g.id),
        "scope": SCOPE,
    }


def _usable_user(db: Session, uid: str) -> User | None:
    u = db.get(User, uid)
    if not u or not u.active or u.must_change_password:
        return None
    current_org.set(u.org_id)          # 토큰 요청엔 Bearer 가 없다 — 연결·감사 기록이 그 사람의 org 에 남게
    return u


@router.post("/token")
def token(
    response: Response,
    grant_type: str = Form(...),
    code: str = Form(""),
    redirect_uri: str = Form(""),
    client_id: str = Form(""),
    code_verifier: str = Form(""),
    refresh_token: str = Form(""),
    db: Session = Depends(get_db),
):
    response.headers["Cache-Control"] = "no-store"      # RFC 6749 §5.1 — 토큰 응답은 캐시 금지
    response.headers["Pragma"] = "no-cache"
    if grant_type == "authorization_code":
        try:
            raw = _redis.getdel(CODE_PREFIX + code) if code else None
        except redis.RedisError:
            return _oauth_error("temporarily_unavailable", "잠시 후 다시 시도하세요", 503)
        if not raw:
            return _oauth_error("invalid_grant", "만료되었거나 이미 사용한 코드입니다")
        data = json.loads(raw)
        if data["client_id"] != client_id or data["redirect_uri"] != redirect_uri:
            return _oauth_error("invalid_grant", "코드를 발급받은 클라이언트·주소가 다릅니다")
        digest = base64.urlsafe_b64encode(hashlib.sha256(code_verifier.encode()).digest()).rstrip(b"=").decode()
        if not code_verifier or not secrets.compare_digest(digest, data["challenge"]):
            return _oauth_error("invalid_grant", "code_verifier 가 맞지 않습니다")
        u = _usable_user(db, data["uid"])
        c = db.get(OAuthClient, client_id)
        if not u or not c:
            return _oauth_error("invalid_grant", "사용할 수 없는 계정입니다")
        g = db.scalar(select(OAuthGrant).where(OAuthGrant.user_id == u.id, OAuthGrant.client_id == c.client_id))
        if not g:
            g = OAuthGrant(user_id=u.id, client_id=c.client_id, client_name=c.name, org_id=u.org_id)
            db.add(g)
            db.flush()
            record(db, CurrentUser(id=u.id, role=u.role, name=u.name, org=u.org_id), "Claude 연결", c.name, "MCP")
        return _tokens_for(db, u, g)

    if grant_type == "refresh_token":
        try:
            claims = decode_mcp_token(refresh_token)
        except jwt.PyJWTError:
            return _oauth_error("invalid_grant", "유효하지 않은 refresh 토큰")
        if claims.get("type") != "mcp_refresh":
            return _oauth_error("invalid_grant", "유효하지 않은 refresh 토큰")
        g = db.scalar(select(OAuthGrant).where(OAuthGrant.id == claims.get("gid", "")).execution_options(skip_org=True))
        if not g or (client_id and client_id != g.client_id):
            return _oauth_error("invalid_grant", "끊긴 연결입니다 — Claude 에서 다시 연결하세요")
        jti, exp = claims.get("jti", ""), int(claims.get("exp", 0))
        try:
            first = _redis.set(USED_PREFIX + jti, "1", nx=True, ex=max(60, exp - int(time.time())))
        except redis.RedisError:
            first = True
        if not first:
            # 이미 회전한 refresh 가 다시 왔다 — 둘 중 하나는 훔친 것이다. 연결을 끊어 둘 다 막는다.
            _revoke_grant_keys(g.id)
            db.delete(g)
            db.commit()
            return _oauth_error("invalid_grant", "이미 사용한 refresh 토큰입니다 — 보안을 위해 연결을 끊었습니다")
        u = _usable_user(db, claims["sub"])
        if not u or int(claims.get("tv", 0) or 0) != (u.token_version or 0):
            return _oauth_error("invalid_grant", "비밀번호가 바뀌었거나 사용할 수 없는 계정입니다 — 다시 연결하세요")
        return _tokens_for(db, u, g)

    return _oauth_error("unsupported_grant_type", "authorization_code·refresh_token 만 지원합니다")


@router.post("/revoke")
def revoke(token: str = Form(""), db: Session = Depends(get_db)):
    """RFC 7009 — 클라이언트가 연결을 끊을 때. 모르는 토큰이어도 200(존재 여부를 알려주지 않는다)."""
    try:
        claims = decode_mcp_token(token)
        g = db.scalar(select(OAuthGrant).where(OAuthGrant.id == claims.get("gid", "")).execution_options(skip_org=True))
        if g:
            _revoke_grant_keys(g.id)
            db.delete(g)
            db.commit()
    except jwt.PyJWTError:
        pass
    return {}


# ───────────────────────── 내 연결(마이페이지) ─────────────────────────
@router.get("/grants")
def my_grants(user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)) -> list[dict]:
    rows = db.scalars(select(OAuthGrant).where(OAuthGrant.user_id == user.id).order_by(OAuthGrant.created_at.desc()))
    return [{"id": g.id, "client_name": g.client_name, "created_at": g.created_at, "last_used_at": g.last_used_at} for g in rows]


@router.delete("/grants/{gid}", status_code=204)
def drop_grant(gid: str, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    g = db.get(OAuthGrant, gid)
    if not g or g.user_id != user.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "연결을 찾을 수 없습니다")
    _revoke_grant_keys(g.id)
    record(db, user, "Claude 연결 해제", g.client_name, "")
    db.delete(g)
    db.commit()


# ───────────────────────── 구성원 연결 관리(환경설정) ─────────────────────────
# 관리 범위는 구성원 관리와 같다(권한상승 방지 규칙 그대로): admin 은 모두, 교수는 admin 을 뺀 모두,
# 행정은 학생만. 본인 연결은 마이페이지에서 다룬다. 위임 학생은 환경설정에 들어오지 않으므로 뺀다.
ADMIN_ROLES = ("admin", "prof", "staff")


def _require_ops(user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
    if user.role not in ADMIN_ROLES:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "연결 관리 권한이 없습니다")
    return user


def _target(db: Session, actor: CurrentUser, uid: str) -> User:
    from .routers import _guard_target   # 순환 import 를 피해 지연 import

    u = db.get(User, uid)
    if not u:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "구성원을 찾을 수 없습니다")
    _guard_target(actor, u)
    return u


def _drop(db: Session, actor: CurrentUser, u: User, g: OAuthGrant) -> None:
    _revoke_grant_keys(g.id)
    record(db, actor, "Claude 연결 해제(관리)", f"{u.name} · {g.client_name}", "")
    db.delete(g)


@router.get("/admin/grants")
def all_grants(actor: CurrentUser = Depends(_require_ops), db: Session = Depends(get_db)) -> list[dict]:
    from .routers import _manageable_roles

    roles = _manageable_roles(actor)
    users = {u.id: u for u in db.scalars(select(User).where(User.role.in_(roles), User.id != actor.id))}
    rows = db.scalars(select(OAuthGrant).where(OAuthGrant.user_id.in_(users)).order_by(OAuthGrant.created_at.desc())) if users else []
    return [{"id": g.id, "user_id": g.user_id, "user_name": users[g.user_id].name, "role": users[g.user_id].role,
             "active": users[g.user_id].active, "client_name": g.client_name,
             "created_at": g.created_at, "last_used_at": g.last_used_at} for g in rows]


@router.delete("/admin/grants/{gid}", status_code=204)
def admin_drop_grant(gid: str, actor: CurrentUser = Depends(_require_ops), db: Session = Depends(get_db)):
    g = db.get(OAuthGrant, gid)
    if not g:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "연결을 찾을 수 없습니다")
    _drop(db, actor, _target(db, actor, g.user_id), g)
    db.commit()


@router.delete("/admin/users/{uid}/grants")
def admin_drop_user_grants(uid: str, actor: CurrentUser = Depends(_require_ops), db: Session = Depends(get_db)) -> dict:
    """한 구성원의 Claude 연결을 모두 끊는다 — 노트북 분실처럼 계정은 두고 연결만 정리할 때."""
    u = _target(db, actor, uid)
    gs = list(db.scalars(select(OAuthGrant).where(OAuthGrant.user_id == u.id)))
    for g in gs:
        _drop(db, actor, u, g)
    db.commit()
    return {"dropped": len(gs)}
