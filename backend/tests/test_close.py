import harness as h
from harness import H, check
PF, ST, S1 = H("pf","prof"), H("st","staff"), H("s1","master")
c, S = h.make("funds")
from app.periods import on_project
from app.models import Expense, YearClose
with S() as d:
    on_project(d, {"type":"grant","project_id":"g1","seq":1,"start":"2025-03-01","end":"2027-02-28","year_start":"2026-03-01","year_end":""}); d.commit()
ps = c.get("/budgets/periods?project_id=g1", headers=PF).json()
check("연차 2개", [p["year_no"] for p in ps] == [1,2])
c.post("/budgets/set", json={"project_id":"g1","category":"재료비","allocated":1000000,"year_no":1,"reason":"x"}, headers=PF)
r = c.post("/expenses", json={"project_id":"g1","category":"재료비","title":"a","amount":100000,"claim_date":"2025-05-01"}, headers=ST)
check("1차 집행 등록", r.status_code == 201)
eid = r.json()["id"]
st = c.get("/budgets/settlement?project_id=g1&year_no=1", headers=ST).json()
pend = st["pending"]
if pend:
    check("결재 중 집행 있으면 마감 409", c.post("/budgets/close", json={"project_id":"g1","year_no":1}, headers=ST).status_code == 409)
    with S() as d: e = d.get(Expense, eid); e.status = "집행"; d.commit()
check("학생은 마감 불가", c.post("/budgets/close", json={"project_id":"g1","year_no":1}, headers=S1).status_code == 403)
r = c.post("/budgets/close", json={"project_id":"g1","year_no":1,"reason":"정산 완료"}, headers=ST)
check("행정 마감", r.status_code == 200 and r.json()[0]["closed"])
check("마감 연차 집행 등록 409", c.post("/expenses", json={"project_id":"g1","category":"재료비","title":"b","amount":1,"claim_date":"2025-06-01"}, headers=ST).status_code == 409)
check("마감 연차 편성 409", c.post("/budgets/set", json={"project_id":"g1","category":"재료비","allocated":5,"year_no":1,"reason":"x"}, headers=PF).status_code == 409)
check("마감 연차 집행 삭제 409", c.delete(f"/expenses/{eid}", headers=ST).status_code == 409)
check("마감 연차에서 이월 409", c.post("/budgets/carryover", json={"project_id":"g1","category":"재료비","from_year":1,"amount":10,"reason":"x"}, headers=PF).status_code == 409)
check("2차 집행은 가능", c.post("/expenses", json={"project_id":"g1","category":"재료비","title":"c","amount":1,"claim_date":"2026-06-01"}, headers=ST).status_code == 201)
st = c.get("/budgets/settlement?project_id=g1&year_no=1", headers=ST).json()
row = [x for x in st["rows"] if x["category"]=="재료비"][0]
check("정산: 잔액 90만", row["balance"] == 900000 and st["closed"] and len(st["expenses"]) == 1)
check("행정은 해제 불가", c.post("/budgets/reopen", json={"project_id":"g1","year_no":1,"reason":"x"}, headers=ST).status_code == 403)
check("사유 없는 해제 400", c.post("/budgets/reopen", json={"project_id":"g1","year_no":1}, headers=PF).status_code == 400)
check("교수 해제", c.post("/budgets/reopen", json={"project_id":"g1","year_no":1,"reason":"오류 정정"}, headers=PF).status_code == 200)
check("해제 후 편성 가능", c.post("/budgets/set", json={"project_id":"g1","category":"재료비","allocated":900000,"year_no":1,"reason":"x"}, headers=PF).status_code == 200)
c.post("/budgets/close", json={"project_id":"g1","year_no":1}, headers=PF)
# 기간 변경: 1차 구간 그대로면 마감 유지, 바뀌면 풀림
with S() as d:
    on_project(d, {"type":"grant","project_id":"g1","seq":2,"start":"2025-03-01","end":"2028-02-28","year_start":"2026-03-01","year_end":""}); d.commit()
check("뒤 연차만 늘면 1차 마감 유지", c.get("/budgets/periods?project_id=g1", headers=PF).json()[0]["closed"])
with S() as d:
    on_project(d, {"type":"grant","project_id":"g1","seq":3,"start":"2025-01-01","end":"2028-02-28","year_start":"2026-03-01","year_end":""}); d.commit()
_ps = c.get("/budgets/periods?project_id=g1", headers=PF).json()
check("앞에 짧은 연차가 생기면 마감이 같은 구간(새 2차)으로 이동", [p["year_no"] for p in _ps if p["closed"]] == [2])
with S() as d:
    on_project(d, {"type":"grant","project_id":"g1","seq":4,"start":"2025-01-01","end":"2028-02-28","year_start":"2026-06-01","year_end":""}); d.commit()
check("구간이 달라지면 마감 풀림", not any(p["closed"] for p in c.get("/budgets/periods?project_id=g1", headers=PF).json()))
# 과제 종료 이벤트 → 모든 연차 마감
with S() as d:
    on_project(d, {"type":"grant","project_id":"g1","seq":5,"start":"2025-01-01","end":"2028-02-28","year_start":"2026-03-01","year_end":"","closed":True}); d.commit()
ps = c.get("/budgets/periods?project_id=g1", headers=PF).json()
check("과제 종료 → 전 연차 마감", ps and all(p["closed"] for p in ps))
with S() as d:
    on_project(d, {"type":"grant","project_id":"g1","seq":6,"deleted":True}); d.commit()
    check("과제 삭제 → 마감 기록 정리", d.query(YearClose).count() == 0)

# projects
c2, S2 = h.make("projects")
g = c2.post("/projects", json={"code":"G1","name":"g","kind":"grant","category":"과제","agency":"NRF","start":"2026-01-01","end":"2027-12-31","lead_id":"pf","pm_id":"s1","members":["s1"]}, headers=PF).json()
t = c2.post(f"/projects/{g['id']}/tasks", json={"title":"t","status":"예정"}, headers=S1).json()
check("학생(실무담당)은 종료 불가", c2.post(f"/projects/{g['id']}/close", headers=S1).status_code == 403)
r = c2.post(f"/projects/{g['id']}/close", headers=ST)
check("행정 과제 종료", r.status_code == 200 and r.json()["status"] == "종료")
from labmate_common.events import OutboxEvent
with S2() as d:
    evs = [e.payload for e in d.query(OutboxEvent).all() if e.payload.get("project_id") == g["id"]]
    check("종료 이벤트 closed=True", evs and evs[-1].get("closed") is True)
check("종료 과제 수정 409", c2.patch(f"/projects/{g['id']}", json={**g, "name":"x"}, headers=PF).status_code == 409)
check("종료 과제 업무 추가 409", c2.post(f"/projects/{g['id']}/tasks", json={"title":"t2"}, headers=PF).status_code == 409)
check("종료 과제 업무 수정 409", c2.patch(f"/tasks/{t['id']}", json={"title":"t","status":"완료"}, headers=S1).status_code == 409)
check("종료 과제 마일스톤 추가 409", c2.post(f"/projects/{g['id']}/milestones", json={"name":"m"}, headers=PF).status_code == 409)
check("행정은 다시 열기 불가", c2.post(f"/projects/{g['id']}/reopen", headers=ST).status_code == 403)
check("교수 다시 열기", c2.post(f"/projects/{g['id']}/reopen", headers=PF).json()["status"] == "진행 중")
check("PATCH 로 종료 상태 우회 불가", c2.patch(f"/projects/{g['id']}", json={**g, "status":"종료"}, headers=PF).json()["status"] != "종료")
check("생성 때 종료 상태 불가", c2.post("/projects", json={"code":"G2","name":"g2","kind":"grant","status":"종료"}, headers=PF).json()["status"] != "종료")

print(f"\n{h.n} checks passed")
