import { useEffect, useRef, useState, useId, cloneElement, isValidElement, Children } from "react";
import { printPage } from "../ui/print";
import { useDirectory } from "../api/directory";
import { useAutoPageSize, Pager } from "../ui/pageTable";
import { richHtml } from "../ui/richHtml";
import { todayKST } from "../lib/date";
import { useSearchParams } from "react-router-dom";
import { api, apiError } from "../api/client";
import { confirmDialog, alertDialog, promptDialog } from "../ui/dialog";
import { useAuth } from "../auth/AuthContext";
import { PageHeader, Card, Chips, statusClass, Req, formSnapshot, confirmDiscard, wonKo, ATTACH_ACCEPT } from "../ui/kit";
import { Gauge, HBars } from "../ui/Charts";
import { useConfig, names } from "../api/config";
import { FIXED_KINDS, seriesOf } from "../lib/pubClass";
import HtmlEditor from "../ui/HtmlEditorLazy";
import { useColumnResize, useTableSort } from "../ui/tableTools";
import { Milestones } from "../components/Milestones";
import { safeFileUrl, safeLink } from "../lib/safeUrl";

interface TFile { name: string; url: string; }

interface Project {
  id: string; kind: string; code: string; name: string; category: string; status: string;
  agency: string; program: string; agreement_no: string; goals: Record<string, number>;
  start: string | null; end: string | null; desc: string; lead_id: string; pm_id: string;
  members: string[]; meta: Record<string, any>;
}
interface Task { id: string; title: string; by_id?: string; assignee_id: string; status: string; start: string | null; due: string | null; done_date?: string | null; body: string; link?: string; files?: TFile[]; }
interface Pub { id?: string; title?: string; kind: string; project_id: string; scope: string; index_type: string; index_grade: string; funding: string;
  status?: string; confirmed?: boolean; funding_ids?: string[]; meta?: Record<string, any>; }
// 과제 성과 집계 조건 — 확인된 게재(확정·완료) 실적만, 사사 과제 id(없으면 예전 방식: project_id·과제 코드)
function pubFundsProject(u: Pub, p: Project): boolean {
  if (u.confirmed === false) return false;                                   // 학생이 올리고 아직 확인 전
  if (u.status && !["게재확정", "게재완료"].includes(u.status)) return false;   // 투고·심사 중은 성과가 아니다
  if (u.funding_ids?.length) return u.funding_ids.includes(p.id);           // 관리코드를 바꿔도 연결 유지
  if (u.project_id === p.id) return true;
  if (!p.code) return false;
  return (u.funding || "").split(/[,;]/).map((s) => s.trim()).includes(p.code);
}
// 다중 사사 1/n 지분 카운트
function pubShare(u: Pub): number {
  const n = u.funding_ids?.length || (u.funding || "").split(/[,;]/).map((s) => s.trim()).filter(Boolean).length;
  return n > 1 ? 1 / n : 1;
}

const ACT_CATS_FB = ["과제", "연구", "세미나", "인프라", "기타"];
// 상태는 기간으로 자동 정의 — 시작 전: 예정 / 기간 중: 진행 중 / 종료 후: 완료
function autoStatus(start: string, end: string): string {
  const today = todayKST();
  if (start && today < start) return "예정";
  if (end && today > end) return "완료";
  return "진행 중";
}
// 연구과제 상태는 해당 연도 기간으로 산정(미입력 시 총 과제기간 폴백)
function grantAutoStatus(yearStart: string, yearEnd: string, start: string, end: string): string {
  // 총 과제기간 기준 — 연차는 총기간으로 자동으로 나뉘므로 해당 연도 기간이 끝나도 과제는 진행 중이다
  if (!(start || end) && (yearStart || yearEnd)) return autoStatus(yearStart, yearEnd);
  return autoStatus(start, end);
}
// 구성원 선택 기준 기간 — 연구과제는 해당 연도 기간(폴백 총기간), 프로젝트는 총기간
function formPeriod(form: any, isGrant: boolean): [string, string] {
  if (isGrant && (form.year_start || form.year_end)) return [form.year_start, form.year_end];
  return [form.start, form.end];
}
// 구성원 선택: 기간과 재직기간이 겹치는 사람만(기간 미정이면 활성 구성원만)
function memberInProjectPeriod(u: any, start: string, end: string): boolean {
  if (!start && !end) return u.active !== false;
  const jd = u.join_date || "", xd = u.exit_date || "";
  if (end && jd && jd > end) return false;
  if (start && xd && xd < start) return false;
  return true;
}
const STC: Record<string, string> = { "예정": "#9aa3ad", "진행 중": "#3f5d7d", "완료": "#2e9e6b" };
const won = (x: any) => { const n = Number(String(x ?? "").replace(/[^0-9.]/g, "")); return n ? n.toLocaleString() : ""; };
const fmtWon = (v: string) => { const n = String(v).replace(/[^0-9]/g, ""); return n ? Number(n).toLocaleString() : ""; };


// 모듈 레벨 정의 — 컴포넌트 내부면 매 렌더 새 타입으로 input 포커스 풀림
// 라벨과 입력을 실제로 연결한다 — 라벨 클릭으로 포커스가 가고, 보조기술이 필드명을 읽는다.
// 입력 옆에 설명·환산값을 같이 두는 칸이 있어, 자식이 여럿이어도 첫 폼 컨트롤을 찾아 연결한다.
const FORM_TAGS = ["input", "select", "textarea"];
const Field = ({ label, children, full, style }: any) => {
  const id = useId();
  const kids = Children.toArray(children);
  const idx = kids.findIndex((c) => isValidElement(c) && FORM_TAGS.includes(c.type as any) && !(c.props as any).id);
  const linked = idx < 0 ? children : kids.map((c, i) => (i === idx ? cloneElement(c as any, { id, key: i }) : c));
  return (
    <div style={{ ...(full ? { gridColumn: "1 / -1" } : {}), ...style }}>
      <label htmlFor={idx < 0 ? undefined : id}>{label}</label>
      {linked}
    </div>
  );
};
const KV = ({ k, v }: { k: string; v: any }) => <><div className="muted small" style={{ marginTop: 8 }}>{k}</div><div>{v || "—"}</div></>;

export default function Projects({ kind = "grant" }: { kind?: "grant" | "activity" }) {
  const uid = useId();   // 라벨-입력 연결용 고유 접두사
  const isGrant = kind === "grant";
  const LABEL = isGrant ? "연구과제" : "프로젝트";
  const { me } = useAuth();
  // 권한 — 생성: 연구과제=교수·위임/활동=구성원 · 수정삭제: 교수·위임 또는 책임자·담당자(공통)
  const canManageProject = !!me && (["prof", "staff"].includes(me.role) || !!me.delegated_admin);   // 행정도 협약·참여연구원 관리
  const canCreate = !!me && (isGrant ? canManageProject : me.role !== "admin");
  const canManageWork = !!me && (["prof", "staff"].includes(me.role) || !!me.delegated_admin);
  const [items, setItems] = useState<Project[]>([]);
  const [pubs, setPubs] = useState<Pub[]>([]);
  const [users, setUsers] = useState<any[]>([]);
  const [open, setOpen] = useState<Project | null>(null);
  const [tasks, setTasks] = useState<Task[]>([]);
  const [dragId, setDragId] = useState<string | null>(null);
  const [overCol, setOverCol] = useState<string | null>(null);
  const [taskOpen, setTaskOpen] = useState<Task | null>(null);
  const [err, setErr] = useState("");
  const [adding, setAdding] = useState(false);
  const [snap, setSnap] = useState("");   // 폼 초기 상태 — 작성 중 이탈 경고 판정용
  const [taskSnap, setTaskSnap] = useState("");   // 업무 모달 초기 상태
  const [editId, setEditId] = useState("");
  const [taskForm, setTaskForm] = useState<any | null>(null);
  const [allInfo, setAllInfo] = useState(false);
  const [filter, setFilter] = useState("진행 중");
  const [q, setQ] = useState("");
  const [taskBody, setTaskBody] = useState("");
  const kanbanRef = useRef<HTMLDivElement>(null);
  const [kbMax, setKbMax] = useState(420);
  const AGENCIES = names(useConfig("agencies", ["NRF", "IITP", "KEIT", "KIAT", "지자체", "교내", "기타"]));
  const ACT_CATS = useConfig<string[]>("project_types", ACT_CATS_FB);
  const PUB_KINDS = names(useConfig("pub_types", FIXED_KINDS));   // 목표 지표 = 실적 종류(실적 분류와 동일)

  const emptyForm = {
    code: "", name: "", category: isGrant ? "과제" : "연구", status: "진행 중", agency: "NRF", program: "",
    start: "", end: "", pm_id: "",
    year_start: "", year_end: "", host_org: "", host_pi: "", partner_orgs: "", partner_pis: "",
    budget_total: "", budget_year: "", ack_ko: "", ack_en: "", link: "", extra: "", desc: "", payroll_pool: "",
    goals: {} as Record<string, number>, members: [] as string[],
  };
  const [form, setForm] = useState(emptyForm);

  const profUser = users.find((u) => u.role === "prof");
  const uname = useDirectory("미지정");

  const [loaded, setLoaded] = useState(false);   // 첫 조회 완료 여부 — "없음"과 "불러오는 중"을 구분
  async function load() {
    try {
      setItems((await api.get<Project[]>(`/projects/projects?kind=${kind}`)).data);
      setPubs((await api.get<Pub[]>("/projects/publications")).data);
      api.get<any[]>("/members/users").then((r) => setUsers(r.data)).catch(() => {});
    } catch (e) { setErr(apiError(e)); } finally { setLoaded(true); }
  }
  useEffect(() => { load(); /* eslint-disable-next-line */ }, [kind]);

  // 칸반 높이를 창 하단까지 맞춤 — 안쪽 컬럼 스크롤만 남기고 페이지 스크롤은 없앰
  useEffect(() => {
    let r1 = 0, r2 = 0;
    function fit() {
      if (!kanbanRef.current) return;
      const top = kanbanRef.current.getBoundingClientRect().top;
      setKbMax(Math.max(140, Math.round(window.innerHeight - top - 108)));
      const scroller = kanbanRef.current.closest(".content") as HTMLElement | null;
      r1 = requestAnimationFrame(() => {
        r2 = requestAnimationFrame(() => {
          if (!scroller) return;
          const overflow = scroller.scrollHeight - scroller.clientHeight;
          if (overflow > 1) setKbMax((h) => Math.max(140, h - overflow - 2));
        });
      });
    }
    fit();
    const t = setTimeout(fit, 200);
    window.addEventListener("resize", fit);
    return () => { cancelAnimationFrame(r1); cancelAnimationFrame(r2); clearTimeout(t); window.removeEventListener("resize", fit); };
  }, [open, tasks]);

  const [sp, setSp] = useSearchParams();
  // 상세 화면을 URL(?open=<id>)에 반영한다.
  // 이렇게 해야 새로고침해도 보던 화면이 유지되고, 뒤로가기가 목록으로 돌아가며, 링크 공유도 된다.
  useEffect(() => {
    const oid = sp.get("open");
    if (oid) {
      if (open?.id === oid || !items.length) return;
      const p = items.find((x) => x.id === oid);
      if (p) openDetail(p);
    } else if (open) {
      setOpen(null);                       // 뒤로가기 등으로 ?open= 이 사라지면 목록으로
    }
  }, [sp, items]);

  async function openDetail(p: Project) {
    setOpen(p); setAllInfo(false);
    if (sp.get("open") !== p.id) setSp({ open: p.id });
    try {
      setTasks((await api.get<Task[]>(`/projects/projects/${p.id}/tasks`)).data);
    } catch (e) { setErr(apiError(e)); }
  }
  // 목록으로 — URL 에서 ?open= 을 지우면 위 effect 가 상세를 닫는다
  function backToList() { setSp({}); }

  function fillForm(p: Project) {
    const mm = p.meta || {};
    const f = {
      code: p.code, name: p.name, category: p.category, status: p.status || "진행 중", agency: p.agency || "NRF", program: p.program || "",
      start: p.start || "", end: p.end || "", pm_id: p.pm_id || "",
      year_start: mm.year_start || "", year_end: mm.year_end || "", host_org: mm.host_org || "", host_pi: mm.host_pi || "",
      partner_orgs: mm.partner_orgs || "", partner_pis: mm.partner_pis || "",
      budget_total: fmtWon(mm.budget_total || ""), budget_year: fmtWon(mm.budget_year || ""),
      ack_ko: mm.ack_ko || "", ack_en: mm.ack_en || "", payroll_pool: mm.payroll_pool || "", link: mm.link || "", extra: mm.extra || "", desc: p.desc || "",
      goals: p.goals || {}, members: p.members || [],
    };
    setForm(f);
    return f;
  }
  function startEdit(p: Project) { const f = fillForm(p); setEditId(p.id); setSp({}); setOpen(null); setAdding(true); setSnap(formSnapshot(f)); }
  function openNew() { setEditId(""); setForm(emptyForm); setAdding(true); setSnap(formSnapshot(emptyForm)); }
  function closeForm() { setAdding(false); setEditId(""); setForm(emptyForm); setSnap(""); }
  // 상단 토글 — 작성 중이면 확인 후 닫는다
  async function toggleForm() {
    if (!adding) return openNew();
    if (!(await confirmDiscard(formSnapshot(form) !== snap))) return;
    closeForm();
  }
  function toggleMember(uid: string) { setForm((f) => ({ ...f, members: f.members.includes(uid) ? f.members.filter((x) => x !== uid) : [...f.members, uid] })); }

  // 검증 실패 시 메시지만 띄우면 긴 폼에서 어느 칸인지 찾아야 한다 — 해당 입력으로 포커스를 옮긴다.
  function fail(msg: string, testid: string) {
    setErr(msg);
    requestAnimationFrame(() => {
      const el = document.querySelector<HTMLElement>(`[data-testid="${testid}"]`);
      if (!el) return;
      el.scrollIntoView({ block: "center", behavior: "smooth" });
      el.focus();
    });
  }
  async function save(e: React.FormEvent) {
    e.preventDefault(); setErr("");
    if (isGrant) {
      if (!form.name.trim()) return fail("과제명을 입력하세요", "p-name");
      if (!form.agency.trim()) return fail("전담기관을 입력하세요", "p-agency");
      if (!form.program.trim()) return fail("사업명을 입력하세요", "p-program");
      if (!form.year_start) return fail("해당 연도 기간(시작)을 입력하세요", "p-year-start");
      if (!form.year_end) return fail("해당 연도 기간(종료)을 입력하세요", "p-year-end");
      if (!form.host_org.trim()) return fail("주관기관을 입력하세요", "p-host-org");
      if (!form.host_pi.trim()) return fail("주관기관 연구책임자를 입력하세요", "p-host-pi");
    } else {
      if (!form.name.trim()) return fail("프로젝트명을 입력하세요", "p-name");
      if (!form.pm_id) return fail("담당자를 선택하세요", "p-pm");
      if (!form.start) return fail("시작일을 입력하세요", "p-start");
      if (!form.end) return fail("종료일을 입력하세요", "p-end");
    }
    const piId = profUser?.id || "";
    const payload = isGrant ? {
      kind: "grant", code: form.code, name: form.name, category: "과제", status: grantAutoStatus(form.year_start, form.year_end, form.start, form.end),
      agency: form.agency, program: form.program,
      start: form.start || null, end: form.end || null,
      lead_id: piId, pm_id: form.pm_id, members: form.members,
      goals: Object.fromEntries(Object.entries(form.goals).filter(([, v]) => Number(v) > 0)),
      meta: {
        year_start: form.year_start, year_end: form.year_end,
        host_org: form.host_org, host_pi: form.host_pi,
        partner_orgs: form.partner_orgs, partner_pis: form.partner_pis,
        budget_total: form.budget_total, budget_year: form.budget_year,
        ack_ko: form.ack_ko, ack_en: form.ack_en, payroll_pool: form.payroll_pool,
      },
    } : {
      kind: "activity", code: form.code, name: form.name, category: form.category, status: autoStatus(form.start, form.end),
      start: form.start || null, end: form.end || null,
      lead_id: piId, pm_id: form.pm_id, members: form.members, desc: form.desc,
      meta: { link: form.link, extra: form.extra },
    };
    try {
      if (editId) await api.patch(`/projects/projects/${editId}`, payload);
      else {
        const r = await api.post<Project>("/projects/projects", payload);
        if (isGrant && r.data?.id) { try { await api.post(`/funds/budgets/ensure/${r.data.id}`); } catch { /* 예산 자동생성 실패 무시 */ } }
      }
      setAdding(false); setEditId(""); setForm(emptyForm); load();
    } catch (e) { setErr(apiError(e)); }
  }
  // 연구과제 종료 — 읽기 전용 + 모든 연차 예산 마감(서버). 다시 열기는 지도교수만
  async function closeGrant() {
    if (!open) return;
    // 결재 중 집행·미확정 인건비가 남아 있으면 먼저 보여 준다(종료하면 모든 연차가 마감돼 처리하지 못한다)
    let warn = "";
    try {
      const ps = (await api.get<any[]>(`/funds/budgets/periods?project_id=${open.id}`)).data;
      const sts = await Promise.all(ps.filter((p) => !p.closed).map((p) => api.get<any>(`/funds/budgets/settlement?project_id=${open.id}&year_no=${p.year_no}`).then((r) => r.data)));
      const pend = sts.reduce((a, s) => a + (s.pending || 0), 0);
      const months = sts.flatMap((s) => s.pending_payroll || []);
      if (pend) warn += `\n\n⚠ 결재 중(작성중·상신) 집행 ${pend}건 — 종료 뒤에는 승인돼도 집행에 반영되지 않습니다`;
      if (months.length) warn += `\n⚠ 지급확정하지 않은 학생인건비: ${months.join(", ")}`;
    } catch { /* 연구비 권한이 없으면 건너뛴다 */ }
    if (!await confirmDialog(`'${open.name}' 과제를 종료할까요?`, { detail: `읽기 전용이 되고 모든 연차 예산이 마감됩니다. 지도교수만 다시 열 수 있습니다.${warn}`, danger: true, ok: "과제 종료" })) return;
    try { const r = await api.post<Project>(`/projects/projects/${open.id}/close`); setOpen(r.data); load(); setErr(""); }
    catch (e) { setErr(apiError(e)); }
  }
  async function reopenGrant() {
    if (!open) return;
    if (!await confirmDialog(`'${open.name}' 과제를 다시 열까요?`, { detail: "마감된 연차 예산은 예산 화면에서 따로 풉니다.", ok: "다시 열기" })) return;
    try { const r = await api.post<Project>(`/projects/projects/${open.id}/reopen`); setOpen(r.data); load(); setErr(""); }
    catch (e) { setErr(apiError(e)); }
  }
  // 프로젝트(논문·활동) 상태를 날짜와 상관없이 정한다 — 일찍 끝낸 프로젝트 완료, 투고가 늦어진 프로젝트 계속 진행
  async function setManualStatus(st: "" | "완료" | "진행 중") {
    if (!open) return;
    try {
      const r = await api.patch<Project>(`/projects/projects/${open.id}`, { ...open, meta: { ...(open.meta || {}), manual_status: st } });
      setOpen(r.data); load();
    } catch (e) { setErr(apiError(e)); }
  }
  async function delDetail() {
    if (!open) return;
    if (open.code && open.code.trim()) {                 // 관리코드 있으면 코드 입력 확인(실수 방지)
      const typed = await promptDialog(`삭제하려면 관리코드 "${open.code}"를 입력하세요.`);
      if (typed === null) return;
      if (typed.trim() !== open.code) { await alertDialog("관리코드가 일치하지 않아 삭제가 취소되었습니다."); return; }
    } else if (!await confirmDialog(`이 ${LABEL}을(를) 삭제할까요?`, { danger: true, ok: "삭제" })) {   // 코드 없으면 일반 확인
      return;
    }
    try { await api.delete(`/projects/projects/${open.id}`); setSp({}); setOpen(null); load(); } catch (e) { setErr(apiError(e)); }
  }
  async function reloadTasks() { if (open) try { setTasks((await api.get<Task[]>(`/projects/projects/${open.id}/tasks`)).data); } catch { /* */ } }
  function newTask() {
    const f = { title: "", assignee_id: "", status: "예정", start: "", due: "", done_date: "", link: "", files: [] };
    setTaskOpen(null); setTaskForm(f); setTaskBody(""); setTaskSnap(formSnapshot({ f, body: "" }));
  }
  // 모달을 닫을 때(✕ · 배경 클릭 · Esc) 작성 중인 내용이 있으면 확인을 받는다
  async function closeTaskForm() {
    if (!(await confirmDiscard(formSnapshot({ f: taskForm, body: taskBody }) !== taskSnap))) return;
    setTaskForm(null); setTaskSnap("");
  }
  function editTask(t: Task) {
    const f = { id: t.id, title: t.title, assignee_id: t.assignee_id || "", status: t.status, start: t.start || "", due: t.due || "", done_date: t.done_date || "", link: t.link || "", files: t.files || [] };
    setTaskOpen(null); setTaskForm(f); setTaskBody(t.body || ""); setTaskSnap(formSnapshot({ f, body: t.body || "" }));
  }
  async function uploadTaskFiles(e: React.ChangeEvent<HTMLInputElement>) {
    const fl = e.target.files; if (!fl || !fl.length) return;
    const fd = new FormData(); Array.from(fl).forEach((f) => fd.append("files", f));
    try {
      const r = await api.post<TFile[]>("/projects/uploads", fd, { headers: { "Content-Type": "multipart/form-data" } });
      setTaskForm((tf: any) => ({ ...tf, files: [...(tf.files || []), ...r.data] }));
    } catch (err) { setErr(apiError(err)); }
    e.target.value = "";
  }
  async function saveTask(e: React.FormEvent) {
    e.preventDefault(); if (!open || !taskForm) return;
    if (!taskForm.title.trim()) return alertDialog("업무 제목을 입력하세요");
    if (!taskForm.start) return alertDialog("시작일을 입력하세요");
    if (!taskForm.due) return alertDialog("마감일을 입력하세요");
    if (!taskBody.replace(/<[^>]*>/g, "").replace(/&nbsp;/g, "").trim()) return alertDialog("내용을 입력하세요");
    // 실제 마감일: 입력값 우선, 미입력+완료면 오늘 자동
    const done_date = (taskForm.done_date || (taskForm.status === "완료" ? todayKST() : "")) || null;
    const payload = { title: taskForm.title, assignee_id: taskForm.assignee_id, status: taskForm.status, start: taskForm.start || null, due: taskForm.due || null, done_date, body: taskBody, link: taskForm.link, files: taskForm.files || [] };
    try {
      if (taskForm.id) await api.patch(`/projects/tasks/${taskForm.id}`, payload);
      else await api.post(`/projects/projects/${open.id}/tasks`, payload);
      setTaskForm(null); reloadTasks();
    } catch (e) { setErr(apiError(e)); }
  }
  async function delTask(t: Task) {
    if (!await confirmDialog("이 업무를 삭제할까요?", { danger: true, ok: "삭제" })) return;
    try { await api.delete(`/projects/tasks/${t.id}`); setTaskOpen(null); reloadTasks(); } catch (e) { setErr(apiError(e)); }
  }
  async function moveTask(t: Task, status: string) {
    if (!t || t.status === status) return;
    // 낙관적 업데이트 후 서버 반영 — 완료 이동 시 실제 마감일 자동 기록
    const done_date = status === "완료" ? (t.done_date || todayKST()) : (t.done_date || null);
    setTasks((ts) => ts.map((x) => (x.id === t.id ? { ...x, status, done_date } : x)));
    try {
      await api.patch(`/projects/tasks/${t.id}`, { title: t.title, assignee_id: t.assignee_id, status, start: t.start || null, due: t.due || null, done_date, body: t.body || "", link: t.link || "", files: t.files || [] });
      reloadTasks();
    } catch (e) { setErr(apiError(e)); reloadTasks(); }
  }

  function goalBars(p: Project) {
    const g = p.goals || {};
    const counts: Record<string, number> = {};
    pubs.filter((u) => pubFundsProject(u, p)).forEach((u) => { const mk = seriesOf(u); counts[mk] = (counts[mk] || 0) + pubShare(u); });
    // 목표 미설정 지표도 실적 있으면 목표 0으로 표시(목표+실적 지표 합집합)
    const keys = Array.from(new Set([...Object.keys(g), ...Object.keys(counts)]));
    return keys.map((k) => {
      const tg = g[k] || 0, ac = counts[k] || 0; const av = +ac.toFixed(1);
      const pct = tg ? Math.round(Math.min(ac, tg) / tg * 100) : (ac > 0 ? 100 : 0);
      return { label: k, pct, text: `달성 ${av} / 목표 ${tg}${tg > 0 && ac >= tg ? " ✓" : ""}`, color: tg === 0 ? "#3a9b9b" : ac >= tg ? "#2e9e6b" : pct >= 50 ? "#3f5d7d" : "#c2891b" };
    });
  }
  const progress = () => { if (!tasks.length) return 0; return Math.round(tasks.filter((t) => t.status === "완료").length / tasks.length * 100); };
  const closedG = isGrant && open?.status === "종료";   // 종료한 연구과제는 읽기 전용(서버도 409)
  // 활동 프로젝트는 구성원 누구나 업무를 더하고 맡는다(서버 _open_activity 와 같음). 연구과제는 참여자만.
  const openAct = !!open && !isGrant && !!me && me.role !== "admin";
  const canTasks = !closedG && (canManageWork || openAct || (!!open && !!me && [open.lead_id, open.pm_id, ...(open.members || [])].includes(me.id)));
  // 수정·삭제·이동: 교수·행정·위임·책임자·실무담당, 참여 연구원은 본인이 추가했거나 맡은 업무만
  // 담당자도 자기 업무를 옮기고 고칠 수 있다(서버 _can_manage_task 와 같은 기준)
  const canEditTask = (t: Task) => !closedG && (canManageWork || (!!open && !!me && [open.lead_id, open.pm_id].includes(me.id)) || t.by_id === me?.id || t.assignee_id === me?.id);
  // 수정·삭제: 교수·위임 또는 책임자·담당자(연구과제·활동 동일)
  const canEdit = canManageProject || (!!open && !!me && [open.lead_id, open.pm_id].includes(me.id));
  // 상태 산정: 연구과제=해당 연도 기간 / 활동=총 기간
  const liveStatus = (p: Project) => isGrant
    ? (p.status === "종료" ? "종료" : grantAutoStatus(p.meta?.year_start || "", p.meta?.year_end || "", p.start || "", p.end || ""))
    : (p.meta?.manual_status || autoStatus(p.start || "", p.end || ""));   // 프로젝트는 직접 정한 상태(완료 처리·다시 진행)가 우선
  const ql = q.trim().toLowerCase();
  const shown = items
    .filter((p) => filter === "전체" || liveStatus(p) === filter)
    .filter((p) => !ql || `${p.code} ${p.name} ${p.agency} ${p.program} ${uname(p.lead_id)} ${uname(p.pm_id)}`.toLowerCase().includes(ql));
  const tableRef = useColumnResize(`project-${kind}`);
  const sort = useTableSort(null, `project-${kind}`);
  const sorted = sort.apply(shown, {
    code: (p) => p.code, name: (p) => p.name,
    agency: (p) => p.agency || "", program: (p) => p.program || "",
    category: (p) => p.category || "", pm: (p) => uname(p.pm_id),
    period: (p) => p.start || "", status: (p) => liveStatus(p),
  });
  const listRef = useRef<HTMLDivElement>(null);
  const [page, setPage] = useState(0);
  useEffect(() => setPage(0), [q, filter]);
  const pageSize = useAutoPageSize(listRef, shown.length);
  const pages = Math.max(1, Math.ceil(shown.length / pageSize));
  const cur = Math.min(page, pages - 1);
  const view = sorted.slice(cur * pageSize, cur * pageSize + pageSize);
  // 담당자·구성원 후보 — 기간 내 재직자. 수정 시 기존 담당자는 후보에서 빠져도 유지
  // 이미 참여자인 사람은 기간과 상관없이 보인다 — 졸업생 칩이 숨으면 빼지도 못했다
  const memberOpts = users.filter((u) => u.role !== "admin" && (memberInProjectPeriod(u, ...formPeriod(form, isGrant)) || form.members.includes(u.id)));
  const pmOpts = (form.pm_id && !memberOpts.some((u) => u.id === form.pm_id) && users.find((u) => u.id === form.pm_id))
    ? [users.find((u) => u.id === form.pm_id)!, ...memberOpts] : memberOpts;

  if (open) {
    const cols = ["예정", "진행 중", "완료"];
    const m = open.meta || {};
    return (
      <div data-testid="page-project-detail">
        <PageHeader crumb={`업무 › ${LABEL}`} title={`${open.code} · ${open.name}`} action={
          <span style={{ display: "flex", gap: 6 }}>
            {canEdit && !closedG && <button className="btn ghost" data-testid="proj-edit" onClick={() => startEdit(open)}>수정</button>}
            {isGrant && !closedG && ["prof", "staff"].includes(me?.role || "") &&
              <button className="btn ghost" data-testid="proj-close" onClick={closeGrant}>과제 종료</button>}
            {!isGrant && canEdit && (liveStatus(open) === "완료"
              ? <button className="btn ghost" data-testid="proj-reopen-activity" onClick={() => setManualStatus(open.end && open.end < todayKST() ? "진행 중" : "")}>다시 진행</button>
              : <button className="btn ghost" data-testid="proj-done" onClick={() => setManualStatus("완료")}>완료 처리</button>)}
            {closedG && me?.role === "prof" && <button className="btn ghost" data-testid="proj-reopen" onClick={reopenGrant}>다시 열기</button>}
            <button className="btn ghost" data-testid="proj-print" title="이 화면 인쇄·PDF 저장" onClick={printPage}>🖨 인쇄</button><button className="btn ghost" data-testid="proj-back" onClick={backToList}>목록</button>
          </span>
        } />
        {err && <div className="form-err">{err}</div>}
        {closedG && <div className="io" data-testid="proj-closed-banner" style={{ marginBottom: 12 }}>종료한 과제입니다(읽기 전용).{me?.role === "prof" ? " 고치려면 '다시 열기'를 누르세요." : ""}</div>}

        <div className={isGrant ? "pdgrid" : ""} style={{ marginBottom: 14 }}>
          <Card title={`${LABEL} 정보`} extra={<a style={{ cursor: "pointer", fontSize: 12 }} data-testid="proj-allinfo" onClick={() => setAllInfo(true)}>모두 보기 →</a>}>
            <div style={{ display: "flex", justifyContent: "space-between", gap: 16 }}>
              <div style={{ flex: 1, minWidth: 0 }}>
                {isGrant ? <>
                  <KV k="전담기관 / 분류" v={<><b>{open.agency || "—"}</b> · {open.category}</>} />
                  <KV k="해당 연도 기간" v={(m.year_start || m.year_end) ? `${m.year_start || "—"} ~ ${m.year_end || "—"}` : "—"} />
                  <KV k="책임자(PI) / 실무 담당자" v={`${uname(open.lead_id)} · ${uname(open.pm_id)}`} />
                </> : <>
                  <KV k="분류" v={open.category} />
                  <KV k="기간" v={`${open.start || "—"} ~ ${open.end || "—"}`} />
                  <KV k="담당자" v={uname(open.pm_id)} />
                  <KV k="참여 구성원" v={(open.members && open.members.length) ? open.members.map(uname).join(", ") : "—"} />
                </>}
              </div>
              <Gauge pct={progress()} label="진척률" size={92} />
            </div>
            {isGrant && (m.ack_ko || m.ack_en) && (
              <div style={{ marginTop: 12, paddingTop: 10, borderTop: "1px solid var(--line2)" }}>
                {m.ack_ko && <>
                  <div className="muted small">국문 사사</div>
                  <div className="small" style={{ marginTop: 3, lineHeight: 1.55, whiteSpace: "pre-wrap" }} data-testid="proj-detail-ack-ko">{m.ack_ko}</div>
                </>}
                {m.ack_en && <>
                  <div className="muted small" style={{ marginTop: m.ack_ko ? 8 : 0 }}>영문 사사</div>
                  <div className="small" style={{ marginTop: 3, lineHeight: 1.55, whiteSpace: "pre-wrap" }} data-testid="proj-detail-ack-en">{m.ack_en}</div>
                </>}
              </div>
            )}
          </Card>
          {isGrant && (
            <Card title="연구성과 목표 대비 달성" testid="proj-goalcard">
              {goalBars(open).length ? <HBars bars={goalBars(open)} /> : <div className="muted">성과목표 미설정</div>}
            </Card>
          )}
        </div>

        {!isGrant && (() => {
          const linked = pubs.filter((u) => u.meta?.activity_id === open.id);
          return linked.length ? (
            <Card title={`연결된 실적 ${linked.length}건`} testid="proj-linked-pubs">
              {linked.map((u) => <div key={u.id} className="small" style={{ padding: "3px 0" }}><a className="lnk" href={`/publications?open=${u.id}`}>{u.title}</a> <span className="muted">· {u.status || "—"}</span></div>)}
            </Card>
          ) : null;
        })()}
        {/* 마일스톤 — 세부 업무보다 굵은 일정 마디. 편집 범위는 세부 업무 추가와 같다(서버 _can_add_task) */}
        <div style={{ marginBottom: 14 }}>
          <Milestones projectId={open.id} start={open.start} end={open.end} canEdit={canTasks} />
        </div>

        <Card title="세부 업무" extra={
          <span style={{ display: "flex", gap: 8, alignItems: "center" }}>
            <span className="pill">{tasks.length}건</span>
            {canTasks && <button className="btn primary sm" data-testid="task-add" onClick={newTask}>+ 업무 추가</button>}
          </span>
        }>
          <div className="kanban" data-testid="kanban" ref={kanbanRef}>
            {cols.map((st) => {
              const list = tasks.filter((t) => t.status === st);
              return (
                <div className={"kbcol" + (overCol === st ? " kbcol-over" : "")} key={st} style={{ ["--kc" as any]: STC[st] }}
                  onDragOver={(e) => { if (dragId) { e.preventDefault(); setOverCol(st); } }}
                  onDragLeave={() => setOverCol((c) => (c === st ? null : c))}
                  onDrop={(e) => { e.preventDefault(); const id = e.dataTransfer.getData("text/plain") || dragId; const t = tasks.find((x) => x.id === id); setOverCol(null); setDragId(null); if (t) moveTask(t, st); }}>
                  <div className="kbh"><span>{st}</span><span className="kbh-n">{list.length}</span></div>
                  <div style={{ maxHeight: kbMax, overflowY: "auto", marginRight: -4, paddingRight: 4 }}>
                    {list.map((t) => {
                      // 마감 경과 강조: 미완료+마감 경과, 또는 완료지만 실제 마감이 늦음
                      const late = t.status !== "완료" ? !!(t.due && t.due < todayKST()) : !!(t.done_date && t.due && t.done_date > t.due);
                      const canMove = canEditTask(t);
                      return (
                        <div className={"kbcard" + (late ? " late" : "") + (dragId === t.id ? " kbcard-drag" : "")} key={t.id}
                          style={{ ["--kc" as any]: STC[st], cursor: canMove ? "grab" : "pointer" }} data-testid={`task-${t.id}`}
                          draggable={canMove}
                          onDragStart={(e) => { setDragId(t.id); e.dataTransfer.effectAllowed = "move"; e.dataTransfer.setData("text/plain", t.id); }}
                          onDragEnd={() => { setDragId(null); setOverCol(null); }}
                          onClick={() => setTaskOpen(t)}>
                          <div className="kbc-t">{t.title}</div>
                          <div className="kbc-m"><span>🗓 {t.due || "—"}{t.status === "완료" && t.done_date ? ` · ✅ ${t.done_date}` : ""}</span>{t.assignee_id && <span>· {uname(t.assignee_id)}</span>}</div>
                        </div>
                      );
                    })}
                    {!list.length && <div className="kbempty">{dragId ? "여기로 이동" : "업무 없음"}</div>}
                  </div>
                </div>
              );
            })}
          </div>
        </Card>

        {/* 연구과제 삭제는 만들 수 있는 사람(교수·위임)만 — 서버와 같은 기준 */}
        {canEdit && (!isGrant || canManageProject) && (
          <div style={{ display: "flex", justifyContent: "flex-end", marginTop: 4 }}>
            <button data-testid="proj-detail-del" onClick={delDetail}
              style={{ background: "none", border: "none", color: "var(--bad-text)", fontSize: 11.5, padding: "2px 4px", textDecoration: "underline", opacity: 0.8 }}>{LABEL} 삭제</button>
          </div>
        )}

        {taskOpen && (
          <div className="modal-ovl" onClick={(e) => { if (e.target === e.currentTarget) setTaskOpen(null); }}>
            <div className="modal" data-testid="task-modal" style={{ width: 840, maxWidth: "90%" }}>
              <div className="modal-h">
                <b>세부 업무</b>
                <span style={{ display: "flex", gap: 6, alignItems: "center" }}>
                  {canEditTask(taskOpen) && <>
                    <button className="btn ghost sm" data-testid="task-edit" onClick={() => editTask(taskOpen)}>수정</button>
                    <button className="btn ghost sm" data-testid="task-del" onClick={() => delTask(taskOpen)}>삭제</button>
                  </>}
                  <button className="btn ghost sm" onClick={() => setTaskOpen(null)}>✕</button>
                </span>
              </div>
              <div className="modal-b">
                <div style={{ fontWeight: 800, fontSize: 17, lineHeight: 1.3 }}>{taskOpen.title}</div>
                <div style={{ display: "flex", gap: 10, alignItems: "center", marginTop: 9, flexWrap: "wrap" }}>
                  <span className={statusClass(taskOpen.status)}>{taskOpen.status}</span>
                  <span className="small"><span className="muted">담당</span> {uname(taskOpen.assignee_id)}</span>
                  <span className="small"><span className="muted">기간</span> {taskOpen.start || "—"} ~ {taskOpen.due || "—"}</span>
                  {taskOpen.done_date && <span className="small"><span className="muted">실제 마감</span> <b style={{ color: (taskOpen.due && taskOpen.done_date > taskOpen.due) ? "var(--bad-text)" : "inherit" }}>{taskOpen.done_date}</b></span>}
                  {taskOpen.status !== "완료" && taskOpen.due && taskOpen.due < todayKST() && <span className="badge s-bad">마감 초과</span>}
                </div>

                {taskOpen.link && (
                  <div style={{ marginTop: 14 }}>
                    <div className="muted small" style={{ marginBottom: 4 }}>링크</div>
                    <a className="lnk small" href={safeLink(taskOpen.link)} target="_blank" rel="noreferrer">🔗 {taskOpen.link}</a>
                  </div>
                )}

                <div style={{ marginTop: 14, paddingTop: 14, borderTop: "1px solid var(--line2)" }}>
                  <div className="muted small" style={{ marginBottom: 6 }}>내용</div>
                  {taskOpen.body
                    ? <div style={{ fontSize: 13.5, lineHeight: 1.75 }} dangerouslySetInnerHTML={{ __html: richHtml(taskOpen.body) }} />
                    : <div className="muted small">등록된 내용이 없습니다</div>}
                </div>

                {!!(taskOpen.files && taskOpen.files.length) && (
                  <div style={{ marginTop: 14, paddingTop: 14, borderTop: "1px solid var(--line2)" }}>
                    <div className="muted small" style={{ marginBottom: 6 }}>첨부파일 ({taskOpen.files.length})</div>
                    <div style={{ display: "flex", flexWrap: "wrap", gap: 8 }}>
                      {taskOpen.files.map((f, i) => <a key={i} className="badge s-info" href={safeFileUrl(f.url)} target="_blank" rel="noreferrer" style={{ textDecoration: "none", padding: "5px 10px" }}>📎 {f.name}</a>)}
                    </div>
                  </div>
                )}
              </div>
            </div>
          </div>
        )}

        {taskForm && (
          <div className="modal-ovl" onClick={(e) => { if (e.target === e.currentTarget) closeTaskForm(); }}>
            <form className="modal" data-testid="task-form" onSubmit={saveTask} style={{ width: 960, maxWidth: "90%" }}>
              <div className="modal-h"><b>{taskForm.id ? "업무 수정" : "업무 추가"}</b><button type="button" className="btn ghost sm" aria-label="닫기" onClick={closeTaskForm}>✕</button></div>
              <div className="modal-b">
                <label htmlFor={`${uid}-1`}>제목<Req/></label>
                <input id={`${uid}-1`} data-testid="tf-title" value={taskForm.title} onChange={(e) => setTaskForm({ ...taskForm, title: e.target.value })} required />
                <div className="grid2">
                  <div><label htmlFor={`${uid}-2`}>상태</label><select id={`${uid}-2`} value={taskForm.status} onChange={(e) => setTaskForm({ ...taskForm, status: e.target.value })}>{["예정", "진행 중", "완료"].map((s) => <option key={s}>{s}</option>)}</select></div>
                  <div><label htmlFor={`${uid}-3`}>담당자</label><select id={`${uid}-3`} value={taskForm.assignee_id} onChange={(e) => setTaskForm({ ...taskForm, assignee_id: e.target.value })}><option value="">미지정</option>{users.filter((u) => u.role !== "admin" && u.active !== false && !!open && (!isGrant || [open.lead_id, open.pm_id, ...(open.members || [])].includes(u.id))).map((u) => <option key={u.id} value={u.id}>{u.name}</option>)}</select></div>
                  <div><label htmlFor={`${uid}-4`}>시작일<Req/></label><input id={`${uid}-4`} type="date" min={open.start || undefined} max={taskForm.due || open.end || undefined} value={taskForm.start} onChange={(e) => setTaskForm({ ...taskForm, start: e.target.value })} /></div>
                  <div><label htmlFor={`${uid}-5`}>마감일<Req/></label><input id={`${uid}-5`} type="date" min={taskForm.start || open.start || undefined} max={open.end || undefined} value={taskForm.due} onChange={(e) => setTaskForm({ ...taskForm, due: e.target.value })} /></div>
                  <div><label htmlFor={`${uid}-6`}>실제 마감일 <span className="muted small">(완료 시 자동)</span></label><input id={`${uid}-6`} type="date" data-testid="tf-donedate" value={taskForm.done_date} onChange={(e) => setTaskForm({ ...taskForm, done_date: e.target.value })} /></div>
                </div>
                {(open.start || open.end) && <div className="muted small" style={{ marginTop: 2 }}>과제 기간: {open.start || "—"} ~ {open.end || "—"} 내로 지정</div>}
                <label htmlFor={`${uid}-7`}>링크 (선택)</label>
                <input id={`${uid}-7`} type="url" placeholder="https://…" value={taskForm.link} onChange={(e) => setTaskForm({ ...taskForm, link: e.target.value })} />
                <label>내용<Req/></label>
                <HtmlEditor value={taskBody} onChange={setTaskBody} testid="tf-body" minHeight={120} />
                <label htmlFor={`${uid}-8`}>첨부파일 (선택)</label>
                <input id={`${uid}-8`} type="file" multiple accept={ATTACH_ACCEPT} data-testid="tf-files" onChange={uploadTaskFiles} />
                {!!(taskForm.files && taskForm.files.length) && (
                  <div style={{ display: "flex", flexWrap: "wrap", gap: 6, marginTop: 6 }}>
                    {taskForm.files.map((f: TFile, i: number) => (
                      <span key={i} className="badge s-info">📎 {f.name}
                        <button type="button" onClick={() => setTaskForm((tf: any) => ({ ...tf, files: tf.files.filter((_: any, j: number) => j !== i) }))} style={{ background: "none", border: "none", cursor: "pointer", color: "inherit", marginLeft: 4 }}>✕</button>
                      </span>
                    ))}
                  </div>
                )}
                <div style={{ display: "flex", gap: 6, marginTop: 12 }}>
                  <button className="btn primary" data-testid="tf-submit">{taskForm.id ? "저장" : "추가"}</button>
                  <button type="button" className="btn ghost" onClick={() => setTaskForm(null)}>취소</button>
                </div>
              </div>
            </form>
          </div>
        )}

        {allInfo && (
          <div className="modal-ovl" onClick={(e) => { if (e.target === e.currentTarget) setAllInfo(false); }}>
            <div className="modal" data-testid="proj-info-modal" style={{ maxWidth: 580 }}>
              <div className="modal-h"><b>{open.code} · 전체 정보</b><button className="btn ghost sm" onClick={() => setAllInfo(false)}>✕</button></div>
              <div className="modal-b">
                {!isGrant ? <>
                  <KV k="분류" v={open.category} />
                  <KV k="기간" v={`${open.start || "—"} ~ ${open.end || "—"}`} />
                  <KV k="담당자" v={uname(open.pm_id)} />
                  <KV k="참여 구성원" v={(open.members && open.members.length) ? open.members.map(uname).join(", ") : "—"} />
                  <KV k="상태" v={liveStatus(open)} />
                  <KV k="설명" v={open.desc ? <span style={{ whiteSpace: "pre-wrap" }}>{open.desc}</span> : "—"} />
                </> : <>
                <KV k="전담기관 / 분류" v={<><b>{open.agency || "—"}</b> · {open.category}</>} />
                <KV k="사업명 / 협약번호" v={`${open.program || "—"}${open.agreement_no ? ` · ${open.agreement_no}` : ""}`} />
                <KV k="총 과제 기간" v={`${open.start || "—"} ~ ${open.end || "—"}`} />
                <KV k="해당 연도 기간" v={(m.year_start || m.year_end) ? `${m.year_start || "—"} ~ ${m.year_end || "—"}` : "—"} />
                <KV k="주관기관 / 책임자" v={`${m.host_org || "—"}${m.host_pi ? ` · ${m.host_pi}` : ""}`} />
                <KV k="참여기관 / 책임자" v={(m.partner_orgs || m.partner_pis) ? `${m.partner_orgs || "—"}${m.partner_pis ? ` · ${m.partner_pis}` : ""}` : "—"} />
                <KV k="총 연구비 / 해당연도" v={`${won(m.budget_total) ? won(m.budget_total) + "원" : "—"} / ${won(m.budget_year) ? won(m.budget_year) + "원" : "—"}`} />
                <KV k="책임자(PI) / 실무 담당자" v={`${uname(open.lead_id)} · ${uname(open.pm_id)}`} />
                <KV k="참여 연구원" v={(open.members && open.members.length) ? open.members.map(uname).join(", ") : "—"} />
                <KV k="상태" v={liveStatus(open)} />
                <div style={{ marginTop: 12, paddingTop: 10, borderTop: "1px solid var(--line2)" }}>
                  <div className="muted small">국문 사사</div>
                  <div className="small" style={{ marginTop: 3, lineHeight: 1.55 }} data-testid="proj-ack">{m.ack_ko || "-"}</div>
                  <div className="muted small" style={{ marginTop: 8 }}>영문 사사</div>
                  <div className="small" style={{ marginTop: 3, lineHeight: 1.55 }} data-testid="proj-ack-en">{m.ack_en || "-"}</div>
                </div>
                </>}
              </div>
            </div>
          </div>
        )}

      </div>
    );
  }

  return (
    <div data-testid="page-projects">
      <PageHeader crumb={`업무 › ${LABEL}`} title={LABEL} action={
        canCreate ? <button className={"btn " + (adding ? "ghost" : "primary")} data-testid="project-add-open" onClick={toggleForm}>{adding ? "닫기" : `+ ${LABEL} 추가`}</button> : undefined
      } />
      {err && <div className="form-err" data-testid="project-error">{err}</div>}
      {adding && (
        <form className="card" onSubmit={save} data-testid="project-form">
          {editId && <div className="io" style={{ margin: "12px 14px 0" }}>수정 중 — 관리코드 <b>{form.code}</b></div>}
          {isGrant ? (
            <div className="bd grid2">
              <Field label="관리코드"><input data-testid="p-code" value={form.code} onChange={(e) => setForm({ ...form, code: e.target.value })} placeholder="미입력 시 자동 생성" /></Field>
              <Field label={<>과제명<Req/></>}><input data-testid="p-name" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} /></Field>
              <Field label={<>전담기관<Req/></>}><select data-testid="p-agency" value={form.agency} onChange={(e) => setForm({ ...form, agency: e.target.value })}>{AGENCIES.map((a) => <option key={a}>{a}</option>)}</select></Field>
              <Field label={<>사업명<Req/></>}><input data-testid="p-program" value={form.program} onChange={(e) => setForm({ ...form, program: e.target.value })} /></Field>
              <Field label={<>총 과제기간 (시작) <span className="muted small" style={{ fontWeight: 400 }}>· 다년 과제 전체</span></>}><input type="date" value={form.start} onChange={(e) => setForm({ ...form, start: e.target.value })} /></Field>
              <Field label={<>총 과제기간 (종료) <span className="muted small" style={{ fontWeight: 400 }}>· 다년 과제 전체</span></>}><input type="date" value={form.end} onChange={(e) => setForm({ ...form, end: e.target.value })} /></Field>
              <Field label={<>해당 연도 기간 (시작)<Req/> <span className="muted small" style={{ fontWeight: 400 }}>· 올해 협약 구간</span></>}><input data-testid="p-year-start" type="date" value={form.year_start} onChange={(e) => setForm({ ...form, year_start: e.target.value })} /></Field>
              <Field label={<>해당 연도 기간 (종료)<Req/> <span className="muted small" style={{ fontWeight: 400 }}>· 올해 협약 구간</span></>}><input data-testid="p-year-end" type="date" value={form.year_end} onChange={(e) => setForm({ ...form, year_end: e.target.value })} /></Field>
              <Field label={<>주관기관<Req/></>}><input data-testid="p-host-org" value={form.host_org} onChange={(e) => setForm({ ...form, host_org: e.target.value })} /></Field>
              <Field label={<>주관기관 연구책임자<Req/></>}><input data-testid="p-host-pi" value={form.host_pi} onChange={(e) => setForm({ ...form, host_pi: e.target.value })} /></Field>
              <Field label="참여기관 (선택)"><input value={form.partner_orgs} onChange={(e) => setForm({ ...form, partner_orgs: e.target.value })} /></Field>
              <Field label="참여기관 연구책임자 (선택)"><input value={form.partner_pis} onChange={(e) => setForm({ ...form, partner_pis: e.target.value })} /></Field>
              <Field label="총 연구비 (원)">
                <input data-testid="p-budget-total" inputMode="numeric" value={form.budget_total} onChange={(e) => setForm({ ...form, budget_total: fmtWon(e.target.value) })} />
                <div className="muted small" data-testid="p-budget-total-ko">{wonKo(Number(String(form.budget_total).replace(/[^0-9]/g, ""))) || "\u00a0"}</div>
              </Field>
              <Field label="해당 연도 연구비 (원)">
                <input data-testid="p-budget-year" inputMode="numeric" value={form.budget_year} onChange={(e) => setForm({ ...form, budget_year: fmtWon(e.target.value) })} />
                <div className="muted small" data-testid="p-budget-year-ko">{wonKo(Number(String(form.budget_year).replace(/[^0-9]/g, ""))) || "\u00a0"}</div>
              </Field>
              <Field label="프로젝트 책임자(PI)"><div style={{ padding: "9px 0" }}>{profUser?.name || "지도교수"} <span className="muted small">· 지도교수 자동 지정</span></div></Field>
              <Field label="실무 담당자"><select data-testid="p-pm" value={form.pm_id} onChange={(e) => setForm({ ...form, pm_id: e.target.value })}><option value="">선택</option>{pmOpts.map((u) => <option key={u.id} value={u.id}>{u.name}</option>)}</select></Field>
              <Field label="통합학생인건비 그룹 (선택)" full><input data-testid="p-pool" value={form.payroll_pool} onChange={(e) => setForm({ ...form, payroll_pool: e.target.value })} placeholder="예: 2025-통합A · 같은 값을 가진 과제끼리 학생인건비 예산을 합산" /></Field>
              <Field label={`참여 연구원${form.members.length ? ` · ${form.members.length}명` : ""}`} full>
                <div className="fchips" data-testid="p-members">
                  {memberOpts.map((u) => <button type="button" key={u.id} className={"chip" + (form.members.includes(u.id) ? " on" : "")} onClick={() => toggleMember(u.id)}>{u.name}</button>)}
                </div>
              </Field>
              {editId && <Field label="연구성과 목표 (지표별 목표 건수)" full style={{ marginTop: 14 }}>
                <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(150px, 1fr))", gap: "4px 14px" }}>
                  {PUB_KINDS.map((ind) => (
                    <div key={ind} style={{ display: "flex", alignItems: "center", gap: 8 }}>
                      <span className="small muted" style={{ width: 82, flexShrink: 0 }}>{ind}</span>
                      <input type="number" min={0} style={{ width: 62, margin: 0 }} value={form.goals[ind] ?? ""} onChange={(e) => setForm({ ...form, goals: { ...form.goals, [ind]: Number(e.target.value) } })} />
                    </div>
                  ))}
                </div>
              </Field>}
              {editId && <Field label="국문 사사 (선택)" full><textarea value={form.ack_ko} onChange={(e) => setForm({ ...form, ack_ko: e.target.value })} style={{ minHeight: 54 }} /></Field>}
              {editId && <Field label="영문 사사 (선택)" full><textarea value={form.ack_en} onChange={(e) => setForm({ ...form, ack_en: e.target.value })} style={{ minHeight: 54 }} /></Field>}
            </div>
          ) : (
            <div className="bd grid2">
              <Field label="관리코드"><input data-testid="p-code" value={form.code} onChange={(e) => setForm({ ...form, code: e.target.value })} placeholder="미입력 시 자동 생성" /></Field>
              <Field label="분류"><select data-testid="p-cat" value={form.category} onChange={(e) => setForm({ ...form, category: e.target.value })}>{ACT_CATS.filter((c) => c !== "과제").map((c) => <option key={c}>{c}</option>)}</select></Field>
              <Field label={<>프로젝트명<Req/></>}><input data-testid="p-name" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} /></Field>
              <Field label={<>담당자<Req/></>}><select data-testid="p-pm" value={form.pm_id} onChange={(e) => setForm({ ...form, pm_id: e.target.value })}><option value="">선택</option>{pmOpts.map((u) => <option key={u.id} value={u.id}>{u.name}</option>)}</select></Field>
              <Field label={<>시작일<Req/></>}><input data-testid="p-start" type="date" value={form.start} onChange={(e) => setForm({ ...form, start: e.target.value })} /></Field>
              <Field label={<>종료일<Req/></>}><input data-testid="p-end" type="date" value={form.end} onChange={(e) => setForm({ ...form, end: e.target.value })} /></Field>
              <Field label={`구성원 선택${form.members.length ? ` · ${form.members.length}명` : ""}`} full>
                <div className="fchips" data-testid="p-members">
                  {memberOpts.map((u) => <button type="button" key={u.id} className={"chip" + (form.members.includes(u.id) ? " on" : "")} onClick={() => toggleMember(u.id)}>{u.name}</button>)}
                </div>
              </Field>
              <Field label="설명" full><textarea value={form.desc} onChange={(e) => setForm({ ...form, desc: e.target.value })} style={{ minHeight: 60 }} /></Field>
            </div>
          )}
          <div className="bd" style={{ display: "flex", gap: 6 }}>
            <button className="btn primary" data-testid="project-add-submit">{editId ? "저장" : "추가"}</button>
            <button type="button" className="btn ghost" onClick={toggleForm}>취소</button>
          </div>
        </form>
      )}
      <div style={{ marginBottom: 10, display: "flex", gap: 10, alignItems: "center", flexWrap: "wrap" }}>
        <Chips testid="proj-filter" value={filter} onChange={setFilter}
          items={(isGrant ? ["진행 중", "예정", "완료", "종료", "전체"] : ["진행 중", "예정", "완료", "전체"]).map((f) => ({ key: f, count: f === "전체" ? items.length : items.filter((p) => liveStatus(p) === f).length }))} />
        <input className="tsearch" data-testid="proj-search" aria-label="연구과제·프로젝트 검색" placeholder={`${LABEL} 검색 (코드·명칭·기관·담당자)`} value={q} onChange={(e) => setQ(e.target.value)} style={{ marginLeft: "auto", maxWidth: 280 }} />
      </div>
      <div className="card scroll" ref={listRef}>
        <table ref={tableRef} className="tbl fit" data-testid="project-table">
          <thead><tr>
            <th {...sort.th("code")} style={{ width: 116 }}>관리코드{sort.mark("code")}</th>
            <th {...sort.th("name")}>{isGrant ? "과제명" : "명칭"}{sort.mark("name")}</th>
            {isGrant
              ? <>
                  <th {...sort.th("agency", "hide-sm")} style={{ width: 92 }}>전담기관{sort.mark("agency")}</th>
                  <th {...sort.th("program", "hide-sm")} style={{ width: 190 }}>사업명{sort.mark("program")}</th>
                </>
              : <>
                  <th {...sort.th("category", "hide-sm")} style={{ width: 92 }}>분류{sort.mark("category")}</th>
                  <th {...sort.th("pm", "hide-sm")} style={{ width: 96 }}>담당자{sort.mark("pm")}</th>
                </>}
            <th {...sort.th("period", "hide-sm")} style={{ width: 140 }}>기간{sort.mark("period")}</th>
            <th {...sort.th("status")} style={{ width: 78 }}>상태{sort.mark("status")}</th>
          </tr></thead>
          <tbody>
            {view.map((p) => (
              <tr key={p.id} style={{ cursor: "pointer" }} onClick={() => openDetail(p)}>
                <td><a style={{ cursor: "pointer", fontWeight: 700 }} data-testid={`proj-open-${p.code}`} onClick={(e) => { e.stopPropagation(); openDetail(p); }}>{p.code}</a></td>
                <td title={p.name}>{p.name}</td>
                {isGrant ? <><td className="hide-sm">{p.agency || "—"}</td><td className="hide-sm" title={p.program || ""}>{p.program || "—"}</td></> : <><td className="hide-sm">{p.category}</td><td className="hide-sm">{uname(p.pm_id)}</td></>}
                <td className="small muted hide-sm">{p.start || "—"}{p.end ? ` ~ ${p.end}` : ""}</td>
                <td><span className={statusClass(liveStatus(p))}>{liveStatus(p)}</span></td>
              </tr>
            ))}
            {!shown.length && <tr><td colSpan={6} className="muted" style={{ textAlign: "center", padding: 16 }}>{filter === "전체" ? `${LABEL} 없음` : `${filter} ${LABEL} 없음`}</td></tr>}
          </tbody>
        </table>
      </div>
      <Pager page={cur} pages={pages} set={setPage} />
    </div>
  );
}
