"""MCP 도구 — 실제 서비스 위에서 업무 흐름. 각 도구가 화면과 같은 순서로 API 를 부르고, 권한은 서비스가 판단하는지 본다.
(오늘 = run.py 가 고정한 2026-11-25 수요일)"""
import mcpstack as ms
from mcpstack import ToolFailed, check

ms.user("ad", "admin", "관리자")
ms.user("pf", "prof", "김교수")
ms.user("st", "staff", "박행정")
ms.user("s1", "master", "이학생")
ms.user("s2", "phd", "정학생")
ms.user("dl", "phd", "최위임", delegated=True)
pf, st, s1, s2, dl, ad = (ms.Client(u) for u in ("pf", "st", "s1", "s2", "dl", "ad"))

# ── 읽기 도구 전부: 역할마다 입력 없이 부를 수 있는 읽기 도구가 오류 없이 돈다 ──
AI = {"mentor_weekly_review"}               # 별도 AI 를 부른다(테스트에서는 끔)
for who, c in (("pf", pf), ("st", st), ("s1", s1), ("dl", dl), ("ad", ad)):
    specs = c.rpc("tools/list")["result"]["tools"]
    bad = []
    for t in specs:
        if t["annotations"]["readOnlyHint"] and not t["inputSchema"]["required"] and t["name"] not in AI:
            out = c.raw(t["name"])
            if out["isError"]:
                bad.append(f"{t['name']}: {out['content'][0]['text'][:120]}")
    check(f"{who}: 입력 없는 읽기 도구 모두 정상" + (f" — {bad}" if bad else ""), not bad)

# ── 과제·업무 ──
p = pf.call("create_project", kind="grant", name="보안 과제", code="G-26", agency="IITP", member_ids=["s1"],
            start="2026-03-01", end="2027-02-28", lead_id="pf")["created"]
pid = p["id"]
check("교수: 연구과제 생성", p["kind"] == "grant" and p["name"] == "보안 과제")
check("학생은 연구과제 생성 불가(서비스가 거절)", "HTTP 403" in s1.fail("create_project", kind="grant", name="몰래 과제"))
act = s2.call("create_project", kind="activity", name="논문 스터디")["created"]
check("학생: 활동 프로젝트 생성은 가능", act["kind"] == "activity")
check("list_projects: 참여자에게 보임", any(x["id"] == pid for x in s1.call("list_projects")))
g = s1.call("get_project", project_id=pid)
check("get_project: 참여자 이름으로", g["lead"] == "김교수" and g["members"][0]["name"] == "이학생")

t = s1.call("create_task", project_id=pid, title="위협 모델 정리", assignee_id="s1", due="2026-12-10", body="초안\n\n두 번째 문단")["created"]
check("참여 학생: 업무 추가", t["title"] == "위협 모델 정리" and t["assignee_id"] == "s1")
check("비참여 학생: 업무 추가 거절", "HTTP 403" in s2.fail("create_task", project_id=pid, title="x"))
mine = s1.call("list_tasks")
check("list_tasks: 내 미완료 업무", [x["title"] for x in mine] == ["위협 모델 정리"] and mine[0]["project"])
u = s1.call("update_task", task_id=t["id"], status="완료")["updated"]
check("update_task: 상태만 바꿔도 제목·마감 유지", u["status"] == "완료" and u["title"] == "위협 모델 정리" and u["due"] == "2026-12-10")
check("완료 업무는 기본 목록에서 빠짐", s1.call("list_tasks") == "해당하는 업무가 없습니다.")
check("include_done 이면 보임", len(s1.call("list_tasks", include_done=True)) == 1)
err = s2.fail("update_task", task_id=t["id"], status="예정")
check("남의 과제 업무는 못 고침", "찾을 수 없습니다" in err or "HTTP 403" in err)
m = s1.call("add_milestone", project_id=pid, name="중간보고", due="2026-12-01")
check("마일스톤 추가", "중간보고" in str(m))
up = s1.call("upcoming_milestones", days=30)
check("다가오는 마일스톤에 보임", "중간보고" in str(up))

# ── 휴가: 신청 → 결재(교수) → 이벤트로 승인 반영 ──
r = s1.call("request_leave", type="연차", start_date="2026-12-01", end_date="2026-12-02", reason="가족 행사")
check("휴가 신청: 근무일 2일, 결재자 지도교수", r["leave"]["days"] == 2 and r["leave"]["status"] == "대기" and r["approver"] == "김교수")
doc_no = r["approval_doc"]
check("학생 결재함(todo)은 비어 있음", s1.call("list_approvals") == "해당하는 문서가 없습니다.")
todo = pf.call("list_approvals")
check("교수 todo 에 휴가 문서", [x["doc_no"] for x in todo] == [doc_no] and todo[0]["drafter"] == "이학생")
# 알림 종류 끄기 — 화면과 같은 계정 설정(notif_mute)을 MCP 알림 조회도 따른다
def kinds():
    out = pf.call("get_notifications")
    return {n["kind"] for n in out} if isinstance(out, list) else set()


check("교수 알림에 결재 요청", "approval" in kinds())
ms.svc["members"].put("/prefs/notif_mute", json={"value": ["approval"]}, headers=ms.H("pf"))
check("결재 알림을 끄면 MCP 알림에서도 빠짐", "approval" not in kinds())
ms.svc["members"].put("/prefs/notif_mute", json={"value": None}, headers=ms.H("pf"))
check("다시 켜면 보임", "approval" in kinds())
check("기안자는 승인 못 함", "차례" in s1.fail("decide_approval", approval_id=doc_no, decision="승인"))
check("결재선에 없는 사람은 문서를 못 찾음", "찾을 수 없습니다" in s2.fail("get_approval", approval_id=doc_no))
full = pf.call("get_approval", approval_id=doc_no)
check("get_approval: 본문·결재선", "가족 행사" in full["content"] and full["line"] == ["김교수:대기"])
check("반려에는 의견 필요(서비스 규칙)", "HTTP" in pf.fail("decide_approval", approval_id=doc_no, decision="반려"))
dec = pf.call("decide_approval", approval_id=doc_no, decision="승인", comment="다녀오세요")
check("교수 승인 → 문서 승인", dec["status"] == "승인")
ms.pump()
ls = s1.call("leave_status")
check("이벤트 반영: 휴가 승인·사용 2일", ls["leaves"][0]["status"] == "승인" and ls["used"] == 2)
check("이미 결재한 문서는 다시 결재 못 함", "차례" in pf.fail("decide_approval", approval_id=doc_no, decision="승인"))

# 대기 중 취소 → 결재 문서도 회수
r2 = s1.call("request_leave", type="반차", start_date="2026-12-04", end_date="2026-12-04")
check("반차 0.5일", r2["leave"]["days"] == 0.5)
c2 = s1.call("cancel_leave", leave_id=r2["leave"]["id"])
check("대기 휴가 취소 시 결재 문서 회수", c2["note"] == "결재 문서도 회수했습니다")
check("회수된 문서는 교수 todo 에서 사라짐", pf.call("list_approvals") == "해당하는 문서가 없습니다.")
check("남의 휴가는 취소 못 함", "찾을 수 없습니다" in s2.fail("cancel_leave", leave_id=r["leave"]["id"]))
check("관리자는 휴가 도구 자체가 없음", "알 수 없는 도구" in str(ad.rpc("tools/call", {"name": "request_leave", "arguments": {}})["error"]))

# ── 일반 결재: 결재선 필요, 반려 → 재상신 → 승인 ──
check("결재선 없이 상신하면 안내", "approver_ids" in s1.fail("create_approval", type="사유서", title="지각 사유"))
ap = s1.call("create_approval", type="사유서", title="지각 사유", content="교통 정체", approver_ids=["pf"])["created"]
check("결재 상신", ap["status"] == "진행")
pf.call("decide_approval", approval_id=ap["doc_no"], decision="반려", comment="사유를 자세히")
check("재상신 전 상태 확인: 반려", s1.call("get_approval", approval_id=ap["doc_no"])["status"] == "반려")
rs = s1.call("resubmit_approval", approval_id=ap["doc_no"], content="교통 정체(버스 사고, 증빙 첨부)")
check("반려 문서 재상신 → 진행", "진행" in str(rs))
check("남의 문서 재상신 불가", "내가 올린" in pf.fail("resubmit_approval", approval_id=ap["doc_no"]))
pf.call("decide_approval", approval_id=ap["doc_no"], decision="승인")
check("재상신 문서 승인", s1.call("get_approval", approval_id=ap["doc_no"])["status"] == "승인")
dr = s1.call("create_approval", type="일반보고", title="임시 보고", draft=True)["created"]
check("임시저장은 결재선 없이 가능", dr["status"] == "임시저장")
check("회수: 아직 아무도 결재 안 한 내 문서",
      s1.call("recall_approval", approval_id=s1.call("create_approval", type="일반보고", title="회수할 것", approver_ids=["pf"])["created"]["doc_no"])
      ["recalled"]["status"] == "회수")

# ── 연구노트: 쓰기 → 덧붙이기 → 제출(공유) → 교수 확인 ──
n = s1.call("write_note", title="실험 1일차", content="환경 구성", project_id=pid, tags=["실험"])["created"]
s1.call("write_note", note_id=n["id"], content="결과: 성공")
body = s1.call("get_note", note_id=n["id"])
check("노트 덧붙이기(append)", "환경 구성" in str(body) and "결과: 성공" in str(body))
check("남의 노트는 안 보임(공유 전)", "찾을 수 없습니다" in s2.fail("get_note", note_id=n["id"]))
sub = s1.call("submit_note", note_id=n["id"], share_ids=["pf"])
check("제출: 잠금 + 교수 공유", sub["submitted"] and sub["shared_with"] == ["김교수"])
check("제출한 노트는 못 고침", "HTTP" in s1.fail("write_note", note_id=n["id"], content="몰래 수정"))
conf = pf.call("confirm_note", note_id=n["id"])
check("교수 확인", conf["confirmed"])
check("학생에게는 confirm_note 가 없음", "confirm_note" not in s1.names())

# ── 일정·공지·게시판 ──
s1.call("create_event", title="개인 메모", date="2026-12-03")
ev = s1.call("create_event", title="랩 세미나", date="2026-12-03", time="14:00", scope="전체 구성원")["created"]
check("일정 추가", ev["title"] == "랩 세미나" and ev["scope"] == "전체 구성원")
cal = s2.call("list_events", start="2026-12-01", end="2026-12-07")
check("전체 일정은 다른 구성원에게 보임, 개인 일정은 안 보임", [e["title"] for e in cal["events"]] == ["랩 세미나"])
check("승인된 휴가가 일정에 함께", cal["leaves"] == [{"who": "이학생", "type": "연차", "start_date": "2026-12-01", "end_date": "2026-12-02"}])
eid = ev["id"]
check("남의 일정 삭제 거절", "HTTP 403" in s2.fail("delete_event", event_id=eid))
# 전체 구성원 일정: 수정은 교수·행정만, 삭제는 만든 사람도
check("전체 일정: 만든 학생도 수정은 거절", "HTTP 403" in s1.fail("update_event", event_id=eid, title="랩 세미나(변경)"))
check("전체 일정: 만든 학생은 삭제", "지웠습니다" in s1.call("delete_event", event_id=eid))
ev2 = s1.call("create_event", title="랩 회식", date="2026-12-04", scope="전체 구성원")["created"]
check("전체 일정: 교수는 남이 만든 것도 삭제", "지웠습니다" in pf.call("delete_event", event_id=ev2["id"]))
check("지운 일정은 목록에서 빠짐", s2.call("list_events", start="2026-12-01", end="2026-12-07")["events"] == [])
nt = pf.call("create_notice", title="연말 대청소", body="12/20 오후", required=True)
check("교수 공지(확인 필수)", "연말 대청소" in str(nt))
check("학생에게도 공지 작성 도구", "create_notice" in s1.names())
un = s1.call("list_notices", unacked_only=True)
check("학생: 미확인 공지", [x["title"] for x in un] == ["연말 대청소"])
s1.call("ack_notice", notice_id=un[0]["id"])
check("확인하면 미확인 목록에서 빠짐", s1.call("list_notices", unacked_only=True) == "해당하는 공지가 없습니다.")
check("교수에게는 확인자 반영", s1.call("list_notices")[0]["acked"] is True)
po = s1.call("create_post", category="자유", title="점심 메뉴", body="추천 받아요")
post_id = next(x["id"] for x in s2.call("list_posts") if x["title"] == "점심 메뉴")
s2.call("add_comment", post_id=post_id, text="김치찌개")
gp = s1.call("get_post", post_id=post_id)
check("게시글 + 댓글", "김치찌개" in str(gp))
cm = next(c for c in gp["comments"] if "김치찌개" in str(c))
check("남의 댓글 수정 거절", "HTTP 403" in s1.fail("edit_comment", post_id=post_id, comment_id=cm["id"], text="된장찌개"))
s2.call("edit_comment", post_id=post_id, comment_id=cm["id"], text="된장찌개")
check("내 댓글 수정", "된장찌개" in str(s1.call("get_post", post_id=post_id)))

# ── 출퇴근·근태 정정 ──
ci = s1.call("attendance", action="check_in", note="재택")
check("출근", ci.get("check_in"))
check("교수: 오늘 근태에 학생", any(x["who"] == "이학생" for x in pf.call("attendance")))
fx = s1.call("request_attendance_fix", date="2026-11-24", check_in="09:00", check_out="18:00", reason="태그 누락")["requested"]
check("근태 정정 요청", fx["status"] == "대기")
pend = pf.call("pending_hr_requests")
check("교수 처리 대기에 정정 요청", "태그 누락" in str(pend) or fx["id"] in str(pend))
check("학생이 정정 승인 시도 → 도구 없음", "decide_attendance_fix" not in s1.names())
pf.call("decide_attendance_fix", request_id=fx["id"], decision="승인")
hist = s1.call("attendance_history", start="2026-11-24", end="2026-11-24")
check("정정 승인 → 기록 반영", "09:00" in str(hist))

# ── 자원 예약 ──
lb = s1.call("list_bookings", start="2026-12-02", end="2026-12-02")
check("예약 가능 자원(설정 기본값)", lb["bookable"] == ["세미나실"] and lb["bookings"] == [])
bk = s1.call("book_resource", resource="세미나실", date="2026-12-02", start="10:00", end="11:00", purpose="회의")["booked"]
check("예약", bk["resource"] == "세미나실" and bk["start"] == "10:00")
check("겹치는 예약 거절", "예약 충돌" in s2.fail("book_resource", resource="세미나실", date="2026-12-02", start="10:30", end="11:30"))
check("없는 자원 예약 거절", "HTTP 400" in s1.fail("book_resource", resource="회의실", date="2026-12-02"))
other = s2.call("list_bookings", start="2026-12-02", end="2026-12-02")["bookings"]
check("다른 사람 목록: 예약자 이름·mine=false", other[0]["by"] == "이학생" and other[0]["mine"] is False)
check("남의 예약 변경 거절", "HTTP 403" in s2.fail("update_booking", booking_id=bk["id"], start="15:00", end="16:00"))
s1.call("update_booking", booking_id=bk["id"], start="15:00", end="16:00")
moved = s1.call("list_bookings", start="2026-12-02", end="2026-12-02")["bookings"][0]
check("예약 변경: 시간만 바뀌고 용도 유지", moved["start"] == "15:00" and moved["purpose"] == "회의")
check("남의 예약 취소 거절", "HTTP 403" in s2.fail("cancel_booking", booking_id=bk["id"]))
check("예약 취소", s1.call("cancel_booking", booking_id=bk["id"]) == "예약을 취소했습니다.")
check("취소 후 목록 비어 있음", s1.call("list_bookings", start="2026-12-02", end="2026-12-02")["bookings"] == [])

# ── 검색·브리핑 ──
srch = s1.call("search", query="위협")
check("검색: 내 업무가 걸림", "위협 모델 정리" in str(srch))
check("검색: 남의 비공개 노트는 안 걸림", "실험 1일차" not in str(s2.call("search", query="실험")))
brief = s1.call("my_briefing")
check("브리핑", isinstance(brief, dict))

# ── 회의록: 참석자·행정도 수정, 삭제는 작성자·교수 ──
mt = s1.call("create_meeting", title="주간 회의", date="2026-11-24", attendee_ids=["s2"], decisions="안건 1")["created"]
check("참석자도 회의록 수정", s2.call("update_meeting", meeting_id=mt["id"], decisions="안건 2 추가")["updated"]["title"] == "주간 회의")
check("행정도 회의록 수정", st.call("update_meeting", meeting_id=mt["id"], title="주간 회의(정리)")["updated"]["title"] == "주간 회의(정리)")
ms.user("s3", "under", "한학부")
s3 = ms.Client("s3")
mt2 = s1.call("create_meeting", title="소규모 회의", date="2026-11-24", attendee_ids=["s2"])["created"]
check("참석자 아닌 학생은 수정 거절(또는 안 보임)", any(k in s3.fail("update_meeting", meeting_id=mt2["id"], title="x") for k in ("HTTP 403", "찾을 수 없")))
check("참석자는 회의록 삭제 거절", "HTTP 403" in s2.fail("delete_item", target="meeting", target_id=mt["id"]))
check("행정도 남의 회의록 삭제는 거절", "HTTP 403" in st.fail("delete_item", target="meeting", target_id=mt["id"]))
check("작성자는 회의록 삭제", s1.call("delete_item", target="meeting", target_id=mt["id"]) == "회의록 '주간 회의(정리)'을(를) 지웠습니다.")

# ── 구성원 선택 일정: 만든 사람도 수정 ──
gv = s1.call("create_event", title="논문 리뷰", date="2026-12-08", scope="구성원 선택", attendee_ids=["s2"])["created"]
check("구성원 선택 일정: 참석자 아닌 작성자도 수정", s1.call("update_event", event_id=gv["id"], time="15:00")["updated"]["time"] == "15:00")
check("구성원 선택 일정: 참석자 수정", s2.call("update_event", event_id=gv["id"], title="논문 리뷰(변경)")["updated"]["title"] == "논문 리뷰(변경)")
check("구성원 선택 일정: 관계없는 학생은 보이지도 않음", "찾을 수 없" in s3.fail("update_event", event_id=gv["id"], title="x"))

# ── 활동 프로젝트: 구성원 누구나 보고 업무를 더하고 맡는다(연구과제는 그대로 참여자만) ──
check("남이 만든 활동 프로젝트도 목록에 보임", any(x["id"] == act["id"] for x in s1.call("list_projects")))
at = s1.call("create_task", project_id=act["id"], title="자료 조사", assignee_id="s3")["created"]
check("비참여 학생이 활동 프로젝트에 업무 추가·다른 학생에게 배정", at["assignee_id"] == "s3")
check("배정받은 학생 업무 목록에 보임", any(x["title"] == "자료 조사" for x in s3.call("list_tasks")))
check("연구과제는 비참여자에게 배정 거절", "HTTP 400" in s1.fail("create_task", project_id=pid, title="x", assignee_id="s3"))
check("연구과제는 비참여자에게 안 보임", "HTTP 404" in s3.fail("get_project", project_id=pid))
check("관리자에게는 업무 도구 없음(그대로)", "create_task" not in ad.names())

# ── 게시판 관리 삭제: 행정·위임도 ──
p1 = s1.call("create_post", category="자유", title="내릴 글")["created"]
s2.call("add_comment", post_id=p1["id"], text="부적절한 댓글")
s2.call("add_comment", post_id=p1["id"], text="평범한 댓글")
cm_ = {c["text"]: c["id"] for c in s1.call("get_post", post_id=p1["id"])["comments"]}
check("학생은 남의 댓글 삭제 거절", "HTTP 403" in s3.fail("delete_comment", post_id=p1["id"], comment_id=cm_["평범한 댓글"]))
check("위임 학생이 남의 댓글 삭제", dl.call("delete_comment", post_id=p1["id"], comment_id=cm_["부적절한 댓글"])["comments_left"] == 1)
check("행정에게도 댓글 삭제 도구", "delete_comment" in st.names())
check("행정이 남의 게시글 삭제", "내릴 글" in st.call("delete_item", target="post", target_id=p1["id"]))

# ── delete_item ──
tk = s1.call("create_task", project_id=pid, title="지울 업무")["created"]
check("남의 업무 삭제 거절", any(k in s2.fail("delete_item", target="task", target_id=tk["id"]) for k in ("HTTP 403", "찾을 수 없")))
check("내가 만든 업무 삭제", s1.call("delete_item", target="task", target_id=tk["id"]) == "업무 '지울 업무'을(를) 지웠습니다.")
check("지운 업무는 목록에서 빠짐", all(x["title"] != "지울 업무" for x in s1.call("list_tasks", scope="all", include_done=True)))
check("없는 id 는 찾을 수 없다고(조용히 성공하지 않음)", "찾을 수 없" in s1.fail("delete_item", target="task", target_id="nope"))
ml = next(m for m in s1.call("get_project", project_id=pid)["milestones"] if m["name"] == "중간보고")
check("마일스톤 삭제", "중간보고" in s1.call("delete_item", target="milestone", target_id=ml["id"]))
nn = s1.call("write_note", title="지울 노트")["created"]
check("남의 노트는 찾을 수 없음", "찾을 수 없" in s2.fail("delete_item", target="note", target_id=nn["id"]))
check("내 노트 삭제", "지울 노트" in s1.call("delete_item", target="note", target_id=nn["id"]))
check("확인(잠금)된 노트는 삭제 거절", "HTTP 409" in s1.fail("delete_item", target="note", target_id=n["id"]))
dlg = s1.call("add_daily_log", title="지울 기록")["created"]
check("남의 일일 기록 삭제 거절", "HTTP 404" in s2.fail("delete_item", target="daily_log", target_id=dlg["id"]))
check("내 일일 기록 삭제", "지웠습니다" in s1.call("delete_item", target="daily_log", target_id=dlg["id"]))
pb = s1.call("add_publication", kind="논문", title="지울 실적", author_uids=["s1"])["created"]
check("확인 전 내 실적 삭제", "지울 실적" in s1.call("delete_item", target="publication", target_id=pb["id"]))
gl = s1.call("create_goal", title="지울 목표")["created"]
check("남의 목표 삭제 거절", any(k in s2.fail("delete_item", target="goal", target_id=gl["id"]) for k in ("HTTP 403", "찾을 수 없")))
check("내 목표 삭제", "지울 목표" in s1.call("delete_item", target="goal", target_id=gl["id"]))
ps = s1.call("create_post", category="자유", title="지울 글")["created"]
check("남의 게시글 삭제 거절(학생)", "HTTP 403" in s2.fail("delete_item", target="post", target_id=ps["id"]))
check("교수는 남의 게시글 삭제", "지울 글" in pf.call("delete_item", target="post", target_id=ps["id"]))
nc = pf.call("create_notice", title="지울 공지")["created"]
check("학생은 공지 삭제 거절", "HTTP 403" in s1.fail("delete_item", target="notice", target_id=nc["id"]))
check("교수 공지 삭제", "지울 공지" in pf.call("delete_item", target="notice", target_id=nc["id"]))
sn = s1.call("create_notice", title="세미나 장소 변경", body="6층 세미나실")["created"]
check("학생 공지 작성", sn.get("title") == "세미나 장소 변경")
check("다른 학생도 학생 공지를 봄", "세미나 장소 변경" in str(s2.call("list_notices")))
check("다른 학생은 학생 공지 삭제 거절", "HTTP 403" in s2.fail("delete_item", target="notice", target_id=sn["id"]))
check("작성 학생은 자기 공지 삭제", "세미나 장소 변경" in s1.call("delete_item", target="notice", target_id=sn["id"]))
ad1 = s1.call("create_approval", type="일반보고", title="지울 보고", approver_ids=["pf"])["created"]
check("결재 전 내 문서 삭제(문서번호로)", "지울 보고" in s1.call("delete_item", target="approval", target_id=ad1["doc_no"]))
check("삭제한 문서는 교수 결재함에서 빠짐", "지울 보고" not in str(pf.call("list_approvals")))
check("결재가 끝난 문서는 삭제 거절", "HTTP 409" in s1.fail("delete_item", target="approval", target_id=ap["doc_no"]))
ms.pump()                                                     # 과제 기간 → funds 연차 구간
r = ms.svc["funds"].post("/budgets/set", json={"project_id": pid, "category": "재료비", "allocated": 1_000_000}, headers=ms.H("pf"))
check("예산 편성(준비)", r.status_code == 200)
ex = dl.call("create_expense", project_id=pid, category="재료비", title="지울 소모품", amount=10000)
ex_id = ex["created"]["id"] if "created" in ex else ex["id"]
check("학생에게는 집행 건이 안 보임(삭제 불가)", "찾을 수 없" in s2.fail("delete_item", target="expense", target_id=ex_id))
check("작성 중인 내 집행 건 삭제(위임)", "지울 소모품" in dl.call("delete_item", target="expense", target_id=ex_id))
check("모르는 대상", "지울 수 없는 대상" in s1.fail("delete_item", target="user", target_id="pf"))

try:
    ad.call("attendance")
    check("관리자 출퇴근 도구 숨김", False)
except ToolFailed as e:
    check("관리자 출퇴근 도구 숨김", "알 수 없는 도구" in str(e))

ms.done()
