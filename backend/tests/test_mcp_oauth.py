"""Claude 연결 OAuth — 등록 → 동의 → 코드 교환(PKCE) → MCP 호출 → refresh 회전 → 끊기. members 와 MCP 서버를 함께 띄워 본다."""
import base64
import hashlib
import secrets
from urllib.parse import parse_qs, urlparse

import mcpstack as ms
from mcpstack import check

ms.user("ad", "admin", "관리자")
ms.user("pf", "prof", "김교수")
ms.user("st", "staff", "박행정")
ms.user("s1", "master", "이학생")
ms.user("s2", "phd", "정학생")
m = ms.svc["members"]
CB = "https://claude.ai/api/mcp/auth_callback"


def pkce():
    v = secrets.token_urlsafe(48)
    return v, base64.urlsafe_b64encode(hashlib.sha256(v.encode()).digest()).rstrip(b"=").decode()


def register(uris=(CB,), name="Claude", ip="10.0.0.1"):
    return m.post("/oauth/register", json={"redirect_uris": list(uris), "client_name": name}, headers={"X-Real-IP": ip})


def connect(uid, cid, redirect=CB):
    """사용자가 허용 화면에서 '허용' → 코드 → 토큰."""
    v, ch = pkce()
    r = m.post("/oauth/approve", json={"client_id": cid, "redirect_uri": redirect, "code_challenge": ch, "state": "st8",
                                       "resource": "https://lab.example/mcp"}, headers=ms.H(uid))
    assert r.status_code == 200, r.text
    q = parse_qs(urlparse(r.json()["redirect"]).query)
    return m.post("/oauth/token", data={"grant_type": "authorization_code", "code": q["code"][0], "redirect_uri": redirect,
                                        "client_id": cid, "code_verifier": v}), q


meta = m.get("/oauth/metadata").json()
check("인가 서버 메타데이터: S256·공개 클라이언트", meta["code_challenge_methods_supported"] == ["S256"]
      and meta["token_endpoint_auth_methods_supported"] == ["none"])
check("메타데이터 주소는 외부 주소 기준", meta["token_endpoint"] == "https://lab.example/api/members/oauth/token")

# ── 등록 ──
r = register()
check("동적 등록 201", r.status_code == 201 and r.json()["client_id"].startswith("lmc_"))
cid = r.json()["client_id"]
check("http 외부 주소는 등록 거절", register(["http://evil.example/cb"]).status_code == 400)
check("localhost http 는 허용(Claude Code)", register(["http://localhost:33418/callback"]).status_code == 201)
check("fragment 있는 주소 거절", register(["https://x.example/cb#a"]).status_code == 400)
check("client_credentials 요청 거절", m.post("/oauth/register", json={"redirect_uris": [CB], "grant_types": ["client_credentials"]},
                                         headers={"X-Real-IP": "10.0.0.9"}).status_code == 400)
codes = [register(ip="10.9.9.9").status_code for _ in range(31)]
check("같은 IP 시간당 30번 넘게 등록하면 429", codes[:30] == [201] * 30 and codes[30] == 429)

# ── 동의 화면 ──
check("동의 화면 정보: 클라이언트 이름·돌아갈 곳", m.get(f"/oauth/clients/{cid}", params={"redirect_uri": CB}, headers=ms.H("s1")).json()["name"] == "Claude")
check("등록 안 된 돌려보낼 주소는 400", m.get(f"/oauth/clients/{cid}", params={"redirect_uri": "https://evil.example/cb"},
                                         headers=ms.H("s1")).status_code == 400)
check("로그인 안 하면 동의 불가", m.post("/oauth/approve", json={"client_id": cid, "redirect_uri": CB, "code_challenge": "x" * 43}).status_code in (401, 403))
r = m.post("/oauth/approve", json={"client_id": cid, "redirect_uri": CB, "code_challenge": "x" * 43, "state": "s", "deny": True}, headers=ms.H("s1"))
check("거절하면 access_denied 로 돌려보냄(state 유지)", "error=access_denied" in r.json()["redirect"] and "state=s" in r.json()["redirect"])
check("plain PKCE 거절", m.post("/oauth/approve", json={"client_id": cid, "redirect_uri": CB, "code_challenge": "x" * 43,
                                                     "code_challenge_method": "plain"}, headers=ms.H("s1")).status_code == 400)
check("MCP 가 아닌 resource 거절", m.post("/oauth/approve", json={"client_id": cid, "redirect_uri": CB, "code_challenge": "x" * 43,
                                                            "resource": "https://lab.example/api"}, headers=ms.H("s1")).status_code == 400)

# ── 코드 교환 ──
v, ch = pkce()
r = m.post("/oauth/approve", json={"client_id": cid, "redirect_uri": CB, "code_challenge": ch}, headers=ms.H("s1"))
code = parse_qs(urlparse(r.json()["redirect"]).query)["code"][0]
bad = m.post("/oauth/token", data={"grant_type": "authorization_code", "code": code, "redirect_uri": CB, "client_id": cid, "code_verifier": "wrong"})
check("code_verifier 틀리면 invalid_grant", bad.status_code == 400 and bad.json()["error"] == "invalid_grant")
again = m.post("/oauth/token", data={"grant_type": "authorization_code", "code": code, "redirect_uri": CB, "client_id": cid, "code_verifier": v})
check("코드는 한 번만(틀린 시도에도 소모됨)", again.status_code == 400)

tok, q = connect("s1", cid)
check("토큰 발급(state 그대로)", tok.status_code == 200 and q["state"] == ["st8"])
t = tok.json()
check("access·refresh·Bearer·15분", t["token_type"] == "Bearer" and t["expires_in"] == 900 and t["refresh_token"])
check("토큰 응답은 캐시 금지(RFC 6749 §5.1)", tok.headers.get("cache-control") == "no-store")
c = ms.Client("s1", token=t["access_token"])
check("발급받은 토큰으로 MCP 호출 — 본인", c.call("whoami")["id"] == "s1")
check("이 토큰은 일반 API 에 안 통함", ms.svc["projects"].get("/projects", headers={"Authorization": "Bearer " + t["access_token"]}).status_code == 401)

grants = m.get("/oauth/grants", headers=ms.H("s1")).json()
check("마이페이지: 연결 1개", len(grants) == 1 and grants[0]["client_name"] == "Claude")
tok2, _ = connect("s1", cid)
check("같은 클라이언트로 다시 연결해도 연결은 하나", len(m.get("/oauth/grants", headers=ms.H("s1")).json()) == 1)

# ── refresh 회전 ──
rt = tok2.json()["refresh_token"]
r1 = m.post("/oauth/token", data={"grant_type": "refresh_token", "refresh_token": rt, "client_id": cid})
check("refresh → 새 토큰", r1.status_code == 200 and r1.json()["refresh_token"] != rt)
check("새 access 로 MCP 호출", ms.Client("s1", token=r1.json()["access_token"]).call("whoami")["id"] == "s1")
check("다른 클라이언트 id 로 refresh 거절", m.post("/oauth/token", data={"grant_type": "refresh_token", "refresh_token": r1.json()["refresh_token"],
                                                                        "client_id": "lmc_other"}).status_code == 400)
r2 = m.post("/oauth/token", data={"grant_type": "refresh_token", "refresh_token": rt, "client_id": cid})
check("쓴 refresh 를 다시 내면 거절", r2.status_code == 400 and "끊었습니다" in r2.json()["error_description"])
check("…그리고 연결 자체를 끊음(탈취 대응)", m.get("/oauth/grants", headers=ms.H("s1")).json() == [])
check("끊긴 연결의 access 토큰은 MCP 에서 바로 401", ms.Client("s1", token=r1.json()["access_token"]).post(
    {"jsonrpc": "2.0", "id": 1, "method": "ping"}).status_code == 401)
check("access 토큰을 refresh 로 쓰면 거절", m.post("/oauth/token", data={"grant_type": "refresh_token", "refresh_token": t["access_token"]}).status_code == 400)
check("모르는 grant_type", m.post("/oauth/token", data={"grant_type": "password"}).json()["error"] == "unsupported_grant_type")

# ── 클라이언트가 끊기(RFC 7009) ──
tok3, _ = connect("s1", cid)
check("revoke 200", m.post("/oauth/revoke", data={"token": tok3.json()["refresh_token"]}).status_code == 200)
check("revoke 후 MCP 401", ms.Client("s1", token=tok3.json()["access_token"]).post({"jsonrpc": "2.0", "id": 1, "method": "ping"}).status_code == 401)
check("모르는 토큰 revoke 도 200", m.post("/oauth/revoke", data={"token": "garbage"}).status_code == 200)

# ── 마이페이지에서 끊기 ──
tok4, _ = connect("s1", cid)
gid = m.get("/oauth/grants", headers=ms.H("s1")).json()[0]["id"]
check("남의 연결은 못 끊음", m.delete(f"/oauth/grants/{gid}", headers=ms.H("s2")).status_code == 404)
check("내 연결 끊기 204", m.delete(f"/oauth/grants/{gid}", headers=ms.H("s1")).status_code == 204)
check("끊은 뒤 MCP 401", ms.Client("s1", token=tok4.json()["access_token"]).post({"jsonrpc": "2.0", "id": 1, "method": "ping"}).status_code == 401)

# ── 관리 화면에서 끊기 ──
tok5, _ = connect("s2", cid)
tok6, _ = connect("pf", cid)
check("행정: 학생 연결은 보임, 교수 연결은 안 보임", {g["user_id"] for g in m.get("/oauth/admin/grants", headers=ms.H("st")).json()} == {"s2"})
check("학생은 관리 목록 403", m.get("/oauth/admin/grants", headers=ms.H("s1")).status_code == 403)
pf_gid = next(g["id"] for g in m.get("/oauth/admin/grants", headers=ms.H("ad")).json() if g["user_id"] == "pf")
check("행정이 교수 연결 끊기 거절", m.delete(f"/oauth/admin/grants/{pf_gid}", headers=ms.H("st")).status_code in (403, 404))
check("행정이 학생 연결 모두 끊기", m.delete("/oauth/admin/users/s2/grants", headers=ms.H("st")).json() == {"dropped": 1})
check("관리 화면에서 끊은 연결도 MCP 바로 401", ms.Client("s2", token=tok5.json()["access_token"]).post(
    {"jsonrpc": "2.0", "id": 1, "method": "ping"}).status_code == 401)
check("교수 연결은 그대로", ms.Client("pf", token=tok6.json()["access_token"]).call("whoami")["id"] == "pf")

# ── 비밀번호 초기화 → refresh 불가 ──
tok7, _ = connect("s2", cid)
check("비밀번호 초기화", m.post("/users/s2/reset-password", json={"temp_password": "Temp-pass-1234"}, headers=ms.H("pf")).status_code == 200)
r = m.post("/oauth/token", data={"grant_type": "refresh_token", "refresh_token": tok7.json()["refresh_token"], "client_id": cid})
check("초기화 뒤 refresh 거절(다시 연결해야 함)", r.status_code == 400)
v, ch = pkce()
r = m.post("/oauth/approve", json={"client_id": cid, "redirect_uri": CB, "code_challenge": ch}, headers=ms.H("s2"))
code = parse_qs(urlparse(r.json()["redirect"]).query).get("code", [""])[0]
r = m.post("/oauth/token", data={"grant_type": "authorization_code", "code": code, "redirect_uri": CB, "client_id": cid, "code_verifier": v})
check("임시 비밀번호 상태에서는 새 연결도 거절", r.status_code == 400)

# ── localhost 클라이언트(Claude Code): 포트가 바뀌어도 ──
lc = register(["http://localhost:33418/callback"], "Claude Code", ip="10.0.0.2").json()["client_id"]
tok8, _ = connect("s1", lc, "http://localhost:51234/callback")
check("localhost 는 포트가 달라도 같은 주소로 봄", tok8.status_code == 200)
check("localhost 경로가 다르면 거절", m.get(f"/oauth/clients/{lc}", params={"redirect_uri": "http://localhost:1/other"},
                                         headers=ms.H("s1")).status_code == 400)

ms.done()
