import harness as h
from harness import H, check
from datetime import date
# ── funds: F1 기간 변경 재배치, F2 이월 후 초과, F3 year_end, F7 seq
c, S = h.make("funds")
from app.periods import compute_periods, on_project
from app.models import Budget, Expense, GrantPeriod
check("F3: 해당 연도 종료일을 연차 끝으로", compute_periods(date(2025,9,1), date(2027,12,31), date(2025,9,1), date(2026,2,28))[:2] == [(1,date(2025,9,1),date(2026,2,28)),(2,date(2026,3,1),date(2027,2,28))])
ev1 = {"type":"grant","project_id":"G","start":"","end":"","year_start":"2026-01-01","year_end":"2026-12-31","seq":10}
with S() as d: on_project(d, ev1); d.commit()
E, PF = H("st","staff"), H("pf","prof")
c.post("/budgets/set", json={"project_id":"G","category":"재료비","allocated":1000,"year_no":1,"reason":"x"}, headers=E)
c.post("/expenses", json={"project_id":"G","category":"재료비","title":"올해","amount":300,"claim_date":"2026-05-01"}, headers=E)
ev2 = {**ev1, "start":"2024-01-01", "end":"2027-12-31", "seq":11}      # 총기간을 채움 → 올해가 3차
with S() as d: on_project(d, ev2); d.commit()
with S() as d:
    bs = {(b.category, b.year_no): b for b in d.query(Budget).filter(Budget.deleted_at.is_(None))}
    ex = d.query(Expense).one()
    check("F1: 기간 변경 → 올해 예산이 3차로 이동", ("재료비",3) in bs and bs[("재료비",3)].allocated == 1000 and ("재료비",1) not in bs)
    check("F1: 집행도 3차, 집행액 재계산", ex.year_no == 3 and bs[("재료비",3)].spent == 300)
with S() as d: on_project(d, {**ev1, "seq": 9}); d.commit()       # 늦게 온 옛 이벤트
with S() as d: check("F7: 옛 seq 기간 이벤트 무시", d.query(GrantPeriod).filter_by(project_id="G").count() == 4)
r = c.post("/budgets/carryover", json={"project_id":"G","category":"재료비","from_year":3,"amount":700,"reason":"전액 이월"}, headers=PF)
check("준비: 3차 잔액 700 전액 4차로 이월", r.status_code == 200)
over = c.post("/expenses", json={"project_id":"G","category":"재료비","title":"늦은 영수증","amount":50,"claim_date":"2026-06-01"}, headers=E)
check("F2: 전액 이월한 연차에 늦게 온 집행 차단", over.status_code == 409)
check("F2: 한 번도 편성 안 된 연차·비목은 통과(미편성)", c.post("/expenses", json={"project_id":"G","category":"장비비","title":"x","amount":10,"claim_date":"2026-06-01"}, headers=E).status_code == 201)
# ── attendance: N1
c2, S2 = h.make("attendance")
check("N1: 행정 본인 연차 조정 403", c2.patch("/leaves/balances/st", json={"granted":99,"reason":"x"}, headers=H("st","staff")).status_code == 403)
check("N1: 위임 학생 본인 403", c2.patch("/leaves/balances/d1", json={"granted":99,"reason":"x"}, headers=H("d1","master",True)).status_code == 403)
check("N1: 행정이 남의 연차 조정 200", c2.patch("/leaves/balances/s1", json={"granted":16,"reason":"x"}, headers=H("st","staff")).status_code == 200)
# ── projects: R1 노트 제출/확인, R2 종류 변경·과제 삭제, B1 링크
c3, S3 = h.make("projects")
from app.models import NotePage, Project
with S3() as d:
    d.add(NotePage(id="n", owner_id="s1", title="노트", share_uids=[])); d.add(Project(id="A", code="A", kind="activity", name="a", lead_id="s1", members=[]))
    d.add(Project(id="G2", code="G2", kind="grant", name="g", lead_id="pf", pm_id="s1", members=[])); d.commit()
S1 = H("s1","master")
c3.post("/notes/n/lock?lock=true&share=pf", headers=S1)   # 제출 때 지도교수 공유(공유 없는 제출은 409)
check("R1: 잠긴 노트도 작성자가 공유 대상 변경 가능", c3.patch("/notes/n", json={"share_uids":["pf"]}, headers=S1).status_code == 200)
check("R1: 잠긴 노트 내용 수정은 409", c3.patch("/notes/n", json={"content":"x"}, headers=S1).status_code == 409)
r = c3.post("/notes/n/lock?lock=true", headers=PF).json()
check("R1: 학생 제출 후 교수 확인 → 확인자로 기록", r["locked_by"] == "pf")
check("R1: 확인된 노트는 학생 혼자 못 풂", c3.post("/notes/n/lock?lock=false", headers=S1).status_code == 403)
check("R2: 학생 책임자가 프로젝트→연구과제 변경 400", c3.patch("/projects/A", json={"kind":"grant","code":"A","name":"a"}, headers=S1).status_code == 400)
check("R2: 실무담당 학생 연구과제 삭제 403", c3.delete("/projects/G2", headers=S1).status_code == 403)
t = c3.post("/projects/A/tasks", json={"title":"t","link":"javascript:alert(1)","files":[{"name":"x","url":"javascript:y"},{"name":"ok","url":"/uploads/projects/a.pdf"}]}, headers=S1).json()
check("B1: 업무 링크·첨부의 위험한 주소 제거", t["link"] == "" and [f["url"] for f in t["files"]] == ["/uploads/projects/a.pdf"])
c4, S4 = h.make("boards")
a = c4.post("/approvals", json={"type":"일반","title":"t","content":"","approver_ids":["pf"],"files":[{"name":"p","url":"https://evil.example/x"}]}, headers=S1).json()
check("B1: 결재 첨부의 외부 주소 제거", a["files"] == [])
n = c4.post("/notices", json={"title":"t","link":"https://ok.example/x"}, headers=PF).json()
check("B1: 정상 http(s) 링크는 유지", n["link"] == "https://ok.example/x")
# 반복 일정: 회차마다 시리즈 시작일(series_date)·반복·종료일을 함께 내려 — 화면이 회차를 고쳐도 시리즈를 지킨다
ev = c4.post("/events", json={"title":"랩 세미나","date":"2026-11-02","time":"10:00","type":"회의","scope":"개인","repeat":"매주","until":"2026-12-28"}, headers=PF).json()
occ = [e for e in c4.get("/events", headers=PF).json() if e["id"] == ev["id"]]
check("반복 일정: 회차마다 series_date·repeat·until", len(occ) > 3 and all(e["series_date"] == "2026-11-02" and e["repeat"] == "매주" and e["until"] == "2026-12-28" for e in occ))
# 화면이 회차(3번째)를 눌러 장소만 고치는 것과 같은 요청 — 시리즈 값 그대로
o = occ[2]
c4.put(f"/events/{ev['id']}", json={"title":"랩 세미나(6층)","date":o["series_date"],"time":"10:00","type":"회의","scope":"개인","repeat":o["repeat"],"until":o["until"],"detail":"","link":"","attendees":[]}, headers=PF)
occ2 = [e for e in c4.get("/events", headers=PF).json() if e["id"] == ev["id"]]
check("반복 일정 수정 후에도 반복·첫 회차 유지", len(occ2) == len(occ) and occ2[0]["date"] == "2026-11-02" and all(e["title"] == "랩 세미나(6층)" for e in occ2))
print(f"\n{h.n} checks passed")
