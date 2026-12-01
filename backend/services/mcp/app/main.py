"""mcp-service — Claude 연결용 MCP 서버(Streamable HTTP, 상태 없음).

Claude(웹·데스크톱·모바일·Claude Code)에 `https://<LabMate 주소>/mcp` 를 커스텀 커넥터로 추가하면
처음 한 번 LabMate 로그인·허용 화면을 거쳐 그 사람 계정으로 연결된다.

프로토콜은 JSON-RPC 2.0 을 POST /mcp 한 곳에서 받아 JSON 으로 바로 답한다(SSE 스트림·세션 없음 —
도구가 모두 짧은 요청·응답이라 필요 없다). 인증은 OAuth 2.1 Bearer(members 가 발급한 MCP 전용 토큰).
"""
from __future__ import annotations

import json
import logging
from typing import Any

import jwt
import redis
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response

from labmate_common.config import settings
from labmate_common.security import decode_mcp_token, public_base_url

from .tools import TOOLS, run_tool
from .upstream import Ctx
from .uploadlink import router as upload_router

log = logging.getLogger("mcp")
SERVER_VERSION = "1.0.0"
PROTOCOLS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
REVOKED_PREFIX = "oauth:revoked:"      # members.oauth 와 같은 키
_redis = redis.from_url(settings.redis_url, decode_responses=True)

INSTRUCTIONS = """LabMate 는 연구실 그룹웨어다(연구과제·연구비·근태·휴가·전자결재·회의록·연구노트·자료실·자원예약·자산·인프라 등).
이 도구들은 연결한 사용자 본인의 계정·권한으로 동작한다 — 화면에서 못 하는 일은 여기서도 못 한다.
- 날짜는 한국 시간(KST) 기준 YYYY-MM-DD, 시각은 YYYY-MM-DDTHH:MM 이다. '오늘'이 애매하면 whoami 의 today 를 쓴다.
- 사람·과제는 이름이 아니라 id 로 다룬다. 이름만 알면 먼저 list_members·list_projects 로 id 를 찾는다.
- 결재 승인·반려, 휴가 신청, 지출 제출, 예약처럼 다른 사람에게 영향을 주거나 기록이 남는 일은 실행 전에
  사용자에게 내용을 보여 주고 확인을 받는다.
- 일정·항목 삭제(delete_item), 실적 확인, 공지·회의록 수정처럼 남의 화면에 바로 보이는 변경도 실행 전에 확인을 받는다.
- ask_mentor·mentor_review·mentor_weekly_review 는 연구실 비용으로 별도 AI 를 부른다 — 사용자가 'AI 멘토'를 원할 때만 쓰고,
  그 밖의 조언은 직접 하되 get_lab_principles 의 지도 지침을 참고한다.
- 파일 첨부: 내용을 글로 가진 파일은 attach_file(text), 그 밖의 파일(PDF·HWP·이미지 등)은 get_upload_link 로 링크를 만들어
  사용자에게 주거나(Claude Code 면 curl 로 직접) 올린다. 새 항목에 붙일 때는 항목을 먼저 만든다.
- 오류 메시지는 서비스가 준 한국어 설명이다. 권한 문제면 우회하지 말고 사용자에게 그대로 알린다."""


app = FastAPI(title="LabMate MCP Server", version=SERVER_VERSION, docs_url=None, redoc_url=None, openapi_url=None)
app.include_router(upload_router)      # /mcp-upload/<토큰> — 1회용 파일 업로드 링크


@app.get("/health")
def health():
    return {"status": "ok", "service": "mcp"}


def _resource_meta(request: Request) -> dict:
    base = public_base_url(request.headers)
    return {
        "resource": f"{base}/mcp",
        "authorization_servers": [base],
        "scopes_supported": ["labmate"],
        "bearer_methods_supported": ["header"],
        "resource_name": "LabMate",
    }


# RFC 9728 — 경로가 붙은 형태(/…/mcp)와 붙지 않은 형태 둘 다 답한다(클라이언트마다 찾는 곳이 다르다)
@app.get("/.well-known/oauth-protected-resource")
@app.get("/.well-known/oauth-protected-resource/mcp")
def protected_resource(request: Request):
    return _resource_meta(request)


def _unauthorized(request: Request, desc: str) -> Response:
    base = public_base_url(request.headers)
    return JSONResponse(
        {"jsonrpc": "2.0", "id": None, "error": {"code": -32001, "message": desc}},
        status_code=401,
        # 헤더는 latin-1 만 된다 — 한국어 설명은 본문에만 싣는다
        headers={"WWW-Authenticate": f'Bearer realm="labmate", error="invalid_token", '
                                     f'resource_metadata="{base}/.well-known/oauth-protected-resource/mcp"'},
    )


def _ctx_from(request: Request) -> Ctx | str:
    auth = request.headers.get("authorization", "")
    if not auth.lower().startswith("bearer "):
        return "LabMate 로그인이 필요합니다"
    try:
        c = decode_mcp_token(auth[7:].strip())
    except jwt.PyJWTError:
        return "만료되었거나 올바르지 않은 토큰입니다"
    if c.get("type") != "access" or not c.get("gid"):
        return "MCP 전용 토큰이 아닙니다"
    try:
        if _redis.exists(REVOKED_PREFIX + c["gid"]):
            return "끊긴 연결입니다 — 다시 연결하세요"
    except redis.RedisError:
        pass
    return Ctx(uid=c["sub"], role=c.get("role", ""), name=c.get("name", ""), delegated=bool(c.get("delegated_admin")),
               infra=bool(c.get("infra_manager")), org=c.get("org", "lab1"), tv=int(c.get("tv", 0) or 0),
               gid=c["gid"], base=public_base_url(request.headers))


def _err(mid: Any, code: int, msg: str) -> dict:
    return {"jsonrpc": "2.0", "id": mid, "error": {"code": code, "message": msg}}


async def _handle(msg: Any, ctx: Ctx) -> dict | None:
    if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0" or not isinstance(msg.get("method"), str):
        if isinstance(msg, dict) and "method" not in msg and ("result" in msg or "error" in msg):
            return None                     # 클라이언트의 응답(이 서버는 요청을 보내지 않으므로 무시)
        return _err(msg.get("id") if isinstance(msg, dict) else None, -32600, "잘못된 요청")
    mid, method, params = msg.get("id"), msg["method"], msg.get("params") or {}
    if "id" not in msg:                     # 알림(notifications/initialized 등) — 답하지 않는다
        return None
    if method == "initialize":
        want = params.get("protocolVersion", "")
        return {"jsonrpc": "2.0", "id": mid, "result": {
            "protocolVersion": want if want in PROTOCOLS else PROTOCOLS[0],
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": "labmate", "title": "LabMate", "version": SERVER_VERSION},
            "instructions": INSTRUCTIONS,
        }}
    if method == "ping":
        return {"jsonrpc": "2.0", "id": mid, "result": {}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": mid, "result": {"tools": [t.spec() for t in TOOLS.values() if t.visible(ctx)]}}
    if method == "tools/call":
        name = params.get("name", "")
        tool = TOOLS.get(name)
        if not tool or not tool.visible(ctx):
            return _err(mid, -32602, f"알 수 없는 도구: {name}")
        args = params.get("arguments") or {}
        if not isinstance(args, dict):
            return _err(mid, -32602, "arguments 는 객체여야 합니다")
        return {"jsonrpc": "2.0", "id": mid, "result": await run_tool(tool, ctx, args)}
    return _err(mid, -32601, f"지원하지 않는 메서드: {method}")


@app.post("/mcp")
async def mcp(request: Request) -> Response:
    ctx = _ctx_from(request)
    if isinstance(ctx, str):
        return _unauthorized(request, ctx)
    try:
        body = json.loads(await request.body())
    except ValueError:
        return JSONResponse(_err(None, -32700, "JSON 파싱 오류"), status_code=400)
    if isinstance(body, list):              # 배치(2025-03-26) — 아직 보내는 클라이언트가 있다
        out = [r for r in [await _handle(m, ctx) for m in body] if r is not None]
        return JSONResponse(out) if out else Response(status_code=202)
    res = await _handle(body, ctx)
    return JSONResponse(res) if res is not None else Response(status_code=202)


@app.get("/mcp")
@app.delete("/mcp")
def mcp_no_stream():
    # 서버가 먼저 보내는 메시지가 없어 SSE 스트림·세션을 열지 않는다(스펙상 405 로 알린다)
    return Response(status_code=405, headers={"Allow": "POST"})
