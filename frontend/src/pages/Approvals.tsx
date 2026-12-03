import { useEffect, useState, useId } from "react";
import { useLocation, useNavigate } from "react-router-dom";
import { pageSlice, usePrinting } from "../ui/print";
import { useDirectory } from "../api/directory";
import { Pager } from "../ui/pageTable";
import { richHtml } from "../ui/richHtml";
import { api, apiError } from "../api/client";
import { confirmDialog } from "../ui/dialog";
import { htmlToPlain, plainToHtml } from "../ui/html";
import { ATTACH_ACCEPT, confirmDiscard, Hint } from "../ui/kit";
import { useAuth } from "../auth/AuthContext";
import { useConfig, names } from "../api/config";
import HtmlEditor from "../ui/HtmlEditorLazy";
import { MentorButton } from "../ui/Mentor";
import { useColumnResize, useTableSort } from "../ui/tableTools";
import { printDoc } from "../ui/pdf";
import { escapeHtml } from "../ui/richHtml";
import { todayKST, dateKST } from "../lib/date";
import { safeFileUrl } from "../lib/safeUrl";

interface Step { uid: string; decision: string | null; at: string; comment?: string; }
interface TFile { name: string; url: string; }
interface Appr { cc_uids?: string[]; period_start?: string | null; period_end?: string | null; deduct_account?: string; version?: number; id: string; doc_no: string; type: string; title: string; by_id: string; project_id: string; content: string; steps: Step[]; status: string; source_ref?: string; amount?: number; files?: TFile[]; created_at?: string; }
interface Project { id: string; code: string; name: string; kind: string; start?: string | null; end?: string | null; meta?: Record<string, any>; lead_id?: string; pm_id?: string; members?: string[]; }
// 진행 중 여부 — 연구과제는 해당 연도 기간(미입력 시 총 기간), 프로젝트는 총 기간 기준.
function isOngoing(p: Project): boolean {
  const t = todayKST();
  const m = p.meta || {};
  // 총 과제기간 기준(연차가 바뀌어도 과제는 진행 중) — 총기간이 없을 때만 해당 연도 기간
  if ((p as any).status === "종료") return false;
  const [s, e] = (p.kind === "grant" && !(p.start || p.end) && (m.year_start || m.year_end)) ? [m.year_start || "", m.year_end || ""] : [p.start || "", p.end || ""];
  if (s && t < s) return false;   // 예정
  if (e && t > e) return false;   // 완료
  return true;                    // 진행 중
}

const REQ_TYPES = ["구매 품의", "출장 품의"];   // 승인되면 집행 초안(+출장 근태)으로 이어지는 품의
const SBADGE: Record<string, string> = { "임시저장": "s-wait", "진행": "s-info", "승인": "s-ok", "반려": "s-bad", "회수": "s-mute" };
// 금액·산출내역은 본문 양식에 포함(별도 필드 없음), 예산 차감은 연구비집행에서 처리
const TEMPLATES_FB: Record<string, string> = {
  "주간보고": "<h3>주간 업무 보고</h3><ul><li>금주 수행 내용: </li><li>진척도 / 이슈: </li><li>차주 계획: </li></ul>",
  "월간보고": "<h3>월간 업무 보고</h3><ul><li>주요 성과: </li><li>실적 대비 계획: </li><li>다음 달 계획: </li></ul>",
  "일반보고": "<h3>보고</h3><p>내용을 입력하세요.</p>",
  "구매": "<h3>구매 품의</h3><ul><li>품목 / 규격: </li><li>수량: </li><li>단가 / 금액: </li><li>차감 비목: </li><li>구매 사유: </li><li>희망 납기: </li></ul>",
  "지출결의": "<h3>지출 결의</h3><ul><li>지출 항목: </li><li>금액(산출내역): </li><li>차감 비목: </li><li>지출 사유: </li><li>증빙: </li></ul>",
  "출장": "<h3>출장 신청</h3><ul><li>기간: </li><li>출장지: </li><li>목적: </li><li>예상 경비(산출내역): </li><li>동행자: </li></ul>",
};

function currentIdx(steps: Step[]): number {
  for (let i = 0; i < steps.length; i++) {
    if (!steps[i].decision) return i;
    if (steps[i].decision === "반려") return -1;
  }
  return -1;
}

export default function Approvals() {
  const printing = usePrinting();   // 인쇄 중에는 목록 전부
  const uid = useId();   // 라벨-입력 연결용 고유 접두사
  const { me } = useAuth();
  const isApprover = !!me && (["prof", "staff", "admin"].includes(me.role) || !!me.delegated_admin);
  const TYPES = names(useConfig<any[]>("approval_types", []));
  const TEMPLATES = useConfig<Record<string, string>>("approval_templates", TEMPLATES_FB);
  const [mine, setMine] = useState<Appr[]>([]);
  const [inbox, setInbox] = useState<Appr[]>([]);
  const [users, setUsers] = useState<any[]>([]);
  const [ccQuery, setCcQuery] = useState("");   // 참조자 이름 찾기
  const [projects, setProjects] = useState<Project[]>([]);
  const [err, setErr] = useState("");
  const [editing, setEditing] = useState<null | { id?: string; resubmit?: boolean; status?: string }>(null);
  const [viewing, setViewing] = useState<Appr | null>(null);
  const [inPage, setInPage] = useState(0);
  const [minePage, setMinePage] = useState(0);
  const [reject, setReject] = useState<null | Appr>(null);
  const [rejectMsg, setRejectMsg] = useState("");
  const [addApprover, setAddApprover] = useState("");
  const EMPTY_FORM = { type: "구매", title: "", project_id: "", approver_ids: [] as string[], files: [] as TFile[],
    amount: 0, deduct_account: "", cc_uids: [] as string[], period_start: "", period_end: "" };
  const [form, setForm] = useState({ ...EMPTY_FORM });
  // 참조 문서함·부재 설정 — 훅은 아래 조건부 return 보다 위에
  const [ccBox, setCcBox] = useState<Appr[]>([]);
  const [away, setAway] = useState<{ start: string; end: string; to_uid: string; active: boolean } | null>(null);
  const [awayEdit, setAwayEdit] = useState<{ start: string; end: string; to_uid: string } | null>(null);
  const BUDGET_CATS = names(useConfig<any[]>("budget_types", ["인건비", "학생인건비", "장비비", "재료비", "연구활동비", "연구수당", "간접비"].map((n) => ({ name: n, subs: [] }))));
  // 결재자 변경(대결) 대상 — 훅은 아래의 조건부 return(작성 화면)보다 위에 둬야 한다(React #300)
  const [reassignTo, setReassignTo] = useState("");
  async function uploadFiles(e: React.ChangeEvent<HTMLInputElement>) {
    const fl = e.target.files; if (!fl || !fl.length) return;
    const fd = new FormData(); Array.from(fl).forEach((f) => fd.append("files", f));
    try {
      const r = await api.post<TFile[]>("/projects/uploads", fd, { headers: { "Content-Type": "multipart/form-data" } });
      setForm((f) => ({ ...f, files: [...f.files, ...r.data] }));
    } catch (err) { setErr(apiError(err)); }
    e.target.value = "";
  }
  const [body, setBody] = useState("");
  const inboxRef = useColumnResize("appr-inbox");
  const mineRef = useColumnResize("appr-mine");
  const inboxSort = useTableSort({ key: "created", dir: -1 }, "appr-inbox");
  const mineSort = useTableSort({ key: "created", dir: -1 }, "appr-mine");

  // 결재자 후보 — 결재 화면에 들어올 수 있는 사람(관리자 계정은 이 화면을 쓰지 않는다)
  const approverPool = users.filter((u) => ["prof", "staff"].includes(u.role) || u.delegated_admin);
  const uname = useDirectory("?");
  const ROLE_KO: Record<string, string> = { prof: "교수", staff: "행정", admin: "관리", phd: "박사과정", master: "석사과정", under: "학사과정" };
  const urole = (id: string) => { const r = users.find((u) => u.id === id)?.role; return ROLE_KO[r] || r; };
  const projName = (id: string) => projects.find((p) => p.id === id)?.name || "-";
  // 기안 대상: 본인 PI·담당·참여 진행 중 과제(편집 중 기존 선택 유지)
  const mineProj = (p: Project) => !!me && (p.lead_id === me.id || p.pm_id === me.id || (p.members || []).includes(me.id));
  const selectableProj = (p: Project) => (isOngoing(p) && mineProj(p)) || p.id === form.project_id;

  async function load() {
    try {
      setMine((await api.get<Appr[]>("/boards/approvals/mine")).data);
      setUsers((await api.get<any[]>("/members/users")).data);
      try {
        const gr = (await api.get<Project[]>("/projects/projects?kind=grant")).data;
        const ac = (await api.get<Project[]>("/projects/projects?kind=activity")).data;
        setProjects([...gr.map((p) => ({ ...p, kind: "grant" })), ...ac.map((p) => ({ ...p, kind: "activity" }))]);
      } catch { /* optional */ }
      if (isApprover) setInbox((await api.get<Appr[]>("/boards/approvals/inbox")).data);
      setCcBox((await api.get<Appr[]>("/boards/approvals/cc")).data);
      setAway((await api.get<any>("/boards/approvals/away")).data || null);
    } catch (e) { setErr(apiError(e)); }
  }
  useEffect(() => { load(); }, []);

  // 기본 결재선은 지도교수 — 다만 교수 본인이 기안하면 자기 자신을 결재자로 넣지 않는다
  function defaultLine(): string[] { const prof = users.find((u) => u.role === "prof" && u.id !== me?.id); return prof ? [prof.id] : []; }
  // 같은 유형으로 마지막에 올린 내 문서 — 결재선·참조·관련 과제를 그대로 쓴다(주간보고처럼 매주 같은 문서는 매번 다시 고르지 않게)
  function lastOf(type: string): Appr | undefined {
    return [...mine].filter((a) => a.type === type).sort((a, b) => (b.created_at || "").localeCompare(a.created_at || ""))[0];
  }
  function openNew(draft?: { type?: string; title?: string; body?: string }) {
    const t0 = draft?.type && TYPES.includes(draft.type) ? draft.type : (TYPES[0] || "구매");
    const last = lastOf(t0);
    setForm({ ...EMPTY_FORM, type: t0, title: draft?.title || "",
      approver_ids: last?.steps?.length ? last.steps.map((s) => s.uid).filter((u) => u !== me?.id) : defaultLine(),
      cc_uids: last?.cc_uids || [], project_id: last?.project_id || "" });
    setEditing({}); setAddApprover(""); setErr("");
    setBody(draft?.body || TEMPLATES[t0] || "");
  }
  // 업무일지 '결재로 올리기'에서 넘어온 초안 — 목록·구성원을 받은 뒤 한 번 연다
  const loc = useLocation();
  const navTo = useNavigate();
  const draftIn = (loc.state as any)?.draft;
  useEffect(() => {
    if (!draftIn || !users.length) return;
    openNew(draftIn);
    navTo(loc.pathname, { replace: true, state: null });       // 새로고침·뒤로 가기에 다시 열리지 않게
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [draftIn, users.length, mine.length]);
  function openEdit(a: Appr, resubmit = false) {
    setForm({ type: a.type, title: a.title, project_id: a.project_id, approver_ids: a.steps.map((s) => s.uid), files: a.files || [],
      amount: a.amount || 0, deduct_account: a.deduct_account || "", cc_uids: a.cc_uids || [], period_start: a.period_start || "", period_end: a.period_end || "" });
    setEditing({ id: a.id, resubmit, status: a.status }); setAddApprover(""); setErr("");
    setBody(a.content || "");
  }
  // 고르는 즉시 결재선에 추가(별도 '추가' 버튼 없음)
  function addStep(uid?: string) {
    const pick = uid ?? addApprover;
    if (pick && !form.approver_ids.includes(pick) && pick !== me?.id)
      setForm({ ...form, approver_ids: [...form.approver_ids, pick] });
    setAddApprover("");
  }
  function removeStep(uid: string) { setForm({ ...form, approver_ids: form.approver_ids.filter((x) => x !== uid) }); }
  function moveStep(i: number, dir: -1 | 1) {
    const ids = [...form.approver_ids]; const j = i + dir;
    if (j < 0 || j >= ids.length) return;
    [ids[i], ids[j]] = [ids[j], ids[i]];
    setForm({ ...form, approver_ids: ids });
  }
  function loadTemplate() { setBody(TEMPLATES[form.type] || ""); }

  /** 개선안을 본문에 넣는다. 덮어쓰는 일이라 한 번 묻는다(편집기 Ctrl+Z 로도 되돌아간다). */
  async function applyRevision(text: string) {
    if (!await confirmDialog("본문을 개선안으로 바꿀까요?", { detail: "지금 내용은 사라집니다.", ok: "바꾸기" })) return;
    setBody(plainToHtml(text));
  }
  async function save(draft = false) {
    setErr("");
    if (!form.title.trim()) { setErr("제목을 입력하세요"); return; }
    if (!draft && !form.approver_ids.length) { setErr("결재선에 최소 1명의 결재자를 지정하세요"); return; }
    const content = body;
    const isReq = REQ_TYPES.includes(form.type);
    if (!draft && isReq && form.amount > 0 && !form.project_id) { setErr("품의 금액이 있으면 집행할 연구과제를 고르세요"); return; }
    if (!draft && form.type === "출장 품의" && !(form.period_start && form.period_end)) { setErr("출장 기간을 입력하세요"); return; }
    const payload = { type: form.type, title: form.title, project_id: form.project_id,
      amount: isReq ? form.amount : 0, deduct_account: isReq ? form.deduct_account : "", content, draft, approver_ids: form.approver_ids, files: form.files,
      cc_uids: form.cc_uids, period_start: form.type === "출장 품의" ? (form.period_start || null) : null, period_end: form.type === "출장 품의" ? (form.period_end || null) : null };
    try {
      if (editing?.resubmit && editing.id) await api.post(`/boards/approvals/${editing.id}/resubmit`, payload);
      else if (editing?.id) await api.put(`/boards/approvals/${editing.id}`, payload);
      else await api.post("/boards/approvals", payload);
      setEditing(null); load();
    } catch (e) { setErr(apiError(e)); }
  }
  // 반려 사유를 쓰던 중 닫으면 내용이 사라지므로 확인을 받는다
  async function closeReject() {
    if (rejectMsg.trim() && !(await confirmDiscard(true))) return;
    setReject(null); setRejectMsg("");
  }
  // 승인은 되돌리기 어려운 처리다. 반려·삭제와 마찬가지로 확인을 받는다.
  // 목록에서 바로 승인하던 버튼은 없앴다 — 휴대폰에서는 제목이 잘려 무엇을 승인하는지 모른 채 누를 수 있었다.
  // 결재는 항상 문서를 열어(본문·첨부·금액을 본 뒤) 한다.
  async function approveWithConfirm(a: Appr) {
    if (!(await confirmDialog(`"${a.title}" 문서를 승인할까요?`, { ok: "승인" }))) return;
    decide(a, "승인");
  }
  async function decide(a: Appr, decision: string, comment = "") {
    try {
      // 연결된 휴가·연구비 집행은 서버가 결재 상태를 받아 맞춘다(boards → 이벤트 → attendance·funds)
      // 본 문서 판(version)을 함께 보낸다 — 그사이 기안자가 고쳤으면 서버가 409 로 막는다
      const upd = (await api.post<Appr>(`/boards/approvals/${a.id}/decide`, { decision, comment, version: a.version })).data;
      setViewing((v) => (v && v.id === a.id ? upd : v));
      load();
    } catch (e) { setErr(apiError(e)); }
  }
  async function undo(a: Appr) {
    try {
      const upd = (await api.post<Appr>(`/boards/approvals/${a.id}/undo`, {})).data;   // 연결 휴가·집행도 서버가 되돌린다
      setViewing((v) => (v && v.id === a.id ? upd : v));   // 팝업 갱신 → 진행 상태로 재결재
      load();
    } catch (e) { setErr(apiError(e)); }
  }
  async function recall(a: Appr) {
    try { await api.post(`/boards/approvals/${a.id}/recall`, {}); load(); } catch (e) { setErr(apiError(e)); }
  }
  async function del(a: Appr): Promise<boolean> {
    if (!await confirmDialog(`"${a.title}" 문서를 삭제할까요?`, { danger: true, ok: "삭제" })) return false;
    try { await api.delete(`/boards/approvals/${a.id}`); load(); return true; }
    catch (e) { setErr(apiError(e)); return false; }
  }
  function submitReject() {
    if (!reject) return;
    if (!rejectMsg.trim()) { setErr("반려 사유를 입력하세요"); return; }
    decide(reject, "반려", rejectMsg); setReject(null); setRejectMsg("");
  }
  const lineSummary = (a: Appr) => a.steps.map((s) => uname(s.uid) + (s.decision ? `(${s.decision})` : "")).join(" → ");

  function exportPdf(a: Appr) {
    const e = escapeHtml;
    const boxes = a.steps.map((s) => {
      const cls = s.decision === "승인" ? "ok" : s.decision === "반려" ? "no" : "wait";
      return `<div class="box"><div class="h">${e(urole(s.uid))}</div><div class="b"><div>${e(uname(s.uid))}</div><div class="${cls}">${e(s.decision || "대기")}</div><div style="color:#9aa3ad;font-size:10px">${e(s.at || "")}</div></div></div>`;
    }).join("");
    const html = `
      <div style="display:flex;justify-content:space-between;align-items:flex-end">
        <div><div class="doc-title">${e(a.title)}</div><div class="doc-sub">전자결재 문서 · ${e(a.doc_no)}</div></div>
        <div class="sign">${boxes}</div>
      </div>
      <table class="kv"><tbody>
        <tr><th>문서번호</th><td>${e(a.doc_no)}</td><th>문서유형</th><td>${e(a.type)}</td></tr>
        <tr><th>기안자</th><td>${e(uname(a.by_id))}</td><th>관련 프로젝트</th><td>${e(projName(a.project_id))}</td></tr>
        <tr><th>상태</th><td>${e(a.status)}</td><th>결재선</th><td>${e(lineSummary(a))}</td></tr>
      </tbody></table>
      <div class="doc-body">${richHtml(a.content) || "<span style='color:#9aa3ad'>본문 없음</span>"}</div>`;
    printDoc(`${a.doc_no} ${a.title}`, html);
  }

  // ── 기안/재상신: 페이지형 작성 화면 ──
  if (editing) {
    return (
      <div data-testid="page-approvals">
        <div className="page-head">
          <div>
            <div className="crumb">업무 › 전자결재 › {editing.resubmit ? "재상신" : editing.id ? "수정" : "기안 작성"}</div>
            <h1>{editing.resubmit ? "결재 재상신" : editing.id ? "결재 수정" : "결재 기안"}</h1>
          </div>
          <button className="btn ghost" onClick={() => setEditing(null)}>목록</button>
        </div>
        {err && <div className="form-err" data-testid="appr-error">{err}</div>}
        <div className="card" data-testid="appr-form">
          <div className="bd">
            <div className="grid2">
              <div><label htmlFor={`${uid}-1`}>문서유형</label><select id={`${uid}-1`} data-testid="a-type" value={form.type} onChange={(e) => setForm({ ...form, type: e.target.value })}>{TYPES.map((t) => <option key={t}>{t}</option>)}</select></div>
              <div><label htmlFor={`${uid}-2`}>관련 프로젝트</label><select id={`${uid}-2`} data-testid="a-project" value={form.project_id} onChange={(e) => setForm({ ...form, project_id: e.target.value })}>
                <option value="">(없음)</option>
                <optgroup label="연구과제">{projects.filter((p) => p.kind === "grant" && selectableProj(p)).map((p) => <option key={p.id} value={p.id}>{p.code} · {p.name}</option>)}</optgroup>
                <optgroup label="프로젝트">{projects.filter((p) => p.kind === "activity" && selectableProj(p)).map((p) => <option key={p.id} value={p.id}>{p.code} · {p.name}</option>)}</optgroup>
              </select></div>
            </div>
            <label htmlFor={`${uid}-3`}>제목</label><input id={`${uid}-3`} data-testid="a-title" value={form.title} onChange={(e) => setForm({ ...form, title: e.target.value })} />
            {REQ_TYPES.includes(form.type) && (
              <div className="grid2" data-testid="a-request">
                <div><label htmlFor={`${uid}-amt`}>품의 금액(원)</label><input id={`${uid}-amt`} data-testid="a-amount" inputMode="numeric" value={form.amount ? form.amount.toLocaleString() : ""} onChange={(e) => setForm({ ...form, amount: Number(e.target.value.replace(/[^0-9]/g, "")) })} placeholder="0" /></div>
                <div><label htmlFor={`${uid}-cat`}>비목</label><select id={`${uid}-cat`} data-testid="a-category" value={form.deduct_account} onChange={(e) => setForm({ ...form, deduct_account: e.target.value })}>
                  <option value="">(행정이 정함)</option>{BUDGET_CATS.map((c) => <option key={c}>{c}</option>)}</select></div>
                {form.type === "출장 품의" && <>
                  <div><label htmlFor={`${uid}-ps`}>출장 시작</label><input id={`${uid}-ps`} type="date" data-testid="a-period-start" value={form.period_start} onChange={(e) => setForm({ ...form, period_start: e.target.value })} /></div>
                  <div><label htmlFor={`${uid}-pe`}>출장 종료</label><input id={`${uid}-pe`} type="date" data-testid="a-period-end" value={form.period_end} min={form.period_start || undefined} onChange={(e) => setForm({ ...form, period_end: e.target.value })} /></div>
                </>}
                <div className="muted small" style={{ gridColumn: "1 / -1" }}>승인되면 연구비 집행에 초안이 생깁니다{form.type === "출장 품의" ? " · 출장 기간은 근태에 '출장'으로 들어갑니다" : ""}.</div>
              </div>
            )}
            <label style={{ marginTop: 10 }}>참조<Hint>결재는 하지 않고 문서를 보며 결과 알림을 받습니다</Hint></label>
            {(() => {
              // 사람이 많으면 이름으로 좁혀 고른다 — 이미 고른 사람은 검색과 상관없이 늘 보인다
              const pool = users.filter((u) => u.active !== false && u.id !== me?.id && u.role !== "admin" && !form.approver_ids.includes(u.id));
              const q = ccQuery.trim();
              const shown = pool.filter((u) => form.cc_uids.includes(u.id) || !q || u.name.includes(q));
              return <>
                {pool.length > 8 && <input data-testid="a-cc-search" aria-label="참조할 사람 찾기" placeholder="이름으로 찾기" value={ccQuery} onChange={(e) => setCcQuery(e.target.value)} style={{ maxWidth: 220, marginBottom: 6 }} />}
                <div className="fchips" data-testid="a-cc">
                  {shown.map((u) => (
                    <button type="button" key={u.id} className={"chip" + (form.cc_uids.includes(u.id) ? " on" : "")}
                      onClick={() => setForm({ ...form, cc_uids: form.cc_uids.includes(u.id) ? form.cc_uids.filter((x) => x !== u.id) : [...form.cc_uids, u.id] })}>{u.name}</button>))}
                  {q && shown.length === form.cc_uids.length && <span className="muted small">‘{q}’ 이름이 없습니다</span>}
                </div>
              </>;
            })()}

            <label>결재선<Hint>위에서 아래 순서로 한 사람씩 결재합니다</Hint></label>
            <div className="card" style={{ marginBottom: 12 }}>
              <div className="bd" style={{ padding: 10 }}>
                {!form.approver_ids.length && <div className="muted small">결재자가 없습니다 — 아래에서 고르면 위에서 아래 순서로 결재됩니다.</div>}
                {form.approver_ids.map((uid, i) => (
                  <div key={uid} data-testid={`a-step-${i}`} style={{ display: "flex", alignItems: "center", gap: 8, padding: "4px 0" }}>
                    <span className="badge s-info">{i + 1}</span>
                    <span style={{ flex: 1 }}>{uname(uid)} <span className="muted small">({urole(uid)})</span></span>
                    <button type="button" className="btn ghost sm" onClick={() => moveStep(i, -1)} disabled={i === 0}>↑</button>
                    <button type="button" className="btn ghost sm" onClick={() => moveStep(i, 1)} disabled={i === form.approver_ids.length - 1}>↓</button>
                    <button type="button" className="btn ghost sm" data-testid={`a-step-del-${i}`} onClick={() => removeStep(uid)}>✕</button>
                  </div>
                ))}
                <div style={{ display: "flex", gap: 6, marginTop: 8 }}>
                  <select data-testid="a-approver" aria-label="결재자 추가" value=""
                    onChange={(e) => { if (e.target.value) addStep(e.target.value); }} style={{ margin: 0, flex: 1 }}>
                    <option value="">결재자 추가…</option>
                    {approverPool.filter((u) => u.id !== me?.id && !form.approver_ids.includes(u.id)).map((u) => <option key={u.id} value={u.id}>{u.name} ({urole(u.id)})</option>)}
                  </select>
                </div>
              </div>
            </div>

            <label style={{ display: "flex", alignItems: "center", gap: 8 }}>결재 문서 본문
              <button type="button" className="btn ghost sm" data-testid="a-template" onClick={loadTemplate} style={{ fontWeight: 400, marginLeft: "auto" }}>문서유형 양식 불러오기</button>
            </label>
            <HtmlEditor value={body} onChange={setBody} testid="a-doc" minHeight={300} />
            <label htmlFor={`${uid}-files`} style={{ marginTop: 10 }}>첨부<Hint>견적서·증빙 등을 붙입니다</Hint></label>
            <input id={`${uid}-files`} type="file" multiple accept={ATTACH_ACCEPT} data-testid="a-files" onChange={uploadFiles} />
            {!!form.files.length && (
              <div style={{ display: "flex", gap: 6, flexWrap: "wrap", marginTop: 6 }}>
                {form.files.map((f, i) => (
                  <span key={i} className="badge s-info">📎 {f.name}
                    <button type="button" aria-label="첨부 빼기" onClick={() => setForm((ff) => ({ ...ff, files: ff.files.filter((_, j) => j !== i) }))} style={{ background: "none", border: "none", cursor: "pointer", color: "inherit", marginLeft: 4 }}>✕</button>
                  </span>
                ))}
              </div>
            )}
          </div>
          <div className="bd field-head" style={{ borderTop: "1px solid var(--line2)", marginBottom: 0 }}>
            {/* 점검·개선안은 왼쪽, 저장·상신은 오른쪽 — 글을 다듬는 일과 넘기는 일을 갈라 둔다 */}
            <MentorButton feature="report" collect={() => ({
              title: form.title,
              body: htmlToPlain(body),
              context: { 문서유형: form.type },
            })} onApply={applyRevision} />
            <button className="btn ghost" onClick={() => setEditing(null)}>취소</button>
            {editing.resubmit ? (
              <button className="btn primary" data-testid="appr-add-submit" onClick={() => save()}>재상신</button>
            ) : (!editing.id || editing.status === "임시저장") ? (<>
              <button className="btn ghost" data-testid="appr-draft" onClick={() => save(true)}>임시저장</button>
              <button className="btn primary" data-testid="appr-add-submit" onClick={() => save(false)}>상신</button>
            </>) : (
              <button className="btn primary" data-testid="appr-add-submit" onClick={() => save(false)}>저장</button>
            )}
            {/* 결재가 시작된 문서는 애초에 이 화면으로 들어오지 못한다 — 목록 대신 여기서만 지운다 */}
            {editing.id && !editing.resubmit && (
              <button type="button" data-testid="appr-del" onClick={async () => { const a = mine.find((x) => x.id === editing.id); if (a && await del(a)) setEditing(null); }}
                style={{ background: "none", border: "none", color: "var(--bad-text)", fontSize: 11.5, textDecoration: "underline", cursor: "pointer", opacity: 0.85 }}>삭제</button>
            )}
          </div>
        </div>
      </div>
    );
  }

  // 상세 팝업 결재 상태 — 내 차례(재결재 가능) / 내가 결재했고 다음 결재자가 아직 미결재(승인취소 가능)
  const vIdx = viewing ? currentIdx(viewing.steps) : -1;
  const vMyTurn = !!viewing && viewing.status === "진행" && vIdx >= 0 && viewing.steps[vIdx]?.uid === me?.id;
  const vUndoIdx = viewing ? viewing.steps.findIndex((s) => s.uid === me?.id && !!s.decision) : -1;
  const vCanUndo = !!viewing && vUndoIdx >= 0 && !viewing.steps.slice(vUndoIdx + 1).some((s) => !!s.decision);
  // 결재자 변경(대결) — 기안자·지금 차례인 결재자·지도교수. 부재·권한 없는 결재자로 멈춘 문서를 넘긴다.
  const vCanReassign = !!viewing && viewing.status === "진행" && vIdx >= 0
    && (viewing.by_id === me?.id || viewing.steps[vIdx]?.uid === me?.id || ["prof", "staff"].includes(me?.role || "") || !!me?.delegated_admin);
  async function reassign(a: Appr) {
    if (!reassignTo) return;
    try {
      const upd = (await api.post<Appr>(`/boards/approvals/${a.id}/reassign`, { uid: reassignTo })).data;
      setViewing((v) => (v && v.id === a.id ? upd : v)); setReassignTo(""); load();
    } catch (e) { setErr(apiError(e)); }
  }
  const ACC = {
    doc_no: (a: Appr) => a.doc_no, type: (a: Appr) => a.type, title: (a: Appr) => a.title,
    by: (a: Appr) => uname(a.by_id), created: (a: Appr) => a.created_at, status: (a: Appr) => a.status,
  };
  const inSorted = inboxSort.apply(inbox, ACC);
  const mineSorted = mineSort.apply(mine, ACC);
  const inPages = Math.max(1, Math.ceil(inbox.length / 10)), inCur = Math.min(inPage, inPages - 1);
  const inView = pageSlice(inSorted, inCur, 10, printing);
  const minePages = Math.max(1, Math.ceil(mine.length / 10)), mineCur = Math.min(minePage, minePages - 1);
  const mineView = pageSlice(mineSorted, mineCur, 10, printing);

  // ── 목록(수신함·상신함) ──
  return (
    <div data-testid="page-approvals">
      <div className="page-head">
        <div><div className="crumb">업무 › 전자결재</div><h1>전자결재</h1></div>
        <span style={{ display: "flex", gap: 6 }}>
          {isApprover && <button className="btn ghost" data-testid="appr-away-open" onClick={() => setAwayEdit({ start: away?.start || todayKST(), end: away?.end || todayKST(), to_uid: away?.to_uid || "" })}>
            {away ? `부재 ${away.active ? "중" : "예정"} · ${uname(away.to_uid)} 대결` : "부재 설정"}</button>}
          <button className="btn primary" data-testid="appr-add-open" onClick={() => openNew()}>+ 기안 작성</button>
        </span>
      </div>
      {err && <div className="form-err" data-testid="appr-error">{err}</div>}
      {awayEdit && (
        <div className="modal-ovl" onClick={(e) => { if (e.target === e.currentTarget) setAwayEdit(null); }}>
          <div className="modal" data-testid="appr-away" style={{ width: 460, maxWidth: "94%" }}>
            <div className="modal-h"><b>결재 부재 설정</b></div>
            <div className="modal-b">
              <div className="muted small" style={{ marginBottom: 8 }}>이 기간에 내 차례인 결재는 대결자에게 넘어갑니다.</div>
              <div className="grid2">
                <div><label>시작</label><input type="date" data-testid="away-start" value={awayEdit.start} onChange={(e) => setAwayEdit({ ...awayEdit, start: e.target.value })} /></div>
                <div><label>종료</label><input type="date" data-testid="away-end" value={awayEdit.end} min={awayEdit.start} onChange={(e) => setAwayEdit({ ...awayEdit, end: e.target.value })} /></div>
              </div>
              <label>대결자</label>
              <select data-testid="away-to" value={awayEdit.to_uid} onChange={(e) => setAwayEdit({ ...awayEdit, to_uid: e.target.value })}>
                <option value="">고르세요</option>{users.filter((u) => u.active !== false && u.id !== me?.id && u.role !== "admin").map((u) => <option key={u.id} value={u.id}>{u.name} ({urole(u.id)})</option>)}
              </select>
            </div>
            <div className="modal-f">
              {away && <button className="btn ghost" data-testid="away-clear" onClick={async () => { try { await api.delete("/boards/approvals/away"); setAwayEdit(null); load(); } catch (e) { setErr(apiError(e)); } }}>부재 해제</button>}
              <button className="btn primary" data-testid="away-save" onClick={async () => { try { await api.put("/boards/approvals/away", awayEdit); setAwayEdit(null); load(); } catch (e) { setErr(apiError(e)); } }}>저장</button>
              <button className="btn ghost" onClick={() => setAwayEdit(null)}>취소</button>
            </div>
          </div>
        </div>
      )}
      {!!ccBox.length && (
        <div className="card" data-testid="appr-cc-box">
          <div className="card-h"><b>참조 문서</b> <span className="muted small">{ccBox.length}건</span></div>
          <table className="tbl fit"><tbody>
            {(printing ? ccBox : ccBox.slice(0, 10)).map((a) => <tr key={a.id}><td className="hide-sm muted" style={{ width: 118 }}>{a.doc_no}</td><td style={{ width: 80 }}>{a.type}</td>
              <td title={a.title}><a className="lnk" onClick={() => setViewing(a)}>{a.title}</a></td><td style={{ width: 90 }}>{uname(a.by_id)}</td>
              <td style={{ width: 78 }}><span className={"badge " + (SBADGE[a.status] || "s-mute")}>{a.status}</span></td></tr>)}
          </tbody></table>
        </div>
      )}

      {isApprover && (<>
        <div className="card">
          <div className="card-h"><b>결재 수신함</b></div>
          <table ref={inboxRef} className="tbl fit" data-testid="appr-inbox">
            <thead><tr>
              <th {...inboxSort.th("doc_no", "hide-sm")} style={{ width: 132 }}>문서번호{inboxSort.mark("doc_no")}</th>
              <th {...inboxSort.th("type", "hide-sm")} style={{ width: 92 }}>유형{inboxSort.mark("type")}</th>
              <th {...inboxSort.th("title")}>제목{inboxSort.mark("title")}</th>
              <th {...inboxSort.th("by", "hide-sm")} style={{ width: 90 }}>기안자{inboxSort.mark("by")}</th>
              <th {...inboxSort.th("created", "hide-sm")} style={{ width: 96 }}>상신일{inboxSort.mark("created")}</th>
              <th className="hide-sm" style={{ width: 140 }}>결재선</th>
              <th {...inboxSort.th("status")} style={{ width: 78 }}>상태{inboxSort.mark("status")}</th>
              <th style={{ width: 124 }}>처리</th>
            </tr></thead>
            <tbody>
              {inView.map((a) => {
                const idx = currentIdx(a.steps);
                const myTurn = idx >= 0 && a.steps[idx]?.uid === me?.id;
                const iAmPending = a.steps.some((s) => s.uid === me?.id && !s.decision);
                return (
                  <tr key={a.id}>
                    <td className="hide-sm">{a.doc_no}</td><td className="hide-sm" title={a.type}>{a.type}</td>
                    {/* 휴대폰에서는 유형·기안자를 제목 아래에 — 제목이 잘려 문서를 구분할 수 없었다 */}
                    <td title={a.title} className="appr-title"><a className="lnk" onClick={() => setViewing(a)}>{a.title}</a>
                      <div className="show-sm muted small">{a.type} · {uname(a.by_id)}</div></td>
                    <td className="hide-sm">{uname(a.by_id)}</td>
                    <td className="muted small hide-sm">{dateKST(a.created_at) || "—"}</td>
                    <td className="muted small hide-sm" title={lineSummary(a)}>{lineSummary(a)}</td>
                    <td><span className={"badge " + (SBADGE[a.status] || "s-mute")}>{a.status}</span></td>
                    <td>{a.status === "진행" && iAmPending ? (myTurn
                      ? <button className="btn primary sm" data-testid={`a-open-${a.id}`} onClick={() => setViewing(a)}>열어서 결재</button>
                      : <span className="muted small">이전 결재 대기</span>) : <span className="muted small">-</span>}</td>
                  </tr>
                );
              })}
              {!inbox.length && <tr><td colSpan={8} className="muted">수신 결재 없음</td></tr>}
            </tbody>
          </table>
        </div>
        <Pager page={inCur} pages={inPages} set={setInPage} />
      </>)}

      <div className="card">
        <div className="card-h"><b>내 상신함</b></div>
        <table ref={mineRef} className="tbl fit" data-testid="appr-mine">
          <thead><tr>
            <th {...mineSort.th("doc_no", "hide-sm")} style={{ width: 132 }}>문서번호{mineSort.mark("doc_no")}</th>
            <th {...mineSort.th("type")} style={{ width: 92 }}>유형{mineSort.mark("type")}</th>
            <th {...mineSort.th("title")}>제목{mineSort.mark("title")}</th>
            <th {...mineSort.th("created", "hide-sm")} style={{ width: 96 }}>상신일{mineSort.mark("created")}</th>
            <th className="hide-sm" style={{ width: 140 }}>결재선</th>
            <th {...mineSort.th("status")} style={{ width: 78 }}>상태{mineSort.mark("status")}</th>
            <th style={{ width: 224 }}>처리</th>
          </tr></thead>
          <tbody>
            {mineView.map((a) => {
              const started = a.steps.some((s) => s.decision);
              return (
                <tr key={a.id}>
                  <td className="hide-sm">{a.doc_no}</td><td title={a.type}>{a.type}</td><td title={a.title}>{a.title}</td>
                  <td className="muted small hide-sm">{dateKST(a.created_at) || "—"}</td>
                  <td className="muted small hide-sm" title={lineSummary(a)}>{lineSummary(a)}</td>
                  <td><span className={"badge " + (SBADGE[a.status] || "s-mute")}>{a.status}</span></td>
                  <td>
                    <button className="btn ghost sm" data-testid={`a-view-${a.id}`} onClick={() => setViewing(a)}>문서</button>{" "}
                    {!started && a.status !== "반려" && <button className="btn ghost sm" data-testid={`a-edit-${a.id}`} onClick={() => openEdit(a)}>수정</button>}{" "}
                    {a.status === "진행" && !started && <button className="btn ghost sm" data-testid={`a-recall-${a.id}`} onClick={() => recall(a)}>회수</button>}{" "}
                    {(a.status === "반려" || a.status === "회수") && <button className="btn ghost sm" data-testid={`a-resubmit-${a.id}`} onClick={() => openEdit(a, true)}>재상신</button>}{" "}
                  </td>
                </tr>
              );
            })}
            {!mine.length && <tr><td colSpan={7} className="muted">상신 문서 없음</td></tr>}
          </tbody>
        </table>
      </div>
      <Pager page={mineCur} pages={minePages} set={setMinePage} />

      {reject && (
        <div className="modal-ovl" onClick={(e) => { if (e.target === e.currentTarget) closeReject(); }}>
          <div className="modal" style={{ width: 460 }} data-testid="appr-reject">
            <div className="modal-h"><b>반려 사유</b><button className="btn ghost sm" aria-label="닫기" onClick={closeReject}>✕</button></div>
            <div className="modal-b">
              <div className="muted small" style={{ marginBottom: 6 }}>{reject.doc_no} · {reject.title}</div>
              <textarea data-testid="reject-comment" value={rejectMsg} onChange={(e) => setRejectMsg(e.target.value)} style={{ width: "100%", minHeight: 90 }} placeholder="반려 사유를 입력하세요" />
            </div>
            <div className="modal-f">
              <button className="btn ghost" onClick={() => setReject(null)}>취소</button>
              <button className="btn primary" data-testid="reject-submit" onClick={submitReject}>반려</button>
            </div>
          </div>
        </div>
      )}

      {viewing && (
        <div className="modal-ovl" onClick={(e) => { if (e.target === e.currentTarget) setViewing(null); }}>
          <div className="modal" data-testid="appr-view" style={{ width: 1020, maxWidth: "90%" }}>
            <div className="modal-h"><span><span className={"badge " + (SBADGE[viewing.status] || "s-mute")} style={{ marginRight: 8 }}>{viewing.status}</span><b>{viewing.title}</b></span><span style={{ display: "flex", gap: 6 }}><button className="btn ghost sm" data-testid="appr-pdf" onClick={() => exportPdf(viewing)}>📄 PDF 저장</button><button className="btn ghost sm" onClick={() => setViewing(null)}>✕</button></span></div>
            <div className="modal-b">
              <div className="grid2" style={{ marginBottom: 12 }}>
                <div className="muted small">문서번호 · <b>{viewing.doc_no}</b></div>
                <div className="muted small">유형 · <b>{viewing.type}</b></div>
                <div className="muted small">관련 프로젝트 · <b>{projName(viewing.project_id)}</b></div>
                <div className="muted small">기안자 · <b>{uname(viewing.by_id)}</b></div>
              </div>
              <div className="card" style={{ marginBottom: 12 }}>
                <div className="bd" style={{ padding: 10 }}>
                  {viewing.steps.map((s, i) => (
                    <div key={i} style={{ padding: "3px 0" }}>
                      <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                        <span className="badge s-info">{i + 1}</span>
                        <span style={{ flex: 1 }}>{uname(s.uid)} <span className="muted small">({urole(s.uid)})</span></span>
                        <span className={"badge " + (s.decision === "승인" ? "s-ok" : s.decision === "반려" ? "s-bad" : "s-mute")}>{s.decision || "대기"}</span>
                        {s.at && <span className="muted small">{s.at}</span>}
                      </div>
                      {s.comment && (
                        <div className="small" data-testid={`a-step-comment-${i}`} style={{ margin: "5px 0 2px 30px", padding: "7px 10px", borderRadius: 8, background: "var(--soft)", border: "1px solid var(--line2)", overflowWrap: "anywhere", lineHeight: 1.5 }}>
                          <span className="muted">{s.decision === "반려" ? "반려 사유" : "의견"}</span> · {s.comment}
                        </div>
                      )}
                    </div>
                  ))}
                </div>
              </div>
              <div style={{ borderTop: "1px solid var(--line)", paddingTop: 12, lineHeight: 1.7 }} dangerouslySetInnerHTML={{ __html: richHtml(viewing.content) || "<span class='muted'>본문 없음</span>" }} />
              {!!viewing.files?.length && (
                <div style={{ display: "flex", gap: 6, flexWrap: "wrap", marginTop: 10 }} data-testid="v-files">
                  {viewing.files.map((f, i) => <a key={i} className="badge s-info" href={safeFileUrl(f.url)} target="_blank" rel="noreferrer" style={{ textDecoration: "none", padding: "5px 10px" }}>📎 {f.name}</a>)}
                </div>
              )}
            </div>
            {vCanReassign && (
              <div className="modal-f" style={{ gap: 6, alignItems: "center" }}>
                <span className="muted small">결재자 변경</span>
                <select data-testid="v-reassign-to" value={reassignTo} onChange={(e) => setReassignTo(e.target.value)} aria-label="새 결재자">
                  <option value="">— 넘길 사람 —</option>
                  {approverPool.filter((u) => u.active !== false && u.id !== viewing.by_id && !viewing.steps.some((s) => s.uid === u.id)).map((u) => <option key={u.id} value={u.id}>{u.name} ({urole(u.id)})</option>)}
                </select>
                <button className="btn ghost sm" data-testid="v-reassign" disabled={!reassignTo} onClick={() => reassign(viewing)}>넘기기</button>
              </div>
            )}
            {(vMyTurn || vCanUndo) && (
              <div className="modal-f" style={{ justifyContent: "space-between", alignItems: "center" }}>
                <span style={{ display: "flex", gap: 6 }}>
                  {vMyTurn && <>
                    <button className="btn ghost sm" data-testid="v-approve" onClick={() => approveWithConfirm(viewing)}>승인</button>
                    <button className="btn ghost sm" style={{ color: "var(--bad-text)" }} onClick={() => { setReject(viewing); setRejectMsg(""); }}>반려</button>
                  </>}
                </span>
                {vCanUndo && <a className="lnk small" data-testid="v-undo" style={{ cursor: "pointer", color: "var(--sub)" }} onClick={() => undo(viewing)}>승인취소</a>}
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
