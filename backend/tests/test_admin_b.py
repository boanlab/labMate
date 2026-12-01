import harness as h
from harness import H, check
from datetime import date, datetime, timezone
PF, ST, AD, S1 = H("pf","prof"), H("st","staff"), H("ad","admin"), H("s1","master")
DL = H("dl","phd",True)
# members
c, S = h.make("members")
from app.models import User
from labmate_common.security import hash_password
from labmate_common.events import OutboxEvent
with S() as d:
    for uid, role, dele in [("pf","prof",False),("st","staff",False),("dl","phd",True),("d2","phd",True),("s1","master",False),("s2","master",False),("s3","under",False)]:
        d.add(User(id=uid, email=f"{uid}@x.io", name=uid, role=role, delegated_admin=dele, password_hash=hash_password("Passw0rd!x"), must_change_password=False))
    d.commit()
    d.get(User,"s2").last_login_at = datetime.now(timezone.utc); d.commit()
check("위임 학생은 다른 위임 계정 비번 초기화 403", c.post("/users/d2/reset-password", json={"temp_password":"Temp1234!x"}, headers=DL).status_code == 403)
check("위임 학생은 일반 학생 초기화 가능", c.post("/users/s1/reset-password", json={"temp_password":"Temp1234!x"}, headers=DL).status_code == 200)
with S() as d: check("비번 초기화 → 푸시 정리 이벤트", any(e.payload.get("type")=="password_reset" for e in d.query(OutboxEvent).all()))
check("행정은 위임 부여 403", c.patch("/users/s1", json={"delegated_admin": True}, headers=ST).status_code == 403)
check("행정은 인프라 부여 가능", c.patch("/users/s1", json={"infra_manager": True}, headers=ST).status_code == 200)
check("교수는 위임 부여", c.patch("/users/s1", json={"delegated_admin": True}, headers=PF).status_code == 200)
r = c.patch("/users/s1", json={"active": False}, headers=PF).json()
check("비활성화 → 위임·인프라 해제", r["delegated_admin"] is False and r["infra_manager"] is False)
c.patch("/users/s1", json={"active": True}, headers=PF)
with S() as d: check("재활성화 이벤트", any(e.payload.get("type")=="reactivated" for e in d.query(OutboxEvent).all()))
check("행정은 계정 삭제 403", c.delete("/users/s3", headers=ST).status_code == 403)
check("사용 이력 계정 삭제 409", c.delete("/users/s2", headers=PF).status_code == 409)
check("로그인 안 한 계정 삭제", c.delete("/users/s3", headers=PF).status_code == 204)
S1H = {"Authorization": "Bearer " + c.post("/login", json={"email":"s2@x.io","password":"Passw0rd!x"}).json()["access"]}
r = c.patch("/me", json={"name":"가짜","bank_account":"국민 1234"}, headers=S1H).json()
check("본인 이름 변경 불가·계좌 입력", r["name"] == "s2" and r["bank_account"] == "국민 1234")
# boards
c2, S2 = h.make("boards")
from app.models import Approval
a1 = c2.post("/approvals", json={"type":"일반","title":"t1","content":"","approver_ids":["s1"]}, headers=H("s2","master")).json()
a2 = c2.post("/approvals", json={"type":"일반","title":"t2","content":"","approver_ids":["s1"]}, headers=PF).json()
of = c2.get("/approvals/of/s1", headers=ST).json()
check("인계 요약에 문서 id", set(of["waiting_ids"]) == {a1["id"], a2["id"]})
check("학생은 일괄 인계 403", c2.post("/approvals/handover", json={"from_uid":"s1","to_uid":"pf"}, headers=H("s2","master")).status_code == 403)
r = c2.post("/approvals/handover", json={"from_uid":"s1","to_uid":"pf"}, headers=ST).json()
check("일괄 인계: 기안자가 받는 사람인 문서는 건너뜀", r["moved"] == 1 and len(r["skipped"]) == 1)
with S2() as d: check("넘긴 문서 결재자 교체", d.get(Approval, a1["id"]).steps[0]["uid"] == "pf")
n = c2.post("/notices", json={"title":"공지","must_ack":True}, headers=PF).json()
c2.post(f"/notices/{n['id']}/ack", headers=S1); r = c2.post(f"/notices/{n['id']}/ack", headers=S1).json()
check("공지 확인 두 번 눌러도 유지", "s1" in r["acked_user_ids"])
from fastapi import FastAPI
from fastapi.testclient import TestClient
from labmate_common.configstore import make_config_router
from labmate_common.audit import make_audit_router
from labmate_common.db import get_db
from labmate_common.tenancy import OrgMiddleware
def _db():
    d = S2()
    try: yield d
    finally: d.close()
ca = FastAPI(); ca.add_middleware(OrgMiddleware); ca.include_router(make_config_router({"approval_types": []})); ca.include_router(make_config_router({"ai": 1}, editors=("admin",)), prefix="/m"); ca.include_router(make_audit_router("boards")); ca.dependency_overrides[get_db] = _db
cc = TestClient(ca)
check("행정 마스터데이터 편집", cc.put("/config/approval_types", json={"value":[{"name":"일반","prefix":"G"}]}, headers=ST).status_code == 200)
check("학생 마스터데이터 편집 403", cc.put("/config/approval_types", json={"value":[]}, headers=S1).status_code == 403)
check("AI 설정은 관리자만", cc.put("/m/config/ai", json={"value":2}, headers=PF).status_code == 403)
check("교수 감사로그 열람", cc.get("/admin/audit", headers=PF).status_code == 200)
check("행정 감사로그 403", cc.get("/admin/audit", headers=ST).status_code == 403)
# attendance reset-year
c3, S3 = h.make("attendance")
from app.models import Leave, LeaveBalance
with S3() as d:
    d.add(LeaveBalance(uid="s1", granted=7, used=3)); d.add(LeaveBalance(uid="s2", granted=15, used=10))
    d.add(Leave(uid="s1", type="연차", start_date=date(2027,12,30), end_date=date(2028,1,4), days=4, status="승인"))   # 걸친 휴가
    d.add(Leave(uid="s2", type="연차", start_date=date(2028,3,2), end_date=date(2028,3,2), days=1, status="승인"))
    d.commit()
r = c3.post("/leaves/balances/reset-year?year=2028&keep_granted=true", headers=ST)
with S3() as d:
    b1, b2 = d.get(LeaveBalance,"s1") if False else d.query(LeaveBalance).filter_by(uid="s1").one(), d.query(LeaveBalance).filter_by(uid="s2").one()
    check("개별 부여 유지", b1.granted == 7 and b2.granted == 15)
    check("해 걸친 휴가는 새해 근무일만(1/3·1/4)", b1.used == 2.0 and b2.used == 1.0)
r = c3.post("/leaves/balances/reset-year?year=2028&granted=12", headers=ST)
with S3() as d: check("부여 지정", d.query(LeaveBalance).filter_by(uid="s1").one().granted == 12)
# resource
c4, S4 = h.make("resource")
from datetime import timedelta
fut = (date.today()+timedelta(days=3)).isoformat()
r = c4.post("/bookings", json={"resource":"세미나실","date":fut,"start":"10:00","end":"11:00","title":"x"}, headers=ST)
check("행정 예약 생성", r.status_code == 201)
bk = c4.post("/bookings", json={"resource":"세미나실","date":fut,"start":"13:00","end":"14:00","title":"y"}, headers=S1).json()
check("위임 연구원이 남의 예약 조정", c4.patch(f"/bookings/{bk['id']}", json={"resource":"세미나실","date":fut,"start":"15:00","end":"16:00","title":"y"}, headers=DL).status_code == 200)
check("관리자는 예약 불가 유지", c4.post("/bookings", json={"resource":"세미나실","date":fut,"start":"17:00","end":"18:00","title":"z"}, headers=AD).status_code == 403)
# projects departure
c5, S5 = h.make("projects")
from app.models import Project, Task, NotePage
from app.departure import on_user_event
from labmate_common.notifications import Notification
with S5() as d:
    d.add(Project(id="G", code="G", kind="grant", name="g", lead_id="pf", pm_id="s2", members=["s1"]))
    d.add(Task(id="t1", project_id="G", title="x", assignee_id="s1", status="진행 중"))
    d.add(NotePage(id="n1", owner_id="s1", title="노트", share_uids=[])); d.commit()
check("퇴실 전 교수는 비공유 노트 못 봄", c5.get("/notes", headers=PF).json() == [])
with S5() as d:
    on_user_event(d, {"type":"deactivated","user_id":"s1","at":datetime.now(timezone.utc).isoformat()}); d.commit()
    check("퇴실 → 업무 담당 해제", d.get(Task,"t1").assignee_id == "")
    check("퇴실 → 책임자·실무담당 알림", d.query(Notification).filter_by(title="담당자 없는 업무").count() == 2)
    check("퇴실 → 참여 기록 유지", "s1" in d.get(Project,"G").members)
notes = c5.get("/notes", headers=PF).json()
check("퇴실자 노트 교수 열람", [x["id"] for x in notes] == ["n1"])
check("교수는 퇴실자 노트 수정 불가", c5.patch("/notes/n1", json={"title":"x"}, headers=PF).status_code in (403, 404))
with S5() as d:
    on_user_event(d, {"type":"reactivated","user_id":"s1"}); d.commit()
check("복귀 → 다시 비공개", c5.get("/notes", headers=PF).json() == [])
print(f"\n{h.n} checks passed")
