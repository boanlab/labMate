import harness as h
from harness import H, check
from datetime import date
PF, ST, S1 = H("pf","prof"), H("st","staff"), H("s1","master")
# ── PR A 추가 ──
c3, S3 = h.make("funds")
from app.models import Expense as E3, Payslip, Budget
from app.periods import on_project as op3
from app.sync import on_approval
from labmate_common.configstore import Setting
with S3() as d:
    d.add(Setting(key="expense_approval", value=True))
    op3(d, {"type":"grant","project_id":"g2","seq":1,"start":"2025-03-01","end":"2027-02-28","year_start":"","year_end":""}); d.commit()
c3.post("/budgets/set", json={"project_id":"g2","category":"재료비","allocated":1000000,"year_no":1,"reason":"x"}, headers=PF)
c3.post("/budgets/set", json={"project_id":"g2","category":"학생인건비","allocated":100,"year_no":1,"reason":"x"}, headers=PF)
with S3() as d:
    d.add(E3(id="ex1", project_id="g2", category="재료비", title="draft", amount=10, status="작성중", by_id="st", year_no=1, claim_date=date(2025,5,1)))
    d.add(E3(id="ex2", project_id="g2", category="재료비", title="up", amount=20, status="상신", by_id="st", year_no=1, claim_date=date(2025,5,1), approval_id="ap2"))
    d.commit()
c3.delete("/expenses/ex1", headers=ST)  # 작성중 - before close fine anyway
with S3() as d: d.get(E3,"ex2").status="상신"; d.commit()
# close requires no pending → ex2 상신 pending
check("상신 건 있으면 마감 409", c3.post("/budgets/close", json={"project_id":"g2","year_no":1}, headers=ST).status_code == 409)
with S3() as d:
    from app.models import YearClose
    d.add(YearClose(project_id="g2", year_no=1, start=date(2025,3,1), end=date(2026,2,28), by_id="st")); d.commit()   # 과제 종료로 강제 마감된 상황
    on_approval(d, {"source_ref":"expense:ex2","drafter_id":"st","status":"승인","seq":99,"approval_id":"ap2","amount":20,
                    "decider":{"id":"pf","role":"prof","name":"교수"}}); d.commit()
    e2 = d.get(E3,"ex2"); b = d.query(Budget).filter_by(project_id="g2", category="재료비", year_no=1).one()
    check("마감 연차 결재 승인은 반영 보류", e2.status == "상신" and (b.spent or 0) == 0)
    from labmate_common.notifications import Notification
    check("보류 알림(기안자)", d.query(Notification).filter_by(user_id="st", title="마감 연차 결재 반영 보류").count() == 1)
    d.add(E3(id="ex3", project_id="g2", category="재료비", title="draft2", amount=5, status="작성중", by_id="st", year_no=1)); d.commit()
check("마감 연차 작성중 집행은 삭제 가능", c3.delete("/expenses/ex3", headers=ST).status_code == 204)
# payroll: closed project skipped, other project confirmed
with S3() as d:
    op3(d, {"type":"grant","project_id":"g3","seq":2,"start":"2025-03-01","end":"2027-02-28","year_start":"","year_end":""})
    d.add(Payslip(uid="s1", project_id="g2", month="2025-06", amount=50, status="예정"))
    d.add(Payslip(uid="s1", project_id="g3", month="2025-06", amount=70, status="예정")); d.commit()
r = c3.post("/payroll/confirm?month=2025-06", headers=ST)
with S3() as d:
    st2 = {p.project_id: p.status for p in d.query(Payslip).filter_by(month="2025-06").all()}
check("마감 과제는 건너뛰고 다른 과제는 확정", r.status_code == 200 and st2 == {"g2":"예정","g3":"지급"} and "건너뛴" in r.json()["detail"])
with S3() as d: check("지급확정 학생 알림", d.query(Notification).filter_by(user_id="s1", title="학생인건비 지급확정").count() == 1)
check("마감 연차 단건 참여율 409", c3.post("/participations/set", json={"uid":"s1","project_id":"g2","month":"2025-07","rate_pct":10,"amount":1}, headers=ST).status_code == 409)
r = c3.post("/payroll/year-matrix", json={"project_id":"g2","year":"2025","rows":[{"uid":"s1","name":"s1","grade":"석사","monthly":{"06":10,"03":10},"grades":{}}]}, headers=ST)
check("연 매트릭스: 마감 달은 그대로 두고 알림", r.status_code == 200 and "그대로" in r.json()["detail"])
st = c3.get("/budgets/settlement?project_id=g2&year_no=1", headers=ST).json()
check("정산: 미확정 인건비 달 표시", "2025-06" in st["pending_payroll"])
# over budget warn
with S3() as d:
    op3(d, {"type":"grant","project_id":"g4","seq":3,"start":"2025-03-01","end":"2027-02-28","year_start":"","year_end":""}); d.commit()
c3.post("/budgets/set", json={"project_id":"g4","category":"학생인건비","allocated":100,"year_no":1,"reason":"x"}, headers=PF)
with S3() as d: d.add(Payslip(uid="s2", project_id="g4", month="2025-08", amount=500, status="예정")); d.commit()
r = c3.post("/payroll/confirm?month=2025-08", headers=ST)
check("학생인건비 초과 지급확정 경고", "예산 초과" in r.json()["detail"])
# pay
with S3() as d: d.add(E3(id="ex4", project_id="g4", category="재료비", title="pay", amount=1, status="승인", by_id="s1", year_no=1)); d.commit()
check("지급 처리", c3.post("/expenses/ex4/pay", headers=ST).json()["status"] == "지급")
with S3() as d: check("지급 알림", d.query(Notification).filter_by(user_id="s1", title="연구비 지급 완료").count() == 1)
# unclose by period change → audit + notify closer
with S3() as d:
    d.add(YearClose(project_id="g4", year_no=1, start=date(2025,3,1), end=date(2026,2,28), by_id="st")); d.commit()
    op3(d, {"type":"grant","project_id":"g4","seq":4,"start":"2025-04-01","end":"2027-02-28","year_start":"","year_end":"","by":{"id":"pf","name":"교수"}}); d.commit()
    from labmate_common.audit import AuditLog
    check("기간 변경 마감 풀림 → 감사로그·알림", d.query(AuditLog).filter_by(action="연차 마감 해제(기간 변경)").count() == 1
          and d.query(Notification).filter_by(user_id="st", title="연차 마감이 풀렸습니다").count() == 1)
# projects perms
c4, S4 = h.make("projects")
g = c4.post("/projects", json={"code":"G9","name":"g","kind":"grant","category":"과제","start":"2026-01-01","end":"2027-12-31","lead_id":"pf","pm_id":"s1","members":["s1"]}, headers=ST)
check("행정 연구과제 등록", g.status_code == 201)
g = g.json()
_r = c4.patch(f"/projects/{g['id']}", json={**g, "end":"2028-12-31"}, headers=S1); print(_r.status_code, _r.text[:200]); check("실무담당 학생은 과제 기간 변경 403", _r.status_code == 403)
check("실무담당 학생은 기간 외 수정 가능", c4.patch(f"/projects/{g['id']}", json={**g, "desc":"x"}, headers=S1).status_code == 200)
check("행정 참여연구원 수정", c4.patch(f"/projects/{g['id']}", json={**g, "members":["s1","s2"]}, headers=ST).status_code == 200)
check("위임 연구원은 과제 종료 403", c4.post(f"/projects/{g['id']}/close", headers=H("dl","phd",True)).status_code == 403)
c4.post(f"/projects/{g['id']}/close", headers=PF)
check("종료 과제 삭제 409", c4.delete(f"/projects/{g['id']}", headers=PF).status_code == 409)
print(f"\n{h.n} checks passed")
