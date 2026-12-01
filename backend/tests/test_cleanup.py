import harness as h
from harness import H, check
from datetime import date, timedelta, datetime, timezone
PF, S1, ST, AD = H("pf","prof"), H("s1","master"), H("st","staff"), H("ad","admin")
# members: priv change revokes sessions; change-password tv check
c, S = h.make("members")
from app.models import User
from labmate_common.security import hash_password
with S() as d:
    d.add(User(id="u1", email="u1@x.io", name="u1", role="master", password_hash=hash_password("Passw0rd!x"), must_change_password=False))
    d.add(User(id="a1", email="a1@x.io", name="a1", role="admin", password_hash=hash_password("Passw0rd!x"), must_change_password=False)); d.commit()
A = {"Authorization": "Bearer " + c.post("/login", json={"email":"a1@x.io","password":"Passw0rd!x"}).json()["access"]}
t = c.post("/login", json={"email":"u1@x.io","password":"Passw0rd!x"}).json()
c.patch("/users/u1", json={"delegated_admin": True}, headers=A)
check("위임 부여 → 그 사람의 옛 refresh 무효", c.post("/refresh", json={"refresh": t["refresh"]}).status_code == 401)
check("끊긴 세션 access 로 비밀번호 변경 401", c.post("/change-password", json={"current_password":"Passw0rd!x","new_password":"NewPassw0rd!"}, headers={"Authorization":"Bearer "+t["access"]}).status_code == 401)
# push: event older than subscription keeps it
from labmate_common.push import PushSubscription, on_user_event
c2, S2 = h.make("projects")
with S2() as d:
    d.add(PushSubscription(user_id="u1", endpoint="https://p/old", created_at=datetime(2026,1,1,tzinfo=timezone.utc)))
    d.add(PushSubscription(user_id="u1", endpoint="https://p/new", created_at=datetime(2026,6,1,tzinfo=timezone.utc))); d.commit()
    on_user_event(d, {"type":"deactivated","user_id":"u1","at":"2026-03-01T00:00:00+00:00"}); d.commit()
    check("늦게 처리된 비활성화 이벤트는 그 뒤 구독을 지우지 않음", [p.endpoint for p in d.query(PushSubscription).all()] == ["https://p/new"])
# OKR admin
from app.models import Objective
with S2() as d: d.add(Objective(owner_id="s1", period="2026-Q4", title="o")); d.commit()
check("관리자도 지도 현황 OKR 조회", len(c2.get("/objectives", headers=AD).json()) == 1)
# resource
c3, S3 = h.make("resource")
from app.models import Rack, Booking
with S3() as d: d.add(Rack(name="R1", u_height=42)); d.commit()
check("없는 랙에 장비 400", c3.post("/devices", json={"rack":"없는랙","pos":1,"size":1,"name":"x","type":"서버"}, headers=AD).status_code == 400)
check("크기 0 장비 400", c3.post("/devices", json={"rack":"R1","pos":1,"size":0,"name":"x","type":"서버"}, headers=AD).status_code == 400)
with S3() as d: d.add(Booking(id="bk", resource="세미나실", date=date.today()-timedelta(days=3), start="10:00", end="11:00", by_id="s1")); d.commit()
check("끝난 예약 본인 삭제 409", c3.delete("/bookings/bk", headers=S1).status_code == 409)
check("교수는 끝난 예약 삭제 가능", c3.delete("/bookings/bk", headers=PF).status_code == 204)
# attendance leave types default non-deduct
c4, S4 = h.make("attendance")
r = c4.post("/leaves", json={"type":"학회","start_date":"2027-03-06","end_date":"2027-03-07"}, headers=S1)
check("학회(기본 비차감)는 주말도 접수", r.status_code == 201 and r.json()["days"] == 2.0)
# boards notifications
c5, S5 = h.make("boards")
from labmate_common.notifications import Notification
from labmate_common.audit import AuditLog
a = c5.post("/approvals", json={"type":"일반","title":"t","content":"","approver_ids":["pf"]}, headers=S1).json()
c5.delete(f"/approvals/{a['id']}", headers=S1)
with S5() as d: check("진행 문서 삭제 → 결재자에게 알림", d.query(Notification).filter_by(user_id="pf", title="결재 문서 삭제").count() == 1)
n = c5.post("/notices", json={"title":"공지","target_user_ids":["s1","s2"]}, headers=PF).json()
c5.patch(f"/notices/{n['id']}", json={"title":"공지","target_user_ids":[]}, headers=PF)
with S5() as d: check("대상을 '전체'로 바꾸면 '대상 제외' 알림 없음", d.query(Notification).filter_by(title="공지 대상 제외").count() == 0)
c5.post("/approvals/resync", json={}, headers=AD)
with S5() as d: check("재동기화 감사로그", d.query(AuditLog).filter_by(action="전자결재 연동 재동기화").count() == 1)
print(f"\n{h.n} checks passed")
