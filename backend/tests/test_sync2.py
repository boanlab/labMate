import fakeredis
import harness as h
from harness import H, check
from labmate_common.events import APPROVAL_STREAM, relay_once, consume_once
R = fakeredis.FakeRedis(decode_responses=True)
bc, BS = h.make("boards")
ac, AS = h.make("attendance"); import app.sync as asy; a_handler = asy.on_approval
from app.models import Leave, LeaveBalance
fc, FS = h.make("funds"); import app.sync as fsy; f_handler = fsy.on_approval
from app.models import Expense, Budget
from labmate_common.configstore import Setting
def pump():
    relay_once(R, session_factory=BS)
    consume_once(APPROVAL_STREAM, "attendance", a_handler, r=R, block_ms=1, session_factory=AS)
    consume_once(APPROVAL_STREAM, "funds", f_handler, r=R, block_ms=1, session_factory=FS)
STU, PROF, E, PEER, ADM = H("s1","master"), H("pf","prof"), H("st","staff"), H("s2","phd"), H("ad","admin")
def lst(lid):
    with AS() as d: return d.get(Leave, lid).status
def est(eid):
    with FS() as d: return d.get(Expense, eid).status
def spent():
    with FS() as d:
        b = d.query(Budget).filter_by(project_id="p1", category="재료비").first(); return b.spent if b else 0
def doc(ref, hdr, approvers=("pf",), amount=0, typ="구매"):
    return bc.post("/approvals", json={"type":typ,"title":"t","content":"","amount":amount,"approver_ids":list(approvers),"source_ref":ref}, headers=hdr)
with FS() as d: d.add(Setting(key="expense_approval", value=True)); d.commit()
F = [{"name":"r","url":"/u"}]
mkexp = lambda amt=500: fc.post("/expenses", json={"project_id":"p1","category":"재료비","title":"x","amount":amt,"files":F}, headers=E).json()

# A4 중복 문서
e = mkexp(); r1 = doc(f"expense:{e['id']}", E, amount=500); r2 = doc(f"expense:{e['id']}", E, amount=500)
check("A4: 같은 기안자 중복 상신 409", r1.status_code == 201 and r2.status_code == 409)
pump()
# A5 금액 불일치: 반려 → 금액 수정 → 승인취소 → 승인
bc.post(f"/approvals/{r1.json()['id']}/decide", json={"decision":"반려","comment":"x"}, headers=PROF); pump()
fc.put(f"/expenses/{e['id']}", json={"project_id":"p1","category":"재료비","title":"x","amount":900,"files":F}, headers=E)
bc.post(f"/approvals/{r1.json()['id']}/undo", headers=PROF); pump()
bc.post(f"/approvals/{r1.json()['id']}/decide", json={"decision":"승인","comment":""}, headers=PROF); pump()
check("A5: 결재 금액(500)≠집행(900)이면 승인 반영 안 함·예산 불변", est(e["id"]) != "승인" and spent() == 0)
# A3 다른 문서 전환 시 옛 이벤트 무시
e2 = mkexp(100); dA = doc(f"expense:{e2['id']}", E, amount=100).json(); pump()
bc.post(f"/approvals/{dA['id']}/recall", headers=E); pump()
dB = doc(f"expense:{e2['id']}", E, amount=100).json(); pump()
bc.post(f"/approvals/{dB['id']}/recall", headers=E); pump()
check("A3: 준비 — B 회수 후 작성중", est(e2["id"]) == "작성중")
# A 의 옛 '진행' 이벤트를 다시 넣는다(재시도 지연 흉내)
import json
old = next(x for x in R.xrange(APPROVAL_STREAM) if json.loads(x[1]["data"]).get("approval_id") == dA["id"] and json.loads(x[1]["data"])["status"] == "진행")
R.xadd(APPROVAL_STREAM, old[1]); pump()
check("A3: 늦게 온 옛 문서 '진행' 이벤트 무시", est(e2["id"]) == "작성중")
# A2 resync 순서: 옛 반려 A, 새 승인 B
e3 = mkexp(300); a1 = doc(f"expense:{e3['id']}", E, amount=300).json(); pump()
bc.post(f"/approvals/{a1['id']}/decide", json={"decision":"반려","comment":"x"}, headers=PROF); pump()
b1 = doc(f"expense:{e3['id']}", E, amount=300).json(); pump()
bc.post(f"/approvals/{b1['id']}/decide", json={"decision":"승인","comment":""}, headers=PROF); pump()
base = spent()
with FS() as d: x = d.get(Expense, e3["id"]); x.approval_id = ""; x.approval_seq = 0; d.commit()   # 마이그레이션 직후 흉내
bc.post("/approvals/resync", json={}, headers=ADM); pump()
check("A2: resync 는 최신 문서(승인)만 — 반려로 뒤집히지 않음", est(e3["id"]) == "승인" and spent() == base)
# A7 옛 문서(역할 기록 없음) + roles 표
e4 = mkexp(50); c1 = doc(f"expense:{e4['id']}", E, amount=50).json(); pump()
from app.models import Expense as _E  # noqa
import sys
bm = sys.modules  # boards 모델은 이미 언로드됨 → DB 직접 수정
from sqlalchemy import text
with BS() as d:
    d.execute(text("UPDATE approvals SET status='승인', steps=:s WHERE id=:i"), {"s": json.dumps([{"uid":"pf","decision":"승인","at":"","comment":""}]), "i": c1["id"]}); d.commit()
bc.post("/approvals/resync", json={}, headers=ADM); pump()
check("A7: 역할표 없이 resync → 승인 반영 안 함", est(e4["id"]) == "상신")
bc.post("/approvals/resync", json={"roles": {"pf": {"role":"prof","delegated":False}}}, headers=ADM); pump()
check("A7: 역할표와 함께 resync → 승인 반영", est(e4["id"]) == "승인")
# A6 결재 OFF 후 이벤트 무시
e5 = mkexp(70); f1 = doc(f"expense:{e5['id']}", E, amount=70).json(); pump()
with FS() as d: d.get(Setting, "expense_approval").value = False; d.commit()
before = spent()
bc.post(f"/approvals/{f1['id']}/decide", json={"decision":"승인","comment":""}, headers=PROF); pump()
check("A6: 결재 OFF 이후 결재 이벤트로 이중 차감 없음", spent() == before)
with FS() as d: d.get(Setting, "expense_approval").value = True; d.commit()
# 결재자 변경(대결)
lv = ac.post("/leaves", json={"type":"연차","start_date":"2027-02-01","end_date":"2027-02-01"}, headers=STU).json()
g = doc(f"leave:{lv['id']}", STU, approvers=("s2",), typ="휴가").json()
check("대결: 학생 최종결재자는 403", bc.post(f"/approvals/{g['id']}/decide", json={"decision":"승인","comment":""}, headers=PEER).status_code == 403)
r = bc.post(f"/approvals/{g['id']}/reassign", json={"uid":"pf"}, headers=STU)
check("대결: 기안자가 교수에게 넘김", r.status_code == 200 and r.json()["steps"][0]["uid"] == "pf")
check("대결: 무관한 사람은 못 넘김", bc.post(f"/approvals/{g['id']}/reassign", json={"uid":"st"}, headers=H("x9","master")).status_code == 403)
bc.post(f"/approvals/{g['id']}/decide", json={"decision":"승인","comment":""}, headers=PROF); pump()
check("대결: 넘겨받은 교수 승인 → 휴가 승인", lst(lv["id"]) == "승인")
# A1 취소 규칙
from datetime import date, timedelta
_wd = [date.today() - timedelta(days=k) for k in range(2, 12) if (date.today() - timedelta(days=k)).weekday() < 5][:2]
past = ac.post("/leaves", json={"type":"연차","start_date":min(_wd).isoformat(),"end_date":max(_wd).isoformat()}, headers=STU).json()
gp = doc(f"leave:{past['id']}", STU, typ="휴가").json(); bc.post(f"/approvals/{gp['id']}/decide", json={"decision":"승인","comment":""}, headers=PROF); pump()
check("A1: 다녀온 승인 휴가 본인 취소 409", ac.post(f"/leaves/{past['id']}/cancel", headers=STU).status_code == 409)
check("A1: 행정은 정정(취소) 가능", ac.post(f"/leaves/{past['id']}/cancel", headers=E).status_code == 200)
check("A1: 미래 승인 휴가 본인 취소 가능", ac.post(f"/leaves/{lv['id']}/cancel", headers=STU).status_code == 200)
# A12 대기 포함 잔여
with AS() as d:
    b = d.get(LeaveBalance, "s1"); b.granted = 5; b.used = 0; d.commit()
ok1 = ac.post("/leaves", json={"type":"연차","start_date":"2027-03-01","end_date":"2027-03-03"}, headers=STU)
ok2 = ac.post("/leaves", json={"type":"연차","start_date":"2027-03-08","end_date":"2027-03-10"}, headers=STU)
check("A12: 대기 3일 + 새 3일 > 잔여 5일 → 409", ok1.status_code == 201 and ok2.status_code == 409)
# A12 반려 부활 이중 사용
L1 = ok1.json(); d1 = doc(f"leave:{L1['id']}", STU, typ="휴가").json(); pump()
bc.post(f"/approvals/{d1['id']}/decide", json={"decision":"반려","comment":"x"}, headers=PROF); pump()
L2 = ac.post("/leaves", json={"type":"연차","start_date":"2027-03-01","end_date":"2027-03-03"}, headers=STU).json()
bc.post(f"/approvals/{d1['id']}/resubmit", json={"type":"휴가","title":"t","content":"","approver_ids":["pf"]}, headers=STU); pump()
check("A12: 같은 기간 새 신청이 있으면 반려 건 부활 안 함", lst(L1["id"]) == "반려")
print(f"\n{h.n} checks passed")
