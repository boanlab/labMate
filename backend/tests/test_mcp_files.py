"""MCP 파일 — attach_file(직접 첨부), 1회용 업로드 링크, read_attachment(글·PDF·오피스·이미지)."""
import base64
import io
import os
import zipfile
from datetime import datetime, timedelta, timezone

import jwt
import mcpstack as ms
from mcpstack import check

from labmate_common.config import settings

ms.user("pf", "prof", "김교수")
ms.user("st", "staff", "박행정")
ms.user("s1", "master", "이학생")
ms.user("s2", "phd", "정학생")
ms.user("ad", "admin", "관리자")
pf, st, s1, s2, ad = (ms.Client(u) for u in ("pf", "st", "s1", "s2", "ad"))


def pdf(text: str) -> bytes:
    """글자 한 줄짜리 PDF(xref 오프셋까지 맞춘 최소 파일)."""
    stream = f"BT /F1 18 Tf 72 720 Td ({text}) Tj ET".encode()
    objs = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
            b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    out, offs = bytearray(b"%PDF-1.4\n"), []
    for i, o in enumerate(objs, 1):
        offs.append(len(out))
        out += b"%d 0 obj\n" % i + o + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1) + b"".join(b"%010d 00000 n \n" % x for x in offs)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, xref)
    return bytes(out)


def office(kind: str) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        if kind == "docx":
            z.writestr("word/document.xml", '<w:document><w:body><w:p><w:r><w:t>첫 문단 &amp; 기호</w:t></w:r></w:p>'
                                            '<w:p><w:r><w:t>둘째 문단</w:t></w:r></w:p></w:body></w:document>')
        elif kind == "xlsx":
            z.writestr("xl/sharedStrings.xml", "<sst><si><t>항목</t></si><si><t>금액</t></si></sst>")
            z.writestr("xl/worksheets/sheet1.xml", '<worksheet><sheetData><row><c t="s"><v>0</v></c><c t="s"><v>1</v></c></row>'
                                                   '<row><c t="inlineStr"><is><t>GPU</t></is></c><c><v>1200000</v></c></row></sheetData></worksheet>')
        elif kind == "pptx":
            for i, t in ((2, "결론"), (1, "개요")):
                z.writestr(f"ppt/slides/slide{i}.xml", f"<p:sld><a:p><a:r><a:t>{t}</a:t></a:r></a:p></p:sld>")
        elif kind == "hwpx":
            z.writestr("Contents/section0.xml", "<hs:sec><hp:p><hp:run><hp:t>한글 문서 본문</hp:t></hp:run></hp:p></hs:sec>")
    return buf.getvalue()


PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==")
b64 = lambda b: base64.b64encode(b).decode()  # noqa: E731

pid = pf.call("create_project", kind="grant", name="첨부 과제", member_ids=["s1"], start="2026-01-01", end="2026-12-31")["created"]["id"]
task = s1.call("create_task", project_id=pid, title="실험")["created"]

# ── attach_file ──
r = s1.call("attach_file", target="task", target_id=task["id"], filename="결과.csv", text="a,b\n1,2\n")
check("글 파일 첨부(업무)", r["attached"] == ["결과.csv"] and r["files_now"] == ["결과.csv"])
r = s1.call("attach_file", target="task", target_id=task["id"], filename="보고서.pdf", content_base64=b64(pdf("Hello LabMate PDF")))
check("이진 파일 첨부는 기존 첨부에 덧붙임", r["files_now"] == ["결과.csv", "보고서.pdf"])
check("업무 제목·상태는 그대로", [(x["title"], x["status"]) for x in s1.call("list_tasks", scope="all")] == [("실험", "예정")])
check("text·base64 둘 다 주면 거절", "하나만" in s1.fail("attach_file", target="task", target_id=task["id"], filename="x.txt", text="a", content_base64="YQ=="))
check("둘 다 없으면 거절", "하나만" in s1.fail("attach_file", target="task", target_id=task["id"], filename="x.txt"))
check("base64 오류", "base64" in s1.fail("attach_file", target="task", target_id=task["id"], filename="x.bin", content_base64="@@@"))
check("허용 안 된 확장자는 서비스가 거절", "HTTP 400" in s1.fail("attach_file", target="task", target_id=task["id"], filename="run.sh", text="rm -rf /"))
check("모르는 대상", "첨부할 수 없는 대상" in s1.fail("attach_file", target="user", target_id="pf", filename="a.txt", text="x"))

before = sum(len(f) for _, _, f in os.walk(ms.UPLOADS))
check("남의 과제 업무: 찾을 수 없음", "찾을 수 없" in s2.fail("attach_file", target="task", target_id=task["id"], filename="a.txt", text="x"))
s1.call("create_post", category="자유", title="공유 자료", body="참고")
post_id = next(x["id"] for x in s1.call("list_posts") if x["title"] == "공유 자료")
check("남의 게시글: 권한 없음(올리기 전에 막음)", "권한이 없습니다" in s2.fail("attach_file", target="post", target_id=post_id, filename="a.txt", text="x"))
after = sum(len(f) for _, _, f in os.walk(ms.UPLOADS))
check("거절된 첨부는 파일이 남지 않음(고아 파일 없음)", before == after)
check("게시글 작성자는 첨부", s1.call("attach_file", target="post", target_id=post_id, filename="메모.md", text="# 메모")["files_now"] == ["메모.md"])
check("교수는 남의 게시글에도 첨부", pf.call("attach_file", target="post", target_id=post_id, filename="보충.txt", text="보충")["files_now"] == ["메모.md", "보충.txt"])
gp = s2.call("get_post", post_id=post_id)
check("게시글 본문·제목 유지", gp["title"] == "공유 자료" and "참고" in str(gp))

page = s1.call("write_archive_page", title="장비 매뉴얼", content="사용법")
page_id = page["created"]["id"] if "created" in page else page["id"]
check("자료실: 누구나 첨부(위키)", s2.call("attach_file", target="archive", target_id=page_id, filename="매뉴얼.txt", text="전원 켜기")["files_now"] == ["매뉴얼.txt"])

ap = s1.call("create_approval", type="일반보고", title="주간 보고", approver_ids=["pf"])["created"]
check("결재 문서(결재 전) 첨부", s1.call("attach_file", target="approval", target_id=ap["doc_no"], filename="부록.txt", text="부록")["files_now"] == ["부록.txt"])
check("결재선 유지", pf.call("get_approval", approval_id=ap["doc_no"])["line"] == ["김교수:대기"])
check("남의 결재 문서 첨부 거절", "내가 올린" in pf.fail("attach_file", target="approval", target_id=ap["doc_no"], filename="a.txt", text="x"))
pf.call("decide_approval", approval_id=ap["doc_no"], decision="승인")
check("결재가 시작된 문서 첨부 거절", "이미 결재" in s1.fail("attach_file", target="approval", target_id=ap["doc_no"], filename="a.txt", text="x"))

pf.call("create_notice", title="안전 교육", body="필수")
nid = s1.call("list_notices")[0]["id"]
check("공지: 작성자(교수) 첨부", pf.call("attach_file", target="notice", target_id=nid, filename="교육자료.txt", text="자료")["files_now"] == ["교육자료.txt"])
check("공지: 학생 첨부 거절", "권한이 없습니다" in s1.fail("attach_file", target="notice", target_id=nid, filename="a.txt", text="x"))

s1.call("add_publication", kind="논문", title="LabMate 논문", author_uids=["s1"])
pub_id = next(x["id"] for x in s1.call("list_publications", mine=True) if x["title"] == "LabMate 논문")
check("실적: 저자 첨부", s1.call("attach_file", target="publication", target_id=pub_id, filename="원고.txt", text="원고")["files_now"] == ["원고.txt"])
err = s2.fail("attach_file", target="publication", target_id=pub_id, filename="a.txt", text="x")
check("실적: 저자 아닌 학생 거절", "권한이 없습니다" in err or "찾을 수 없" in err)

# ── read_attachment ──
check("첨부 목록", s1.call("read_attachment", target="task", target_id=task["id"]) == [{"no": 1, "name": "결과.csv"}, {"no": 2, "name": "보고서.pdf"}])
check("글 파일 읽기(번호)", s1.call("read_attachment", target="task", target_id=task["id"], file="1") == "[결과.csv]\na,b\n1,2\n")
check("PDF 글자 뽑기(이름)", "Hello LabMate PDF" in s1.call("read_attachment", target="task", target_id=task["id"], file="보고서.pdf"))
check("없는 첨부 → 있는 파일 안내", "결과.csv" in s1.fail("read_attachment", target="task", target_id=task["id"], file="없음.txt"))
check("남의 과제 첨부는 못 읽음", "찾을 수 없" in s2.fail("read_attachment", target="task", target_id=task["id"], file="1"))
check("범위 밖 순번 → 있는 파일 안내", "매뉴얼.txt" in pf.fail("read_attachment", target="archive", target_id=page_id, file="9"))
check("첨부 없는 항목", s1.call("read_attachment", target="note", target_id=s1.call("write_note", title="빈 노트")["created"]["id"]) == "첨부 파일이 없습니다.")

cases = [("보고서.docx", office("docx"), ["첫 문단 & 기호", "둘째 문단"]),
         ("예산.xlsx", office("xlsx"), ["항목\t금액", "GPU\t1200000"]),
         ("발표.pptx", office("pptx"), ["[슬라이드 1]\n개요", "[슬라이드 2]\n결론"]),
         ("문서.hwpx", office("hwpx"), ["한글 문서 본문"]),
         ("윈도우.txt", "한글 메모장".encode("cp949"), ["한글 메모장"])]
for name, data, want in cases:
    s1.call("attach_file", target="task", target_id=task["id"], filename=name, content_base64=b64(data))
    got = s1.call("read_attachment", target="task", target_id=task["id"], file=name)
    check(f"read_attachment {name}", all(w in got for w in want))

s1.call("attach_file", target="task", target_id=task["id"], filename="그림.png", content_base64=b64(PNG))
img = s1.raw("read_attachment", target="task", target_id=task["id"], file="그림.png")
check("이미지는 image 블록으로", img["content"][1] == {"type": "image", "data": b64(PNG), "mimeType": "image/png"})
s1.call("attach_file", target="task", target_id=task["id"], filename="옛문서.hwp", content_base64=b64(b"HWP Document File"))
check("HWP 는 못 읽는다고 안내", "HWPX" in s1.call("read_attachment", target="task", target_id=task["id"], file="옛문서.hwp"))
s1.call("attach_file", target="task", target_id=task["id"], filename="스캔.pdf", content_base64=b64(pdf("")))
check("글자 없는 PDF 안내", "스캔" in s1.call("read_attachment", target="task", target_id=task["id"], file="스캔.pdf"))

# 연구노트 본문에 끼워 넣은 파일(노트에는 files 필드가 없다)
up = ms.svc["projects"].post("/uploads", files=[("files", ("측정.csv", b"t,v\n0,1\n"))], headers=ms.H("s1")).json()[0]
note = s1.call("write_note", title="측정", content=f'<p>데이터: <a href="{up["url"]}">측정.csv</a></p>')["created"]
check("노트 본문 링크 첨부 목록", s1.call("read_attachment", target="note", target_id=note["id"]) == [{"no": 1, "name": "측정.csv"}])
check("노트 본문 링크 첨부 읽기", s1.call("read_attachment", target="note", target_id=note["id"], file="1") == "[측정.csv]\nt,v\n0,1\n")
check("남의 노트 첨부는 못 읽음", "찾을 수 없" in s2.fail("read_attachment", target="note", target_id=note["id"]))
check("결재 문서 첨부: 결재자도 읽음", pf.call("read_attachment", target="approval", target_id=ap["doc_no"], file="1") == "[부록.txt]\n부록")

# ── 1회용 업로드 링크 ──
check("관리자에게는 업로드 도구 없음", "get_upload_link" not in ad.names())
lk = s1.call("get_upload_link", target="task", target_id=task["id"])
url = lk["upload_url"]
check("링크는 외부 주소 + 15분", url.startswith("https://lab.example/mcp-upload/") and lk["expires_in_minutes"] == 15)
check("curl 안내 포함", url in lk["curl"])
path = url.removeprefix("https://lab.example")
h = ms.http
pg = h.get(path)
check("업로드 화면 200 + 캐시·프레임 금지", pg.status_code == 200 and pg.headers["cache-control"] == "no-store" and pg.headers["x-frame-options"] == "DENY")
check("화면에 누구 계정·어디에 붙는지", "이학생" in pg.text and "세부업무" in pg.text)
check("파일 없이 올리면 400", h.post(path, files={"x": (None, "y")}).status_code == 400)
r = h.post(path, files=[("files", ("논문.pdf", pdf("Uploaded via link"), "application/pdf")), ("files", ("표.csv", b"x,y", "text/csv"))])
check("링크로 두 파일 올리기 → 업무에 붙음", r.status_code == 200 and r.json()["attached"] == ["논문.pdf", "표.csv"])
check("링크로 올린 PDF 읽기", "Uploaded via link" in s1.call("read_attachment", target="task", target_id=task["id"], file="논문.pdf"))
r = h.post(path, files=[("file", ("또.txt", b"again"))])
check("한 번 쓴 링크는 410", r.status_code == 410 and "이미 사용한" in r.json()["detail"])
check("쓴 링크의 화면도 410", h.get(path).status_code == 410)

lk2 = s1.call("get_upload_link", target="task", target_id=task["id"])["upload_url"].removeprefix("https://lab.example")
r = h.post(lk2, files=[("file", ("bad.exe", b"MZ"))])
check("허용 안 된 형식은 400(링크는 그대로 남음)", r.status_code == 400 and h.get(lk2).status_code == 200)
check("21개 이상은 거절", h.post(lk2, files=[("files", (f"{i}.txt", b"x")) for i in range(21)]).status_code == 400)

tok = lk2.rsplit("/", 1)[1]
claims = jwt.decode(tok, settings.jwt_secret, algorithms=[settings.jwt_algorithm], audience="labmate-mcp-upload")
check("링크 토큰: 대상·사용자·aud", claims["target"] == "task" and claims["tid"] == task["id"] and claims["sub"] == "s1")
check("링크 토큰으로 MCP 호출 불가", ms.Client("s1", token=tok).post({"jsonrpc": "2.0", "id": 1, "method": "ping"}).status_code == 401)
check("링크 토큰으로 서비스 호출 불가", ms.svc["projects"].get("/tasks", headers={"Authorization": f"Bearer {tok}"}).status_code == 401)
check("MCP 토큰을 링크로 쓰면 410", h.get("/mcp-upload/" + s1.token).status_code == 410)
exp = jwt.encode({**claims, "exp": datetime.now(timezone.utc) - timedelta(seconds=1)}, settings.jwt_secret, algorithm=settings.jwt_algorithm)
r = h.get("/mcp-upload/" + exp)
check("만료된 링크 410 + 새 링크 안내", r.status_code == 410 and "만료" in r.text)
forged = jwt.encode({**claims, "target": "user"}, settings.jwt_secret, algorithm=settings.jwt_algorithm)
check("모르는 대상 링크 410", h.get("/mcp-upload/" + forged).status_code == 410)
check("서명 틀린 링크 410", h.get("/mcp-upload/" + jwt.encode(claims, "x" * 40, algorithm="HS256")).status_code == 410)

ms.R.set(f"oauth:revoked:{claims['gid']}", "1")
check("연결을 끊으면 안 쓴 링크도 410", h.get(lk2).status_code == 410 and "끊긴" in h.get(lk2).text)
ms.R.delete(f"oauth:revoked:{claims['gid']}")

check("남의 게시글 링크는 만들지도 못함", "권한이 없습니다" in s2.fail("get_upload_link", target="post", target_id=post_id))
ap3 = s1.call("create_approval", type="일반보고", title="링크 결재", approver_ids=["pf"])["created"]
doc_no = ap3["doc_no"]
lk3 = s1.call("get_upload_link", target="approval", target_id=doc_no)
check("결재는 문서번호로 요청해도 링크 토큰엔 문서 id", jwt.decode(lk3["upload_url"].rsplit("/", 1)[1], options={"verify_signature": False})["tid"]
      == ap3["id"] != doc_no)
pf.call("decide_approval", approval_id=doc_no, decision="승인")
r = h.post(lk3["upload_url"].removeprefix("https://lab.example"), files=[("file", ("늦음.txt", b"late"))])
check("링크를 만든 뒤 결재가 시작되면 올리기 거절(409)", r.status_code == 409 and "이미 결재" in r.json()["detail"])

# 이름이 HTML 이어도 화면에 그대로 찍히지 않음
ms.user("xss", "master", "<script>alert(1)</script>")
x = ms.Client("xss")
x.call("create_post", category="자유", title="x")
xpid = next(p["id"] for p in x.call("list_posts") if p["title"] == "x")
pg = h.get(x.call("get_upload_link", target="post", target_id=xpid)["upload_url"].removeprefix("https://lab.example"))
check("업로드 화면은 이름을 이스케이프", "<script>alert(1)</script>" not in pg.text and "&lt;script&gt;" in pg.text)

ms.done()
