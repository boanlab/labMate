import { useEffect, useState, useId } from "react";
import { useDirectory } from "../api/directory";
import { useNavigate, useSearchParams } from "react-router-dom";
import { todayKST } from "../lib/date";
import { readHint, writeHint } from "../api/prefs";
import { api, apiError } from "../api/client";
import { confirmDialog } from "../ui/dialog";
import { useAuth } from "../auth/AuthContext";
import { useConfig, names } from "../api/config";
import { Chips, formSnapshot, confirmDiscard, wonKo, won, ATTACH_ACCEPT } from "../ui/kit";
import { useColumnResize, useTableSort } from "../ui/tableTools";
import { pickApprover } from "../lib/approver";
import { safeFileUrl } from "../lib/safeUrl";


interface TFile { name: string; url: string; }
interface Exp { source_ref?: string; id: string; project_id: string; category: string; subcategory: string; title: string; amount: number; status: string; by_id: string; claim_date?: string; files?: TFile[]; }
interface Proj { id: string; code: string; start?: string | null; end?: string | null; meta?: Record<string, any>; }
const CATS_FB = [{ name: "인건비", subs: [] }, { name: "학생인건비", subs: [] }, { name: "장비비", subs: [] }, { name: "재료비", subs: [] }, { name: "연구활동비", subs: [] }, { name: "연구수당", subs: [] }, { name: "간접비", subs: [] }];
const FILTERS = ["전체", "진행 중", "예정", "완료"];
// 과제 상태는 해당 연도 기간 기준(미입력 시 총 과제기간)
function autoStatus(start?: string | null, end?: string | null): string {
  const t = todayKST();
  if (start && t < start) return "예정";
  if (end && t > end) return "완료";
  return "진행 중";
}
function grantAutoStatus(p?: Proj): string {
  if (!p) return "";
  const m = p.meta || {};
  if ((p as any).status === "종료") return "완료";
  if (!(p.start || p.end) && (m.year_start || m.year_end)) return autoStatus(m.year_start || null, m.year_end || null);   // 총기간 우선
  return autoStatus(p.start, p.end);
}

export default function Expenses() {
  const nav = useNavigate();
  const uid = useId();   // 라벨-입력 연결용 고유 접두사
  const { me } = useAuth();
  const isAdmin = !!me && (["prof", "staff"].includes(me.role) || !!me.delegated_admin);
  const BCATS = useConfig<any[]>("budget_types", CATS_FB);
  const STD = names(BCATS);
  const subsOf = (category: string): string[] => (BCATS.find((c: any) => (c.name || c) === category)?.subs) || [];
  const [items, setItems] = useState<Exp[]>([]);
  const [projects, setProjects] = useState<Proj[]>([]);
  const [budgets, setBudgets] = useState<{ project_id: string; category: string; allocated: number; spent: number }[]>([]);
  // 집행이 결재를 거치는지(환경설정 › 마스터데이터). 기본은 꺼짐 — 등록 즉시 확정된다.
  // 켜면 작성중 → 상신(증빙 필수) → 승인 흐름을 타고, 예산은 승인 시점에 차감된다.
  const approvalOn = useConfig<boolean>("expense_approval", false);
  const [users, setUsers] = useState<any[]>([]);
  const [err, setErr] = useState("");
  const [adding, setAdding] = useState(false);
  const [editId, setEditId] = useState("");
  const today = todayKST();
  const uname = useDirectory();
  const code = (pid: string) => projects.find((p) => p.id === pid)?.code || "—";
  const [filterPid, setFilterPid] = useState("");
  const [query, setQuery] = useState("");
  const [statusFilter, setStatusFilter] = useState("진행 중");   // 기본: 진행 중 과제 내역만
  const [formYear, setFormYear] = useState(todayKST().slice(0, 4));   // 등록 화면 연도(기본 현 시점)
  const [form, setForm] = useState({ project_id: "", category: "인건비", subcategory: "", title: "", claim_date: today, amount: 0, files: [] as TFile[] });
  const [snap, setSnap] = useState("");   // 폼 초기 상태 — 작성 중 이탈 경고 판정용

  async function uploadFiles(e: React.ChangeEvent<HTMLInputElement>) {
    const fl = e.target.files; if (!fl || !fl.length) return;
    const fd = new FormData(); Array.from(fl).forEach((f) => fd.append("files", f));
    try { const r = await api.post<TFile[]>("/projects/uploads", fd, { headers: { "Content-Type": "multipart/form-data" } }); setForm((f) => ({ ...f, files: [...f.files, ...r.data] })); }
    catch (err) { setErr(apiError(err)); }
    e.target.value = "";
  }

  // 지금 고른 과제·비목의 잔액 — 초과 집행을 등록 전에 알아챌 수 있게 한다
  const curBudget = budgets.find((b) => b.project_id === form.project_id && b.category === form.category);
  // 잔액 = 편성 + 이월받음 − 이월보냄 − 집행(지금 연차 기준 — 서버는 집행일 연차로 다시 검사한다)
  const remain = curBudget ? curBudget.allocated + ((curBudget as any).carry_in || 0) - ((curBudget as any).carry_out || 0) - curBudget.spent : null;
  const afterRemain = remain === null ? null : remain - (form.amount || 0);

  const tableRef = useColumnResize("expenses");
  const sort = useTableSort({ key: "date", dir: -1 }, "expenses");
  const [loaded, setLoaded] = useState(false);   // 첫 조회 완료 여부 — "없음"과 "불러오는 중"을 구분
  // 상신: 서버에 상신 가능 여부(증빙 등)만 확인받고 결재 문서를 만든다. 문서가 '진행'이 되면
  // 서버(funds)가 이 건을 '상신'으로 바꾸고, 이후 승인·반려·회수·승인취소도 서버가 따라 맞춘다.
  const [submitting, setSubmitting] = useState("");   // 상신 중인 건 — 중복 클릭으로 결재 문서가 둘 생기지 않게
  async function submitExpense(x: Exp) {
    if (submitting) return;
    if (!x.files?.length && x.amount > 0) { setErr("증빙 파일을 첨부해야 상신할 수 있습니다 — [수정]에서 첨부하세요"); return; }
    const approver = pickApprover(users, me?.id);
    if (!approver) { setErr("결재할 사람을 찾지 못했습니다 — 지도교수·행정 계정이 필요합니다"); return; }
    setErr(""); setSubmitting(x.id);
    try {
      await api.post(`/funds/expenses/${x.id}/submit`);          // 확인만(상태 변경 없음)
      await api.post("/boards/approvals", {
        type: "구매",
        title: `연구비 집행 · ${x.title} (${x.amount.toLocaleString()}원)`,
        content: `<p>과제 ${code(x.project_id)} · ${x.category}${x.subcategory ? " · " + x.subcategory : ""}</p><p>집행일자 ${x.claim_date || "-"}</p>`,
        project_id: x.project_id,
        amount: x.amount,                                         // 서버가 결재 금액과 집행 금액을 대조한다
        files: x.files || [],                                     // 증빙을 결재 문서에도 붙여 결재자가 바로 본다
        approver_ids: [approver.id],
        source_ref: `expense:${x.id}`,
      });
      setTimeout(() => { load(); setSubmitting(""); }, 1500);   // 상태 반영은 서버 이벤트로 곧 따라온다
    } catch (e) { setErr(apiError(e)); setSubmitting(""); }
  }

  async function load() {
    try {
      setItems((await api.get<Exp[]>("/funds/expenses")).data);
      const pr = (await api.get<Proj[]>("/projects/projects?kind=grant")).data;
      setProjects(pr);
      if (pr.length && !form.project_id) setForm((f) => ({ ...f, project_id: pr[0].id }));
      setUsers((await api.get<any[]>("/members/users")).data);
      // 집행 등록 시 '이 비목에 얼마 남았는지'를 그 자리에서 보여주기 위해 예산도 함께 받는다
      api.get<{ project_id: string; category: string; allocated: number; carry_in?: number; carry_out?: number; spent: number }[]>("/funds/budgets?current=true")
        .then((r) => setBudgets(r.data)).catch(() => {});
    } catch (e) { setErr(apiError(e)); } finally { setLoaded(true); }
  }
  useEffect(() => { load(); }, []);

  const EXP_BADGE: Record<string, string> = { "작성중": "s-mute", "상신": "s-wait", "승인": "s-ok", "지급": "s-ok", "반려": "s-bad", "집행": "s-info" };
const EMPTY = { project_id: projects[0]?.id || "", category: "인건비", subcategory: "", title: "", claim_date: today, amount: 0, files: [] as TFile[] };
  function openForm() {
    setEditId("");
    const yr = today.slice(0, 4); setFormYear(yr);                               // 등록 시작: 현 시점 연도
    const yp = projects.filter((p) => projInYear(p, yr));
    // 새 등록의 과제·비목은 마지막에 쓴 값으로 — 비목 기본값이 '인건비'라 거의 매번 바꿔야 했다
    const last = readHint<{ project_id?: string; category?: string }>("exp_last", {});
    const f = { ...EMPTY, project_id: (last.project_id && yp.some((p) => p.id === last.project_id)) ? last.project_id : (yp[0]?.id || projects[0]?.id || ""),
      category: last.category || EMPTY.category };
    setForm(f); setAdding(true); setSnap(formSnapshot(f));
  }
  // 복제 — 매달 같은 지출(클라우드 사용료 등)을 이번 날짜로 다시 등록. 증빙은 새로 붙인다.
  function copyExpense(x: Exp) {
    setEditId("");
    setFormYear(today.slice(0, 4));
    const f = { project_id: x.project_id, category: x.category, subcategory: x.subcategory || "", title: x.title, claim_date: today, amount: x.amount, files: [] as TFile[] };
    setForm(f); setAdding(true); setSnap(formSnapshot({ ...EMPTY, project_id: f.project_id }));
    window.scrollTo({ top: 0, behavior: "smooth" });
  }
  // 상단 토글 — 작성 중이면 확인 후 닫는다
  async function toggleForm() {
    if (!adding) return openForm();
    if (!(await confirmDiscard(formSnapshot(form) !== snap))) return;
    closeForm();
  }
  function editExpense(x: Exp) {
    setFormYear((x.claim_date || today).slice(0, 4));                            // 수정: 집행연도로 맞춰 과제 노출
    setForm({ project_id: x.project_id, category: x.category, subcategory: x.subcategory || "", title: x.title, claim_date: x.claim_date || today, amount: x.amount, files: x.files || [] });
    setEditId(x.id); setAdding(true);
    setSnap(formSnapshot({ project_id: x.project_id, category: x.category, subcategory: x.subcategory || "", title: x.title, claim_date: x.claim_date || today, amount: x.amount, files: x.files || [] }));
  }
  function closeForm() { setAdding(false); setEditId(""); setForm({ ...EMPTY, project_id: form.project_id || projects[0]?.id || "" }); setSnap(""); }
  async function save() {
    setErr("");
    if (!form.title.trim()) { setErr("집행 내용을 입력하세요"); return; }
    if (!form.amount) { setErr("금액을 입력하세요"); return; }
    const payload = { ...form, amount: Number(form.amount) };
    try {
      if (editId) await api.put(`/funds/expenses/${editId}`, payload);
      else { await api.post("/funds/expenses", payload); writeHint("exp_last", { project_id: form.project_id, category: form.category }); }
      closeForm(); load();
    } catch (e) { setErr(apiError(e)); }
  }
  async function del(x: Exp): Promise<boolean> {
    if (!await confirmDialog(`"${x.title}" 집행을 삭제할까요?`, { detail: "예산 집행액도 되돌아갑니다.", danger: true, ok: "삭제" })) return false;
    try { await api.delete(`/funds/expenses/${x.id}`); load(); return true; } catch (e) { setErr(apiError(e)); return false; }
  }

  // 승인된 청구를 실제로 돈을 보낸 뒤 '지급'으로 — 지급된 건은 결재 승인취소로 되돌아가지 않는다
  async function payExpense(x: Exp) {
    if (!await confirmDialog(`${x.amount.toLocaleString()}원을 지급 처리할까요?`, { detail: `${x.title} · 청구자에게 알림이 갑니다.`, ok: "지급 처리" })) return;
    try { await api.post(`/funds/expenses/${x.id}/pay`); load(); } catch (e) { setErr(apiError(e)); }
  }
  // 과제 해당 연도 기간(미입력 시 총 기간)이 선택 연도를 포함하면 그 연도 과제로 노출
  const projInYear = (p: Proj, yr: string) => {
    const m = p.meta || {};
    const useYear = !(p.start || p.end) && (m.year_start || m.year_end);   // 총 과제기간 우선(연차는 자동)
    const s = useYear ? (m.year_start || "") : (p.start || "");
    const e = useYear ? (m.year_end || "") : (p.end || "");
    return (!s || s.slice(0, 4) <= yr) && (!e || e.slice(0, 4) >= yr);
  };
  // 과제 해당 연도 기간의 최소~최대 연도를 연속 표시(최근 연도부터)
  const yearOpts = (() => {
    let min = Infinity, max = -Infinity;
    projects.forEach((p) => {
      const m = p.meta || {};
      const sy = Number(String(p.start || m.year_start || "").slice(0, 4)) || 0;   // 총 과제기간(없으면 해당 연도 기간) 시작
      const ey = Number(String(p.end || m.year_end || "").slice(0, 4)) || 0;       // 총 과제기간 종료
      if (sy) { min = Math.min(min, sy); max = Math.max(max, sy); }
      if (ey) { min = Math.min(min, ey); max = Math.max(max, ey); }
    });
    if (min === Infinity || max === -Infinity) return [todayKST().slice(0, 4)];   // 과제 없으면 올해만
    const out: string[] = [];
    for (let y = max; y >= min; y--) out.push(String(y));
    return out;
  })();
  const yearProjects = projects.filter((p) => projInYear(p, formYear));
  // 선택된 과제가 연도 목록에 없으면(수정 등) 함께 노출해 선택 유지.
  const formProjects = (form.project_id && !yearProjects.some((p) => p.id === form.project_id) && projects.find((p) => p.id === form.project_id))
    ? [projects.find((p) => p.id === form.project_id)!, ...yearProjects] : yearProjects;
  // '전체 과제' 필터: 연도별 그룹(최근 먼저), 연도는 해당 연도 기간→총 기간→코드 순 추출
  const projYear = (p: Proj) => {
    const m = p.meta || {};
    const y = String(m.year_start || m.year_end || p.start || p.end || "").slice(0, 4);
    if (y) return y;
    const mt = String(p.code || "").match(/(20\d{2})/);
    return mt ? mt[1] : "미상";
  };
  const byYear: Record<string, Proj[]> = {};
  projects.forEach((p) => { (byYear[projYear(p)] ||= []).push(p); });
  Object.values(byYear).forEach((arr) => arr.sort((a, b) => (b.code || "").localeCompare(a.code || "")));
  const yearsSorted = Object.keys(byYear).sort((a, b) => (a === "미상" ? 1 : b === "미상" ? -1 : b.localeCompare(a)));
  // 상태 필터는 집행 내역이 속한 과제 기준
  const statusOf = (pid: string) => grantAutoStatus(projects.find((p) => p.id === pid));
  const q = query.trim().toLowerCase();
  const matchQ = (x: Exp) => !q || [code(x.project_id), x.category, x.subcategory, x.title, uname(x.by_id), x.claim_date, String(x.amount)].some((v) => (v || "").toLowerCase().includes(q));
  // 승인된 품의에서 만든 초안(아직 아무도 맡지 않음) — 알림에서 ?filter=request 로 들어온다
  const [qs, setQs] = useSearchParams();
  const isDraftReq = (x: Exp) => (x.source_ref || "").startsWith("request:") && !x.by_id;
  const reqOnly = qs.get("filter") === "request";
  const base = items.filter((x) => (!filterPid || x.project_id === filterPid) && matchQ(x) && (!reqOnly || isDraftReq(x)));
  const shown = sort.apply(base.filter((x) => statusFilter === "전체" || statusOf(x.project_id) === statusFilter),
    { date: (x) => x.claim_date || "", proj: (x) => code(x.project_id), cat: (x) => `${x.category} ${x.subcategory || ""}`,
      title: (x) => x.title, by: (x) => uname(x.by_id), amount: (x) => x.amount, status: (x) => x.status });
  const statusCount = (t: string) => t === "전체" ? base.length : base.filter((x) => statusOf(x.project_id) === t).length;
  const total = shown.reduce((a, x) => a + x.amount, 0);

  return (
    <div data-testid="page-expenses">
      <div className="page-head">
        <div><div className="crumb">연구비 › 연구비집행</div><h1>연구비집행</h1></div>
        <button className={"btn " + (adding ? "ghost" : "primary")} data-testid="exp-add-open" onClick={toggleForm}>{adding ? "닫기" : "+ 집행 등록"}</button>
      </div>
      {err && <div className="form-err" data-testid="exp-error">{err}</div>}
      {adding && (
        <form className="card" onSubmit={(e) => { e.preventDefault(); save(); }} data-testid="exp-form">
          <div className="card-h"><b>{editId ? "집행 내역 수정" : "집행 내역 등록"}</b></div>
          <div className="bd grid" style={{ gridTemplateColumns: "repeat(6, 1fr)", gap: "0 14px" }}>
            <div style={{ gridColumn: "span 2" }}><label htmlFor={`${uid}-1`}>연도</label><select id={`${uid}-1`} data-testid="e-year" value={formYear} onChange={(e) => { const yr = e.target.value; setFormYear(yr); const yp = projects.filter((p) => projInYear(p, yr)); if (!yp.some((p) => p.id === form.project_id)) setForm((f) => ({ ...f, project_id: yp[0]?.id || "" })); }}>{yearOpts.map((y) => <option key={y} value={y}>{y}년</option>)}</select></div>
            <div style={{ gridColumn: "span 2" }}><label htmlFor={`${uid}-2`}>과제 <span className="muted small">({formYear}년)</span></label><select id={`${uid}-2`} data-testid="e-project" value={form.project_id} onChange={(e) => setForm({ ...form, project_id: e.target.value })}>{formProjects.length ? formProjects.map((p) => <option key={p.id} value={p.id}>{p.code}</option>) : <option value="">해당 연도 과제 없음</option>}</select></div>
            <div style={{ gridColumn: "span 2" }}><label htmlFor={`${uid}-3`}>집행일자</label><input id={`${uid}-3`} data-testid="e-date" type="date" value={form.claim_date} onChange={(e) => setForm({ ...form, claim_date: e.target.value })} /></div>
            <div style={{ gridColumn: "span 3" }}>
              <label htmlFor={`${uid}-4`}>비목</label>
              <select id={`${uid}-4`} data-testid="e-category" value={form.category} onChange={(e) => setForm({ ...form, category: e.target.value, subcategory: "" })}>{STD.map((c) => <option key={c}>{c}</option>)}</select>
              <div className="small" data-testid="e-remain">
                {remain === null
                  ? <span className="muted">이 비목의 예산이 아직 편성되지 않았습니다</span>
                  : <>
                      <span className="muted">편성 {won(curBudget!.allocated)} · 집행 {won(curBudget!.spent)} · </span>
                      <b style={{ color: remain <= 0 ? "var(--bad-text)" : "inherit" }}>잔액 {won(remain)}</b>
                      {!!form.amount && (afterRemain! < 0
                        ? <span className="badge s-bad" style={{ marginLeft: 6 }}>이 건을 넣으면 {won(-afterRemain!)} 초과</span>
                        : <span className="badge s-ok" style={{ marginLeft: 6 }}>등록 후 잔액 {won(afterRemain!)}</span>)}
                    </>}
              </div>
            </div>
            <div style={{ gridColumn: "span 3" }}><label>세목(선택)</label>{subsOf(form.category).length ? (
              <select data-testid="e-subcategory" aria-label="세목" value={form.subcategory} onChange={(e) => setForm({ ...form, subcategory: e.target.value })}>
                <option value="">선택…</option>{subsOf(form.category).map((s) => <option key={s}>{s}</option>)}
              </select>
            ) : (
              <input data-testid="e-subcategory" aria-label="세목" value="" disabled placeholder="세목 없음" style={{ background: "var(--soft)", cursor: "not-allowed" }} />
            )}</div>
            <div style={{ gridColumn: "span 4" }}><label htmlFor={`${uid}-5`}>집행 내용</label><input id={`${uid}-5`} data-testid="e-title" value={form.title} onChange={(e) => setForm({ ...form, title: e.target.value })} placeholder="예: 클라우드 사용료" /></div>
            <div style={{ gridColumn: "span 2" }}>
              <label htmlFor={`${uid}-6`}>금액(원)</label>
              <input id={`${uid}-6`} data-testid="e-amount" inputMode="numeric" value={form.amount ? form.amount.toLocaleString() : ""} onChange={(e) => setForm({ ...form, amount: Number(e.target.value.replace(/[^0-9]/g, "")) })} placeholder="0" />
              <div className="muted small" data-testid="e-amount-ko">{wonKo(form.amount) || "\u00a0"}</div>
            </div>
            <div style={{ gridColumn: "1 / -1" }}>
              <label htmlFor={`${uid}-7`}>증빙 첨부</label>
              <input id={`${uid}-7`} type="file" multiple accept={ATTACH_ACCEPT} data-testid="e-files" onChange={uploadFiles} />
              {!!form.files.length && (
                <div style={{ display: "flex", flexWrap: "wrap", gap: 6, marginTop: 6 }}>
                  {form.files.map((f, i) => (
                    <span key={i} className="badge s-info">📎 {f.name}
                      <button type="button" onClick={() => setForm((ff) => ({ ...ff, files: ff.files.filter((_, j) => j !== i) }))} style={{ background: "none", border: "none", cursor: "pointer", color: "inherit", marginLeft: 4 }}>✕</button>
                    </span>
                  ))}
                </div>
              )}
            </div>
          </div>
          <div className="bd" style={{ display: "flex", gap: 8, alignItems: "center" }}>
            <button type="submit" className="btn primary" data-testid="exp-save">{editId ? "저장" : "등록"}</button>
            <button type="button" className="btn ghost" onClick={toggleForm}>취소</button>
            {editId && <button type="button" data-testid="exp-del" onClick={async () => { const x = items.find((i) => i.id === editId); if (x && await del(x)) closeForm(); }} style={{ marginLeft: "auto", background: "none", border: "none", color: "var(--bad-text)", fontSize: 11.5, textDecoration: "underline", cursor: "pointer", opacity: 0.85 }}>삭제</button>}
          </div>
        </form>
      )}

      <div className="card scroll">
        <div className="card-h" style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 8 }}>
          <span style={{ display: "flex", gap: 10, alignItems: "center", flexWrap: "wrap" }}>
            <b>집행 내역</b>
            {items.some(isDraftReq) && <button className={"btn sm " + (reqOnly ? "primary" : "ghost")} data-testid="exp-filter-request" onClick={() => setQs(reqOnly ? {} : { filter: "request" })}>품의 초안 {items.filter(isDraftReq).length}</button>}
        <Chips testid="exp-status-filter" value={statusFilter} onChange={setStatusFilter}
              items={FILTERS.map((t) => ({ key: t, count: statusCount(t) }))} />
          </span>
          <span style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
            <input data-testid="exp-search" aria-label="집행 내역 검색" placeholder="내용·과제·비목·등록자 검색" value={query} onChange={(e) => setQuery(e.target.value)} style={{ width: 200, margin: 0 }} />
            <select data-testid="exp-filter" aria-label="진행 상태 필터" value={filterPid} onChange={(e) => setFilterPid(e.target.value)} style={{ width: "auto", margin: 0 }}>
              <option value="">전체 과제</option>
              {yearsSorted.map((y) => <optgroup key={y} label={y === "미상" ? "연도 미상" : `${y}년`}>{byYear[y].map((p) => <option key={p.id} value={p.id}>{p.code}</option>)}</optgroup>)}
            </select>
            <span className="pill">합계 {total.toLocaleString()}원</span>
          </span>
        </div>
        <table ref={tableRef} className="tbl fit" data-testid="exp-table">
          <thead><tr>
            <th {...sort.th("date")} style={{ width: 104 }}>집행일자{sort.mark("date")}</th>
            <th {...sort.th("proj", "hide-sm")} style={{ width: 100 }}>과제{sort.mark("proj")}</th>
            <th {...sort.th("cat", "hide-sm")} style={{ width: 130 }}>비목/세목{sort.mark("cat")}</th>
            <th {...sort.th("title")}>집행 내용{sort.mark("title")}</th>
            {isAdmin && <th {...sort.th("by", "hide-sm")} style={{ width: 90 }}>등록자{sort.mark("by")}</th>}
            <th {...sort.th("amount")} style={{ width: 104 }}>금액{sort.mark("amount")}</th>
            <th className="hide-sm" style={{ width: 64 }}>증빙</th>
            {approvalOn && <th {...sort.th("status")} style={{ width: 78 }}>상태{sort.mark("status")}</th>}
            <th style={{ width: isAdmin ? 196 : 124 }}>처리</th>
          </tr></thead>
          <tbody>
            {shown.map((x) => (
              <tr key={x.id}>
                <td className="small muted">{x.claim_date || "—"}</td>
                <td className="hide-sm">{code(x.project_id)}</td>
                <td className="hide-sm">{x.category}{x.subcategory ? <span className="muted small"> · {x.subcategory}</span> : ""}</td>
                <td className="ell" title={x.title}>{isDraftReq(x) && <span className="badge s-wait" data-testid={`e-req-${x.id}`} style={{ marginRight: 4 }} title="승인된 품의에서 만든 초안 — 수정해 증빙을 붙이면 내가 맡습니다">품의 초안</span>}{x.title}</td>
                {isAdmin && <td className="muted hide-sm">{uname(x.by_id)}</td>}
                <td>{x.amount.toLocaleString()}원</td>
                <td className="small hide-sm">{x.files?.length ? x.files.map((f, i) => <a key={i} href={safeFileUrl(f.url)} target="_blank" rel="noreferrer" title={f.name} style={{ marginRight: 6 }}>📎{x.files!.length > 1 ? i + 1 : ""}</a>) : <span className="muted">—</span>}</td>
                {approvalOn && <td><span className={"badge " + (EXP_BADGE[x.status] || "s-mute")} data-testid={`e-status-${x.id}`}>{x.status}</span></td>}
                <td style={{ whiteSpace: "nowrap" }}>
                  {approvalOn && x.by_id === me?.id && ["작성중", "반려"].includes(x.status)
                    && <><button className="btn primary sm" data-testid={`e-submit-${x.id}`} disabled={!!submitting} onClick={() => submitExpense(x)}>{submitting === x.id ? "상신 중…" : "상신"}</button>{" "}</>}
                  {approvalOn && isAdmin && x.status === "승인"
                    && <><button className="btn primary sm" data-testid={`e-pay-${x.id}`} onClick={() => payExpense(x)}>지급 처리</button>{" "}</>}
                  {(x.by_id === me?.id || isAdmin) && <button className="btn ghost sm" data-testid={`e-edit-${x.id}`} onClick={() => editExpense(x)}>수정</button>}
                  {isAdmin && <>{" "}<button className="btn ghost sm" data-testid={`e-copy-${x.id}`} title="같은 내용으로 오늘 날짜 새 등록(증빙은 새로)" onClick={() => copyExpense(x)}>복제</button></>}
                </td>
              </tr>
            ))}
            {!shown.length && (
              <tr><td colSpan={isAdmin ? 8 : 7} className="muted" style={{ textAlign: "center", padding: 20 }}>
                {projects.length === 0
                  ? <>집행은 연구과제 예산에서 나갑니다. <a className="lnk" style={{ cursor: "pointer" }} data-testid="exp-goto-grants" onClick={() => nav("/grants")}>연구과제</a>를 먼저 등록해 주세요.</>
                  : <>아직 등록된 집행 내역이 없습니다 — 위 <b>+ 집행 등록</b>으로 첫 건을 올려보세요.</>}
              </td></tr>
            )}
          </tbody>
        </table>
      </div>
    </div>
  );
}
