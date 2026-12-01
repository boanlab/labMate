import harness as h
from harness import H, check
A = H("st", "staff")
# ── funds
c, S = h.make("funds")
from app.models import Budget, Participation, Payslip
db = S(); db.add(Budget(id="b1", project_id="p1", category="재료비", allocated=1000, spent=0)); db.commit()
# 다른 탭에서 집행 300
db.get(Budget, "b1").spent = 300; db.commit()
r = c.patch("/budgets/b1", json={"project_id":"p1","category":"재료비","allocated":2000,"spent":0,"reason":"증액"}, headers=A)
db.expire_all()
check("funds: 편성액 수정이 집행액을 덮지 않음", r.status_code == 200 and db.get(Budget, "b1").spent == 300)
# 비활성 학생 sX 참여율·지급 이력
db.add_all([Participation(uid="sX", project_id="p1", rate_pct=50, month="2026-02"),
            Payslip(uid="sX", project_id="p1", month="2026-02", amount=1100000, status="지급")]); db.commit()
body = {"year":"2026","project_id":"p1","rows":[{"uid":"s1","name":"김학생","grade":"석사과정","monthly":{"03":50}}],
        "grade_rates":{"석사과정":1}}
r = c.post("/payroll/year-matrix", json=body, headers=A)
check("funds: 연간 저장 200", r.status_code == 200)
db.expire_all()
check("funds: 화면에 없는 학생 참여율 보존", db.query(Participation).filter_by(uid="sX").count() == 1)
amt = db.query(Payslip).filter_by(uid="s1", month="2026-03").one().amount
check("funds: 화면이 보낸 단가 무시(서버 설정 사용)", amt > 1)
c.post("/payroll/confirm?month=2026-02", headers=A); db.expire_all()
check("funds: 다음 지급확정 뒤에도 지급 이력 유지", db.query(Payslip).filter_by(uid="sX", status="지급").count() == 1)
# 보내지 않은 달 보존
c.post("/payroll/year-matrix", json={**body, "rows":[{"uid":"s1","grade":"석사과정","monthly":{"04":30}}]}, headers=A); db.expire_all()
check("funds: 보내지 않은 달(3월) 보존", db.query(Participation).filter_by(uid="s1", month="2026-03").count() == 1)
# 0 으로 보내면 지움
c.post("/payroll/year-matrix", json={**body, "rows":[{"uid":"s1","grade":"석사과정","monthly":{"04":0}}]}, headers=A); db.expire_all()
check("funds: 0 으로 보낸 달은 지움", db.query(Participation).filter_by(uid="s1", month="2026-04").count() == 0)
# 과제 간 100% 초과
r = c.post("/payroll/year-matrix", json={"year":"2026","project_id":"p2","rows":[{"uid":"s1","name":"김학생","grade":"석사과정","monthly":{"03":60}}]}, headers=A)
check("funds: 과제 합계 110% 차단(연간)", r.status_code == 400 and "김학생" in r.json()["detail"])
r = c.post("/participations/set", json={"uid":"s1","project_id":"p2","month":"2026-03","rate_pct":60}, headers=A)
check("funds: 과제 합계 110% 차단(단건)", r.status_code == 400)
r = c.post("/participations/set", json={"uid":"s1","project_id":"p2","month":"2026-03","rate_pct":50}, headers=A)
check("funds: 합계 100% 는 허용", r.status_code == 200)
# 실패한 연간 저장은 롤백되어야 함(부분 반영 없음)
db.expire_all()
check("funds: 실패한 저장은 반영 안 됨", db.query(Participation).filter_by(uid="s1", project_id="p2").one().rate_pct == 50)
# ── projects
c, S = h.make("projects")
from app.models import Publication
db = S(); db.add(Publication(id="pb", title="논문", kind="SCI", files=[{"url":"/uploads/a.pdf","name":"a.pdf"}])); db.commit()
r = c.patch("/publications/pb", json={"title":"논문","kind":"SCI","authors":"홍"}, headers=H("pf","prof"))
db.expire_all()
check("projects: 실적 부분 수정이 첨부를 지우지 않음", r.status_code == 200 and len(db.get(Publication, "pb").files) == 1)
# ── boards
c, S = h.make("boards")
P = H("s1","master")
mk = lambda: c.post("/approvals", json={"type":"일반","title":"t","body":"","approver_ids":["pf"]}, headers=P).json()
a1, a2, a3 = mk(), mk(), mk()
c.delete(f"/approvals/{a2['id']}", headers=P)
a4 = mk()
nos = [a1["doc_no"], a2["doc_no"], a3["doc_no"], a4["doc_no"]]
print("   문서번호:", nos)
check("boards: 삭제 후에도 문서번호 중복 없음", len(set(nos)) == 4)
print(f"\n{h.n} checks passed")
