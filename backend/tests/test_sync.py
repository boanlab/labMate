import fakeredis
import harness as h
from harness import H, check
from labmate_common.events import APPROVAL_STREAM, relay_once, consume_once
R = fakeredis.FakeRedis(decode_responses=True)

bc, BS = h.make("boards")
ac, AS = h.make("attendance");  import app.sync as asy; a_handler = asy.on_approval
from app.models import Leave, LeaveBalance
fc, FS = h.make("funds");       import app.sync as fsy; f_handler = fsy.on_approval
from app.models import Expense

def pump():
    relay_once(R, session_factory=BS)
    consume_once(APPROVAL_STREAM, "attendance", a_handler, r=R, block_ms=1, session_factory=AS)
    consume_once(APPROVAL_STREAM, "funds", f_handler, r=R, block_ms=1, session_factory=FS)

STU, PROF, STAFF, PEER = H("s1", "master"), H("pf", "prof"), H("st", "staff"), H("s2", "phd")
def leave_status(lid):
    with AS() as d: return d.get(Leave, lid).status
def used():
    with AS() as d: b = d.get(LeaveBalance, "s1"); return b.used if b else 0
def mkdoc(ref, approvers, hdr=STU, typ="휴가"):
    r = bc.post("/approvals", json={"type": typ, "title": "t", "content": "", "approver_ids": approvers, "source_ref": ref}, headers=hdr)
    assert r.status_code == 201, r.text; return r.json()

# ── 휴가: 승인 → 승인취소 → 반려 → 재상신 → 승인
lv = ac.post("/leaves", json={"type":"연차","start_date":"2026-12-07","end_date":"2026-12-08"}, headers=STU).json()
doc = mkdoc(f"leave:{lv['id']}", ["pf"]); pump()
check("휴가: 상신 직후 대기", leave_status(lv["id"]) == "대기")
bc.post(f"/approvals/{doc['id']}/decide", json={"decision":"승인","comment":""}, headers=PROF); pump()
check("휴가: 최종 승인 → 승인 + 연차 2일 차감", leave_status(lv["id"]) == "승인" and used() == 2)
pump(); pump()
check("휴가: 같은 이벤트 재처리해도 차감 1번", used() == 2)
bc.post(f"/approvals/{doc['id']}/undo", headers=PROF); pump()
check("휴가: 승인취소 → 대기 + 잔여 복원", leave_status(lv["id"]) == "대기" and used() == 0)
bc.post(f"/approvals/{doc['id']}/decide", json={"decision":"반려","comment":"기간 조정"}, headers=PROF); pump()
check("휴가: 반려 → 반려", leave_status(lv["id"]) == "반려")
bc.post(f"/approvals/{doc['id']}/resubmit", json={"type":"휴가","title":"t","content":"","approver_ids":["pf"]}, headers=STU); pump()
check("휴가: 재상신 → 대기", leave_status(lv["id"]) == "대기")
bc.post(f"/approvals/{doc['id']}/decide", json={"decision":"승인","comment":""}, headers=PROF); pump()
check("휴가: 재상신 후 승인 → 승인", leave_status(lv["id"]) == "승인" and used() == 2)

# ── 휴가: 회수 / 삭제
lv2 = ac.post("/leaves", json={"type":"연차","start_date":"2026-12-14","end_date":"2026-12-14"}, headers=STU).json()
d2 = mkdoc(f"leave:{lv2['id']}", ["pf"]); pump()
bc.post(f"/approvals/{d2['id']}/recall", headers=STU); pump()
check("휴가: 회수 → 대기 유지(재상신 가능)", leave_status(lv2["id"]) == "대기")
bc.delete(f"/approvals/{d2['id']}", headers=STU); pump()
check("휴가: 결재 문서 삭제 → 취소(같은 기간 재신청 가능)", leave_status(lv2["id"]) == "취소")
r = ac.post("/leaves", json={"type":"연차","start_date":"2026-12-14","end_date":"2026-12-14"}, headers=STU)
check("휴가: 삭제 후 같은 기간 재신청 201", r.status_code == 201)

# ── 휴가: 권한 없는 최종 결재자(학생 동료)
lv3 = ac.post("/leaves", json={"type":"연차","start_date":"2026-12-21","end_date":"2026-12-21"}, headers=STU).json()
d3 = mkdoc(f"leave:{lv3['id']}", ["s2"])
r = bc.post(f"/approvals/{d3['id']}/decide", json={"decision":"승인","comment":""}, headers=PEER)
check("휴가: 학생 동료의 최종 승인은 boards 가 403", r.status_code == 403)
# 남의 휴가에 문서를 걸어 승인 받으려는 시도(기안자≠신청자)
d4 = mkdoc(f"leave:{lv3['id']}", ["pf"], hdr=PEER)
bc.post(f"/approvals/{d4['id']}/decide", json={"decision":"승인","comment":""}, headers=PROF); pump()
check("휴가: 기안자가 신청자가 아니면 반영 안 함", leave_status(lv3["id"]) == "대기")
# 본인 취소 후 승인 이벤트 → 되살아나지 않음
ac.post(f"/leaves/{lv3['id']}/cancel", headers=STU)
bc.post(f"/approvals/{d3['id']}/recall", headers=STU)
check("휴가: 취소한 휴가 유지", leave_status(lv3["id"]) == "취소")

# ── 집행(결재 ON)
from app.models import Budget as B2
from labmate_common.configstore import Setting
with FS() as d:
    d.add(Setting(key="expense_approval", value=True)); d.commit()
def exp_status(eid):
    with FS() as d: return d.get(Expense, eid).status
def spent():
    with FS() as d:
        b = d.query(B2).filter_by(project_id="p1", category="재료비").first(); return b.spent if b else 0
E = H("st", "staff")
e = fc.post("/expenses", json={"project_id":"p1","category":"재료비","title":"x","amount":500,"files":[{"name":"r.pdf","url":"/uploads/r.pdf"}]}, headers=E).json()
check("집행: 결재 ON → 작성중", e["status"] == "작성중")
check("집행: 상신 확인은 상태를 바꾸지 않음", fc.post(f"/expenses/{e['id']}/submit", headers=E).status_code == 200 and exp_status(e["id"]) == "작성중")
de = mkdoc(f"expense:{e['id']}", ["pf"], hdr=E, typ="구매"); pump()
check("집행: 결재 진행 → 상신", exp_status(e["id"]) == "상신")
check("집행: 상신 중 수정 409", fc.put(f"/expenses/{e['id']}", json={"project_id":"p1","category":"재료비","title":"y","amount":900}, headers=E).status_code == 409)
bc.post(f"/approvals/{de['id']}/decide", json={"decision":"승인","comment":""}, headers=PROF); pump()
check("집행: 승인 → 승인 + 예산 차감", exp_status(e["id"]) == "승인" and spent() == 500)
bc.post(f"/approvals/{de['id']}/undo", headers=PROF); pump()
check("집행: 승인취소 → 상신 + 예산 복원(예전엔 남았음)", exp_status(e["id"]) == "상신" and spent() == 0)
bc.post(f"/approvals/{de['id']}/decide", json={"decision":"반려","comment":"증빙 보완"}, headers=PROF); pump()
check("집행: 반려 → 반려", exp_status(e["id"]) == "반려")
check("집행: 반려 건은 수정 가능", fc.put(f"/expenses/{e['id']}", json={"project_id":"p1","category":"재료비","title":"y","amount":700,"files":[{"name":"r.pdf","url":"/uploads/r.pdf"}]}, headers=E).status_code == 200)
bc.post(f"/approvals/{de['id']}/resubmit", json={"type":"구매","title":"t","content":"","approver_ids":["pf"]}, headers=E); pump()
bc.post(f"/approvals/{de['id']}/decide", json={"decision":"승인","comment":""}, headers=PROF); pump()
check("집행: 반려→재상신→승인 반영(예전엔 409 로 무시)", exp_status(e["id"]) == "승인" and spent() == 700)
# 회수 → 작성중
e2 = fc.post("/expenses", json={"project_id":"p1","category":"재료비","title":"z","amount":100,"files":[{"name":"r","url":"/u"}]}, headers=E).json()
de2 = mkdoc(f"expense:{e2['id']}", ["pf"], hdr=E, typ="구매"); pump()
bc.post(f"/approvals/{de2['id']}/recall", headers=E); pump()
check("집행: 회수 → 작성중(다시 상신 가능, 예전엔 상신 고착)", exp_status(e2["id"]) == "작성중")
de3 = mkdoc(f"expense:{e2['id']}", ["pf"], hdr=E, typ="구매"); pump()
check("집행: 새 문서로 재상신 → 상신", exp_status(e2["id"]) == "상신")
# 옛 문서 이벤트는 무시
bc.delete(f"/approvals/{de2['id']}", headers=E); pump()
check("집행: 옛 문서 삭제 이벤트는 새 문서 상태를 덮지 않음", exp_status(e2["id"]) == "상신")

# ── 장애 내성: Redis 없이 결재 → 나중에 relay
lv5 = ac.post("/leaves", json={"type":"연차","start_date":"2027-01-04","end_date":"2027-01-04"}, headers=STU).json()
d5 = mkdoc(f"leave:{lv5['id']}", ["pf"])
bc.post(f"/approvals/{d5['id']}/decide", json={"decision":"승인","comment":""}, headers=PROF)
check("장애: relay 전엔 미반영(outbox 에 대기)", leave_status(lv5["id"]) == "대기")
pump()
check("장애: relay 후 반영", leave_status(lv5["id"]) == "승인")
# 소비 실패 → 재시도
orig = a_handler; fails = {"n": 0}
def flaky(db, ev):
    if ev.get("status") == "승인" and fails["n"] < 1: fails["n"] += 1; raise RuntimeError("DB 일시 장애")
    orig(db, ev)
lv6 = ac.post("/leaves", json={"type":"연차","start_date":"2027-01-11","end_date":"2027-01-11"}, headers=STU).json()
d6 = mkdoc(f"leave:{lv6['id']}", ["pf"]); bc.post(f"/approvals/{d6['id']}/decide", json={"decision":"승인","comment":""}, headers=PROF)
relay_once(R, session_factory=BS)
ok, bad = consume_once(APPROVAL_STREAM, "attendance", flaky, r=R, block_ms=1, session_factory=AS)
check("장애: 처리 실패 시 ACK 안 함", bad >= 1 and leave_status(lv6["id"]) == "대기")
consume_once(APPROVAL_STREAM, "attendance", flaky, r=R, block_ms=1, session_factory=AS)
check("장애: 다음 루프에서 재처리되어 반영", leave_status(lv6["id"]) == "승인")
# resync 는 멱등
before = used()
bc.post("/approvals/resync", headers=H("ad", "admin")); pump()
check("resync: 다시 보내도 결과 같음", used() == before)
print(f"\n{h.n} checks passed")
