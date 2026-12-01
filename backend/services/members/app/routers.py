"""인증 + 사용자(구성원) 관리 라우터."""
from __future__ import annotations

import time

import jwt
import redis
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from labmate_common.config import settings
from labmate_common.db import get_db
from labmate_common.audit import record
from labmate_common.deps import ACCESS_COOKIE, REFRESH_COOKIE, CurrentUser, get_current_user, get_current_user_pending, is_web
from labmate_common.events import USER_STREAM, emit
from labmate_common.security import (
    create_access_token,
    create_download_token,
    create_refresh_token,
    decode_token,
    hash_password,
    verify_password,
)

from . import schemas
from .models import ROLE_POSITION, ROLES, User, UserPref

router = APIRouter()
_redis = redis.from_url(settings.redis_url, decode_responses=True)
BLACKLIST_PREFIX = "auth:bl:"


def _blacklisted(jti: str) -> bool:
    try:
        return bool(_redis.exists(BLACKLIST_PREFIX + jti))
    except redis.RedisError:
        return False  # redis 장애 시 통과(가용성 우선)


DL_COOKIE = "lm_dl"

# ── 로그인 시도 제한 ──
# 제한이 없으면 비밀번호를 무제한으로 시도할 수 있다. 계정 기준과 IP 기준을 함께 센다.
#  · 계정 기준 — 특정 사람을 노린 대입
#  · IP 기준  — 여러 계정을 훑는 대입
# 성공하면 그 계정의 카운터는 지운다. 잠금은 자동으로 풀린다(관리자 개입 불필요).
FAIL_PREFIX = "auth:fail:"
MAX_FAILS_ACCOUNT = 5
MAX_FAILS_IP = 20
LOCK_SECONDS = 300


def _client_ip(request: Request) -> str:
    """실제 접속 IP. 게이트웨이가 덮어쓰는 X-Real-IP 만 믿는다.

    X-Forwarded-For 첫 값은 클라이언트가 마음대로 넣을 수 있어(게이트웨이는 뒤에 덧붙일 뿐)
    요청마다 바꾸면 IP 기준 잠금을 피해 간다.
    """
    real = request.headers.get("x-real-ip", "").strip()
    return real or (request.client.host if request.client else "-")


def _fail_keys(email: str, ip: str) -> tuple[str, str]:
    return FAIL_PREFIX + "id:" + email.lower(), FAIL_PREFIX + "ip:" + ip


def _login_locked(email: str, ip: str) -> int:
    """잠겨 있으면 남은 초, 아니면 0. redis 장애 시에는 막지 않는다(로그인 자체가 불가해지므로)."""
    try:
        ka, ki = _fail_keys(email, ip)
        na, ni = _redis.get(ka), _redis.get(ki)
        if na and int(na) >= MAX_FAILS_ACCOUNT:
            return max(1, _redis.ttl(ka))
        if ni and int(ni) >= MAX_FAILS_IP:
            return max(1, _redis.ttl(ki))
    except (redis.RedisError, ValueError):
        return 0
    return 0


def _note_login_fail(email: str, ip: str) -> None:
    try:
        for k in _fail_keys(email, ip):
            if _redis.incr(k) == 1:
                _redis.expire(k, LOCK_SECONDS)
    except redis.RedisError:
        pass


def _clear_login_fails(email: str, ip: str) -> None:
    try:
        _redis.delete(*_fail_keys(email, ip))
    except redis.RedisError:
        pass


def _clear_account_fails(email: str) -> None:
    """계정 기준 잠금만 푼다 — 관리자가 비밀번호를 초기화하면 바로 로그인할 수 있게."""
    try:
        _redis.delete(_fail_keys(email, "")[0])
    except redis.RedisError:
        pass


def _now_iso() -> str:
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).isoformat()


def _revoke_sessions(user: User) -> None:
    """지금까지 발급된 refresh·다운로드 토큰을 모두 무효로 만든다(비밀번호 변경·초기화·비활성화)."""
    user.token_version = (user.token_version or 0) + 1


def _token_revoked(user: User, claims: dict) -> bool:
    return int(claims.get("tv", 0) or 0) != (user.token_version or 0)


def _access_for(user: User) -> str:
    return create_access_token(
        sub=user.id, role=user.role, name=user.name, delegated=user.delegated_admin,
        infra=user.infra_manager, org=user.org_id, must_change=user.must_change_password,
        tv=user.token_version or 0,
    )


def _issue_dl_cookie(response: Response, user: User) -> None:
    """첨부 다운로드용 httpOnly 쿠키 발급 — 스크립트가 읽을 수 없고 API 에도 통하지 않는다."""
    response.set_cookie(
        DL_COOKIE,
        create_download_token(sub=user.id, tv=user.token_version or 0),
        max_age=settings.download_token_hours * 3600,
        httponly=True,
        samesite="lax",
        secure=settings.is_prod,     # 앞단이 https 인 운영에서만 secure
        path="/",                    # 로그아웃(/api/...)에서도 읽고 지워야 한다
    )


def _revoke_dl_cookie(request: Request, response: Response) -> None:
    """쿠키를 지우고, 남아 있는 토큰도 만료까지 블랙리스트에 올린다."""
    _blacklist(request.cookies.get(DL_COOKIE))
    response.delete_cookie(DL_COOKIE, path="/")


# ── 화면 세션 쿠키 ──
# 화면은 토큰을 받지 않는다. 접근·갱신 토큰을 httpOnly 쿠키로만 주어 스크립트(XSS 포함)가 읽지 못하게 한다.
# 스크립트·QA 같은 API 클라이언트(X-LM-Client: web 헤더 없음)는 지금처럼 본문으로 토큰을 받는다.
_ACCESS_PATH = "/api"
_REFRESH_PATH = "/api/members"


def _set_access_cookie(response: Response, access: str) -> None:
    response.set_cookie(ACCESS_COOKIE, access, max_age=settings.access_token_minutes * 60,
                        httponly=True, samesite="strict", secure=settings.is_prod, path=_ACCESS_PATH)


def _set_session(request: Request, response: Response, user: User, *, refresh_token: str | None = None) -> tuple[str, str]:
    """로그인·비밀번호 변경: 세 쿠키(접근·갱신·다운로드)를 모두 주고, 본문에 실을 (access, refresh) 를 돌려준다."""
    access = _access_for(user)
    refresh = refresh_token or create_refresh_token(sub=user.id, tv=user.token_version or 0)
    _set_access_cookie(response, access)
    response.set_cookie(REFRESH_COOKIE, refresh, max_age=settings.refresh_token_days * 86400,
                        httponly=True, samesite="strict", secure=settings.is_prod, path=_REFRESH_PATH)
    _issue_dl_cookie(response, user)
    return ("", "") if is_web(request) else (access, refresh)


def _clear_session(response: Response) -> None:
    response.delete_cookie(ACCESS_COOKIE, path=_ACCESS_PATH)
    response.delete_cookie(REFRESH_COOKIE, path=_REFRESH_PATH)


def _blacklist(raw: str | None) -> None:
    if not raw:
        return
    try:
        claims = decode_token(raw)
        jti, exp = claims.get("jti"), claims.get("exp")
        if jti and exp:
            _redis.setex(BLACKLIST_PREFIX + jti, max(1, int(exp - time.time())), "1")
    except (jwt.PyJWTError, redis.RedisError):
        pass


def _can_manage_users(user: CurrentUser, db: Session) -> bool:
    if user.role in ("admin", "staff", "prof"):
        return True
    row = db.get(User, user.id)
    return bool(row and row.delegated_admin)


def _require_manage(user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)) -> CurrentUser:
    if not _can_manage_users(user, db):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "구성원 관리 권한이 없습니다")
    return user


# ── 권한상승 방지 ──
# 구성원 관리는 교수·관리자·행정·위임 학생이 모두 할 수 있지만, 할 수 있는 범위는 다르다.
#  · admin         — 모든 계정
#  · prof          — admin 계정을 제외한 모든 계정
#  · staff·위임 학생 — 학생 계정(phd·master·under)만. 역할도 학생 역할 사이에서만(진급).
#  · 위임·인프라 권한 부여/해제는 교수·관리자·행정만(위임 학생은 못 한다).
# 누구도 이 경로로 자기 계정을 바꾸지 못한다(본인 정보는 /me, 비밀번호는 /change-password).
STUDENT_ROLES = ("phd", "master", "under")
LEGACY_DEFAULT_PASSWORD = "labmate123"   # 예전 기본 임시 비밀번호 — 로그인·발급 모두 거부
GRANT_FIELDS = ("delegated_admin", "infra_manager")
PRIV_FIELDS = ("role",) + GRANT_FIELDS


def _check_temp_password(pw: str) -> None:
    if pw == LEGACY_DEFAULT_PASSWORD:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "예전 기본 임시 비밀번호는 쓸 수 없습니다 — 다른 값을 넣으세요")


def _manageable_roles(actor: CurrentUser) -> tuple[str, ...]:
    if actor.role == "admin":
        return ROLES
    if actor.role == "prof":
        return tuple(r for r in ROLES if r != "admin")
    return STUDENT_ROLES


def _guard_target(actor: CurrentUser, target: User, *, changes: dict | None = None) -> None:
    if target.id == actor.id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "본인 계정은 여기서 바꿀 수 없습니다(마이페이지를 이용하세요)")
    allowed = _manageable_roles(actor)
    if target.role not in allowed:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "이 계정을 관리할 권한이 없습니다")
    if actor.role not in ("prof", "admin", "staff") and target.delegated_admin:
        # 위임 학생끼리 서로의 비밀번호 초기화·비활성화로 다른 랩장 계정을 넘겨받지 못하게
        raise HTTPException(status.HTTP_403_FORBIDDEN, "다른 위임(랩장) 계정은 지도교수·행정만 관리할 수 있습니다")
    if changes:
        if actor.role not in ("prof", "admin", "staff") and any(k in changes for k in GRANT_FIELDS):
            raise HTTPException(status.HTTP_403_FORBIDDEN, "위임·인프라 권한은 교수/행정/관리자만 바꿀 수 있습니다")
        if actor.role not in ("prof", "admin") and "delegated_admin" in changes:
            # 위임은 연구과제 관리 등 행정보다 넓은 권한을 포함한다 — 부여·해제는 지도교수만
            raise HTTPException(status.HTTP_403_FORBIDDEN, "위임(랩장) 권한은 지도교수만 부여·해제할 수 있습니다")
        if "role" in changes and changes["role"] not in allowed:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "그 역할을 부여할 권한이 없습니다")


# ───────────────────────── 인증 ─────────────────────────
@router.post("/login", response_model=schemas.TokenOut)
def login(body: schemas.LoginIn, request: Request, response: Response, db: Session = Depends(get_db)):
    ip = _client_ip(request)
    if (wait := _login_locked(body.email, ip)):
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            f"로그인 시도가 너무 많습니다. {max(1, wait // 60)}분 뒤에 다시 시도하거나 관리자에게 비밀번호 재설정을 요청하세요.",
            headers={"Retry-After": str(wait)},
        )
    # 이메일은 대소문자를 가리지 않는다(대문자로 입력하면 로그인이 안 되던 문제)
    user = db.scalar(select(User).where(func.lower(User.email) == body.email.lower()))
    if not user or not user.active or not verify_password(body.password, user.password_hash):
        _note_login_fail(body.email, ip)
        # 감사로그는 있는 계정에만 남긴다 — 없는 이메일로 기록을 마구 채우지 못하게(잠금은 그대로 센다)
        if user:
            who = CurrentUser(id=user.id, role="", name=user.name)
            record(db, who, "로그인 실패", user.email, ip)
            if _login_locked(body.email, ip):
                record(db, who, "로그인 잠금", user.email, ip)
            db.commit()
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "이메일 또는 비밀번호가 올바르지 않습니다")
    if user.must_change_password and body.password == LEGACY_DEFAULT_PASSWORD:
        # 예전 기본 임시 비밀번호는 모두가 안다 — 첫 로그인 전 계정을 남이 먼저 차지하지 못하게 막는다
        record(db, CurrentUser(id=user.id, role=user.role, name=user.name), "로그인 차단", body.email, "기본 임시 비밀번호")
        db.commit()
        raise HTTPException(status.HTTP_403_FORBIDDEN, "기본 임시 비밀번호는 더 이상 쓸 수 없습니다 — 관리자에게 임시 비밀번호 재발급을 요청하세요")
    _clear_login_fails(body.email, ip)
    from datetime import datetime, timezone
    user.last_login_at = datetime.now(timezone.utc)
    record(db, CurrentUser(id=user.id, role=user.role, name=user.name), "로그인", user.email, ip)
    db.commit()
    access, refresh = _set_session(request, response, user)
    return schemas.TokenOut(access=access, refresh=refresh, must_change_password=user.must_change_password)


@router.post("/refresh", response_model=schemas.AccessOut)
def refresh(request: Request, response: Response, body: schemas.RefreshIn | None = None, db: Session = Depends(get_db)):
    """본문의 refresh(API 클라이언트) 또는 갱신 쿠키(화면). 쿠키로 오면 새 접근 토큰도 쿠키로만 준다."""
    raw = body.refresh if body and body.refresh else None
    from_cookie = raw is None
    if from_cookie:
        raw = request.cookies.get(REFRESH_COOKIE)
        if raw and not is_web(request):
            raise HTTPException(status.HTTP_403_FORBIDDEN, "요청 출처를 확인할 수 없습니다")
    if not raw:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "로그인이 필요합니다")
    try:
        claims = decode_token(raw)
    except jwt.PyJWTError:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "유효하지 않은 refresh 토큰")
    if claims.get("type") != "refresh" or _blacklisted(claims.get("jti", "")):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "사용할 수 없는 토큰")
    user = db.get(User, claims["sub"])
    if not user or not user.active:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "사용자를 찾을 수 없습니다")
    if _token_revoked(user, claims):      # 비밀번호 변경·초기화 이전 세션
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "다시 로그인하세요")
    _issue_dl_cookie(response, user)
    access = _access_for(user)
    if is_web(request):
        # 화면: 쿠키로만. 예전 화면(localStorage)에서 넘어오는 첫 갱신이면 갱신 토큰도 쿠키로 옮겨 준다.
        _set_access_cookie(response, access)
        if not from_cookie:
            response.set_cookie(REFRESH_COOKIE, raw, max_age=max(1, int(claims["exp"] - time.time())),
                                httponly=True, samesite="strict", secure=settings.is_prod, path=_REFRESH_PATH)
        return schemas.AccessOut(access="")
    return schemas.AccessOut(access=access)


@router.post("/logout", response_model=schemas.MessageOut)
def logout(request: Request, response: Response, body: schemas.RefreshIn | None = None):
    """갱신 토큰(본문 또는 쿠키)을 만료까지 막고 세션 쿠키를 지운다. 쿠키는 남의 사이트가 지우게 두어도 해가 없다."""
    _blacklist(body.refresh if body and body.refresh else None)
    _blacklist(request.cookies.get(REFRESH_COOKIE))
    _clear_session(response)
    _revoke_dl_cookie(request, response)
    return schemas.MessageOut(detail="로그아웃되었습니다")


@router.get("/uploads-auth", include_in_schema=False)
def uploads_auth(request: Request, db: Session = Depends(get_db)) -> Response:
    """gateway auth_request 전용 — 첨부 열람 가능 여부만 204/401 로 답한다."""
    raw = request.cookies.get(DL_COOKIE)
    if not raw:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "로그인이 필요합니다")
    try:
        claims = decode_token(raw)
    except jwt.PyJWTError:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "만료되었거나 올바르지 않은 인증입니다")
    if claims.get("type") != "download" or _blacklisted(claims.get("jti", "")):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "사용할 수 없는 인증입니다")
    user = db.get(User, claims.get("sub", ""))
    if not user or not user.active or _token_revoked(user, claims):   # 비활성화·비밀번호 초기화 즉시 차단
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "사용할 수 없는 인증입니다")
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/me", response_model=schemas.UserOut)
def me(response: Response, user: CurrentUser = Depends(get_current_user_pending), db: Session = Depends(get_db)):
    row = db.get(User, user.id)
    if not row or not row.active:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "사용자 없음")
    if user.tv != (row.token_version or 0):
        # 비밀번호 변경·초기화로 끊긴 세션의 access 토큰 — 다운로드 쿠키를 새로 주지 않는다
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "다시 로그인하세요")
    _issue_dl_cookie(response, row)      # 화면을 새로 열 때마다 다운로드 쿠키도 되살린다
    return row


@router.patch("/me", response_model=schemas.UserOut)
def update_me(body: schemas.MeUpdate, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    """본인 프로필 수정(이름·연락처·학번). 역할·권한은 변경 불가."""
    row = db.get(User, user.id)
    if not row:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "사용자 없음")
    for k, v in body.model_dump(exclude_unset=True).items():
        setattr(row, k, v)
    db.commit()
    db.refresh(row)
    return row


@router.post("/change-password", response_model=schemas.TokenOut)
def change_password(
    body: schemas.ChangePasswordIn,
    request: Request,
    response: Response,
    user: CurrentUser = Depends(get_current_user_pending),
    db: Session = Depends(get_db),
):
    """비밀번호 변경 — 다른 기기의 기존 세션은 모두 끊고, 이 기기에는 새 토큰을 준다."""
    row = db.get(User, user.id)
    if not row or not row.active or user.tv != (row.token_version or 0):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "다시 로그인하세요")   # 비활성화·끊긴 세션으로 새 토큰을 받지 못하게
    if not verify_password(body.current_password, row.password_hash):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "현재 비밀번호가 올바르지 않습니다")
    if body.new_password == body.current_password:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "새 비밀번호가 기존과 동일합니다")
    row.password_hash = hash_password(body.new_password)
    row.must_change_password = False
    _revoke_sessions(row)
    record(db, user, "비밀번호 변경", row.name, "")
    db.commit()
    access, refresh = _set_session(request, response, row)
    return schemas.TokenOut(access=access, refresh=refresh, must_change_password=False)


# ───────────────────────── 구성원 관리 ─────────────────────────
# 구성원 관리 권한이 없는 사람에게는 내려보내지 않는 항목(계좌·생년월일·과학기술인번호)
SENSITIVE_FIELDS = {"bank_account", "birth", "researcher_no"}


@router.get("/users", response_model=list[schemas.UserOut])
def list_users(user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    manager = _can_manage_users(user, db)
    mine = set(_manageable_roles(user)) if manager else set()
    rows = list(db.scalars(select(User).order_by(User.created_at)))
    out = []
    for r in rows:
        own = r.id == user.id
        in_scope = own or r.role in mine          # 내가 관리할 수 있는 계정
        # 비활성(오프보딩) 구성원은 관리 범위 안에서만 보인다 — 행정이 비활성화한 학생을 행정이 되살릴 수 있게
        if not r.active and not in_scope:
            continue
        o = schemas.UserOut.model_validate(r)
        if not in_scope:
            # 관리 범위 밖이면 민감 항목과 계정 상태(첫 로그인 전인지·마지막 로그인)를 비운다
            o = o.model_copy(update={**{k: (None if k == "birth" else "") for k in SENSITIVE_FIELDS},
                                     "must_change_password": False, "last_login_at": None})
        out.append(o)
    return out


@router.get("/directory", response_model=list[schemas.DirectoryOut])
def directory(_: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    """이름 표시용 명부 — 비활성(퇴사) 구성원 포함, 연락처 제외.

    구성원 목록(/users)은 학생에게 퇴사자를 감추므로 id→이름 조회는 이쪽을 쓴다.
    """
    return list(db.scalars(select(User).order_by(User.name)))


@router.post("/users", response_model=schemas.UserOut, status_code=201)
def create_user(body: schemas.UserCreate, actor: CurrentUser = Depends(_require_manage), db: Session = Depends(get_db)):
    if body.role not in ROLES:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"role 은 {ROLES} 중 하나")
    if body.role not in _manageable_roles(actor):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "그 역할의 계정을 만들 권한이 없습니다")
    _check_temp_password(body.temp_password)
    body.email = body.email.lower()
    if db.scalar(select(User).where(func.lower(User.email) == body.email)):
        raise HTTPException(status.HTTP_409_CONFLICT, "이미 존재하는 이메일")
    profile = body.model_dump(exclude={"email", "name", "role", "temp_password"})
    # 직급·인건비등급은 역할에서 자동 파생(역할이 단일 기준)
    profile["position"] = profile["grade"] = ROLE_POSITION.get(body.role, "")
    user = User(
        email=body.email, name=body.name, role=body.role,
        password_hash=hash_password(body.temp_password), must_change_password=True,
        **profile,
    )
    db.add(user)
    record(db, actor, "구성원 추가", body.name, body.email)
    db.commit()
    db.refresh(user)
    return user


@router.patch("/users/{user_id}", response_model=schemas.UserOut)
def update_user(user_id: str, body: schemas.UserUpdate, actor: CurrentUser = Depends(_require_manage), db: Session = Depends(get_db)):
    user = db.get(User, user_id)
    if not user:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "사용자 없음")
    data = body.model_dump(exclude_unset=True)
    tmp = data.pop("temp_password", None)
    if "role" in data and data["role"] not in ROLES:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "유효하지 않은 role")
    # 권한상승 방지 — 값이 실제로 바뀌는 권한 항목만 따진다(폼이 같은 값을 다시 보내는 경우 허용)
    changes = {k: v for k, v in data.items() if getattr(user, k, None) != v}
    _guard_target(actor, user, changes=changes)
    if tmp is not None and len(tmp) < 8:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "임시 비밀번호는 8자 이상이어야 합니다")
    if tmp:
        _check_temp_password(tmp)
    for k, v in data.items():
        setattr(user, k, v)
    if any(k in changes for k in PRIV_FIELDS):
        # 역할·위임·인프라 권한이 바뀌면 그 사람의 세션을 끊는다 — 옛 권한이 실린 토큰을 refresh 로 계속 받지 않게.
        # (다른 서비스는 access 토큰의 권한을 믿으므로 남은 access 토큰 수명(최대 15분)만큼은 옛 권한이 남는다)
        _revoke_sessions(user)
    # 임시 비밀번호 입력 시 비밀번호 초기화 + 첫 로그인 변경 강제 + 기존 세션 종료
    if tmp:
        user.password_hash = hash_password(tmp)
        user.must_change_password = True
        _revoke_sessions(user)
        _clear_account_fails(user.email)
        record(db, actor, "비밀번호 초기화", user.name, "")
        emit(db, USER_STREAM, {"type": "password_reset", "user_id": user.id, "org": user.org_id, "at": _now_iso()})
    # 역할 변경 시 직급·인건비등급도 함께 갱신(역할이 단일 기준)
    user.position = user.grade = ROLE_POSITION.get(user.role, "")
    # 비활성화(오프보딩) 시 퇴실일 자동 기록 / 재활성화 시 해제
    if "active" in data:
        from datetime import date as _date
        if data["active"] is False:
            _revoke_sessions(user)
            # 퇴실하면 위임·인프라 권한도 내려놓는다 — 재활성화(재입학 등) 때 옛 권한이 그대로 되살아나지 않게
            if user.delegated_admin or user.infra_manager:
                record(db, actor, "퇴실로 권한 해제", user.name, f"위임={user.delegated_admin} 인프라={user.infra_manager}")
                user.delegated_admin = False
                user.infra_manager = False
            emit(db, USER_STREAM, {"type": "deactivated", "user_id": user.id, "org": user.org_id,
                                   "at": _now_iso()})   # 푸시 구독 정리
            if not user.exit_date:
                user.exit_date = _date.today()
        elif data["active"] is True:
            user.exit_date = None
            emit(db, USER_STREAM, {"type": "reactivated", "user_id": user.id, "org": user.org_id, "at": _now_iso()})
    detail = ", ".join(f"{k}={v}" if k in PRIV_FIELDS + ("active",) else k for k, v in changes.items())
    record(db, actor, "구성원 수정", user.name, detail)
    db.commit()
    db.refresh(user)
    return user


@router.post("/users/{user_id}/reset-password", response_model=schemas.MessageOut)
def reset_password(user_id: str, body: schemas.ResetPasswordIn, actor: CurrentUser = Depends(_require_manage), db: Session = Depends(get_db)):
    """관리자 비밀번호 초기화 — 임시 비밀번호 발급 + 강제 변경 플래그 ON."""
    user = db.get(User, user_id)
    if not user:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "사용자 없음")
    _guard_target(actor, user)
    _check_temp_password(body.temp_password)
    user.password_hash = hash_password(body.temp_password)
    user.must_change_password = True
    _revoke_sessions(user)
    _clear_account_fails(user.email)
    record(db, actor, "비밀번호 초기화", user.name, "")
    # 폰 분실 등으로 초기화했다면 그 기기의 푸시도 끊는다(새로 로그인하면 다시 구독된다)
    emit(db, USER_STREAM, {"type": "password_reset", "user_id": user.id, "org": user.org_id, "at": _now_iso()})
    db.commit()
    return schemas.MessageOut(detail=f"{user.name} 비밀번호가 초기화되었습니다(첫 로그인 시 변경 필요)")


@router.delete("/users/{user_id}", status_code=204)
def delete_user(user_id: str, actor: CurrentUser = Depends(_require_manage), db: Session = Depends(get_db)):
    """구성원 삭제 — 본인 불가, 위임 학생은 교수·행정·관리자 계정 삭제 불가(권한상승 방지)."""
    user = db.get(User, user_id)
    if not user:
        return
    if user.id == actor.id:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "본인 계정은 삭제할 수 없습니다")
    if actor.role not in ("prof", "admin"):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "계정 삭제는 지도교수·관리자만 할 수 있습니다 — 퇴실은 '비활성화'를 쓰세요")
    _guard_target(actor, user)
    if user.last_login_at:
        # 한 번이라도 쓴 계정을 지우면 결재·근태·인건비·노트에 이름 없는 기록이 남는다 — 비활성화로 보존
        raise HTTPException(status.HTTP_409_CONFLICT, "사용 이력이 있는 계정은 삭제할 수 없습니다 — 비활성화(퇴실)하세요")
    record(db, actor, "구성원 삭제", user.name, user.email)
    emit(db, USER_STREAM, {"type": "deleted", "user_id": user.id, "org": user.org_id, "at": _now_iso()})
    db.delete(user)
    db.commit()


# ───────────────────────── 화면 설정(사용자별) ─────────────────────────
# 표 컬럼 폭처럼 "이 사람이 이렇게 보고 싶다"는 값. 브라우저가 아니라 계정에 붙여
# 두면 다른 PC 에서 접속해도 같은 화면으로 시작한다.

@router.get("/prefs")
def list_prefs(user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)) -> dict:
    rows = db.scalars(select(UserPref).where(UserPref.user_id == user.id))
    return {r.key: r.value for r in rows}


@router.put("/prefs/{key}")
def set_pref(key: str, body: schemas.PrefIn, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)) -> dict:
    if len(key) > 60:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "설정 키가 너무 깁니다")
    row = db.get(UserPref, (user.id, key))
    if body.value is None or (isinstance(body.value, (dict, list)) and not body.value):
        if row:                                   # 빈 값은 저장하지 않고 지운다(기본값으로 되돌리기)
            db.delete(row); db.commit()
        return {"key": key, "value": None}
    if row:
        row.value = body.value
    else:
        db.add(UserPref(user_id=user.id, key=key, value=body.value))
    db.commit()
    return {"key": key, "value": body.value}
