# 화면 세션(httpOnly 쿠키) — 화면에는 토큰이 본문으로 가지 않고, 쿠키로만 인증된다.
# 쿠키로 들어온 쓰기 요청은 화면 헤더(X-LM-Client: web)가 있어야 한다(CSRF). API 클라이언트(Bearer)는 그대로.
import sys
from harness import SERVICES
sys.path.insert(0, str(SERVICES / "members"))
import fakeredis
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.testclient import TestClient
from labmate_common.db import Base, get_db
from labmate_common.deps import CurrentUser, get_current_user
from labmate_common.security import hash_password
from labmate_common.tenancy import OrgMiddleware, current_org
from app import models, routers
from app.routers import router

routers._redis = fakeredis.FakeRedis(decode_responses=True)
eng = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
Base.metadata.create_all(eng)
S = sessionmaker(bind=eng)
def _db():
    d = S()
    try: yield d
    finally: d.close()

app = FastAPI()
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_credentials=False, allow_methods=["*"], allow_headers=["*"])
app.add_middleware(OrgMiddleware)
# 쿠키 경로(/api, /api/members)가 맞도록 게이트웨이와 같은 주소에 붙인다
app.include_router(router, prefix="/api/members")
app.dependency_overrides[get_db] = _db

@app.post("/api/other/write")          # 다른 서비스의 쓰기 API 대용
def other_write(u: CurrentUser = Depends(get_current_user)):
    return {"id": u.id, "org": current_org.get()}

@app.get("/api/other/read")
def other_read(u: CurrentUser = Depends(get_current_user)):
    return {"id": u.id}

db = S()
u = models.User(email="stu@x.io", name="stu", role="master", password_hash=hash_password("Passw0rd!x"), org_id="labX", must_change_password=False)
db.add(u); db.commit(); uid = u.id

WEB = {"X-LM-Client": "web"}
ok = n = 0
def check(name, cond):
    global ok, n
    n += 1; ok += bool(cond)
    print(("PASS " if cond else "FAIL ") + name)

# ── 화면 로그인 ──
c = TestClient(app)
r = c.post("/api/members/login", json={"email": "stu@x.io", "password": "Passw0rd!x"}, headers=WEB)
check("화면 로그인 200", r.status_code == 200)
check("화면 로그인: 본문에 토큰 없음", r.json()["access"] == "" and r.json()["refresh"] == "")
sc = r.headers.get_list("set-cookie")
def cookie(name): return next((x for x in sc if x.startswith(name + "=")), "")
check("접근 쿠키 httpOnly·Strict·path=/api", all(k in cookie("lm_at") for k in ("HttpOnly", "SameSite=strict", "Path=/api")))
check("갱신 쿠키 httpOnly·Strict·path=/api/members", all(k in cookie("lm_rt") for k in ("HttpOnly", "SameSite=strict", "Path=/api/members")))
check("다운로드 쿠키도 함께", "HttpOnly" in cookie("lm_dl"))

check("쿠키로 /me", c.get("/api/members/me").status_code == 200)
check("쿠키로 읽기(헤더 없어도)", c.get("/api/other/read").json().get("id") == uid)
w = c.post("/api/other/write", headers=WEB)
check("쿠키 + 화면 헤더로 쓰기", w.status_code == 200 and w.json()["id"] == uid)
check("쿠키 인증에서도 org 를 읽는다", w.json().get("org") == "labX")
check("화면 헤더 없는 쿠키 쓰기는 403(CSRF)", c.post("/api/other/write").status_code == 403)
check("화면 헤더 없는 쿠키 갱신은 403", c.post("/api/members/refresh").status_code == 403)

# ── 갱신: 접근 쿠키가 없어도 갱신 쿠키로 새 접근 쿠키 ──
c.cookies.delete("lm_at", path="/api")
check("접근 쿠키가 없으면 401", c.get("/api/other/read").status_code == 401)
r = c.post("/api/members/refresh", headers=WEB)
check("갱신 쿠키로 갱신 200, 본문에 토큰 없음", r.status_code == 200 and r.json()["access"] == "")
check("갱신 뒤 다시 읽기", c.get("/api/other/read").status_code == 200)

# ── 로그아웃: 쿠키를 지우고 갱신 토큰을 막는다 ──
rt = c.cookies.get("lm_rt", path="/api/members")
r = c.post("/api/members/logout", headers=WEB)
check("로그아웃 200", r.status_code == 200)
check("로그아웃: 접근·갱신 쿠키 삭제", c.cookies.get("lm_at", path="/api") is None and c.cookies.get("lm_rt", path="/api/members") is None)
check("로그아웃 뒤 읽기 401", c.get("/api/other/read").status_code == 401)
c2 = TestClient(app); c2.cookies.set("lm_rt", rt, path="/api/members")
check("로그아웃한 갱신 쿠키는 다시 못 씀", c2.post("/api/members/refresh", headers=WEB).status_code == 401)

# ── API 클라이언트(Bearer)는 그대로 ──
a = TestClient(app)
r = a.post("/api/members/login", json={"email": "stu@x.io", "password": "Passw0rd!x"})
tok = r.json()
check("API 로그인: 본문에 토큰", bool(tok["access"]) and bool(tok["refresh"]))
B = {"Authorization": f"Bearer {tok['access']}"}
check("Bearer 쓰기는 화면 헤더 없이도", TestClient(app).post("/api/other/write", headers=B).status_code == 200)
r = TestClient(app).post("/api/members/refresh", json={"refresh": tok["refresh"]})
check("API 갱신: 본문에 접근 토큰", r.status_code == 200 and bool(r.json()["access"]))

# ── 예전 화면(localStorage 토큰)에서 넘어오기: 본문 refresh + 화면 헤더 → 쿠키로 옮김 ──
m = TestClient(app)
r = m.post("/api/members/refresh", json={"refresh": tok["refresh"]}, headers=WEB)
check("옮기기: 본문에 토큰 없음", r.status_code == 200 and r.json()["access"] == "")
check("옮기기: 접근·갱신 쿠키 받음", m.cookies.get("lm_at", path="/api") and m.cookies.get("lm_rt", path="/api/members"))
check("옮긴 뒤 쿠키로 /me", m.get("/api/members/me").status_code == 200)

# ── 다른 출처에 쿠키 응답을 열어 주지 않는다 ──
r = c.get("/api/other/read", headers={"Origin": "https://evil.example", "Cookie": "lm_at=x"})
check("CORS: 자격증명 허용 안 함", r.headers.get("access-control-allow-credentials") != "true" and r.headers.get("access-control-allow-origin") != "https://evil.example")

print(f"\n{ok}/{n} checks passed")
sys.exit(0 if ok == n else 1)
