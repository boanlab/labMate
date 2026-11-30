import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { todayKST } from "../lib/date";
import { api, apiError } from "../api/client";
import { useAuth } from "../auth/AuthContext";
import { PageHeader, Card, Chips, won, statusClass, Req, wonKo } from "../ui/kit";
import { useColumnResize, useTableSort } from "../ui/tableTools";
import { useConfig, names } from "../api/config";
import { promptDialog, confirmDialog } from "../ui/dialog";
import * as XLSX from "xlsx";


interface Budget { id: string; project_id: string; category: string; year_no: number; allocated: number; carry_in: number; carry_out: number; spent: number; }
interface Period { year_no: number; start: string; end: string; current: boolean; closed?: boolean; closed_at?: string | null; closed_reason?: string; }
interface Settlement { year_no: number; start: string | null; end: string | null; closed: boolean; pending: number;
  rows: { category: string; allocated: number; carry_in: number; carry_out: number; spent: number; balance: number }[];
  expenses: { id: string; claim_date: string; category: string; subcategory: string; title: string; amount: number; status: string }[];
  payroll: { month: string; amount: number }[]; pending_payroll?: string[]; }
interface Project { id: string; code: string; name: string; agency: string; category: string; status: string; start: string | null; end: string | null; meta?: Record<string, any>; }
const STD_FB = ["인건비", "학생인건비", "장비비", "재료비", "연구활동비", "연구수당", "간접비"];
const FILTERS = ["진행 중", "예정", "완료", "종료", "전체"];
function autoStatus(start: string | null, end: string | null): string {
  const today = todayKST();
  if (start && today < start) return "예정";
  if (end && today > end) return "완료";
  return "진행 중";
}
// 연구과제 상태는 해당 연도 기간 기준(미입력 시 총 과제기간)
function grantAutoStatus(p: Project): string {
  if (p.status === "종료") return "종료";
  const m = p.meta || {};
  if (!(p.start || p.end) && (m.year_start || m.year_end)) return autoStatus(m.year_start || "", m.year_end || "");   // 총기간 우선
  return autoStatus(p.start, p.end);
}

export default function BudgetPage() {
  const nav = useNavigate();
  const { me } = useAuth();
  const isAdmin = !!me && (["prof", "staff"].includes(me.role) || !!me.delegated_admin);
  const STD = names(useConfig<any[]>("budget_types", STD_FB.map((n) => ({ name: n, subs: [] }))));
  const [budgets, setBudgets] = useState<Budget[]>([]);
  const [projects, setProjects] = useState<Project[]>([]);
  const [sel, setSel] = useState("");
  const [err, setErr] = useState("");
  const [editing, setEditing] = useState(false);
  const [allocated, setAlloc] = useState<Record<string, number>>({});
  const [reason, setReason] = useState("");
  const [filter, setFilter] = useState("진행 중");
  // 협약 연차 — 예산은 과제·비목·연차별. 기본은 지금 연차(연차 구간을 모르면 0 = 연차 미지정)
  const [periods, setPeriods] = useState<Period[]>([]);
  const [yr, setYr] = useState<number | null>(null);
  const canCarry = !!me && ["prof", "staff"].includes(me.role);
  const [settle, setSettle] = useState<Settlement | null>(null);   // 정산 보기(열려 있을 때만)

  async function load() {
    try {
      const bg = (await api.get<Budget[]>("/funds/budgets")).data;
      const pr = (await api.get<Project[]>("/projects/projects?kind=grant")).data.filter((p) => p.category !== "세미나");
      setProjects(pr);
      setBudgets(bg);
      setSel((s) => s || pr.filter((p) => grantAutoStatus(p) === "진행 중")[0]?.id || pr[0]?.id || "");
    } catch (e) { setErr(apiError(e)); }
  }
  useEffect(() => { load(); /* eslint-disable-next-line */ }, []);
  // 과제를 고르면 연차 구간을 받고 지금 연차를 고른다
  useEffect(() => {
    // 과제를 바꾸면 연차를 먼저 비운다 — 이전 과제의 연차로 ensure 가 불려 없는 연차 행이 생기던 문제
    setYr(null); setPeriods([]);
    if (!sel) return;
    api.get<Period[]>(`/funds/budgets/periods?project_id=${sel}`).then((r) => {
      setPeriods(r.data);
      setYr((r.data.find((p) => p.current) || r.data[r.data.length - 1])?.year_no ?? 0);
    }).catch(() => { setPeriods([]); setYr(0); });
  }, [sel]);
  // 고른 연차에 표준 비목이 없으면 0원으로 만든다(관리자)
  useEffect(() => {
    if (!isAdmin || !sel || yr === null) return;
    const cats = new Set(budgets.filter((b) => b.project_id === sel && b.year_no === yr).map((b) => b.category));
    if (STD.some((c) => !cats.has(c)))
      api.post(`/funds/budgets/ensure/${sel}?year_no=${yr}`).then(load).catch(() => { /* */ });
    // eslint-disable-next-line
  }, [sel, yr, budgets.length]);

  const stat = (p: Project) => grantAutoStatus(p);
  const visProjects = projects.filter((p) => filter === "전체" || stat(p) === filter);
  const proj = projects.find((p) => p.id === sel);
  const rowsOf = (pid: string) => budgets.filter((b) => b.project_id === pid);
  // 간접비는 편성액 전액을 집행으로 간주
  const spentOf = (b: { category: string; allocated: number; spent: number }) => (b.category === "간접비" ? b.allocated : b.spent);
  // 위 요약은 과제 전체(모든 연차) — 이월은 연차 사이를 옮길 뿐이라 합계에서는 상쇄된다
  const totOf = (pid: string) => rowsOf(pid).reduce((a, b) => ({ allocated: a.allocated + b.allocated, spent: a.spent + spentOf(b) }), { allocated: 0, spent: 0 });
  const pctOf = (a: number, s: number) => (a ? Math.round((s / a) * 100) : 0);
  // 아래 상세는 고른 연차만
  const EMPTY_B = { id: "", year_no: 0, allocated: 0, carry_in: 0, carry_out: 0, spent: 0 };
  const allocOf = (pid: string, category: string) => rowsOf(pid).find((b) => b.category === category && b.year_no === (yr ?? 0)) || { ...EMPTY_B, category };
  const carryNet = (b: { carry_in: number; carry_out: number }) => (b.carry_in || 0) - (b.carry_out || 0);
  const curPeriod = periods.find((p) => p.year_no === yr);
  const yrClosed = !!curPeriod?.closed;          // 마감한 연차는 편성·이월을 막는다(서버도 409)
  async function reloadPeriods() {
    const r = await api.get<Period[]>(`/funds/budgets/periods?project_id=${sel}`); setPeriods(r.data);
  }
  async function closeYear() {
    if (!await confirmDialog(`${yr}차를 마감할까요?\n마감하면 이 연차의 편성·집행·이월·인건비 확정이 막힙니다(지도교수만 풀 수 있음).\n남은 잔액은 정산 보기에 그대로 표시됩니다.`)) return;
    const why = await promptDialog("마감 메모(선택)", "", { title: `${yr}차 마감` });
    if (why === null) return;
    try { await api.post("/funds/budgets/close", { project_id: sel, year_no: yr, reason: why }); setErr(""); await reloadPeriods(); }
    catch (e) { setErr(apiError(e)); }
  }
  async function reopenYear() {
    const why = await promptDialog(`${yr}차 마감을 풀 사유(필수, 감사로그에 남습니다)`, "", { title: "마감 해제" });
    if (!why?.trim()) return;
    try { await api.post("/funds/budgets/reopen", { project_id: sel, year_no: yr, reason: why }); setErr(""); await reloadPeriods(); }
    catch (e) { setErr(apiError(e)); }
  }
  async function openSettle() {
    try { setSettle((await api.get<Settlement>(`/funds/budgets/settlement?project_id=${sel}&year_no=${yr}`)).data); }
    catch (e) { setErr(apiError(e)); }
  }
  function exportSettle() {
    if (!settle || !proj) return;
    const wb = XLSX.utils.book_new();
    const sum = settle.rows.map((r) => ({ 비목: r.category, 편성: r.allocated, 이월받음: r.carry_in, 이월보냄: r.carry_out, 집행: r.spent, 잔액: r.balance }));
    const t = settle.rows.reduce((a, r) => ({ 편성: a.편성 + r.allocated, 이월받음: a.이월받음 + r.carry_in, 이월보냄: a.이월보냄 + r.carry_out, 집행: a.집행 + r.spent, 잔액: a.잔액 + r.balance }), { 편성: 0, 이월받음: 0, 이월보냄: 0, 집행: 0, 잔액: 0 });
    sum.push({ 비목: "합계", ...t });
    XLSX.utils.book_append_sheet(wb, XLSX.utils.json_to_sheet(sum), "비목별 정산");
    XLSX.utils.book_append_sheet(wb, XLSX.utils.json_to_sheet(settle.expenses.map((e) => ({ 집행일: e.claim_date, 비목: e.category, 세목: e.subcategory, 내용: e.title, 금액: e.amount, 상태: e.status }))), "집행 내역");
    XLSX.utils.book_append_sheet(wb, XLSX.utils.json_to_sheet(settle.payroll.map((p) => ({ 월: p.month, 학생인건비_지급: p.amount }))), "학생인건비");
    XLSX.writeFile(wb, `정산-${proj.code}-${settle.year_no}차.xlsx`);
  }
  const hasNext = periods.some((p) => p.year_no === (yr ?? 0) + 1);
  async function carry(c: string) {
    const b = allocOf(sel, c);
    const left = b.allocated + carryNet(b) - b.spent;
    const v = await promptDialog(`${c} — ${yr}차에서 ${(yr ?? 0) + 1}차로 이월할 금액(원)\n지금 잔액 ${won(left)} · 이미 이월 ${won(b.carry_out)}\n음수를 넣으면 그만큼 이월을 취소합니다.`, left > 0 ? String(left) : "", { title: "다음 연차로 이월" });
    if (v === null) return;
    const amount = Number(v.replace(/[^0-9-]/g, ""));
    if (!amount) return setErr("이월 금액을 입력하세요");
    const why = await promptDialog("이월 사유(필수)", "", { title: "다음 연차로 이월" });
    if (!why?.trim()) return setErr("이월 사유를 입력하세요");
    try { await api.post("/funds/budgets/carryover", { project_id: sel, category: c, from_year: yr, amount, reason: why }); setErr(""); load(); }
    catch (e) { setErr(apiError(e)); }
  }

  const sumRef = useColumnResize("bg-summary");
  const detRef = useColumnResize("bg-detail");
  const sumSort = useTableSort(null, "bg-summary");
  const detSort = useTableSort(null, "bg-detail");

  function startEdit() {
    const m: Record<string, number> = {}; STD.forEach((c) => { m[c] = allocOf(sel, c).allocated; });
    setAlloc(m); setReason(""); setEditing(true); setErr("");
  }
  async function saveEdit() {
    setErr("");
    const changed = STD.filter((c) => allocOf(sel, c).allocated !== allocated[c]);
    if (!changed.length) { setEditing(false); return; }
    if (!reason.trim()) { setErr("편성액 변경 시 사유를 입력하세요"); return; }
    try {
      for (const c of changed) {
        const b = allocOf(sel, c) as Budget;
        await api.patch(`/funds/budgets/${b.id}`, { project_id: sel, category: c, allocated: allocated[c], reason });   // 집행액은 서버가 관리(보내지 않음)
      }
      setEditing(false); load();
    } catch (e) { setErr(apiError(e)); }
  }

  return (
    <div data-testid="page-budget">
      <PageHeader crumb="연구비 › 예산" title="예산" action={!isAdmin ? <span className="muted small" title="예산 편성·수정은 지도교수와 행정 담당이 맡습니다">조회 전용 <span className="badge s-info" style={{ marginLeft: 4 }}>편성은 지도교수·행정</span></span> : undefined} />
      {err && <div className="form-err" data-testid="budget-error">{err}</div>}

      <Card title="과제 예산 현황" extra={
        <Chips testid="bg-filter" value={filter}
          onChange={(t) => { setFilter(t); setEditing(false); const vis = projects.filter((p) => t === "전체" || stat(p) === t); if (!vis.some((p) => p.id === sel)) setSel(vis[0]?.id || ""); }}
          items={FILTERS.map((t) => ({ key: t, count: t === "전체" ? projects.length : projects.filter((p) => stat(p) === t).length }))} />
      } testid="budget-summary">
        <table ref={sumRef} className="tbl fit">
          <thead><tr>
            <th {...sumSort.th("code", "hide-sm")} style={{ width: 116 }}>관리코드{sumSort.mark("code")}</th>
            <th {...sumSort.th("name")}>과제명{sumSort.mark("name")}</th>
            <th {...sumSort.th("status")} style={{ width: 78 }}>상태{sumSort.mark("status")}</th>
            <th {...sumSort.th("alloc", "hide-sm")} style={{ width: 100 }}>총 편성{sumSort.mark("alloc")}</th>
            <th {...sumSort.th("spent", "hide-sm")} style={{ width: 100 }}>총 집행{sumSort.mark("spent")}</th>
            <th {...sumSort.th("left")} style={{ width: 100 }}>잔액{sumSort.mark("left")}</th>
            <th {...sumSort.th("pct", "hide-sm")} style={{ width: 72 }}>집행률{sumSort.mark("pct")}</th>
          </tr></thead>
          <tbody>
            {sumSort.apply(visProjects, {
              code: (p) => p.code, name: (p) => p.name, status: (p) => stat(p),
              alloc: (p) => totOf(p.id).allocated, spent: (p) => totOf(p.id).spent,
              left: (p) => totOf(p.id).allocated - totOf(p.id).spent,
              pct: (p) => pctOf(totOf(p.id).allocated, totOf(p.id).spent),
            }).map((p) => { const t = totOf(p.id); const r = pctOf(t.allocated, t.spent); const st = stat(p); return (
              <tr key={p.id} data-testid={`bg-row-${p.code}`} onClick={() => { setSel(p.id); setEditing(false); }} style={{ cursor: "pointer", background: sel === p.id ? "var(--bsoft)" : undefined }}>
                <td className="hide-sm"><b>{p.code}</b></td><td className="muted" title={p.name}>{p.name}</td>
                <td><span className={statusClass(st)}>{st}</span></td>
                <td className="hide-sm">{won(t.allocated)}</td><td className="hide-sm">{won(t.spent)}</td>
                <td style={{ color: t.allocated - t.spent < 0 ? "var(--bad-text)" : "inherit" }}>{won(t.allocated - t.spent)}</td>
                <td className="hide-sm">{r}%</td>
              </tr>
            ); })}
            {!visProjects.length && (
              <tr><td colSpan={7} className="muted" style={{ textAlign: "center", padding: 20 }}>
                {projects.length === 0
                  ? <>예산은 연구과제에 딸린 정보입니다. <a className="lnk" style={{ cursor: "pointer" }} data-testid="budget-goto-grants" onClick={() => nav("/grants")}>연구과제</a>를 먼저 등록하면 비목별로 편성할 수 있습니다.</>
                  : <>{filter} 상태인 과제가 없습니다 — 위 필터를 <b>전체</b>로 바꿔보세요.</>}
              </td></tr>
            )}
          </tbody>
        </table>
      </Card>

      {proj && (
        <Card testid="budget-detail" title={<>{proj.code} <span className="muted small">{proj.name}</span></>} extra={
          isAdmin && (editing
            ? <span style={{ display: "flex", gap: 6 }}><button className="btn primary sm" data-testid="bg-save" onClick={saveEdit}>저장</button><button className="btn ghost sm" onClick={() => setEditing(false)}>취소</button></span>
            : <span style={{ display: "flex", gap: 6 }}>
                {!!periods.length && <button className="btn ghost sm" data-testid="bg-settle" onClick={openSettle}>정산 보기</button>}
                {canCarry && !!periods.length && !yrClosed && <button className="btn ghost sm" data-testid="bg-close-year" onClick={closeYear}>{yr}차 마감</button>}
                {me?.role === "prof" && yrClosed && <button className="btn ghost sm" data-testid="bg-reopen-year" onClick={reopenYear}>마감 해제</button>}
                {!yrClosed && <button className="btn primary sm" data-testid="bg-edit" onClick={startEdit}>예산 편성</button>}
              </span>)
        }>
          {periods.length > 0 && (
            <div className="bd" style={{ paddingBottom: 0 }}>
              <Chips testid="bg-years" value={String(yr ?? 0)} onChange={(k) => { setYr(Number(k)); setEditing(false); }}
                items={periods.map((p) => ({ key: String(p.year_no), label: `${p.year_no}차${p.current ? " · 지금" : ""}${p.closed ? " 🔒" : ""}` }))} />
              {curPeriod && <div className="muted small" style={{ marginTop: 6 }} data-testid="bg-year-range">{yr}차년도 {curPeriod.start} ~ {curPeriod.end}
                {yrClosed && <span className="badge s-wait" data-testid="bg-year-closed" style={{ marginLeft: 6 }}>마감{curPeriod.closed_reason ? ` · ${curPeriod.closed_reason}` : ""}</span>}</div>}
            </div>
          )}
          {!periods.length && <div className="bd muted small" style={{ paddingBottom: 0 }}>과제 기간이 없어 연차를 나누지 못했습니다 — 연구과제에 총 과제기간·해당 연도 기간을 넣으면 연차별로 나뉩니다.</div>}
          <table ref={detRef} className="tbl" data-testid="bg-detail-table">
            <thead><tr>
              <th {...detSort.th("cat")}>비목{detSort.mark("cat")}</th>
              <th {...detSort.th("alloc")} style={{ width: 180 }}>편성{detSort.mark("alloc")}</th>
              <th {...detSort.th("carry", "hide-sm")} title="전 연차에서 받은 이월 − 다음 연차로 보낸 이월">이월{detSort.mark("carry")}</th>
              <th {...detSort.th("spent")}>집행{detSort.mark("spent")}</th>
              <th {...detSort.th("left")}>잔액{detSort.mark("left")}</th>
              <th {...detSort.th("pct")} style={{ width: 120 }}>집행률{detSort.mark("pct")}</th>
            </tr></thead>
            <tbody>
              {detSort.apply([...STD], {
                cat: (c) => c,
                alloc: (c) => (editing ? (allocated[c] || 0) : allocOf(sel, c).allocated),
                carry: (c) => carryNet(allocOf(sel, c)),
                spent: (c) => (c === "간접비" ? (editing ? (allocated[c] || 0) : allocOf(sel, c).allocated) : allocOf(sel, c).spent),
                left: (c) => { const b = allocOf(sel, c); const a = (editing ? (allocated[c] || 0) : b.allocated) + carryNet(b); return a - (c === "간접비" ? a : b.spent); },
                pct: (c) => { const b = allocOf(sel, c); const a = (editing ? (allocated[c] || 0) : b.allocated) + carryNet(b); return pctOf(a, c === "간접비" ? a : b.spent); },
              }).map((c) => {
                // 쓸 수 있는 돈 = 편성 + 이월(받음 − 보냄)
                const b = allocOf(sel, c); const a0 = editing ? (allocated[c] || 0) : b.allocated; const a = a0 + carryNet(b);
                const sp = c === "간접비" ? a : b.spent; const r = pctOf(a, sp);
                return (
                  <tr key={c}>
                    <td><b>{c}</b>{c === "간접비" && <span className="muted small"> (집행 간주)</span>}</td>
                    <td>{editing
                      ? <><input data-testid={`bg-allocated-${c}`} inputMode="numeric" value={allocated[c] ? allocated[c].toLocaleString() : ""} onChange={(e) => setAlloc({ ...allocated, [c]: Number(e.target.value.replace(/[^0-9]/g, "")) })} placeholder="0" style={{ margin: 0, width: 150 }} />
                          {!!allocated[c] && <div className="muted small" data-testid={`bg-ko-${c}`}>{wonKo(allocated[c])}</div>}</>
                      : won(a0)}</td>
                    <td className="hide-sm small" data-testid={`bg-carry-${c}`}>
                      {b.carry_in ? <div title="전 연차에서 받음">+{won(b.carry_in)}</div> : null}
                      {b.carry_out ? <div className="muted" title="다음 연차로 보냄">−{won(b.carry_out)}</div> : null}
                      {!b.carry_in && !b.carry_out && <span className="muted">—</span>}
                    </td>
                    <td>{won(sp)}</td>
                    <td style={{ color: a - sp < 0 ? "var(--bad-text)" : "inherit" }}>{won(a - sp)}
                      {canCarry && !editing && hasNext && !yrClosed && !periods.find((p) => p.year_no === (yr ?? 0) + 1)?.closed && c !== "간접비" && (a - sp > 0 || b.carry_out > 0) &&
                        <button className="btn ghost sm" data-testid={`bg-carry-btn-${c}`} style={{ marginLeft: 6 }} onClick={() => carry(c)}>이월</button>}</td>
                    <td><div className="bar" style={{ width: 70, display: "inline-block", verticalAlign: "middle" }}><i style={{ width: `${Math.min(r, 100)}%`, background: r > 90 ? "var(--bad)" : "var(--brand)" }} /></div> {r}%</td>
                  </tr>
                );
              })}
              {(() => {
                const ta0 = STD.reduce((a, c) => a + (editing ? (allocated[c] || 0) : allocOf(sel, c).allocated), 0);   // 편성 합계
                const tc = STD.reduce((a, c) => a + carryNet(allocOf(sel, c)), 0);                                      // 이월 합계
                const ta = ta0 + tc;
                const ts = STD.reduce((a, c) => a + (c === "간접비" ? (editing ? (allocated[c] || 0) : allocOf(sel, c).allocated) : allocOf(sel, c).spent), 0);
                // 비목 편성 합계 vs 과제의 해당 연도 연구비 — 편성 화면에서 즉시 대조.
                // 과제의 '해당 연도 연구비'는 값이 하나라 지금 연차일 때만 대조한다(지난 연차는 늘 불일치로 보였다)
                const yearBudget = (!periods.length || curPeriod?.current) ? (Number(String(proj?.meta?.budget_year ?? "").replace(/[^0-9]/g, "")) || 0) : 0;
                const gap = yearBudget ? ta0 - yearBudget : 0;   // 해당 연도 연구비와는 편성 합계(이월 제외)로 대조
                return (<>
                  <tr style={{ fontWeight: 700, background: "var(--soft)" }}><td>합계</td><td>{won(ta0)}{!!ta0 && <div className="muted small" style={{ fontWeight: 400 }}>{wonKo(ta0)}</div>}</td><td className="hide-sm">{tc ? (tc > 0 ? "+" : "−") + won(Math.abs(tc)) : "—"}</td><td>{won(ts)}</td><td>{won(ta - ts)}</td><td>{pctOf(ta, ts)}%</td></tr>
                  {!!yearBudget && (
                    <tr data-testid="bg-year-check">
                      <td className="muted small">{curPeriod?.current ? "해당 연도 연구비" : "해당 연도 연구비(지금 연차 기준)"}</td>
                      <td className="muted small">{won(yearBudget)}</td>
                      <td colSpan={4} className="small">
                        {gap === 0
                          ? <span className="badge s-ok">편성 합계와 일치</span>
                          : <span className={"badge " + (gap > 0 ? "s-bad" : "s-wait")}>
                              {gap > 0 ? `연구비보다 ${won(gap)} 초과 편성` : `${won(-gap)} 남음 — 아직 편성되지 않았습니다`}
                            </span>}
                      </td>
                    </tr>
                  )}
                </>);
              })()}
            </tbody>
          </table>
          {settle && (
            <div className="modal-ovl" onClick={(e) => { if (e.target === e.currentTarget) setSettle(null); }}>
              <div className="modal" style={{ maxWidth: 820, width: "100%" }} data-testid="bg-settle-modal">
                <div className="modal-h"><b>{proj.code} · {settle.year_no}차 정산</b> <span className="muted small">{settle.start} ~ {settle.end}</span>
                  {settle.closed ? <span className="badge s-wait" style={{ marginLeft: 6 }}>마감</span> : <span className="badge s-info" style={{ marginLeft: 6 }}>진행 중</span>}</div>
                <div className="modal-b" style={{ maxHeight: "70vh", overflow: "auto" }}>
                  {!!settle.pending && <div className="form-err">결재 중(작성중·상신) 집행 {settle.pending}건 — 끝내야 마감할 수 있습니다</div>}
                  {!!settle.pending_payroll?.length && <div className="io" data-testid="bg-settle-payroll-pending">지급확정하지 않은 학생인건비가 남은 달: {settle.pending_payroll.join(", ")}</div>}
                  <div style={{ overflowX: "auto" }}>
                    <table className="tbl" data-testid="bg-settle-table">
                      <thead><tr><th>비목</th><th>편성</th><th>이월받음</th><th>이월보냄</th><th>집행</th><th>잔액</th></tr></thead>
                      <tbody>
                        {settle.rows.map((r) => <tr key={r.category}><td><b>{r.category}</b></td><td>{won(r.allocated)}</td><td>{r.carry_in ? won(r.carry_in) : "—"}</td><td>{r.carry_out ? won(r.carry_out) : "—"}</td><td>{won(r.spent)}</td><td style={{ color: r.balance < 0 ? "var(--bad-text)" : "inherit" }}>{won(r.balance)}</td></tr>)}
                        {(() => { const t = settle.rows.reduce((a, r) => [a[0] + r.allocated, a[1] + r.carry_in, a[2] + r.carry_out, a[3] + r.spent, a[4] + r.balance], [0, 0, 0, 0, 0]);
                          return <tr style={{ fontWeight: 700, background: "var(--soft)" }}><td>합계</td>{t.map((v, i) => <td key={i} data-testid={i === 4 ? "bg-settle-left" : undefined}>{won(v)}</td>)}</tr>; })()}
                      </tbody>
                    </table>
                  </div>
                  <div className="small" style={{ fontWeight: 700, margin: "12px 0 4px" }}>집행 내역 ({settle.expenses.length}건)</div>
                  <div style={{ overflowX: "auto" }}>
                    <table className="tbl"><thead><tr><th>집행일</th><th>비목</th><th>내용</th><th>금액</th><th>상태</th></tr></thead>
                      <tbody>{settle.expenses.map((e) => <tr key={e.id}><td>{e.claim_date || "—"}</td><td>{e.category}{e.subcategory ? ` · ${e.subcategory}` : ""}</td><td>{e.title}</td><td>{won(e.amount)}</td><td><span className={statusClass(e.status)}>{e.status}</span></td></tr>)}
                        {!settle.expenses.length && <tr><td colSpan={5} className="muted" style={{ textAlign: "center" }}>집행 없음</td></tr>}</tbody></table>
                  </div>
                  {!!settle.payroll.length && <>
                    <div className="small" style={{ fontWeight: 700, margin: "12px 0 4px" }}>학생인건비 지급(월별)</div>
                    <div className="small">{settle.payroll.map((p) => `${p.month} ${won(p.amount)}`).join(" · ")}</div>
                  </>}
                </div>
                <div className="modal-f">
                  <button className="btn primary" data-testid="bg-settle-export" onClick={exportSettle}>엑셀로 내보내기</button>
                  <button className="btn ghost" onClick={() => setSettle(null)}>닫기</button>
                </div>
              </div>
            </div>
          )}
          {editing && (
            <div className="bd" style={{ display: "flex", gap: 8, alignItems: "center" }}>
              <label style={{ margin: 0 }}>변경 사유<Req/></label>
              <input data-testid="bg-reason" value={reason} onChange={(e) => setReason(e.target.value)} placeholder={`예: ${yr || 1}차년도 예산 편성`} style={{ margin: 0, flex: 1 }} />
            </div>
          )}
        </Card>
      )}
    </div>
  );
}
