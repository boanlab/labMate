import harness as h
from harness import H, check
PF, ST, S1, S2, AD = H("pf","prof"), H("st","staff"), H("s1","master"), H("s2","phd"), H("ad","admin")
c, S = h.make("projects")
from app.models import ArchivePage, NotePage, Project
from labmate_common.notifications import Notification
import importlib; dv = importlib.import_module("app.derived")
from labmate_common.deps import CurrentUser
# publications
r = c.post("/publications", json={"kind":"국제논문지","title":"내 논문","status":"투고"}, headers=S1)
check("학생 실적 등록", r.status_code == 201); p1 = r.json()
check("학생 등록은 확인 대기 + 본인 저자", p1["confirmed"] is False and "s1" in p1["author_uids"])
al = [x for x in dv.derive(CurrentUser(id="pf", role="prof", name="pf"), S()) if x.id.startswith("pub-wait")]
check("교수 알림: 실적 확인 대기", al and "1건" in al[0].title)
check("다른 학생은 수정 403", c.patch(f"/publications/{p1['id']}", json={"kind":"국제논문지","title":"x"}, headers=S2).status_code == 403)
check("저자 학생 상태 변경", c.patch(f"/publications/{p1['id']}", json={"kind":"국제논문지","title":"내 논문","status":"게재확정"}, headers=S1).json()["status"] == "게재확정")
check("학생은 확인 403", c.post(f"/publications/{p1['id']}/confirm", headers=S1).status_code == 403)
r = c.post(f"/publications/{p1['id']}/confirm", headers=ST).json()
check("행정 확인", r["confirmed"] is True)
with S() as d: check("확인 알림(저자)", d.query(Notification).filter_by(user_id="s1", title="실적 확인").count() == 1)
r = c.patch(f"/publications/{p1['id']}", json={"kind":"국제논문지","title":"내 논문","status":"게재완료"}, headers=S1).json()
check("학생이 확인된 실적 고치면 다시 확인 대기", r["confirmed"] is False)
check("관리자 등록은 바로 확인", c.post("/publications", json={"kind":"국제논문지","title":"교수 논문","funding_ids":["G1"]}, headers=PF).json()["confirmed"] is True)
c.post(f"/publications/{p1['id']}/confirm", headers=PF)
check("확인된 실적은 학생이 삭제 403", c.delete(f"/publications/{p1['id']}", headers=S1).status_code == 403)
# notes submit share
with S() as d: d.add(NotePage(id="n1", owner_id="s1", title="주간 노트", share_uids=[])); d.commit()
check("공유 없이 제출 409", c.post("/notes/n1/lock?lock=true", headers=S1).status_code == 409)
r = c.post("/notes/n1/lock?lock=true&share=pf", headers=S1)
check("제출 시 지도교수 자동 공유", r.status_code == 200 and "pf" in r.json()["share_uids"] and r.json()["locked_at"])
with S() as d:
    n = d.query(Notification).filter_by(user_id="pf", title="연구노트 제출").one()
    check("제출 알림 링크 ?open=", n.link == "/notes?open=n1")
# archive
with S() as d:
    d.add(ArchivePage(id="a1", owner_id="s2", title="매뉴얼", content="v1", files=[{"name":"m.pdf","url":"/uploads/x/m.pdf"}]))
    d.add(ArchivePage(id="f1", owner_id="s1", title="폴더")); d.add(ArchivePage(id="c1", owner_id="s2", parent_id="f1", title="남의 문서"))
    d.add(ArchivePage(id="c2", owner_id="s1", parent_id="f1", title="내 문서")); d.commit()
check("남의 자료 첨부 제거 403", c.patch("/archive/a1", json={"files": []}, headers=S1).status_code == 403)
check("남의 자료 이동 403", c.patch("/archive/a1", json={"parent_id": "f1"}, headers=S1).status_code == 403)
check("남의 자료 본문 수정 허용", c.patch("/archive/a1", json={"content": "v2"}, headers=S1).status_code == 200)
revs = c.get("/archive/a1/revisions", headers=S1).json()
check("이전 판 기록", len(revs) == 1 and revs[0]["content"] == "v1")
check("이전 판 복원", c.post(f"/archive/a1/restore/{revs[0]['id']}", headers=S2).json()["content"] == "v1")
check("폴더 삭제(작성자)", c.delete("/archive/f1", headers=S1).status_code == 204)
with S() as d:
    check("남의 하위 문서는 위로 올리고 남김", d.get(ArchivePage, "c1").deleted_at is None and d.get(ArchivePage, "c1").parent_id == "")
    check("내 하위 문서는 함께 삭제(소프트삭제라 조회에서 빠짐)", d.get(ArchivePage, "c2") is None)
# OKR
o = c.post("/objectives", json={"period":"2026-Q4","title":"논문 1편"}, headers=S1).json()
check("행정은 학생 목표 수정 403", c.patch(f"/objectives/{o['id']}", json={"title":"x"}, headers=ST).status_code == 403)
check("교수는 학생 목표 수정", c.patch(f"/objectives/{o['id']}", json={"title":"논문 2편"}, headers=PF).json()["title"] == "논문 2편")
k = c.post(f"/objectives/{o['id']}/key-results", json={"title":"투고"}, headers=S1).json()
check("KR 잘못된 값 422", c.patch(f"/key-results/{k['id']}", json={"target":"abc"}, headers=S1).status_code == 422)
check("KR 일부만 수정", c.patch(f"/key-results/{k['id']}", json={"current":1}, headers=S1).json()["title"] == "투고")
check("행정 목표 조회는 가능", len(c.get("/objectives?owner_id=s1", headers=ST).json()) >= 1)
# activity creator & manual status
pj = c.post("/projects", json={"kind":"activity","code":"P1","name":"논문 A","pm_id":"s2","lead_id":"pf","members":["s2"]}, headers=S1).json()
check("만든 학생이 수정 가능(담당 아님)", c.patch(f"/projects/{pj['id']}", json={**pj, "desc":"x"}, headers=S1).status_code == 200)
r = c.patch(f"/projects/{pj['id']}", json={**pj, "meta": {"manual_status":"완료"}}, headers=S1).json()
check("직접 완료 처리 + 만든 사람 기록 유지", r["meta"].get("manual_status") == "완료" and r["meta"].get("created_by") == "s1")
# grant overdue alert
with S() as d:
    from datetime import date
    d.add(Project(id="G0", code="G0", kind="grant", name="끝난 과제", start=date(2024,1,1), end=date(2025,12,31))); d.commit()
al = [x for x in dv.derive(CurrentUser(id="st", role="staff", name="st"), S()) if x.id == "gx-G0"]
check("기간 끝난 과제 종료 처리 알림", len(al) == 1)
print(f"\n{h.n} checks passed")
