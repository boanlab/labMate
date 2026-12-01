import harness as h
from harness import H, check
from datetime import date, timedelta
c, S = h.make("attendance")
from app.models import Attendance, LeaveBalance
from labmate_common.configstore import Setting
STU, PF, ST = H("s1","master"), H("pf","prof"), H("st","staff")
with S() as d:
    d.add(Attendance(uid="s1", date=date.today()-timedelta(days=3), check_in="09:00", session_start="13:00", work_min=180, status="업무 중"))
    d.add(Setting(key="holidays", value=["2027-03-01"])); d.commit()
rows = c.get("/attendance/me", headers=STU).json()
old = [r for r in rows if r["date"] == (date.today()-timedelta(days=3)).isoformat()][0]
check("#29: 지난날 열린 세션 자동 마감(퇴근 미기록, 근무시간 고정)", old["status"] == "퇴근 미기록" and old["session_start"] == "" and old["work_min"] == 180)
r = c.post("/leaves", json={"type":"연차","start_date":"2027-02-26","end_date":"2027-03-02"}, headers=STU).json()   # 금~화, 3/1 공휴일
check("휴가 일수: 주말·공휴일 제외(금,화=2일)", r["days"] == 2.0)
check("휴가 일수: 주말만이면 400", c.post("/leaves", json={"type":"연차","start_date":"2027-03-06","end_date":"2027-03-07"}, headers=STU).status_code == 400)
check("연차 조정: 학생 403", c.patch("/leaves/balances/s1", json={"granted":20,"reason":"x"}, headers=STU).status_code == 403)
check("연차 조정: 사유 없으면 400", c.patch("/leaves/balances/s1", json={"granted":20}, headers=ST).status_code == 400)
b = c.patch("/leaves/balances/s1", json={"granted":20,"used":1,"reason":"입사 비례"}, headers=ST).json()
check("연차 조정: 행정 200", b["granted"] == 20 and b["used"] == 1)
check("연차 목록: 행정 조회", any(x["uid"] == "s1" for x in c.get("/leaves/balances", headers=ST).json()))
check("새해 초기화", "초기화" in c.post("/leaves/balances/reset-year?granted=15", headers=PF).json()["detail"])
with S() as d: bb = d.get(LeaveBalance, "s1"); check("초기화 반영", bb.used == 0 and bb.granted == 15)
q = {"date": date.today().isoformat(), "check_in":"09:00","check_out":"18:00","requested_status":"퇴근","reason":"누락"}
r1 = c.post("/attendance/correct-requests", json=q, headers=STU); r2 = c.post("/attendance/correct-requests", json=q, headers=STU)
check("정정 요청 중복 409", r1.status_code == 201 and r2.status_code == 409)
check("정정 요청 철회", c.delete(f"/attendance/correct-requests/{r1.json()['id']}", headers=STU).status_code == 204)
check("철회 후 다시 요청 가능", c.post("/attendance/correct-requests", json=q, headers=STU).status_code == 201)
check("행정 본인 근태 직접 보정 403", c.post("/attendance/correct", json={"uid":"st","date":date.today().isoformat(),"status":"퇴근","reason":"x"}, headers=ST).status_code == 403)
c2, S2 = h.make("resource")
from app.models import Rack, Booking
with S2() as d: d.add(Rack(name="R12", u_height=12)); d.commit()
A = H("ad","admin")
check("장비 등록: 랙 높이(12U) 초과 400", c2.post("/devices", json={"rack":"R12","pos":40,"size":1,"name":"srv","type":"서버"}, headers=A).status_code == 400)
d0 = (date.today()+timedelta(days=2)).isoformat()
bk = c2.post("/bookings", json={"resource":"세미나실","date":d0,"start":"","end":""}, headers=STU)
check("종일 예약(시간 없음) 생성", bk.status_code == 201)
bid = bk.json()["id"]
check("예약을 지난 날짜로 옮기기 400", c2.patch(f"/bookings/{bid}", json={"resource":"세미나실","date":"2020-01-01","start":"","end":""}, headers=STU).status_code == 400)
check("교수가 남의 예약 삭제", c2.delete(f"/bookings/{bid}", headers=PF).status_code == 204)
with S2() as d:
    from labmate_common.audit import AuditLog
    x = d.query(Booking).execution_options(include_deleted=True).filter_by(id=bid).one()
    check("예약 삭제는 소프트삭제 + 감사로그", x.deleted_at is not None and d.query(AuditLog).filter_by(action="남의 예약 삭제").count() == 1)
print(f"\n{h.n} checks passed")
r = c.post("/leaves", json={"type":"병가","start_date":"2027-04-03","end_date":"2027-04-04"}, headers=STU)
check("주말 병가(차감 없음)는 달력일로 접수", r.status_code == 201 and r.json()["days"] == 2.0)
print(f"\n{h.n} checks passed")
