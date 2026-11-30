"""관리자 계정 시드 — 관리자 계정이 없으면 .env(ADMIN_EMAIL/PASSWORD)로 생성(가입 없음)."""
from __future__ import annotations

from sqlalchemy import select

from labmate_common.config import PUBLIC_DEFAULTS, settings
from labmate_common.db import Base, SessionLocal, engine
from labmate_common.security import hash_password

from .models import User

ADMIN_NAME = "관리자"


def ensure_admin() -> bool:
    """관리자 계정이 하나도 없으면 .env 값으로 생성(멱등). 생성 시 True."""
    db = SessionLocal()
    try:
        if db.scalar(select(User).where(User.role == "admin")):
            return False
        db.add(User(
            email=settings.admin_email, name=ADMIN_NAME, role="admin",
            position="관리자", grade="",
            password_hash=hash_password(settings.admin_password),
            # 공개된 예시 비밀번호로 만들었으면 첫 로그인 때 바꾸게 한다
            must_change_password=settings.admin_password in PUBLIC_DEFAULTS["admin_password"],
            delegated_admin=False, org_id="lab1",
        ))
        db.commit()
        print(f"[seed] 관리자 계정 생성: {settings.admin_email}")
        return True
    finally:
        db.close()


def reset_admin() -> None:
    """관리자 복구 — .env(ADMIN_EMAIL) 관리자 계정을 활성화하고 비밀번호를 .env 값으로 되돌린다.

    관리자가 한 명뿐인데 비밀번호를 잊었거나 비활성화된 경우에 쓴다. 기존 세션은 모두 끊는다.
    """
    db = SessionLocal()
    try:
        u = db.scalar(select(User).where(User.email == settings.admin_email))
        if not u:
            print(f"[seed] {settings.admin_email} 계정이 없어 새로 만듭니다")
            db.close()
            ensure_admin()
            return
        u.role, u.active = "admin", True
        u.password_hash = hash_password(settings.admin_password)
        u.must_change_password = True                     # 복구 후 바로 바꾸게 한다
        u.token_version = (u.token_version or 0) + 1
        db.commit()
        try:                                              # 잠긴 뒤 복구하는 경우가 많다 — 계정 잠금도 푼다
            import redis
            redis.from_url(settings.redis_url).delete("auth:fail:id:" + u.email.lower())
        except Exception:  # noqa: BLE001
            pass
        print(f"[seed] 관리자 복구: {settings.admin_email} (첫 로그인 시 비밀번호 변경)")
    finally:
        db.close()


def run() -> None:
    Base.metadata.create_all(bind=engine)
    if not ensure_admin():
        print("[seed] 관리자 계정이 이미 있어 건너뜀")


if __name__ == "__main__":
    run()
