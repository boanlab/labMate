import { useEffect, useRef, useState, useId } from "react";
import { printPage } from "../ui/print";
import { useDirectory } from "../api/directory";
import { richHtml } from "../ui/richHtml";
import { useAutoPageSize, Pager } from "../ui/pageTable";
import { todayKST, dateKST } from "../lib/date";
import { api, apiError } from "../api/client";
import { useDetailParam } from "../lib/useDetailParam";
import { confirmDialog } from "../ui/dialog";
import { MentorButton } from "../ui/Mentor";
import { useAuth } from "../auth/AuthContext";
import { htmlToPlain, plainToHtml, stripHtml } from "../ui/html";
import HtmlEditor from "../ui/HtmlEditorLazy";
import { PageHeader, Card, AuthorMeta, Req, formSnapshot, confirmDiscard, ATTACH_ACCEPT } from "../ui/kit";
import { useColumnResize, useTableSort } from "../ui/tableTools";
import { safeFileUrl, safeLink } from "../lib/safeUrl";

interface TFile { name: string; url: string; }
interface Notice { id: string; title: string; body: string; by_id: string; required: boolean; due: string | null; acked_user_ids: string[]; link?: string; files?: TFile[]; target_user_ids?: string[]; updated_by?: string; created_at?: string; updated_at?: string; }

export default function Notices() {
  const uid = useId();   // 라벨-입력 연결용 고유 접두사
  const { me } = useAuth();
  const isMgr = !!me && (["prof", "staff"].includes(me.role) || !!me.delegated_admin);   // 남의 공지 관리·확인 현황 = 교수·행정·위임
  const canWrite = !!me && me.role !== "admin";            // 공지 작성은 구성원 누구나(세미나 담당 등)
  const [items, setItems] = useState<Notice[]>([]);
  const [users, setUsers] = useState<any[]>([]);
  const [err, setErr] = useState("");
  const [adding, setAdding] = useState(false);
  const [editId, setEditId] = useState("");
  const [open, setOpen] = useState<Notice | null>(null);
  const detail = useDetailParam(items, open, (n) => setOpen(n), () => setOpen(null));   // 상세를 URL(?open=)에 반영
  const [q, setQ] = useState("");
  const emptyForm = { title: "", required: false, due: "", link: "", files: [] as TFile[], targetMode: "all" as "all" | "select", target_user_ids: [] as string[], by_id: "" };
  const [form, setForm] = useState(emptyForm);
  const [body, setBody] = useState("");
  const [snap, setSnap] = useState("");   // 폼을 열 때의 상태 — 작성 중 이탈 경고 판정용
  const [baseAt, setBaseAt] = useState<string | null>(null);   // 편집 시작 시점(낙관적 잠금)
  const today = todayKST();
  const uname = useDirectory();
  const members = users.filter((u) => u.active !== false && u.role !== "admin");

  const tableRef = useColumnResize("notices");
  // 기본은 서버 순서(마감 전 필독 공지 먼저 → 최근 등록순). 머리글을 누르면 그 기준으로 정렬
  const sort = useTableSort(null, "notices");
  const [loaded, setLoaded] = useState(false);   // 첫 조회 완료 여부 — "없음"과 "불러오는 중"을 구분
  async function load() {
    try {
      setItems((await api.get<Notice[]>("/boards/notices")).data);
      setUsers((await api.get<any[]>("/members/users")).data);
    } catch (e) { setErr(apiError(e)); } finally { setLoaded(true); }
  }
  useEffect(() => { load(); }, []);

  function openForm() {
    setBaseAt(null);
    const f = { ...emptyForm, by_id: me?.id || "" };
    setEditId(""); setForm(f); setAdding(true); setBody(""); setSnap(formSnapshot({ form: f, body: "" }));
  }
  /** 개선안을 본문에 넣는다. 덮어쓰는 일이라 한 번 묻는다(편집기 Ctrl+Z 로도 되돌아간다). */
  async function applyRevision(text: string) {
    if (!await confirmDialog("내용을 개선안으로 바꿀까요?", { detail: "지금 내용은 사라집니다.", ok: "바꾸기" })) return;
    setBody(plainToHtml(text));
  }
  function closeForm() { setAdding(false); setEditId(""); setForm(emptyForm); setBody(""); setSnap(""); }
  // 상단 토글 버튼 — 작성 중이면 확인 후 닫는다
  async function toggleForm() {
    if (!adding) return openForm();
    if (!(await confirmDiscard(formSnapshot({ form, body }) !== snap))) return;
    closeForm();
  }
  function editNotice(n: Notice) {
    setEditId(n.id);
    setForm({ title: n.title, required: n.required, due: n.due || "", link: n.link || "", files: n.files || [], targetMode: (n.target_user_ids && n.target_user_ids.length) ? "select" : "all", target_user_ids: n.target_user_ids || [], by_id: n.by_id });
    setOpen(null); setAdding(true); setBody(n.body || ""); setBaseAt(n.updated_at || null);
    setSnap(formSnapshot({ form: { title: n.title, required: n.required, due: n.due || "", link: n.link || "", files: n.files || [], targetMode: (n.target_user_ids && n.target_user_ids.length) ? "select" : "all", target_user_ids: n.target_user_ids || [], by_id: n.by_id }, body: n.body || "" }));
  }
  function toggleTarget(uid: string) { setForm((f) => ({ ...f, target_user_ids: f.target_user_ids.includes(uid) ? f.target_user_ids.filter((x) => x !== uid) : [...f.target_user_ids, uid] })); }
  async function uploadFiles(e: React.ChangeEvent<HTMLInputElement>) {
    const fl = e.target.files; if (!fl || !fl.length) return;
    const fd = new FormData(); Array.from(fl).forEach((f) => fd.append("files", f));
    try {
      const r = await api.post<TFile[]>("/projects/uploads", fd, { headers: { "Content-Type": "multipart/form-data" } });
      setForm((f) => ({ ...f, files: [...f.files, ...r.data] }));
    } catch (err) { setErr(apiError(err)); }
    e.target.value = "";
  }
  async function save(e: React.FormEvent) {
    e.preventDefault(); setErr("");
    if (!form.title.trim()) return setErr("제목을 입력하세요");
    if (!body.replace(/<[^>]*>/g, "").replace(/&nbsp;/g, "").trim()) return setErr("내용을 입력하세요");
    // 이미 지난 마감일은 올리는 순간 "초과" 로 뜨는 무의미한 공지가 된다(달력 min 은 직접 입력으로 우회 가능).
    if (form.due && form.due < today && !editId) return setErr("확인 마감일이 이미 지났습니다 — 오늘 이후로 지정하세요");
    const payload = {
      title: form.title, body, required: form.required, due: form.due || null,
      link: form.link, files: form.files, target_user_ids: form.targetMode === "select" ? form.target_user_ids : [],
      notify_uids: form.targetMode === "all" ? members.map((u) => u.id) : [],   // 전체 공지 알림 대상(전 구성원)
      base_updated_at: editId ? baseAt : null,   // 다른 사람이 먼저 고쳤는지 서버가 확인
    };
    try {
      if (editId) await api.patch(`/boards/notices/${editId}`, payload);
      else await api.post("/boards/notices", payload);
      setAdding(false); setEditId(""); setForm(emptyForm); load();
    } catch (e) { setErr(apiError(e)); }
  }
  async function delNotice(n: Notice) {
    if (!await confirmDialog("이 공지를 삭제할까요?", { danger: true, ok: "삭제" })) return;
    try { await api.delete(`/boards/notices/${n.id}`); detail.hide(); setOpen(null); load(); } catch (e) { setErr(apiError(e)); }
  }
  async function ack(n: Notice) {
    try { const r = await api.post<Notice>(`/boards/notices/${n.id}/ack`); if (open) setOpen(r.data); load(); } catch (e) { setErr(apiError(e)); }
  }

  const audience = (n: Notice) => (n.target_user_ids && n.target_user_ids.length) ? n.target_user_ids : members.map((u) => u.id);
  const ackInfo = (n: Notice) => { const aud = audience(n); return { acked: aud.filter((id) => n.acked_user_ids.includes(id)).length, total: aud.length }; };
  const canEdit = (n: Notice) => isMgr || n.by_id === me?.id;
  const mustAck = (n: Notice) => !!me && audience(n).includes(me.id);
  const filtered = items.filter((n) => !q.trim() || `${n.title} ${stripHtml(n.body || "")}`.toLowerCase().includes(q.trim().toLowerCase()));
  const shown = sort.apply(filtered, {
    title: (n) => n.title,
    author: (n) => uname(n.by_id),
    created: (n) => n.created_at || "",
    target: (n) => (n.target_user_ids?.length ? `선택 ${n.target_user_ids.length}` : "전체"),
    due: (n) => n.due || "",
    ack: (n) => (mustAck(n) ? (n.acked_user_ids || []).includes(me?.id || "") ? 1 : 0 : 2),
  });
  const listRef = useRef<HTMLDivElement>(null);
  const [page, setPage] = useState(0);
  useEffect(() => setPage(0), [q]);
  const pageSize = useAutoPageSize(listRef, shown.length);
  const pages = Math.max(1, Math.ceil(shown.length / pageSize));
  const cur = Math.min(page, pages - 1);
  // 확인 마감을 정한 공지가 없으면 빈 '마감' 컬럼을 그리지 않는다
  const hasDue = items.some((n) => n.due);
  const view = shown.slice(cur * pageSize, cur * pageSize + pageSize);

  // ===== 공지 보기 페이지 =====
  if (open) {
    return (
      <div data-testid="page-notice-view">
        <PageHeader crumb={"소통 › 공지사항" + (open.required ? " · 필독" : "")} title={open.title} action={
          <span style={{ display: "flex", gap: 6 }}>
            {canEdit(open) && <button className="btn ghost" onClick={() => editNotice(open)}>수정</button>}
            <button className="btn ghost" data-testid="notice-print" title="이 화면 인쇄·PDF 저장" onClick={printPage}>🖨 인쇄</button><button className="btn ghost" data-testid="notice-back" onClick={detail.hide}>목록</button>
          </span>
        } />
        {err && <div className="form-err" data-testid="notice-error">{err}</div>}
        <Card>
          <table className="metatbl"><tbody>
            <tr><th>작성·수정</th><td><AuthorMeta by={open.by_id} updatedBy={open.updated_by} createdAt={open.created_at} updatedAt={open.updated_at} nameOf={uname} className="" /></td></tr>
            <tr><th>확인 마감</th><td>{open.due || "—"}</td></tr>
            <tr><th>대상</th><td>{(open.target_user_ids && open.target_user_ids.length) ? `선택 ${open.target_user_ids.length}명 · ${open.target_user_ids.map(uname).join(", ")}` : "전체 연구원"}</td></tr>
          </tbody></table>
          <div style={{ lineHeight: 1.7 }} dangerouslySetInnerHTML={{ __html: richHtml(open.body) || "<span class='muted'>내용 없음</span>" }} />
          {open.link && <div style={{ marginTop: 12 }}><a className="lnk small" href={safeLink(open.link)} target="_blank" rel="noreferrer">🔗 {open.link}</a></div>}
          {!!(open.files && open.files.length) && (
            <div style={{ marginTop: 12 }}>
              <div className="muted small" style={{ marginBottom: 4 }}>첨부파일</div>
              <div style={{ display: "flex", flexWrap: "wrap", gap: 8 }}>
                {open.files.map((f, i) => <a key={i} className="badge s-info" href={safeFileUrl(f.url)} target="_blank" rel="noreferrer" style={{ textDecoration: "none", padding: "5px 10px" }}>📎 {f.name}</a>)}
              </div>
            </div>
          )}
          {(isMgr || open.by_id === me?.id) && (
            <div style={{ marginTop: 16, borderTop: "1px solid var(--line)", paddingTop: 12 }}>
              <div style={{ marginBottom: 6 }}><b className="small">확인 현황 {ackInfo(open).acked}/{ackInfo(open).total}</b></div>
              <div style={{ display: "flex", flexWrap: "wrap", gap: 6 }}>
                {members.filter((u) => audience(open).includes(u.id)).map((u) => {
                  const ok = open.acked_user_ids.includes(u.id);
                  return <span key={u.id} className={"badge " + (ok ? "s-ok" : "s-mute")}>{ok ? "✓ " : "· "}{u.name}</span>;
                })}
              </div>
            </div>
          )}
          {me && (
            <div style={{ marginTop: 18, paddingTop: 14, borderTop: "1px solid var(--line2)", display: "flex", alignItems: "center", gap: 10 }}>
              {!mustAck(open)
                ? <span className="muted small">확인 대상이 아닙니다</span>
                : open.acked_user_ids.includes(me.id)
                  ? <><button className="btn ok" data-testid="notice-ack-modal" disabled>✓ 확인 완료</button><span className="muted small">확인을 기록했습니다</span></>
                  : <><button className="btn primary" data-testid="notice-ack-modal" onClick={() => ack(open)}>이 공지를 확인했습니다</button><span className="muted small">아직 확인하지 않은 공지입니다</span></>}
            </div>
          )}
        </Card>
        {canEdit(open) && (
          <div style={{ display: "flex", justifyContent: "flex-end", marginTop: 4 }}>
            <button data-testid="notice-del" onClick={() => delNotice(open)} style={{ background: "none", border: "none", color: "var(--bad-text)", fontSize: 11.5, padding: "2px 4px", textDecoration: "underline", opacity: 0.8 }}>공지사항 삭제</button>
          </div>
        )}
      </div>
    );
  }

  return (
    <div data-testid="page-notices">
      <div className="page-head">
        <div><div className="crumb">소통 › 공지사항</div><h1>공지사항</h1></div>
        {canWrite && <button className={"btn " + (adding ? "ghost" : "primary")} data-testid="notice-add-open" onClick={toggleForm}>{adding ? "닫기" : "+ 공지 작성"}</button>}
      </div>
      {err && <div className="form-err" data-testid="notice-error">{err}</div>}
      {adding && (
        <form className="card" onSubmit={save} data-testid="notice-form">
          <div className="bd">
            {editId && <div className="io" style={{ marginBottom: 10 }}>수정 중</div>}
            <div className="muted small" style={{ marginBottom: 8 }}>작성자 · <b>{uname(form.by_id)}</b></div>
            <div className="grid3">
              <div style={{ gridColumn: "span 2" }}><label htmlFor={`${uid}-1`}>제목<Req/></label><input id={`${uid}-1`} data-testid="n-title" value={form.title} onChange={(e) => setForm({ ...form, title: e.target.value })} /></div>
              <div><label htmlFor={`${uid}-2`}>확인 마감일(선택)</label><input id={`${uid}-2`} data-testid="n-due" type="date" min={today} value={form.due} onChange={(e) => setForm({ ...form, due: e.target.value })} /></div>
            </div>
            <div className="grid3" style={{ marginTop: 4 }}>
              <div style={{ gridColumn: "span 2" }}>
                <label>확인 대상</label>
                <div style={{ display: "flex", gap: 6 }}>
                  <button type="button" className={"btn sm " + (form.targetMode === "all" ? "primary" : "ghost")} onClick={() => setForm({ ...form, targetMode: "all" })} data-testid="n-target-all">전체</button>
                  <button type="button" className={"btn sm " + (form.targetMode === "select" ? "primary" : "ghost")} onClick={() => setForm({ ...form, targetMode: "select" })} data-testid="n-target-select">선택{form.targetMode === "select" && form.target_user_ids.length ? ` ${form.target_user_ids.length}` : ""}</button>
                </div>
              </div>
              <div>
                <label>필독 지정</label>
                <label style={{ display: "flex", gap: 6, alignItems: "center", marginTop: 6 }}><input type="checkbox" data-testid="n-required" checked={form.required} onChange={(e) => setForm({ ...form, required: e.target.checked })} style={{ width: "auto", margin: 0 }} /> 필독</label>
              </div>
            </div>
            {form.targetMode === "select" && (
              <div className="fchips" data-testid="n-target_user_ids" style={{ marginTop: 6 }}>
                {members.map((u) => <button type="button" key={u.id} className={"chip" + (form.target_user_ids.includes(u.id) ? " on" : "")} onClick={() => toggleTarget(u.id)}>{u.name}</button>)}
              </div>
            )}
            <div className="field-head">
              <label>내용<Req/></label>
              <MentorButton feature="post" collect={() => ({
                title: form.title,
                body: htmlToPlain(body),
                context: { 필독: form.required ? "예" : "아니오", 확인기한: form.due || "없음", 대상: form.targetMode === "all" ? "전원" : `${form.target_user_ids.length}명 지정` },
              })} onApply={applyRevision} />
            </div>
            <HtmlEditor value={body} onChange={setBody} testid="n-body" minHeight={200} />
            <label htmlFor={`${uid}-3`}>링크(선택)</label>
            <input id={`${uid}-3`} data-testid="n-link" type="url" placeholder="https://…" value={form.link} onChange={(e) => setForm({ ...form, link: e.target.value })} />
            <label htmlFor={`${uid}-4`}>첨부파일(선택)</label>
            <input id={`${uid}-4`} type="file" multiple accept={ATTACH_ACCEPT} data-testid="n-files" onChange={uploadFiles} />
            {!!form.files.length && (
              <div style={{ display: "flex", flexWrap: "wrap", gap: 6, marginTop: 6 }}>
                {form.files.map((f, i) => (
                  <span key={i} className="badge s-info">📎 {f.name}
                    <button type="button" onClick={() => setForm((ff) => ({ ...ff, files: ff.files.filter((_, j) => j !== i) }))} style={{ background: "none", border: "none", cursor: "pointer", color: "inherit", marginLeft: 4 }}>✕</button>
                  </span>
                ))}
              </div>
            )}
            <div style={{ display: "flex", gap: 6, marginTop: 10 }}>
              <button className="btn primary" data-testid="notice-add-submit">{editId ? "저장" : "작성"}</button>
              <button type="button" className="btn ghost" onClick={toggleForm}>취소</button>
            </div>
          </div>
        </form>
      )}
      <div className="tbar"><input className="tsearch" data-testid="notice-search" aria-label="공지 검색" placeholder="제목·내용 검색…" value={q} onChange={(e) => setQ(e.target.value)} /><span className="muted small" style={{ marginLeft: "auto" }}>{shown.length}건</span></div>
      <div className="card" ref={listRef}>
        <table ref={tableRef} className="tbl fit" data-testid="notice-table">
          <thead><tr>
            <th {...sort.th("title")}>공지{sort.mark("title")}</th>
            <th {...sort.th("author", "hide-sm")} style={{ width: 90 }}>작성자{sort.mark("author")}</th>
            <th {...sort.th("created", "hide-sm")} style={{ width: 96 }}>작성일{sort.mark("created")}</th>
            <th {...sort.th("target", "hide-sm")} style={{ width: 90 }}>대상{sort.mark("target")}</th>
            {hasDue && <th style={{ width: 96 }} {...sort.th("due")}>마감{sort.mark("due")}</th>}
            <th style={{ width: 92 }} {...sort.th("ack")}>내 확인{sort.mark("ack")}</th>
            {isMgr && <th className="hide-sm" style={{ width: 84 }}>현황</th>}
          </tr></thead>
          <tbody>
            {view.map((n) => {
              const acked = me ? n.acked_user_ids.includes(me.id) : false;
              const overdue = n.due && n.due < today;
              const info = ackInfo(n);
              return (
                <tr key={n.id}>
                  <td>{n.required && <span className="badge s-bad" style={{ marginRight: 6 }}>필독</span>}<a className="lnk" style={{ fontWeight: 600 }} title={n.title} data-testid={`notice-open-${n.id}`} onClick={() => detail.show(n)}>{n.title}</a><div className="muted small" title={stripHtml(n.body)}>{stripHtml(n.body)}{(n.files && n.files.length) ? ` 📎${n.files.length}` : ""}{n.link ? " 🔗" : ""}</div></td>
                  <td className="small muted hide-sm">{uname(n.by_id)}</td>
                  <td className="small muted hide-sm">{dateKST(n.created_at) || "—"}</td>
                  <td className="small muted hide-sm">{(n.target_user_ids && n.target_user_ids.length) ? `선택 ${n.target_user_ids.length}명` : "전체"}</td>
                  {hasDue && <td>{n.due ? <span className={overdue ? "badge s-bad" : "muted small"}>{n.due}{overdue ? " 초과" : ""}</span> : <span className="muted small">—</span>}</td>}
                  <td>{mustAck(n) ? (acked ? <span className="badge s-ok">✓ 확인</span> : <span className="badge s-wait">미확인</span>) : <span className="muted small">대상 아님</span>}</td>
                  {isMgr && <td className="hide-sm"><span className={info.acked >= info.total ? "badge s-ok" : "badge s-wait"}>{info.acked}/{info.total}</span></td>}
                </tr>
              );
            })}
            {!shown.length && <tr><td colSpan={7} className="muted">{!loaded ? "불러오는 중…" : items.length ? "검색 결과 없음" : "아직 등록된 공지가 없습니다"}</td></tr>}
          </tbody>
        </table>
      </div>
      <Pager page={cur} pages={pages} set={setPage} />

    </div>
  );
}
