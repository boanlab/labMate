import harness as h
from harness import H, check
c, S = h.make("projects")
from app.models import Project, NotePage, Publication
db = S()
db.add_all([Project(id="G", code="G", kind="grant", name="과제", lead_id="pf", members=["s1"]),
            Project(id="A", code="A", kind="activity", name="활동", lead_id="s1", members=[])]); db.commit()
PF, S1, S2, ST = H("pf","prof"), H("s1","master"), H("s2","phd"), H("st","staff")
r = c.post("/projects/G/tasks", json={"title":"t","assignee_id":"s2","status":"예정"}, headers=PF)
check("담당자 비참여자 400", r.status_code == 400)
t = c.post("/projects/G/tasks", json={"title":"t","assignee_id":"s1","status":"완료"}, headers=PF).json()
check("완료로 만들면 실제 마감일 자동", t["done_date"] is not None)
t2 = c.patch(f"/tasks/{t['id']}", json={**{k: t[k] for k in ("title","assignee_id","start","due","body","link","files")}, "status":"진행 중", "done_date": t["done_date"]}, headers=S1).json()
check("완료에서 되돌리면 실제 마감일 지움", t2["done_date"] is None)
tasks = c.get("/tasks", headers=S1).json()
check("/tasks 에 project_kind 포함", tasks and tasks[0]["project_kind"] == "grant")
st = c.get(f"/tasks/status?ids={t['id']}", headers=S2).json()
check("비참여자도 회의록용 업무 상태는 조회", st == [{"id": t["id"], "status": "진행 중"}])
c.delete("/projects/G", headers=PF)
check("과제 삭제 → 업무도 사라짐(고아 없음)", all(x["project_id"] != "G" for x in c.get("/tasks", headers=ST).json()))
import importlib; dv = importlib.import_module("app.derived")
from labmate_common.deps import CurrentUser
with S() as d:
    check("과제 삭제 후 마감 알림 없음", not [x for x in dv.derive(CurrentUser(id="s1", role="master", name="s1"), d) if x.kind == "task"])
# 실적 권한
db.add(Publication(id="pb", title="p", kind="SCI", files=[])); db.commit()
check("석사는 실적 수정 403", c.patch("/publications/pb", json={"title":"x","kind":"SCI"}, headers=S1).status_code == 403)
check("위임 학생은 실적 삭제 가능(화면과 일치)", c.delete("/publications/pb", headers=H("d1","master",True)).status_code == 204)
# 연구노트
db.add_all([NotePage(id="n1", owner_id="s1", title="부모", share_uids=["pf"]), NotePage(id="n2", owner_id="s1", parent_id="n1", title="비공개 자식", share_uids=[]),
            NotePage(id="n3", owner_id="s2", parent_id="n1", title="남의 자식", share_uids=["s1"])]); db.commit()
check("공유받은 교수는 공유 대상 변경 403", c.patch("/notes/n1", json={"share_uids":["pf","x"]}, headers=PF).status_code == 403)
check("공유받은 교수는 내용 수정 가능", c.patch("/notes/n1", json={"content":"ok"}, headers=PF).status_code == 200)
check("보이지 않는 노트 밑에 생성 404", c.post("/notes", json={"title":"x","parent_id":"n2"}, headers=S2).status_code == 404)
check("교수 확인(잠금)", c.post("/notes/n1/lock?lock=true", headers=PF).json()["locked_by"] == "pf")
check("잠긴 노트 수정 409", c.patch("/notes/n1", json={"content":"x"}, headers=S1).status_code == 409)
check("잠긴 노트 삭제 409", c.delete("/notes/n1", headers=S1).status_code == 409)
check("학생은 교수 잠금 해제 403", c.post("/notes/n1/lock?lock=false", headers=S1).status_code == 403)
c.post("/notes/n1/lock?lock=false", headers=PF)
c.delete("/notes/n1", headers=PF)       # 교수: 그 노트 하나만
with S() as d:
    n2 = d.query(NotePage).execution_options(include_deleted=True).filter_by(id="n2").one()
    check("교수가 지우면 공유 안 받은 하위 노트는 남음", n2.deleted_at is None and n2.parent_id == "")
db.add(NotePage(id="m1", owner_id="s1", title="m", share_uids=[])); db.add(NotePage(id="m2", owner_id="s1", parent_id="m1", title="mine")); db.add(NotePage(id="m3", owner_id="s2", parent_id="m1", title="theirs", share_uids=["s1"])); db.commit()
c.delete("/notes/m1", headers=S1)
with S() as d:
    q = {x.id: x for x in d.query(NotePage).execution_options(include_deleted=True).filter(NotePage.id.in_(["m2","m3"]))}
    check("작성자가 지우면 내 하위 노트는 함께, 남의 하위 노트는 위로", q["m2"].deleted_at is not None and q["m3"].deleted_at is None and q["m3"].parent_id == "")
print(f"\n{h.n} checks passed")
