import fakeredis, json
import harness as h
from harness import H, check
from labmate_common import events as ev
fc, FS = h.make("funds")
from app.models import Budget, Payslip
E, PF, S1 = H("st","staff"), H("pf","prof"), H("s1","master")
with FS() as d: d.add(Budget(project_id="p1", category="재료비", allocated=1000, spent=800)); d.commit()
check("예산 초과 집행 409", fc.post("/expenses", json={"project_id":"p1","category":"재료비","title":"x","amount":300}, headers=E).status_code == 409)
check("잔액 안 집행 201", fc.post("/expenses", json={"project_id":"p1","category":"재료비","title":"x","amount":200}, headers=E).status_code == 201)
body = {"year":"2026","project_id":"p1","rows":[{"uid":"s1","grade":"석사과정","monthly":{"03":50}}]}
fc.post("/payroll/year-matrix", json=body, headers=E); fc.post("/payroll/confirm?month=2026-03", headers=E)
fc.post("/payroll/year-matrix", json=body, headers=E)
with FS() as d: n = d.query(Payslip).filter_by(uid="s1", month="2026-03", status="예정").count()
check("지급된 달을 같은 값으로 다시 저장해도 '예정' 재생성 안 함", n == 0)
with FS() as d: sp = d.query(Budget).filter_by(project_id="p1", category="학생인건비").one().spent
check("지급확정 취소: 학생 403", fc.post("/payroll/unconfirm?month=2026-03", headers=S1).status_code == 403)
r = fc.post("/payroll/unconfirm?month=2026-03", headers=PF)
with FS() as d:
    st = d.query(Payslip).filter_by(uid="s1", month="2026-03").one().status
    sp2 = d.query(Budget).filter_by(project_id="p1", category="학생인건비").one().spent
check("지급확정 취소 → 예정 + 집행액 복원", r.status_code == 200 and st == "예정" and sp2 == sp - 1100000 and sp > 0)
# boards: notice ack reset / visibility, attachments, moderation audit
bc, BS = h.make("boards")
n = bc.post("/notices", json={"title":"필독","body":"a","required":True,"target_user_ids":["s1"]}, headers=PF).json()
check("대상 아닌 사람 확인 404", bc.post(f"/notices/{n['id']}/ack", headers=H("s2","phd")).status_code == 404)
bc.post(f"/notices/{n['id']}/ack", headers=S1)
u = bc.patch(f"/notices/{n['id']}", json={"title":"필독","body":"b(변경)","required":True,"target_user_ids":["s1"]}, headers=PF).json()
check("필독 내용 변경 → 확인 초기화", u["acked_user_ids"] == [])
a = bc.post("/approvals", json={"type":"일반","title":"t","content":"","approver_ids":["pf"],"files":[{"name":"q.pdf","url":"/uploads/q.pdf"}]}, headers=S1).json()
check("결재 첨부 저장", a["files"] and a["files"][0]["name"] == "q.pdf")
p = bc.post("/posts", json={"title":"글","body":"x","cat":"자유"}, headers=S1).json()
bc.delete(f"/posts/{p['id']}", headers=PF)
from labmate_common.audit import AuditLog
with BS() as d: check("교수의 남 글 삭제 감사로그", d.query(AuditLog).filter_by(action="게시글 관리 삭제").count() == 1)
# events dead-letter
R = fakeredis.FakeRedis(decode_responses=True)
R.xadd("st", {"data": json.dumps({"x": 1})})
def boom(db, p): raise RuntimeError("poison")
for _ in range(ev.MAX_DELIVERIES + 2):
    ev.consume_once("st", "g", boom, r=R, block_ms=1, session_factory=FS)
check("계속 실패하는 이벤트는 dead-letter 로", R.xlen("st:dead:g") == 1 and not R.xpending_range("st", "g", "-", "+", 10))
print(f"\n{h.n} checks passed")
