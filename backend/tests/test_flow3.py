import harness as h
from harness import H, check
from datetime import date
E, PF, S1, ST = H("st","staff"), H("pf","prof"), H("s1","master"), H("st","staff")
# ── funds
c, S = h.make("funds")
from app.periods import on_project
from labmate_common.configstore import Setting
with S() as d: on_project(d, {"type":"grant","project_id":"G","start":"2026-01-01","end":"2027-12-31","year_start":"2026-01-01","year_end":"2026-12-31","seq":1}); d.add(Setting(key="expense_approval", value=True)); d.commit()
c.post("/budgets/set", json={"project_id":"G","category":"재료비","allocated":1000,"year_no":1,"reason":"x"}, headers=E)
F = [{"name":"r","url":"/uploads/r.pdf"}]
a = c.post("/expenses", json={"project_id":"G","category":"재료비","title":"a","amount":600,"claim_date":"2026-05-01","files":F}, headers=E)
b = c.post("/expenses", json={"project_id":"G","category":"재료비","title":"b","amount":600,"claim_date":"2026-05-02","files":F}, headers=E)
check("F5: 결재 중 600 이 있으면 두 번째 600 은 409(예약)", a.status_code == 201 and b.status_code == 409)
check("F5: 이월도 결재 중 금액을 뺀 잔액(400)까지만", c.post("/budgets/carryover", json={"project_id":"G","category":"재료비","from_year":1,"amount":500,"reason":"x"}, headers=PF).status_code == 409)
check("F8: 간접비 이월 400", c.post("/budgets/carryover", json={"project_id":"G","category":"간접비","from_year":1,"amount":1,"reason":"x"}, headers=PF).status_code == 400)
check("F8: 없는 연차(9차) 편성 400", c.post("/budgets/set", json={"project_id":"G","category":"재료비","allocated":1,"year_no":9}, headers=E).status_code == 400)
check("F8: 음수 집행 422", c.post("/expenses", json={"project_id":"G","category":"재료비","title":"n","amount":-5}, headers=E).status_code == 422)
check("F8: 음수 편성 422", c.post("/budgets/set", json={"project_id":"G","category":"재료비","allocated":-1,"year_no":1}, headers=E).status_code == 422)
# ── attendance
c2, S2 = h.make("attendance")
from app.models import Leave, LeaveBalance, Attendance
sat = date(2027, 3, 6)
check("T1: 토요일 반차 400", c2.post("/leaves", json={"type":"반차","start_date":sat.isoformat(),"end_date":sat.isoformat()}, headers=S1).status_code == 400)
check("T1: 여러 날 반차 400", c2.post("/leaves", json={"type":"반차","start_date":"2027-03-08","end_date":"2027-03-09"}, headers=S1).status_code == 400)
nxt = date.today().year + 1
with S2() as d:
    d.add(LeaveBalance(uid="s2", granted=15, used=7)); d.add(Leave(uid="s2", type="연차", start_date=date(date.today().year,1,5), end_date=date(date.today().year,1,6), days=2, status="승인")); d.commit()
c2.post(f"/leaves/balances/reset-year?granted=15&year={date.today().year}", headers=PF)
with S2() as d: check("T1: 새해 초기화가 그 해 승인 휴가(2일)는 사용으로 남김", d.get(LeaveBalance, "s2").used == 2)
import app.routers as _ar
_real_today = _ar._today
for fake, want in ((date(date.today().year, 12, 10), 0), (date(date.today().year, 6, 10), 2)):
    _ar._today = lambda f=fake: f                      # 연도를 비우면 12월엔 다음 해, 그 밖엔 올해가 대상
    c2.post("/leaves/balances/reset-year?granted=15", headers=PF)
    with S2() as d: check(f"T1: 연도 비움 · {fake.month}월 실행 → {'다음 해' if fake.month == 12 else '올해'} 기준(사용 {want}일)", d.get(LeaveBalance, "s2").used == want)
_ar._today = _real_today
with S2() as d:
    d.add(Attendance(uid="s1", date=date.today(), check_in="09:00", session_start="09:00", status="업무 중")); d.commit()
r = c2.post("/attendance/correct", json={"uid":"s1","date":date.today().isoformat(),"check_in":"08:30","check_out":"","status":"업무 중","reason":"출근 누락"}, headers=PF).json()
check("T1: 오늘 출근만 정정 → 세션이 고친 출근부터 이어짐", r["session_start"] == "08:30")
# ── boards: version, reassign by staff, line dedupe
c3, S3 = h.make("boards")
ap = c3.post("/approvals", json={"type":"일반","title":"품의","content":"<p>100만</p>","approver_ids":["pf"]}, headers=S1).json()
seen = ap["version"]
u = c3.put(f"/approvals/{ap['id']}", json={"type":"일반","title":"품의","content":"<p>900만</p>","approver_ids":["pf","pf"]}, headers=S1).json()
check("B3: 진행 중 내용 수정 → 판 증가, 결재선 중복 제거", u["version"] == seen + 1 and len(u["steps"]) == 1)
check("B3: 옛 판으로 결재 409", c3.post(f"/approvals/{ap['id']}/decide", json={"decision":"승인","comment":"","version":seen}, headers=PF).status_code == 409)
check("B3: 새 판으로 결재 200", c3.post(f"/approvals/{ap['id']}/decide", json={"decision":"승인","comment":"","version":u["version"]}, headers=PF).status_code == 200)
ap2 = c3.post("/approvals", json={"type":"일반","title":"t","content":"","approver_ids":["gone"]}, headers=S1).json()
check("B5: 행정이 퇴실자 차례 문서를 넘김", c3.post(f"/approvals/{ap2['id']}/reassign", json={"uid":"pf"}, headers=ST).status_code == 200)
check("B5: 무관한 학생은 403", c3.post(f"/approvals/{ap2['id']}/reassign", json={"uid":"x"}, headers=H("s9","master")).status_code == 403)
# ── projects: removed participant
c4, S4 = h.make("projects")
from app.models import Project, Task
with S4() as d: d.add(Project(id="P", code="P", kind="activity", name="p", lead_id="pf", members=["s1"])); d.commit()
t = c4.post("/projects/P/tasks", json={"title":"t","assignee_id":"s1","status":"진행 중"}, headers=PF).json()
c4.patch("/projects/P", json={"code":"P","name":"p","members":[]}, headers=PF)
with S4() as d: check("R3: 참여자에서 빠진 사람의 업무 담당 비움", d.get(Task, t["id"]).assignee_id == "")
# ── members: email case, audit noise
c5, S5 = h.make("members")
from app.models import User
from labmate_common.security import hash_password
from labmate_common.audit import AuditLog
with S5() as d: d.add(User(email="kim@x.io", name="kim", role="master", password_hash=hash_password("Passw0rd!x"), must_change_password=False)); d.commit()
check("O3: 대문자 이메일로도 로그인", c5.post("/login", json={"email":"KIM@x.io","password":"Passw0rd!x"}).status_code == 200)
c5.post("/login", json={"email":"nobody@x.io","password":"bad"})
with S5() as d: check("O3: 없는 이메일 실패는 감사로그에 남기지 않음", d.query(AuditLog).filter_by(action="로그인 실패").count() == 0)
r = c5.post("/login", json={"email":("a"*120)+"@x.io","password":"bad"})
check("O3: 긴 이메일도 500 아님", r.status_code in (401, 422))
# ── mentor clip
c6, S6 = h.make("mentor")
import app.routers as MR
check("B6: 멘토 입력 자르기", len(MR._clip("x"*999)) == 300 and len(MR._clip(list(range(99)))) == 50)
print(f"\n{h.n} checks passed")
