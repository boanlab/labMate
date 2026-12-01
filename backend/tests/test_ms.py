import harness as h
from harness import H, check
from datetime import date, timedelta
c, S = h.make("projects")
from app.models import Project
db = S()
db.add_all([Project(id="G", code="G-1", kind="grant", name="과제", lead_id="pf", pm_id="pm", members=["s1"], start=date(2026,1,1), end=date(2027,12,31)),
            Project(id="X", code="X-1", kind="grant", name="남의 과제", lead_id="pf", members=[])]); db.commit()
PF, S1, S2, D1, ST = H("pf","prof"), H("s1","master"), H("s2","phd"), H("d1","master",True), H("st","staff")
from datetime import datetime, timezone
soon = (datetime.now(timezone(timedelta(hours=9))).date() + timedelta(days=5)).isoformat()   # 서버 알림은 KST 기준
r = c.post("/projects/G/milestones", json={"name":"중간보고","due":soon}, headers=S1)
check("참여 학생 마일스톤 등록", r.status_code == 201); m1 = r.json()
check("비참여 학생 등록 403", c.post("/projects/G/milestones", json={"name":"x"}, headers=S2).status_code == 403)
check("위임 학생 등록 가능(세부업무와 같은 범위)", c.post("/projects/X/milestones", json={"name":"킥오프"}, headers=D1).status_code == 201)
check("빈 이름 400", c.post("/projects/G/milestones", json={"name":"  "}, headers=S1).status_code == 400)
check("과제 기간 밖 마감 400", c.post("/projects/G/milestones", json={"name":"x","due":"2030-01-01"}, headers=S1).status_code == 400)
c.post("/projects/G/milestones", json={"name":"마감 없음"}, headers=S1)
c.post("/projects/G/milestones", json={"name":"이른 것","due":"2026-03-01"}, headers=S1)
names = [m["name"] for m in c.get("/projects/G/milestones", headers=S1).json()]
check("마감일 순, 마감 없는 것은 뒤", names[0] == "이른 것" and names[-1] == "마감 없음")
r = c.patch(f"/milestones/{m1['id']}", json={"done": True}, headers=S1).json()
check("완료만 보내도 이름·마감 유지", r["done"] and r["name"] == "중간보고" and r["due"] == soon)
check("비참여자 수정 403", c.patch(f"/milestones/{m1['id']}", json={"done": False}, headers=S2).status_code == 403)
mine = c.get("/milestones", headers=S1).json()
check("/milestones: 참여 과제만 + project_code·kind", {m["project_id"] for m in mine} == {"G"} and mine[0]["project_code"] == "G-1" and mine[0]["project_kind"] == "grant")
check("/milestones: 행정은 전체", {m["project_id"] for m in c.get("/milestones", headers=ST).json()} == {"G", "X"})
c.patch(f"/milestones/{m1['id']}", json={"done": False}, headers=S1)
import importlib; dv = importlib.import_module("app.derived")
from labmate_common.deps import CurrentUser
with S() as d:
    al = [x for x in dv.derive(CurrentUser(id="s1", role="master", name="s1"), d) if x.id.startswith("ms-")]
    check("참여자에게 임박 마일스톤 알림(D-5)", any("D-5" in x.title and "중간보고" in x.body for x in al))
    check("알림 링크는 /grants?open=", al and al[0].link == "/grants?open=G")
    # 단계가 id 에 들어가 — 종을 열어 읽은 뒤에도 임박·지남으로 바뀌면 다시 안 읽음으로 뜬다
    check("리마인더 id 에 단계(D-5 = soon)", al and al[0].id.endswith("-soon"))
    check("단계: 다가옴 → 임박 → 지남", (dv._stage(5, 3), dv._stage(3, 3), dv._stage(0, 1), dv._stage(-1, 1)) == ("soon", "near", "near", "over"))
check("마일스톤 삭제", c.delete(f"/milestones/{m1['id']}", headers=S1).status_code == 204)
c.delete("/projects/G", headers=PF)
check("과제 삭제 후 마일스톤도 목록에서 빠짐", all(m["project_id"] != "G" for m in c.get("/milestones", headers=ST).json()))
print(f"\n{h.n} checks passed")
