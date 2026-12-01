"""각 서비스 API 호출 — 요청한 사용자의 권한 그대로.

Claude 가 낸 MCP 토큰은 여기서 끝난다. 서비스에는 그 사용자의 짧은 내부 접근 토큰을 새로 만들어 보낸다
(토큰 통과 금지). 그래서 권한 판단은 전부 각 서비스가 평소처럼 한다 — 이 서버가 따로 권한을 두지 않는다.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any

import httpx

from labmate_common.security import create_access_token

# 서비스 주소 — 컴포즈 네트워크 이름. 테스트·다른 배치에서는 MCP_UPSTREAM_<SVC> 로 바꾼다.
SERVICES = ("members", "projects", "funds", "attendance", "boards", "resource", "mentor")

# 테스트가 ASGI 앱을 바로 꽂을 수 있게 열어 둔다(None 이면 실제 네트워크)
transport: httpx.AsyncBaseTransport | None = None


def base_url(svc: str) -> str:
    return os.environ.get(f"MCP_UPSTREAM_{svc.upper()}", f"http://{svc}-service:8000")


class UpstreamError(Exception):
    def __init__(self, status: int, detail: str):
        super().__init__(detail)
        self.status = status
        self.detail = detail


def _detail(r: httpx.Response) -> str:
    try:
        d = r.json().get("detail")
    except Exception:  # noqa: BLE001
        return r.text[:300] or f"HTTP {r.status_code}"
    if isinstance(d, list):          # 검증 오류(422) — 어느 필드가 왜 틀렸는지
        return "; ".join(f"{'.'.join(str(x) for x in e.get('loc', [])[1:])}: {e.get('msg', '')}" for e in d)[:500]
    return str(d or f"HTTP {r.status_code}")


@dataclass
class Ctx:
    """도구 하나를 실행하는 동안의 사용자 문맥."""
    uid: str
    role: str
    name: str
    delegated: bool
    infra: bool
    org: str
    tv: int
    gid: str = ""          # 이 Claude 연결(끊으면 업로드 링크도 막힌다)
    base: str = ""         # 외부 주소(업로드 링크용)

    @property
    def manager(self) -> bool:
        return self.role in ("prof", "staff") or self.delegated

    def _token(self) -> str:
        return create_access_token(sub=self.uid, role=self.role, name=self.name, delegated=self.delegated,
                                   infra=self.infra, org=self.org, tv=self.tv)

    async def call(self, svc: str, method: str, path: str, *, params: dict | None = None, json: Any = None,
                   files: list[tuple[str, bytes]] | None = None) -> Any:
        if svc not in SERVICES:
            raise UpstreamError(400, f"알 수 없는 서비스: {svc}")
        clean = {k: v for k, v in (params or {}).items() if v is not None and v != ""}
        async with httpx.AsyncClient(base_url=base_url(svc), transport=transport, timeout=300 if svc == "mentor" else 30) as c:
            r = await c.request(method, path, params=clean, json=json,
                                files=[("files", (n, b)) for n, b in files] if files else None,
                                headers={"Authorization": f"Bearer {self._token()}"})
        if r.status_code >= 400:
            raise UpstreamError(r.status_code, _detail(r))
        if r.status_code == 204 or not r.content:
            return None
        try:
            return r.json()
        except ValueError:
            return r.text

    async def get(self, svc: str, path: str, **params) -> Any:
        return await self.call(svc, "GET", path, params=params)
