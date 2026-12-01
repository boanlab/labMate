import harness as h
from harness import H, check
from datetime import date
c, S = h.make("funds")
from app.periods import compute_periods, on_project, year_of
from app.models import Budget, Expense, Payslip, GrantPeriod
P = compute_periods(date(2025,3,1), date(2027,12,31), date(2025,6,1), None)
check("연차 구간: 짧은 첫 연차 + 1년씩 + 끝 자름", P == [(1,date(2025,3,1),date(2025,5,31)),(2,date(2025,6,1),date(2026,5,31)),(3,date(2026,6,1),date(2027,5,31)),(4,date(2027,6,1),date(2027,12,31))])
check("연차 구간: 해당 연도 없으면 시작일 기준", compute_periods(date(2025,1,1), date(2026,12,31), None, None) == [(1,date(2025,1,1),date(2025,12,31)),(2,date(2026,1,1),date(2026,12,31))])
check("연차 구간: 총 기간 없으면 해당 연도 하나", compute_periods(None, None, date(2026,3,1), date(2027,2,28)) == [(1,date(2026,3,1),date(2027,2,28))])
check("연차 구간: 기준이 시작 3년 뒤여도 앞쪽을 1년씩 채움", [x[0] for x in compute_periods(date(2023,3,1), date(2027,2,28), date(2026,3,1), None)] == [1,2,3,4])
# 예전 데이터(연차 0) → 이벤트로 자리 잡기 + 집행액 연차별 재계산
with S() as d:
    d.add_all([Budget(project_id="G", category="재료비", year_no=0, allocated=1000, spent=999),
               Budget(project_id="G", category="학생인건비", year_no=0, allocated=0, spent=0),
               Expense(project_id="G", category="재료비", title="옛 집행", amount=300, by_id="st", status="집행", claim_date=date(2025,1,10)),
               Expense(project_id="G", category="재료비", title="올해 집행", amount=200, by_id="st", status="집행", claim_date=date(2026,1,10)),
               Payslip(uid="s1", project_id="G", month="2026-02", amount=500, status="지급")]); d.commit()
ev = {"type":"grant","project_id":"G","start":"2025-01-01","end":"2027-12-31","year_start":"2026-01-01","year_end":"2026-12-31"}
with S() as d: on_project(d, ev); d.commit()
with S() as d:
    ps = d.query(GrantPeriod).filter_by(project_id="G").order_by(GrantPeriod.year_no).all()
    check("이벤트로 연차 구간 3개 저장", [(p.year_no, p.start.isoformat()) for p in ps] == [(1,"2025-01-01"),(2,"2026-01-01"),(3,"2027-01-01")])
    exp = {e.title: e.year_no for e in d.query(Expense).all()}
    check("예전 집행은 집행일 연차로", exp == {"옛 집행": 1, "올해 집행": 2})
    bs = {(b.category, b.year_no): b for b in d.query(Budget).filter(Budget.deleted_at.is_(None)).all()}
    check("예전 편성은 지금 연차(2차)로", bs[("재료비", 2)].allocated == 1000)
    check("집행액은 실제 기록으로 연차별 재계산(2차 200)", bs[("재료비", 2)].spent == 200)
    check("1차 집행 300 은 1차 행으로 드러남", bs[("재료비", 1)].spent == 300)
    check("인건비 지급 2026-02 → 2차 학생인건비 500", bs[("학생인건비", 2)].spent == 500)
with S() as d: on_project(d, ev); d.commit()     # 같은 이벤트 다시
with S() as d: check("같은 이벤트 재처리 멱등", d.query(GrantPeriod).filter_by(project_id="G").count() == 3)
E, PF, ST = H("st","staff"), H("pf","prof"), H("st","staff")
# 연차별 집행·잔액
r = c.post("/expenses", json={"project_id":"G","category":"재료비","title":"x","amount":700,"claim_date":"2026-05-01"}, headers=E)
check("2차 잔액(1000-200=800) 안 집행 201 · 2차로 기록", r.status_code == 201 and r.json()["year_no"] == 2)
check("2차 잔액 초과 409(연차 표시)", c.post("/expenses", json={"project_id":"G","category":"재료비","title":"y","amount":200,"claim_date":"2026-06-01"}, headers=E).status_code == 409)
# 이월
check("이월 사유 없으면 400", c.post("/budgets/carryover", json={"project_id":"G","category":"재료비","from_year":2,"amount":50}, headers=PF).status_code == 400)
check("학생 이월 403", c.post("/budgets/carryover", json={"project_id":"G","category":"재료비","from_year":2,"amount":50,"reason":"x"}, headers=H("s1","master")).status_code == 403)
check("잔액보다 큰 이월 409", c.post("/budgets/carryover", json={"project_id":"G","category":"재료비","from_year":2,"amount":500,"reason":"x"}, headers=PF).status_code == 409)
r = c.post("/budgets/carryover", json={"project_id":"G","category":"재료비","from_year":2,"amount":100,"reason":"연말 잔액"}, headers=PF).json()
check("이월 100: 2차 이월보냄·3차 이월받음", r[0]["carry_out"] == 100 and r[1]["carry_in"] == 100 and r[1]["year_no"] == 3)
check("마지막 연차 이월 400", c.post("/budgets/carryover", json={"project_id":"G","category":"재료비","from_year":3,"amount":10,"reason":"x"}, headers=PF).status_code == 400)
check("2차 잔액은 0(초과 집행 차단)", c.post("/expenses", json={"project_id":"G","category":"재료비","title":"z","amount":1,"claim_date":"2026-07-01"}, headers=E).status_code == 409)
check("3차는 이월받은 100 안에서 집행 가능", c.post("/expenses", json={"project_id":"G","category":"재료비","title":"w","amount":60,"claim_date":"2027-02-01"}, headers=E).status_code == 201)
check("이미 쓴 만큼은 이월 취소 불가", c.post("/budgets/carryover", json={"project_id":"G","category":"재료비","from_year":2,"amount":-100,"reason":"취소"}, headers=PF).status_code == 409)
r = c.post("/budgets/carryover", json={"project_id":"G","category":"재료비","from_year":2,"amount":-40,"reason":"일부 취소"}, headers=PF)
check("남은 만큼 이월 취소", r.status_code == 200 and r.json()[0]["carry_out"] == 60)
# 조회
cur = c.get("/budgets?current=true", headers=ST).json()
check("current=true 는 지금 연차 행만", cur and all(b["year_no"] == year_of(S(), "G", date.today()) for b in cur))
ps = c.get("/budgets/periods?project_id=G", headers=ST).json()
check("연차 목록 + 지금 연차 표시", len(ps) == 3 and sum(p["current"] for p in ps) == 1)
# 인건비 지급확정 → 그 달의 연차
c.post("/payroll/year-matrix", json={"year":"2027","project_id":"G","rows":[{"uid":"s1","grade":"석사과정","monthly":{"03":50}}]}, headers=E)
c.post("/payroll/confirm?month=2027-03", headers=E)
with S() as d:
    b3 = d.query(Budget).filter_by(project_id="G", category="학생인건비", year_no=3).one()
    check("2027-03 인건비 지급 → 3차 학생인건비 집행", b3.spent > 0)
print(f"\n{h.n} checks passed")
