"""환경변수 기반 공통 설정."""
from __future__ import annotations

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    service_name: str = "service"
    env: str = "development"

    database_url: str = "postgresql+psycopg://labmate:labmate@localhost:5432/labmate"
    redis_url: str = "redis://localhost:6379/0"

    # JWT — 모든 서비스가 동일한 값을 공유해야 토큰 검증이 된다.
    jwt_secret: str = "dev-insecure-secret-change-me"
    jwt_algorithm: str = "HS256"
    access_token_minutes: int = 15
    refresh_token_days: int = 14
    # 첨부 다운로드 전용 쿠키의 수명(시간). 접근 토큰보다 길게 둬야 화면을 오래 열어 둔
    # 사용자가 첨부를 눌렀을 때 갑자기 막히지 않는다. 로그아웃하면 즉시 폐기된다.
    download_token_hours: int = 12

    # 외부에서 접속하는 주소(예: https://lab.example.ac.kr). Claude 연결(OAuth·MCP)이 자기 주소를 알려 줄 때 쓴다.
    # 비워 두면 요청의 Host·X-Forwarded-Proto 로 짐작한다 — 앞단에 HTTPS 프록시를 두면 꼭 적으세요.
    public_url: str = ""

    upload_dir: str = "/data/uploads"
    # 첨부 한 개당 상한(MB). gateway 의 client_max_body_size 보다 작아야 의미가 있다.
    max_upload_mb: int = 30

    # Web Push(VAPID) — 모든 서비스가 동일 키 공유. 미설정 시 푸시 비활성(인앱 알림은 정상).
    vapid_public_key: str = ""
    vapid_private_key: str = ""
    vapid_subject: str = "mailto:admin@labmate.local"

    # 첫 배포 자동 관리자 시드(.env의 ADMIN_EMAIL/ADMIN_PASSWORD)
    admin_email: str = "admin@example.com"
    admin_password: str = "labmate-admin-1234"

    @property
    def is_prod(self) -> bool:
        return self.env.lower() in ("production", "prod")


# 저장소에 공개된 예시·기본값 — 이대로 운영하면 누구나 토큰을 위조하거나 관리자로 로그인할 수 있다
PUBLIC_DEFAULTS = {
    "jwt_secret": {"dev-insecure-secret-change-me", "change-me-to-a-long-random-secret"},
    "admin_password": {"labmate-admin-1234"},
}


def insecure_settings(s: Settings) -> list[str]:
    return [k for k, vals in PUBLIC_DEFAULTS.items() if getattr(s, k) in vals]


settings = Settings()

if settings.is_prod and (_bad := insecure_settings(settings)):
    # 운영(ENV=production)에서 공개값으로 기동하지 않는다 — make env 가 무작위 값을 넣어 준다
    raise RuntimeError(f"ENV=production 인데 공개된 기본값을 쓰고 있습니다: {', '.join(_bad).upper()} — .env 에서 바꾸세요")
