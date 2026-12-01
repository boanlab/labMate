# 바뀐 것을 당사자가 알게 — 남이 내 예약을 고치거나 지움, 일정 날짜·시간 변경, 업무 마감일 변경
import harness as h
from harness import H, check
from datetime import date, timedelta
from sqlalchemy import select
from labmate_common.notifications import Notification

PF, ST, S1, S2 = H("pf", "prof"), H("st", "staff"), H("s1", "master"), H("s2", "phd")


def inbox(S, uid):
    with S() as d:
        return [(n.title, n.body) for n in d.scalars(select(Notification).where(Notification.user_id == uid))]


# ── 자원예약 ──
c, S = h.make("resource")
day = (date.today() + timedelta(days=10)).isoformat()
bk = c.post("/bookings", json={"resource": "세미나실", "date": day, "start": "10:00", "end": "11:00", "purpose": "랩미팅"}, headers=S1).json()
c.patch(f"/bookings/{bk['id']}", json={"resource": "세미나실", "date": day, "start": "10:00", "end": "11:30", "purpose": "랩미팅"}, headers=S1)
check("내가 고친 내 예약은 알림 없음", inbox(S, "s1") == [])
r = c.patch(f"/bookings/{bk['id']}", json={"resource": "세미나실", "date": day, "start": "13:00", "end": "14:00", "purpose": "랩미팅"}, headers=ST)
check("행정이 남의 예약 수정 200", r.status_code == 200)
got = inbox(S, "s1")
check("예약자에게 '예약 변경'(전·후 시간)", any(t == "예약 변경" and "10:00~11:30" in b and "13:00~14:00" in b for t, b in got))
c.delete(f"/bookings/{bk['id']}", headers=ST)
check("예약자에게 '예약 취소'", any(t == "예약 취소" for t, _ in inbox(S, "s1")))
check("행정 본인에게는 알림 없음", inbox(S, "st") == [])

# ── 일정 ──
c, S = h.make("boards")
ev = c.post("/events", json={"title": "논문 리뷰", "date": "2026-12-10", "time": "14:00", "type": "회의", "scope": "구성원 선택", "attendees": ["s1", "s2"]}, headers=PF).json()
base = {"title": "논문 리뷰", "type": "회의", "scope": "구성원 선택", "attendees": ["s1", "s2"], "detail": "", "link": "", "repeat": "없음", "until": None}
c.put(f"/events/{ev['id']}", json={**base, "title": "논문 리뷰(자료 추가)", "date": "2026-12-10", "time": "14:00"}, headers=PF)
check("제목만 바뀌면 '일정 변경' 없음", not any(t == "일정 변경" for t, _ in inbox(S, "s1")))
c.put(f"/events/{ev['id']}", json={**base, "date": "2026-12-11", "time": "15:00"}, headers=PF)
got = inbox(S, "s2")
check("참석자에게 '일정 변경'(새 날짜·시간)", any(t == "일정 변경" and "2026-12-11" in b and "15:00" in b for t, b in got))
check("바꾼 사람(교수)에게는 없음", not any(t == "일정 변경" for t, _ in inbox(S, "pf")))
c.put(f"/events/{ev['id']}", json={**base, "attendees": ["s1"], "date": "2026-12-12", "time": "15:00"}, headers=S1)
check("참석자가 바꾸면 만든 사람에게도", any(t == "일정 변경" for t, _ in inbox(S, "pf")))
check("빠진 사람은 '일정 제외'만", sum(1 for t, _ in inbox(S, "s2") if t == "일정 변경") == 1 and any(t == "일정 제외" for t, _ in inbox(S, "s2")))

# ── 업무 마감 ──
c, S = h.make("projects")
from app.models import Project
with S() as d:
    d.add(Project(id="G", code="G-1", kind="grant", name="과제", lead_id="pf", members=["s1"], start=date(2026, 1, 1), end=date(2027, 12, 31))); d.commit()
t = c.post("/projects/G/tasks", json={"title": "실험 정리", "assignee_id": "s1", "due": "2026-12-20"}, headers=PF).json()
body = {"title": "실험 정리", "assignee_id": "s1", "status": "진행 중"}
c.patch(f"/tasks/{t['id']}", json={**body, "due": "2026-12-15"}, headers=PF)
got = inbox(S, "s1")
check("담당자에게 '세부업무 마감 변경'(전·후)", any(t_ == "세부업무 마감 변경" and "2026-12-20" in b and "2026-12-15" in b for t_, b in got))
n0 = len(inbox(S, "s1"))
c.patch(f"/tasks/{t['id']}", json={**body, "due": "2026-12-16"}, headers=S1)
check("담당자 본인이 바꾸면 알림 없음", len(inbox(S, "s1")) == n0)
# ── 연구노트: 상위에서 이미 공유받던 사람에게 하위 페이지마다 다시 알리지 않음 ──
top = c.post("/notes", json={"title": "과제 실험 노트", "share_uids": ["pf"]}, headers=S1).json()
n0 = sum(1 for t_, _ in inbox(S, "pf") if t_ == "연구노트 공유")
c.post("/notes", json={"parent_id": top["id"], "title": "2026-12-01", "share_uids": ["pf"]}, headers=S1)
check("하위 페이지가 같은 공유를 물려받으면 다시 알리지 않음", sum(1 for t_, _ in inbox(S, "pf") if t_ == "연구노트 공유") == n0 == 1)
c.post("/notes", json={"parent_id": top["id"], "title": "2026-12-02", "share_uids": ["pf", "s2"]}, headers=S1)
check("새로 추가된 공유 대상에게는 알림", any(t_ == "연구노트 공유" for t_, _ in inbox(S, "s2")))

# ── 휴가 승인 대기(파생 알림): 결재로 올라간 휴가는 결재가 맡는다 ──
c, S = h.make("attendance")
import importlib
from app.models import Leave
from labmate_common.deps import CurrentUser
dv = importlib.import_module("app.derived")
with S() as d:
    d.add_all([Leave(id="L1", uid="s1", start_date=date(2026, 12, 21), end_date=date(2026, 12, 21), approval_id="AP1"),
               Leave(id="L2", uid="s2", start_date=date(2026, 12, 22), end_date=date(2026, 12, 22), approval_id="")]); d.commit()
    ids = [x.id for x in dv.derive(CurrentUser(id="st", role="staff", name="st"), d)]
check("결재 문서가 있는 휴가는 '휴가 승인 요청'으로 다시 띄우지 않음", "lv-L1" not in ids)
check("결재 없이 남은 휴가는 그대로 알림", "lv-L2" in ids)
print(f"\n{h.n} checks passed")
