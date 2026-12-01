import harness as h
from harness import H, check
# ── funds
c, S = h.make("funds")
from app.models import Participation
db = S(); db.add_all([Participation(uid="s1", project_id="p1", rate_pct=50, month="2026-03"),
                      Participation(uid="s2", project_id="p1", rate_pct=70, month="2026-03")]); db.commit()
r = c.get("/participations/all", headers=H("s1", "master")).json()
check("funds: 학생은 본인 참여율만", {x["uid"] for x in r} == {"s1"})
check("funds: 연도 조회도 본인만", {x["uid"] for x in c.get("/participations/year?year=2026", headers=H("s1","master")).json()} == {"s1"})
check("funds: 행정은 전체", len(c.get("/participations/all", headers=H("st","staff")).json()) == 2)
check("funds: 학생 예산이력 403", c.get("/budgets/logs", headers=H("s1","master")).status_code == 403)
e = {"project_id":"p1","category":"재료비","title":"x","amount":1000,"claim_date":"2026-03-02"}
check("funds: 학생 집행 등록 403", c.post("/expenses", json=e, headers=H("s1","master")).status_code == 403)
check("funds: 위임 학생 집행 등록 허용", c.post("/expenses", json=e, headers=H("d1","master",True)).status_code == 201)
# ── projects
c, S = h.make("projects")
from app.models import Project, Task, NotePage
db = S()
db.add_all([Project(id="pA", code="A", kind="grant", name="A", lead_id="s1", members=[]), Project(id="pB", code="B", kind="grant", name="B", lead_id="s9", members=[]),
            Project(id="pC", code="C", kind="activity", name="C", lead_id="s9", members=[])])
db.add_all([Task(id="t1", project_id="pA", title="a"), Task(id="t2", project_id="pB", title="b"), Task(id="t3", project_id="pB", title="c", assignee_id="s1")])
db.add_all([NotePage(id="n1", owner_id="s9", title="비공개", share_uids=[]), NotePage(id="n2", owner_id="s9", title="공유", share_uids=["pf"])])
db.commit()
ids = {t["id"] for t in c.get("/tasks", headers=H("s1","master")).json()}
check("projects: /tasks 참여과제+본인 담당만", ids == {"t1", "t3"})
check("projects: 교수는 전체 업무", len(c.get("/tasks", headers=H("pf","prof")).json()) == 3)
check("projects: 비참여 과제 단건 404", c.get("/projects/pB", headers=H("s1","master")).status_code == 404)
check("projects: 활동 프로젝트는 비참여 학생도 단건 조회", c.get("/projects/pC", headers=H("s1","master")).status_code == 200)
check("projects: 활동 프로젝트는 비참여 학생도 업무 추가·남에게 배정",
      c.post("/projects/pC/tasks", json={"title": "d", "assignee_id": "s7"}, headers=H("s1","master")).status_code == 201)
check("projects: 관리자 계정은 활동 프로젝트 열람만(업무 관리 대상 아님)", c.get("/projects/pC", headers=H("ad","admin")).status_code == 200)
check("projects: 비참여 과제 업무목록 404", c.get("/projects/pB/tasks", headers=H("s1","master")).status_code == 404)
check("projects: 참여 과제 단건 200", c.get("/projects/pA", headers=H("s1","master")).status_code == 200)
check("projects: 위임학생 남의 노트 수정 403", c.patch("/notes/n1", json={"title":"x"}, headers=H("d1","master",True)).status_code == 403)
check("projects: 위임학생 남의 노트 삭제 403", c.delete("/notes/n1", headers=H("d1","master",True)).status_code == 403)
check("projects: 교수, 공유 안 받은 노트 수정 403", c.patch("/notes/n1", json={"title":"x"}, headers=H("pf","prof")).status_code == 403)
check("projects: 교수, 공유받은 노트 수정 200", c.patch("/notes/n2", json={"title":"y"}, headers=H("pf","prof")).status_code == 200)
check("projects: 행정 노트 ZIP 403", c.get("/notes/export", headers=H("st","staff")).status_code == 403)
check("projects: 위임 노트 ZIP 403", c.get("/notes/export", headers=H("d1","master",True)).status_code == 403)
check("projects: 관리자 노트 ZIP 200", c.get("/notes/export", headers=H("ad","admin")).status_code == 200)
# ── boards
c, S = h.make("boards")
from app.models import Post
db = S(); db.add(Post(id="pp", by_id="pf", title="박사 이상", body="secret", min_role="phd", comments=[])); db.commit()
check("boards: 공개범위 밖 댓글 작성 404", c.post("/posts/pp/comments", json={"text":"hi"}, headers=H("u1","under")).status_code == 404)
check("boards: 공개범위 안 댓글 작성 200", c.post("/posts/pp/comments", json={"text":"hi"}, headers=H("ph","phd")).status_code == 200)
# ── resource
c, S = h.make("resource")
from datetime import date, timedelta
d = (date.today() + timedelta(days=3)).isoformat()
ok = {"resource":"세미나실","date":d,"start":"10:00","end":"11:00"}
check("resource: 정상 예약 201", c.post("/bookings", json=ok, headers=H("s1","master")).status_code == 201)
check("resource: end 비워 충돌 우회 차단", c.post("/bookings", json={**ok,"start":"10:30","end":""}, headers=H("s2","master")).status_code == 400)
check("resource: 끝<시작 차단", c.post("/bookings", json={**ok,"start":"12:00","end":"11:00"}, headers=H("s2","master")).status_code == 400)
check("resource: 없는 자원 차단", c.post("/bookings", json={**ok,"resource":"아무거나"}, headers=H("s2","master")).status_code == 400)
check("resource: 행정 예약 허용·관리자 차단", c.post("/bookings", json={**ok,"start":"13:00","end":"14:00"}, headers=H("st","staff")).status_code == 201 and c.post("/bookings", json={**ok,"start":"15:00","end":"16:00"}, headers=H("ad","admin")).status_code == 403)
check("resource: 지난 날짜 차단", c.post("/bookings", json={**ok,"date":"2020-01-01"}, headers=H("s2","master")).status_code == 400)
check("resource: 겹침 여전히 차단", c.post("/bookings", json={**ok,"start":"10:30","end":"11:30"}, headers=H("s2","master")).status_code == 400)
print(f"\n{h.n} checks passed")
