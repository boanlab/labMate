import harness as h
from harness import H, check
from datetime import date, timedelta, datetime, timezone
PF, ST, S1, S2 = H("pf","prof"), H("st","staff"), H("s1","master"), H("s2","phd")
c, S = h.make("boards")
from app.models import Approval
from labmate_common.events import OutboxEvent
from labmate_common.notifications import Notification
# request flow + cc
a = c.post("/approvals", json={"type":"구매 품의","title":"GPU 구매","project_id":"G","amount":3000000,"deduct_account":"장비비",
                               "approver_ids":["pf"],"cc_uids":["st","pf","s1"]}, headers=S1).json()
check("참조자에서 기안자·결재선 제외", a["cc_uids"] == ["st"])
check("참조 문서함", [x["id"] for x in c.get("/approvals/cc", headers=ST).json()] == [a["id"]])
c.post(f"/approvals/{a['id']}/decide", json={"decision":"승인"}, headers=PF)
with S() as d:
    evs = [e.payload for e in d.query(OutboxEvent).all() if e.payload.get("type") == "request"]
    check("품의 승인 → request 이벤트", len(evs) == 1 and evs[0]["status"] == "승인" and evs[0]["amount"] == 3000000 and evs[0]["category"] == "장비비")
    check("참조자 결과 알림", d.query(Notification).filter_by(user_id="st", title="참조 문서 승인").count() == 1)
c.post(f"/approvals/{a['id']}/undo", headers=PF)
with S() as d:
    evs = [e.payload for e in d.query(OutboxEvent).all() if e.payload.get("type") == "request"]
    check("승인취소 → request 이벤트(진행)", len(evs) == 2 and evs[-1]["status"] == "진행")
check("출장 기간 역전 400", c.post("/approvals", json={"type":"출장 품의","title":"학회","approver_ids":["pf"],"period_start":"2027-05-10","period_end":"2027-05-01"}, headers=S1).status_code == 400)
# away
today = datetime.now(timezone(timedelta(hours=9))).date()
w = c.post("/approvals", json={"type":"일반보고","title":"대기 중","approver_ids":["pf"]}, headers=S2).json()
check("대결자가 본인이면 400", c.put("/approvals/away", json={"start":today.isoformat(),"end":today.isoformat(),"to_uid":"pf"}, headers=PF).status_code == 400)
r = c.put("/approvals/away", json={"start":today.isoformat(),"end":(today+timedelta(days=3)).isoformat(),"to_uid":"st"}, headers=PF)
check("부재 설정", r.status_code == 200 and r.json()["active"])
with S() as d: check("기다리던 문서도 대결자에게", d.get(Approval, w["id"]).steps[0]["uid"] == "st" and d.get(Approval, w["id"]).steps[0]["proxy_for"] == "pf")
n = c.post("/approvals", json={"type":"일반보고","title":"새 문서","approver_ids":["pf"]}, headers=S1).json()
check("부재 중 새 문서는 바로 대결자", n["steps"][0]["uid"] == "st")
n2 = c.post("/approvals", json={"type":"일반보고","title":"행정 기안","approver_ids":["pf"]}, headers=ST).json()
check("대결자가 기안자면 넘기지 않음", n2["steps"][0]["uid"] == "pf")
check("부재 해제", c.delete("/approvals/away", headers=PF).status_code == 204 and c.get("/approvals/away", headers=PF).json() is None)
# funds draft
c2, S2_ = h.make("funds")
from app.sync import on_approval
from app.models import Expense
from app.periods import on_project
with S2_() as d:
    on_project(d, {"type":"grant","project_id":"G","seq":1,"start":"2026-01-01","end":"2028-12-31","year_start":"","year_end":""})
    ev = {"type":"request","approval_id":"A1","doc_no":"PUR-1","doc_type":"구매 품의","status":"승인","title":"GPU","drafter_id":"s1","project_id":"G","amount":3000000,"category":"장비비"}
    on_approval(d, ev); on_approval(d, ev); d.commit()
    rows = d.query(Expense).filter_by(source_ref="request:A1").all()
    check("품의 승인 → 작성중 초안 1건(중복 없음)", len(rows) == 1 and rows[0].status == "작성중" and rows[0].by_id == "" and rows[0].category == "장비비")
import importlib; fd = importlib.import_module("app.derived")
from labmate_common.deps import CurrentUser
with S2_() as d: check("행정 알림: 품의 집행 초안", any(x.id.startswith("exp-req") for x in fd.derive(CurrentUser(id="st", role="staff", name="st"), d)))
eid = rows[0].id
r = c2.put(f"/expenses/{eid}", json={"project_id":"G","category":"장비비","title":"GPU","amount":3000000,"claim_date":today.isoformat(),"files":[{"name":"r.pdf","url":"/uploads/a/r.pdf"}]}, headers=ST)
check("행정이 고치면 초안을 맡음", r.status_code == 200 and r.json()["by_id"] == "st")
with S2_() as d:
    on_approval(d, {"type":"request","approval_id":"A2","doc_no":"PUR-2","doc_type":"구매 품의","status":"승인","title":"x","drafter_id":"s1","project_id":"G","amount":100,"category":""})
    d.commit()
    on_approval(d, {"type":"request","approval_id":"A2","doc_no":"PUR-2","doc_type":"구매 품의","status":"진행","drafter_id":"s1","project_id":"G","amount":100})
    d.commit()
    check("승인취소 → 맡지 않은 초안 거둠", d.query(Expense).filter_by(source_ref="request:A2").count() == 0)
# attendance trip
c3, S3 = h.make("attendance")
from app.sync import on_approval as att_on
from app.models import Leave
with S3() as d:
    tev = {"type":"request","approval_id":"T1","doc_no":"TRP-1","doc_type":"출장 품의","status":"승인","title":"학회","drafter_id":"s1","period_start":"2027-05-10","period_end":"2027-05-14"}
    att_on(d, tev); att_on(d, tev); d.commit()
    lv = d.query(Leave).filter_by(approval_id="T1").all()
    check("출장 품의 승인 → 출장 근태(승인·비차감 5일)", len(lv) == 1 and lv[0].type == "출장" and lv[0].status == "승인" and lv[0].days == 5)
    att_on(d, {**tev, "status": "진행"}); d.commit()
    check("승인취소 → 출장 취소", d.query(Leave).filter_by(approval_id="T1").one().status == "취소")
    d.add(Leave(uid="s2", type="연차", start_date=date(2027,6,1), end_date=date(2027,6,2), days=2, status="승인")); d.commit()
    att_on(d, {**tev, "approval_id":"T2", "drafter_id":"s2", "period_start":"2027-06-02", "period_end":"2027-06-03"}); d.commit()
    check("같은 기간 휴가가 있으면 출장 근태 넣지 않음", d.query(Leave).filter_by(approval_id="T2").count() == 0)
print(f"\n{h.n} checks passed")
