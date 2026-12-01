"""MCP 서버 — JSON-RPC 처리, 인증, 도구 목록·입력 검사, 토큰 통과 금지."""
import json

import jwt
import mcpstack as ms
from mcpstack import check

ms.user("pf", "prof", "김교수")
ms.user("st", "staff", "박행정")
ms.user("s1", "master", "이학생")
ms.user("ad", "admin", "관리자")
ms.user("dl", "phd", "최위임", delegated=True)
s1 = ms.Client("s1")
http = ms.http


def post(body, token=None, raw=False):
    h = {"Content-Type": "application/json"}
    if token is not None:
        h["Authorization"] = f"Bearer {token}"
    return http.post("/mcp", content=body if raw else json.dumps(body), headers=h)


# ── 인증 ──
r = post({"jsonrpc": "2.0", "id": 1, "method": "ping"})
check("토큰 없음 401", r.status_code == 401)
www = r.headers.get("www-authenticate", "")
check("401 에 resource_metadata 주소(외부 주소 기준)",
      'resource_metadata="https://lab.example/.well-known/oauth-protected-resource/mcp"' in www)
check("401 본문은 JSON-RPC 오류", r.json()["error"]["code"] == -32001)
check("서명이 다른 토큰 401", post({"jsonrpc": "2.0", "id": 1, "method": "ping"},
                              jwt.encode({"sub": "s1", "type": "access", "gid": "x", "aud": "labmate-mcp"}, "other-secret-0123456789012345678901234567", algorithm="HS256")).status_code == 401)
plain = ms.H("s1")["Authorization"][7:]
check("일반 API 토큰으로는 MCP 401(aud 없음)", post({"jsonrpc": "2.0", "id": 1, "method": "ping"}, plain).status_code == 401)
tok = ms.mcp_token("s1", "g-rev")
check("MCP 토큰 200", post({"jsonrpc": "2.0", "id": 1, "method": "ping"}, tok).status_code == 200)
ms.R.set("oauth:revoked:g-rev", "1")
check("끊은 연결(gid 폐기)은 토큰이 살아 있어도 401", post({"jsonrpc": "2.0", "id": 1, "method": "ping"}, tok).status_code == 401)
r = ms.svc["projects"].get("/projects", headers={"Authorization": f"Bearer {ms.mcp_token('s1')}"})
check("MCP 토큰을 서비스에 그대로 보내면 401(토큰 통과 금지)", r.status_code == 401)

meta = http.get("/.well-known/oauth-protected-resource/mcp").json()
check("보호 자원 메타데이터", meta["resource"] == "https://lab.example/mcp" and meta["authorization_servers"] == ["https://lab.example"])
check("경로 없는 메타데이터도", http.get("/.well-known/oauth-protected-resource").json() == meta)
check("GET /mcp 는 405(스트림 없음)", http.get("/mcp").status_code == 405)

# ── JSON-RPC ──
init = s1.rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}})
check("initialize: 요청한 버전을 지원하면 그대로", init["result"]["protocolVersion"] == "2025-06-18")
check("initialize: 도구 capability·instructions", "tools" in init["result"]["capabilities"] and "LabMate" in init["result"]["instructions"])
check("모르는 버전이면 최신으로", s1.rpc("initialize", {"protocolVersion": "1999-01-01"})["result"]["protocolVersion"] == "2025-11-25")
check("ping", s1.rpc("ping")["result"] == {})
check("알림(id 없음)은 202·본문 없음", s1.post({"jsonrpc": "2.0", "method": "notifications/initialized"}).status_code == 202)
check("클라이언트 응답 메시지는 무시(202)", s1.post({"jsonrpc": "2.0", "id": 9, "result": {}}).status_code == 202)
check("모르는 메서드 -32601", s1.rpc("resources/list")["error"]["code"] == -32601)
check("jsonrpc 필드 없으면 -32600", s1.post({"id": 1, "method": "ping"}).json()["error"]["code"] == -32600)
r = post("{not json", ms.mcp_token("s1"), raw=True)
check("JSON 파싱 오류 -32700", r.status_code == 400 and r.json()["error"]["code"] == -32700)
r = s1.post([{"jsonrpc": "2.0", "id": 1, "method": "ping"}, {"jsonrpc": "2.0", "method": "notifications/x"},
             {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "whoami", "arguments": {}}}])
check("배치: 알림은 빼고 요청 수만큼 답", [x["id"] for x in r.json()] == [1, 2])
check("알림만 있는 배치는 202", s1.post([{"jsonrpc": "2.0", "method": "notifications/x"}]).status_code == 202)

# ── 도구 목록·스키마 ──
tools = s1.rpc("tools/list")["result"]["tools"]
check("도구 스펙 모양(inputSchema·annotations)", all(t["inputSchema"]["type"] == "object" and t["inputSchema"]["additionalProperties"] is False
                                                 and set(t["annotations"]) >= {"readOnlyHint", "destructiveHint"} for t in tools))
check("required 는 모두 properties 안에", all(set(t["inputSchema"]["required"]) <= set(t["inputSchema"]["properties"]) for t in tools))
check("도구 이름 64자 이하·영문", all(len(t["name"]) <= 64 and t["name"].replace("_", "").isalnum() for t in tools))
check("쓰기 도구는 readOnlyHint=false", next(t for t in tools if t["name"] == "request_leave")["annotations"]["readOnlyHint"] is False)
check("삭제 도구는 destructiveHint", next(t for t in tools if t["name"] == "cancel_leave")["annotations"]["destructiveHint"] is True)

names = {u: ms.Client(u).names() for u in ("pf", "st", "s1", "ad", "dl")}
check("학생: 관리 도구 안 보임", not {"pending_hr_requests", "pay_expense", "leave_balances", "decide_attendance_fix"} & names["s1"])
check("학생: 연구 도구 보임", {"request_leave", "write_note", "create_task", "attach_file"} <= names["s1"])
check("교수: 관리 도구 보임", {"pending_hr_requests", "pay_expense", "decide_attendance_fix"} <= names["pf"])
check("위임 학생: 관리 도구 보임", {"pending_hr_requests", "pay_expense"} <= names["dl"])
check("관리자: 근태·휴가·연구 도구 안 보임", not {"attendance", "request_leave", "write_note", "create_task"} & names["ad"])
check("관리자도 공통 도구는 보임", {"whoami", "list_members", "list_approvals"} <= names["ad"])
check("교수 도구가 학생보다 많다", len(names["pf"]) > len(names["s1"]))

# ── 도구 호출 검사 ──
e = s1.rpc("tools/call", {"name": "pending_hr_requests", "arguments": {}})
check("숨긴 도구를 이름으로 불러도 -32602(목록과 같은 규칙)", e["error"]["code"] == -32602)
check("없는 도구 -32602", s1.rpc("tools/call", {"name": "nope"})["error"]["code"] == -32602)
check("arguments 가 객체가 아니면 -32602", s1.rpc("tools/call", {"name": "whoami", "arguments": [1]})["error"]["code"] == -32602)
check("필수 입력 빠짐 → isError", "필수 입력" in s1.fail("get_project"))
check("모르는 입력 → isError", "알 수 없는 입력: bogus" in s1.fail("whoami", bogus=1))
check("날짜 형식 오류 → isError", "YYYY-MM-DD" in s1.fail("request_leave", type="연차", start_date="내일", end_date="2026-12-01"))
msg = s1.fail("get_project", project_id="none")
check("서비스 거절은 HTTP 상태·한국어 설명과 함께 isError", "HTTP 404" in msg)

# ── 서비스 호출: 사용자 본인 권한의 새 내부 토큰 ──
ms.router.calls.clear()
me = s1.call("whoami")
check("whoami: 토큰의 사용자", me["id"] == "s1" and me["role"] == "master" and me["name"] == "이학생")
svc_, method, path, auth = ms.router.calls[0]
claims = jwt.decode(auth[7:], options={"verify_signature": False})
check("서비스에는 MCP 토큰이 아닌 내부 접근 토큰(aud 없음)", "aud" not in claims and claims["type"] == "access" and claims["sub"] == "s1")
check("내부 토큰은 짧게(1시간 이하)", claims["exp"] - claims["iat"] <= 3600)
check("내부 토큰에 MCP 토큰 문자열이 들어가지 않음", s1.token not in auth)
dl_claims = None
ms.router.calls.clear()
ms.Client("dl").call("whoami")
dl_claims = jwt.decode(ms.router.calls[0][3][7:], options={"verify_signature": False})
check("위임 여부도 내부 토큰에 그대로", dl_claims.get("delegated_admin") is True)

ms.done()
