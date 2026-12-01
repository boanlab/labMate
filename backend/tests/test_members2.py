import harness as h
from harness import check
c, S = h.make("members")
from app.models import User
from labmate_common.security import hash_password
from labmate_common.audit import AuditLog
db = S()
def mk(email, role, pw="Passw0rd!x", must=False, deleg=False, active=True, bank="", ):
    u = User(email=email, name=email.split("@")[0], role=role, password_hash=hash_password(pw), must_change_password=must,
             delegated_admin=deleg, active=active, bank_account=bank)
    db.add(u); db.commit(); return u.id
ids = {"admin": mk("admin@x.io","admin"), "prof": mk("prof@x.io","prof", bank="P-111"), "staff": mk("staff@x.io","staff"),
       "dele": mk("dele@x.io","master", deleg=True), "stu": mk("stu@x.io","master", bank="S-222"),
       "legacy": mk("legacy@x.io","under", pw="labmate123", must=True), "gone": mk("gone@x.io","phd", active=False)}
def login(k, pw="Passw0rd!x"):
    return c.post("/login", json={"email": f"{k}@x.io", "password": pw})
T = {k: login(k).json() for k in ("admin","prof","staff","dele","stu")}
Hh = lambda k: {"Authorization": "Bearer " + T[k]["access"]}
check("C1: 예전 기본 비밀번호 미로그인 계정 로그인 403", login("legacy", "labmate123").status_code == 403)
check("C1: 임시 비밀번호로 labmate123 발급 400", c.patch(f"/users/{ids['stu']}", json={"temp_password":"labmate123"}, headers=Hh("admin")).status_code == 400)
users = {u["email"]: u for u in c.get("/users", headers=Hh("dele")).json()}
check("C-mask: 위임 학생에게 교수 계좌 비노출", users["prof@x.io"]["bank_account"] == "")
check("C-mask: 위임 학생은 학생 계좌는 봄(관리 범위)", users["stu@x.io"]["bank_account"] == "S-222")
su = {u["email"]: u for u in c.get("/users", headers=Hh("stu")).json()}
check("C-mask: 학생에게 다른 계정의 첫 로그인 여부 비노출", su["legacy@x.io"]["must_change_password"] is False and su["legacy@x.io"]["last_login_at"] is None)
check("#27: 행정은 비활성 학생 계정을 봄", "gone@x.io" in {u["email"] for u in c.get("/users", headers=Hh("staff")).json()})
check("#27: 학생은 비활성 계정을 못 봄", "gone@x.io" not in su)
check("#27: 행정이 비활성 학생 재활성화", c.patch(f"/users/{ids['gone']}", json={"active": True}, headers=Hh("staff")).status_code == 200)
# /me 와 끊긴 세션
old_access = T["stu"]["access"]
cp = c.post("/change-password", json={"current_password":"Passw0rd!x","new_password":"NewPassw0rd!"}, headers=Hh("stu"))
check("C4: 비밀번호 변경 후 옛 access 로 /me → 401(쿠키 재발급 없음)", c.get("/me", headers={"Authorization": "Bearer " + old_access}).status_code == 401)
check("C4: 새 access 로 /me 200", c.get("/me", headers={"Authorization": "Bearer " + cp.json()["access"]}).status_code == 200)
# 날짜 지우기
c.patch(f"/users/{ids['gone']}", json={"exit_date": "2026-01-01"}, headers=Hh("admin"))
r = c.patch(f"/users/{ids['gone']}", json={"exit_date": None}, headers=Hh("admin"))
check("#32: 퇴실일 null 로 지우기", r.status_code == 200 and r.json()["exit_date"] is None)
# 감사로그
login("stu", "wrong-password")
with S() as d:
    acts = [a.action for a in d.query(AuditLog).all()]
check("감사: 로그인 성공·실패·차단 기록", "로그인" in acts and "로그인 실패" in acts and "로그인 차단" in acts)
print(f"\n{h.n} checks passed")
