import sys
from harness import SERVICES
sys.path.insert(0, str(SERVICES / "members"))
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from fastapi import FastAPI
from fastapi.testclient import TestClient
from labmate_common.db import Base, get_db
from labmate_common.security import hash_password
from labmate_common.tenancy import OrgMiddleware
from app import models
from app.routers import router

eng = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
Base.metadata.create_all(eng)
S = sessionmaker(bind=eng)
def _db():
    d = S()
    try: yield d
    finally: d.close()
app = FastAPI(); app.add_middleware(OrgMiddleware); app.include_router(router)
app.dependency_overrides[get_db] = _db
c = TestClient(app)

db = S()
def mk(email, role, deleg=False, must=False):
    u = models.User(email=email, name=email.split("@")[0], role=role, password_hash=hash_password("Passw0rd!x"),
                    must_change_password=must, delegated_admin=deleg)
    db.add(u); db.commit(); return u.id
ids = {k: mk(f"{k}@x.io", r, d) for k, r, d in [
    ("admin","admin",False),("prof","prof",False),("prof2","prof",False),("staff","staff",False),
    ("dele","master",True),("stu","master",False),("stu2","phd",False)]}
def login(k, pw="Passw0rd!x"):
    r = c.post("/login", json={"email": f"{k}@x.io", "password": pw}); assert r.status_code == 200, r.text; return r.json()
H = lambda t: {"Authorization": f"Bearer {t['access']}"}
ok = 0
def check(name, cond):
    global ok
    print(("PASS " if cond else "FAIL ") + name); ok += bool(cond)
    if not cond: raise SystemExit(1)

dele, staff, prof, admin, stu = login("dele"), login("staff"), login("prof"), login("admin"), login("stu")
# 1 escalation
check("위임학생 본인 role→admin 차단", c.patch(f"/users/{ids['dele']}", json={"role":"admin"}, headers=H(dele)).status_code == 403)
check("위임학생 교수 비번 초기화 차단(PATCH)", c.patch(f"/users/{ids['prof']}", json={"temp_password":"Hacked123!"}, headers=H(dele)).status_code == 403)
check("위임학생 교수 비번 초기화 차단(reset)", c.post(f"/users/{ids['prof']}/reset-password", json={"temp_password":"Hacked123!"}, headers=H(dele)).status_code == 403)
check("위임학생 교수 삭제 차단", c.delete(f"/users/{ids['prof']}", headers=H(dele)).status_code == 403)
check("위임학생 학생→prof 승격 차단", c.patch(f"/users/{ids['stu']}", json={"role":"prof"}, headers=H(dele)).status_code == 403)
check("위임학생 위임 부여 차단", c.patch(f"/users/{ids['stu']}", json={"delegated_admin":True}, headers=H(dele)).status_code == 403)
check("위임학생 학생 진급 허용", c.patch(f"/users/{ids['stu2']}", json={"role":"master"}, headers=H(dele)).status_code == 200)
check("위임학생 prof 계정 생성 차단", c.post("/users", json={"email":"n1@x.io","name":"n","role":"prof","temp_password":"Abcdefgh1"}, headers=H(dele)).status_code == 403)
check("staff admin 계정 생성 차단", c.post("/users", json={"email":"n2@x.io","name":"n","role":"admin","temp_password":"Abcdefgh1"}, headers=H(staff)).status_code == 403)
check("staff 위임 부여 차단(지도교수만)", c.patch(f"/users/{ids['stu']}", json={"delegated_admin":True}, headers=H(staff)).status_code == 403)
check("prof 위임 부여 허용", c.patch(f"/users/{ids['stu']}", json={"delegated_admin":True}, headers=H(prof)).status_code == 200)
check("staff 위임 해제도 차단", c.patch(f"/users/{ids['stu']}", json={"delegated_admin":False}, headers=H(staff)).status_code == 403)
c.patch(f"/users/{ids['stu']}", json={"delegated_admin":False}, headers=H(prof))
check("prof admin 승격 차단", c.patch(f"/users/{ids['staff']}", json={"role":"admin"}, headers=H(prof)).status_code == 403)
check("prof 다른 교수 수정 허용", c.patch(f"/users/{ids['prof2']}", json={"note":"x"}, headers=H(prof)).status_code == 200)
check("admin 전부 허용", c.patch(f"/users/{ids['prof2']}", json={"role":"admin"}, headers=H(admin)).status_code == 200)
check("같은 role 재전송은 통과", c.patch(f"/users/{ids['stu']}", json={"role":"master","note":"y"}, headers=H(dele)).status_code == 200)
check("본인 계정 관리경로 수정 차단", c.patch(f"/users/{ids['prof']}", json={"note":"z"}, headers=H(prof)).status_code == 403)
# 2 temp password required + pwc
check("임시비번 없이 생성 422", c.post("/users", json={"email":"n3@x.io","name":"n","role":"under"}, headers=H(admin)).status_code == 422)
r = c.post("/users", json={"email":"new@x.io","name":"new","role":"under","temp_password":"TempPw123!"}, headers=H(admin)); assert r.status_code == 201
new = login("new", "TempPw123!")
check("변경 전 토큰: /me 허용", c.get("/me", headers=H(new)).status_code == 200)
check("변경 전 토큰: 일반 API 거절", c.get("/users", headers=H(new)).status_code == 403)
cp = c.post("/change-password", json={"current_password":"TempPw123!","new_password":"NewPw12345!"}, headers=H(new))
check("비번 변경 → 새 토큰 발급", cp.status_code == 200 and cp.json().get("access"))
check("새 토큰으로 일반 API 허용", c.get("/users", headers={"Authorization": "Bearer " + cp.json()["access"]}).status_code == 200)
check("변경 전 refresh 무효", c.post("/refresh", json={"refresh": new["refresh"]}).status_code == 401)
check("새 refresh 유효", c.post("/refresh", json={"refresh": cp.json()["refresh"]}).status_code == 200)
# 4 revoke on reset/deactivate

s1 = login("stu")

c.patch(f"/users/{ids['stu']}", json={"temp_password":"Reset1234!"}, headers=H(admin))
check("관리자 초기화 후 기존 refresh 무효", c.post("/refresh", json={"refresh": s1["refresh"]}).status_code == 401)
dl = c.cookies.get("lm_dl")
s2 = login("stu2"); cookie = c.cookies.get("lm_dl")
check("다운로드 쿠키 유효", c.get("/uploads-auth", cookies={"lm_dl": cookie}).status_code == 204)

c.patch(f"/users/{ids['stu2']}", json={"active": False}, headers=H(admin))
check("비활성화 후 다운로드 쿠키 차단", c.get("/uploads-auth", cookies={"lm_dl": cookie}).status_code == 401)
# 3 IP
from app.routers import _client_ip
class R:
    def __init__(s, h): s.headers = h; s.client = type("c", (), {"host": "9.9.9.9"})()
check("XFF 무시, X-Real-IP 사용", _client_ip(R({"x-forwarded-for": "1.2.3.4", "x-real-ip": "5.6.7.8"})) == "5.6.7.8")
check("헤더 없으면 소켓 IP", _client_ip(R({"x-forwarded-for": "1.2.3.4"})) == "9.9.9.9")
# 5 sensitive
c.patch(f"/users/{ids['prof2']}", json={"bank_account":"123-456"}, headers=H(admin))
st = login("stu2b") if False else None
lst = c.get("/users", headers={"Authorization": "Bearer " + cp.json()["access"]}).json()
p2 = [u for u in lst if u["id"] == ids["prof2"]][0]
check("학생에게 계좌 비노출", p2["bank_account"] == "")
lst = c.get("/users", headers=H(admin)).json()
check("관리자에게 계좌 노출", [u for u in lst if u["id"] == ids["prof2"]][0]["bank_account"] == "123-456")
print(f"\n{ok} checks passed")
