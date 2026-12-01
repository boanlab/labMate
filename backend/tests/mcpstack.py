"""MCP 단위 테스트 도우미 — MCP 서버와 서비스 7개를 한 프로세스의 메모리 SQLite 위에 함께 띄운다.

harness.make() 는 서비스 하나만 띄우지만, MCP 도구는 여러 서비스를 차례로 부르므로(휴가 = attendance → projects 결재 등)
전부 필요하다. 서비스마다 패키지 이름이 `app` 이라 그대로는 한 프로세스에 못 올리므로 각각을 `lm_<서비스>` 라는
이름의 패키지로 불러온다(서비스 코드의 상대 import 는 그 이름 아래에서 풀린다).

  - DB: 모든 서비스가 같은 메모리 SQLite 하나를 쓴다(테이블 이름이 겹치지 않는다).
  - Redis: fakeredis(폐기 표시·1회용 링크·로그인 실패 횟수 등).
  - 서비스 간 이벤트는 돌지 않는다(LM_EVENTS_OFF) — 각 서비스가 직접 답하는 것만 본다.
  - MCP → 서비스 호출: upstream.transport 에 주소(<svc>-service)별로 그 서비스 ASGI 앱을 꽂는다. 실제 경로·토큰·
    권한 검사를 그대로 거친다(가짜 응답 없음).

쓰기:
    import mcpstack as ms
    ms.user("pf", "prof"); ms.user("s1", "master")
    c = ms.Client("s1")                    # 그 사람의 MCP 토큰으로 /mcp 를 부르는 클라이언트
    c.call("whoami")                       # → 도구 결과(JSON 이면 파싱해서)
"""
from __future__ import annotations

import atexit
import importlib
import importlib.util
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SVC_DIR = ROOT / "services"
SERVICES = ("members", "projects", "funds", "attendance", "boards", "resource", "mentor")

# ── 설정은 labmate_common.config 를 처음 import 하기 전에 ──
UPLOADS = tempfile.mkdtemp(prefix="lm-mcp-uploads-")
atexit.register(shutil.rmtree, UPLOADS, ignore_errors=True)
os.environ.update({
    "DATABASE_URL": "sqlite://",
    "SERVICE_NAME": "projects",                     # 업로드는 projects 가 받는다 → /uploads/projects/<파일>
    "UPLOAD_DIR": os.path.join(UPLOADS, "projects"),
    "MCP_UPLOADS_DIR": UPLOADS,
    "PUBLIC_URL": "https://lab.example",            # 외부 주소(401 안내·업로드 링크)
})
sys.path.insert(0, str(ROOT / "libs" / "common"))

import fakeredis  # noqa: E402
import redis  # noqa: E402

_server = fakeredis.FakeServer()


def _fake_from_url(url, **kw):  # noqa: ARG001
    return fakeredis.FakeRedis(server=_server, decode_responses=kw.get("decode_responses", False))


redis.from_url = _fake_from_url
redis.Redis.from_url = staticmethod(_fake_from_url)
R = _fake_from_url("", decode_responses=True)       # 테스트가 직접 보는 Redis

from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402
from sqlalchemy.pool import StaticPool  # noqa: E402

import labmate_common.db as _db  # noqa: E402

_db.engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool, future=True)
_db.SessionLocal = sessionmaker(bind=_db.engine, autoflush=False, expire_on_commit=False, future=True)
Session = _db.SessionLocal


def _load(svc: str, pkg: str):
    spec = importlib.util.spec_from_file_location(pkg, SVC_DIR / svc / "app" / "__init__.py",
                                                  submodule_search_locations=[str(SVC_DIR / svc / "app")])
    mod = importlib.util.module_from_spec(spec)
    sys.modules[pkg] = mod
    spec.loader.exec_module(mod)
    return importlib.import_module(pkg + ".main")


APPS = {svc: _load(svc, f"lm_{svc}").app for svc in SERVICES}
_db.Base.metadata.create_all(_db.engine)

mcp_main = _load("mcp", "lm_mcp")
tools = importlib.import_module("lm_mcp.tools")
upstream = importlib.import_module("lm_mcp.upstream")
uploadlink = importlib.import_module("lm_mcp.uploadlink")
tools.UPLOADS_DIR = UPLOADS

import httpx  # noqa: E402


class _Router(httpx.AsyncBaseTransport):
    """http://<svc>-service:8000/… → 그 서비스의 ASGI 앱."""

    def __init__(self):
        self._t = {f"{s}-service": httpx.ASGITransport(app=a) for s, a in APPS.items()}
        self.calls: list[tuple[str, str, str, str]] = []      # (서비스, 메서드, 경로, Authorization)

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        host = request.url.host
        self.calls.append((host.removesuffix("-service"), request.method, request.url.path,
                           request.headers.get("authorization", "")))
        return await self._t[host].handle_async_request(request)


router = _Router()
upstream.transport = router
for s in SERVICES:
    os.environ.pop(f"MCP_UPSTREAM_{s.upper()}", None)

from labmate_common import events as _ev  # noqa: E402

# 운영에서 lifespan 이 띄우는 소비자들(각 서비스 main.py 와 같음)
_CONSUMERS = [
    (_ev.APPROVAL_STREAM, "funds", importlib.import_module("lm_funds.sync").on_approval),
    (_ev.PROJECT_STREAM, "funds-periods", importlib.import_module("lm_funds.periods").on_project),
    (_ev.APPROVAL_STREAM, "attendance", importlib.import_module("lm_attendance.sync").on_approval),
]


def pump() -> int:
    """서비스 간 이벤트를 한 바퀴 돌린다(outbox → Stream → 소비자). 운영의 백그라운드 루프 대신 테스트가 부른다."""
    total = 0
    for _ in range(5):                      # 소비하다 새 이벤트가 생기면 한 번 더
        moved = _ev.relay_once(R, session_factory=Session)
        for stream, group, fn in _CONSUMERS:
            ok, bad = _ev.consume_once(stream, group, fn, r=R, block_ms=1, session_factory=Session)
            assert not bad, f"이벤트 처리 실패: {stream}/{group}"
            total += ok
        if not moved:
            break
    return total


from fastapi.testclient import TestClient  # noqa: E402

from labmate_common.security import create_access_token, create_mcp_access_token  # noqa: E402

http = TestClient(mcp_main.app, base_url="https://lab.example")
svc = {s: TestClient(a) for s, a in APPS.items()}              # 서비스를 직접 부를 때(준비·확인용)

User = importlib.import_module("lm_members.models").User

DELEGATED: set[str] = set()


def user(uid: str, role: str, name: str | None = None, *, delegated: bool = False, infra: bool = False) -> str:
    with Session() as d:
        d.add(User(id=uid, email=f"{uid}@lab.example", name=name or uid, role=role, password_hash="x",
                   must_change_password=False, delegated_admin=delegated, infra_manager=infra))
        d.commit()
    if delegated:
        DELEGATED.add(uid)
    return uid


def _row(uid: str):
    with Session() as d:
        return d.get(User, uid)


def H(uid: str) -> dict:
    """서비스를 직접 부를 때 쓰는 일반 접근 토큰 헤더."""
    u = _row(uid)
    return {"Authorization": "Bearer " + create_access_token(sub=u.id, role=u.role, name=u.name,
                                                             delegated=u.delegated_admin, infra=u.infra_manager)}


def mcp_token(uid: str, gid: str | None = None) -> str:
    u = _row(uid)
    return create_mcp_access_token(sub=u.id, role=u.role, name=u.name, delegated=u.delegated_admin,
                                   infra=u.infra_manager, org="lab1", tv=0, gid=gid or f"g-{uid}")


class ToolFailed(AssertionError):
    pass


class Client:
    """한 사람의 Claude 연결. rpc() 는 JSON-RPC 응답 그대로, call() 은 도구 결과."""

    def __init__(self, uid: str, gid: str | None = None, token: str | None = None):
        self.uid = uid
        self.token = token or mcp_token(uid, gid)
        self._id = 0

    def post(self, body):
        return http.post("/mcp", content=json.dumps(body), headers={"Authorization": f"Bearer {self.token}",
                                                                    "Content-Type": "application/json"})

    def rpc(self, method: str, params: dict | None = None) -> dict:
        self._id += 1
        r = self.post({"jsonrpc": "2.0", "id": self._id, "method": method, "params": params or {}})
        assert r.status_code == 200, (r.status_code, r.text)
        return r.json()

    def names(self) -> set[str]:
        return {t["name"] for t in self.rpc("tools/list")["result"]["tools"]}

    # 도구 입력에 name 이 있어서(create_project 등) 도구 이름 인자는 _tool 로 받는다
    def raw(self, _tool: str, **args) -> dict:
        """도구 결과(content·isError) 그대로."""
        res = self.rpc("tools/call", {"name": _tool, "arguments": args})
        if "error" in res:
            raise ToolFailed(f"{_tool}: {res['error']['message']}")
        return res["result"]

    def call(self, _tool: str, **args):
        """성공하면 결과(JSON 이면 파싱), 실패(isError)면 ToolFailed."""
        out = self.raw(_tool, **args)
        text = out["content"][0].get("text", "") if out["content"] else ""
        if out["isError"]:
            raise ToolFailed(text)
        try:
            return json.loads(text)
        except ValueError:
            return text

    def fail(self, _tool: str, **args) -> str:
        """실패해야 하는 호출 — 오류 글을 돌려준다(성공하면 ToolFailed)."""
        out = self.raw(_tool, **args)
        if not out["isError"]:
            raise ToolFailed(f"{_tool} 이 성공해 버렸습니다: {out['content'][0].get('text', '')[:200]}")
        return out["content"][0]["text"]


n = 0


def check(name: str, cond) -> None:
    global n
    print(("PASS " if cond else "FAIL ") + name)
    if not cond:
        raise SystemExit(1)
    n += 1


def done() -> None:
    print(f"\n{n} checks passed")
