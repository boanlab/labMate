import { useEffect, useRef, useState, useId } from "react";
import { printPage } from "../ui/print";
import { useDirectory } from "../api/directory";
import { richHtml } from "../ui/richHtml";
import { htmlToPlain, plainToHtml } from "../ui/html";
import { useAutoPageSize, Pager } from "../ui/pageTable";
import { shortDay, todayKST } from "../lib/date";
import { api, apiError } from "../api/client";
import { useDetailParam } from "../lib/useDetailParam";
import { confirmDialog } from "../ui/dialog";
import { useAuth } from "../auth/AuthContext";
import { PageHeader, Card, AuthorMeta, Req } from "../ui/kit";
import { useColumnResize, useTableSort } from "../ui/tableTools";
import HtmlEditor from "../ui/HtmlEditorLazy";
import { MentorButton, useMentorEnabled } from "../ui/Mentor";

interface Action { id?: string; title: string; assignee_id: string; due: string; done: boolean; task_id?: string; }
interface Meeting { id: string; date: string; title: string; by_id: string; decisions: string; actions: Action[]; attendees: string[]; project_id?: string; updated_by?: string; created_at?: string; updated_at?: string; }
// 진행 중 판정 — 연구과제=해당 연도 기간(폴백 총기간), 프로젝트=총기간
function ongoing(p: any, isGrant: boolean): boolean {
  const t = todayKST();
  const m = p.meta || {};
  const [s, e] = (isGrant && (m.year_start || m.year_end)) ? [m.year_start || "", m.year_end || ""] : [p.start || "", p.end || ""];
  if (s && t < s) return false;   // 예정
  if (e && t > e) return false;   // 완료
  return true;                    // 진행 중
}

export default function Meetings() {
  const tableRef = useColumnResize("meetings");   // 컬럼 폭 조절
  const sort = useTableSort({ key: "date", dir: -1 }, "meetings");   // 머리글 클릭 정렬
  const uid = useId();   // 라벨-입력 연결용 고유 접두사
  const { me } = useAuth();
  const isMgr = !!me && ["prof", "staff", "admin"].includes(me.role);
  // boards 와 같은 규칙 — 수정: 작성자·참석자·교수·행정·위임·관리자 / 삭제: 작성자·교수·관리자
  const canEdit = (m: Meeting) => !!me && (m.by_id === me.id || (m.attendees || []).includes(me.id) || isMgr || !!me.delegated_admin);
  const canDelete = (m: Meeting) => !!me && (m.by_id === me.id || ["prof", "admin"].includes(me.role));
  const [items, setItems] = useState<Meeting[]>([]);
  const [users, setUsers] = useState<any[]>([]);
  const [grants, setGrants] = useState<any[]>([]);
  const [activities, setActivities] = useState<any[]>([]);
  const [tasks, setTasks] = useState<any[]>([]);
  const [err, setErr] = useState("");
  const mentorOn = useMentorEnabled("meeting");
  const [extracting, setExtracting] = useState(false);
  const [editing, setEditing] = useState<null | { id?: string }>(null);
  const [open, setOpen] = useState<Meeting | null>(null);
  const [baseAt, setBaseAt] = useState<string | null>(null);   // 편집 시작 시점(낙관적 잠금)
  const detail = useDetailParam(items, open, (m) => setOpen(m), () => setOpen(null));   // 상세를 URL(?open=)에 반영
  const [q, setQ] = useState("");
  const today = todayKST();
  const [form, setForm] = useState({ date: today, title: "", project_id: "", decisions: "", attendees: [] as string[], actions: [] as Action[] });
  const [dec, setDec] = useState("");
  const [carried, setCarried] = useState<Meeting | null>(null);   // 이어 쓴 지난 회의(못 끝낸 일 표시용)

  const uname = useDirectory();
  const taskById: Record<string, any> = Object.fromEntries(tasks.map((t: any) => [t.id, t]));
  const isDone = (a: Action) => (a.task_id ? taskById[a.task_id]?.status === "완료" : !!a.done);
  const projName = (id?: string) => { const p = [...grants, ...activities].find((x) => x.id === id); return p ? `${p.code} · ${p.name}` : ""; };
  const projCode = (id?: string) => [...grants, ...activities].find((x) => x.id === id)?.code || "";
  const shown = sort.apply(
    items.filter((m) => !q.trim() || `${m.title} ${m.decisions || ""} ${projCode(m.project_id)} ${uname(m.by_id)}`.toLowerCase().includes(q.trim().toLowerCase())),
    { date: (m) => m.date || "", code: (m) => projCode(m.project_id), title: (m) => m.title,
      author: (m) => uname(m.by_id), att: (m) => (m.attendees || []).length });
  const listRef = useRef<HTMLDivElement>(null);
  const [page, setPage] = useState(0);
  useEffect(() => setPage(0), [q]);
  const pageSize = useAutoPageSize(listRef, shown.length);
  const pages = Math.max(1, Math.ceil(shown.length / pageSize));
  const cur = Math.min(page, pages - 1);
  // 관리코드(과제·프로젝트 연결)가 하나도 없으면 빈 컬럼을 그리지 않는다
  const hasCode = items.some((m) => projCode(m.project_id));
  const view = shown.slice(cur * pageSize, cur * pageSize + pageSize);
  // 관련 프로젝트 후보 — 본인 참여+진행 중(기존 선택은 유지)
  const mineProj = (p: any) => !!me && (p.lead_id === me.id || p.pm_id === me.id || (p.members || []).includes(me.id));
  const ongoingGrants = grants.filter((p) => (ongoing(p, true) && mineProj(p)) || p.id === form.project_id);
  const ongoingActs = activities.filter((p) => (ongoing(p, false) && mineProj(p)) || p.id === form.project_id);
  const [loaded, setLoaded] = useState(false);   // 첫 조회 완료 여부 — "없음"과 "불러오는 중"을 구분
  async function load() {
    try {
      setItems((await api.get<Meeting[]>("/boards/meetings")).data);
      setUsers((await api.get<any[]>("/members/users")).data);
      api.get("/projects/projects?kind=grant").then((r) => setGrants(r.data)).catch(() => {});
      api.get("/projects/projects?kind=activity").then((r) => setActivities(r.data)).catch(() => {});
      // 연결 업무 상태 — 참여하지 않은 과제의 업무도 상태는 받아 온다(목록 조회는 참여 과제만 준다)
      api.get<any[]>("/projects/tasks").then(async (r) => {
        const got = r.data || [];
        const have = new Set(got.map((t: any) => t.id));
        const ms = (await api.get<any[]>("/boards/meetings").catch(() => ({ data: [] as any[] }))).data || [];
        const need = [...new Set(ms.flatMap((m: any) => (m.actions || []).map((a: any) => a.task_id).filter((id: string) => id && !have.has(id))))];
        const extra = need.length ? (await api.get<any[]>(`/projects/tasks/status?ids=${need.join(",")}`).catch(() => ({ data: [] as any[] }))).data : [];
        setTasks([...got, ...extra]);
      }).catch(() => {});
    } catch (e) { setErr(apiError(e)); } finally { setLoaded(true); }
  }
  useEffect(() => { load(); }, []);

  function openNew() { setBaseAt(null); setForm({ date: today, title: "", project_id: "", decisions: "", attendees: [], actions: [] }); setEditing({}); setDec(""); setCarried(null); }
  // 지난 회의에서 이어 쓰기 — 정기회의는 제목·프로젝트·참석자가 매주 같다. 가장 최근 회의록(프로젝트를 골랐으면 그 프로젝트,
  // 아니면 내가 쓰거나 참석한 것)에서 가져오고, 날짜는 오늘로 둔다. 못 끝낸 액션은 옮기지 않고 아래에 보여 준다
  // (옮기면 지난 회의록과 새 회의록에 같은 일이 둘로 남는다).
  const prevMeeting = (() => {
    const mine = items.filter((m) => m.date <= today && (form.project_id ? m.project_id === form.project_id : (m.by_id === me?.id || (m.attendees || []).includes(me?.id || ""))));
    return [...mine].sort((a, b) => (b.date + (b.created_at || "")).localeCompare(a.date + (a.created_at || "")))[0] || null;
  })();
  function continueFrom(m: Meeting) {
    setForm((f) => ({ ...f, title: m.title, project_id: m.project_id || "", attendees: [...(m.attendees || [])] }));
    setCarried(m);
  }
  function openEdit(m: Meeting) {
    setForm({ date: m.date, title: m.title, project_id: m.project_id || "", decisions: m.decisions, attendees: m.attendees || [], actions: (m.actions || []).map((a) => ({ ...a })) });
    setEditing({ id: m.id }); setDec(m.decisions || ""); setBaseAt(m.updated_at || null);
  }
  function toggleAttendee(uid: string) {
    setForm((f) => ({ ...f, attendees: f.attendees.includes(uid) ? f.attendees.filter((x) => x !== uid) : [...f.attendees, uid] }));
  }
  /** 회의록에서 액션아이템 초안을 뽑아 목록 끝에 붙인다. 저장 전에 사람이 손볼 수 있게 채워만 준다. */
  async function extractActions() {
    const body = htmlToPlain(dec);
    if (!body) return setErr("결정사항을 먼저 작성하세요");
    setExtracting(true); setErr("");
    try {
      const { data } = await api.post<{ items: { title: string; assignee: string; due: string }[]; detail: string }>(
        "/mentor/meeting/actions",
        { title: form.title, body, date: form.date, attendees: form.attendees.map((id) => uname(id)).filter(Boolean) },
      );
      if (!data.items.length) return setErr(data.detail || "회의록에서 할 일을 찾지 못했습니다.");
      const add: Action[] = data.items.map((it) => ({
        title: it.title,
        // 이름 → 계정. 동명이인이나 명단 밖 이름은 비워 두고 사람이 고르게 한다.
        assignee_id: users.find((u) => u.name === it.assignee)?.id || "",
        due: it.due,
        done: false,
      }));
      setForm((f) => ({ ...f, actions: [...f.actions, ...add] }));
    } catch (e) { setErr(apiError(e)); } finally { setExtracting(false); }
  }
  /** 개선안을 결정사항에 넣는다. 덮어쓰는 일이라 한 번 묻고, 편집기 되돌리기(Ctrl+Z)로도 복구된다. */
  async function applyRevision(text: string) {
    if (!await confirmDialog("결정사항을 개선안으로 바꿀까요?", { detail: "지금 내용은 사라집니다.", ok: "바꾸기" })) return;
    setDec(plainToHtml(text));
  }
  function addAction() { setForm((f) => ({ ...f, actions: [...f.actions, { title: "", assignee_id: "", due: "", done: false }] })); }
  function setAction(i: number, patch: Partial<Action>) { setForm((f) => ({ ...f, actions: f.actions.map((a, j) => j === i ? { ...a, ...patch } : a) })); }
  function delAction(i: number) { setForm((f) => ({ ...f, actions: f.actions.filter((_, j) => j !== i) })); }

  async function save() {
    setErr("");
    if (!form.title.trim()) return setErr("제목을 입력하세요");
    if (!dec.replace(/<[^>]*>/g, "").replace(/&nbsp;/g, "").trim()) return setErr("결정사항을 입력하세요");
    const actions = form.actions.map((a) => ({ ...a }));
    // 관련 과제가 있으면 신규 액션을 세부 업무(예정)로 등록하고 task_id 연결
    const notLinked: string[] = [];
    const created: string[] = [];   // 이번 저장에서 새로 만든 업무 — 회의록 저장이 실패하면 되돌린다
    if (form.project_id) {
      for (const a of actions) {
        if (!a.task_id && a.title.trim()) {
          try {
            const r = await api.post<any>(`/projects/projects/${form.project_id}/tasks`, { title: a.title, assignee_id: a.assignee_id || "", due: a.due || null, status: "예정" });
            a.task_id = r.data.id; created.push(r.data.id);
          } catch (e) { notLinked.push(`'${a.title}' — ${apiError(e)}`); }   // 연결 못 한 액션은 회의록에서 직접 체크
        }
      }
    }
    const payload = { ...form, actions, decisions: dec };
    try {
      if (editing?.id) await api.put(`/boards/meetings/${editing.id}`, { ...payload, base_updated_at: baseAt });
      else await api.post("/boards/meetings", payload);
      setEditing(null); load();
      if (notLinked.length) setErr(`저장했습니다. 세부업무로 넘기지 못한 액션: ${notLinked.join(" · ")}`);
    } catch (e) {
      // 회의록이 저장되지 않았으면(동시 수정 409 등) 방금 만든 업무를 지운다 — 다시 저장할 때 업무가 중복으로 생기지 않게
      await Promise.all(created.map((id) => api.delete(`/projects/tasks/${id}`).catch(() => { /* */ })));
      setErr(apiError(e));
    }
  }
  async function del(m: Meeting) {
    if (!await confirmDialog("회의록을 삭제할까요?", { danger: true, ok: "삭제" })) return;
    try { await api.delete(`/boards/meetings/${m.id}`); detail.hide(); setOpen(null); load(); } catch (e) { setErr(apiError(e)); }
  }
  async function toggleAction(m: Meeting, a: Action) {
    try { const r = await api.post<Meeting>(`/boards/meetings/${m.id}/actions/${a.id}/toggle`); setOpen(r.data); load(); } catch (e) { setErr(apiError(e)); }
  }

  // ===== 작성/수정 페이지 =====
  if (editing) {
    return (
      <div data-testid="page-meeting-form">
        <PageHeader crumb="소통 › 회의록" title={editing.id ? "회의록 수정" : "회의록 작성"} action={<button className="btn ghost" onClick={() => setEditing(null)}>목록</button>} />
        {err && <div className="form-err" data-testid="meeting-error">{err}</div>}
        {!editing.id && prevMeeting && !carried && (
          <div className="io" data-testid="mt-continue-box" style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
            <span style={{ flex: 1, minWidth: 0 }}>정기회의인가요? 지난 회의 <b>{prevMeeting.title}</b> <span className="muted small">({prevMeeting.date})</span>의 제목·프로젝트·참석자를 가져올 수 있어요.</span>
            <button type="button" className="btn ghost sm" data-testid="mt-continue" onClick={() => continueFrom(prevMeeting)}>지난 회의에서 이어 쓰기</button>
          </div>
        )}
        {carried && (() => {
          const left = (carried.actions || []).filter((a) => !isDone(a));
          return (
            <div className="io" data-testid="mt-carried" style={{ whiteSpace: "normal" }}>
              <b>{carried.date} 회의에서 가져왔어요.</b> 제목은 필요하면 고치세요.
              {left.length > 0 && <>
                <div className="small" style={{ marginTop: 6 }}>지난 회의에서 아직 못 끝낸 일 {left.length}건 — 이번 회의에서 확인하세요(지난 회의록에서 완료 처리):</div>
                <ul className="small" style={{ margin: "4px 0 0", paddingLeft: 18 }}>
                  {left.map((a, i) => <li key={a.id || i}>{a.title}{a.assignee_id ? ` · ${uname(a.assignee_id)}` : ""}{a.due ? ` · ~${a.due}` : ""}{a.task_id ? " (세부 업무)" : ""}</li>)}
                </ul>
              </>}
            </div>
          );
        })()}
        <Card>
          <div><label htmlFor={`${uid}-1`}>제목<Req/></label><input id={`${uid}-1`} data-testid="mt-title" value={form.title} onChange={(e) => setForm({ ...form, title: e.target.value })} /></div>
          <div className="grid2" style={{ marginBottom: 10 }}>
            <div><label htmlFor={`${uid}-2`}>일자</label><input id={`${uid}-2`} data-testid="mt-date" type="date" value={form.date} onChange={(e) => setForm({ ...form, date: e.target.value })} /></div>
            <div><label htmlFor={`${uid}-3`}>관련 프로젝트 <span className="muted small">(선택 시 액션아이템이 세부 업무로 등록)</span></label>
              <select id={`${uid}-3`} data-testid="mt-project" value={form.project_id} onChange={(e) => setForm({ ...form, project_id: e.target.value })} style={{ margin: 0 }}>
                <option value="">(없음 — 회의록에서 직접 체크)</option>
                {ongoingGrants.length > 0 && <optgroup label="연구과제">{ongoingGrants.map((p) => <option key={p.id} value={p.id}>{p.code} · {p.name}</option>)}</optgroup>}
                {ongoingActs.length > 0 && <optgroup label="프로젝트">{ongoingActs.map((p) => <option key={p.id} value={p.id}>{p.code} · {p.name}</option>)}</optgroup>}
              </select>
            </div>
          </div>
          <label>참석자</label>
          <div className="field-head">
            <div className="fchips" data-testid="mt-attendees">
              {users.filter((u) => u.role !== "admin" && u.active !== false).map((u) => <button type="button" key={u.id} className={"chip" + (form.attendees.includes(u.id) ? " on" : "")} onClick={() => toggleAttendee(u.id)}>{u.name}</button>)}
            </div>
            <MentorButton feature="meeting" collect={() => ({
              title: form.title,
              body: `[결정사항]\n${dec}\n\n[액션아이템]\n` + (form.actions.length
                ? form.actions.map((a) => `- ${a.title || "(제목 없음)"} / 담당: ${uname(a.assignee_id) || "미지정"} / 기한: ${a.due || "미지정"}`).join("\n")
                : "(없음)"),
              context: { 일자: form.date, 참석자수: form.attendees.length },
            })} onApply={applyRevision} />
          </div>
          <label>결정사항<Req/></label>
          <HtmlEditor value={dec} onChange={setDec} testid="mt-decisions" minHeight={120} />
          <div className="field-head">
            <label>액션아이템</label>
            {mentorOn && <button type="button" className="btn ghost sm" data-testid="mt-action-extract" disabled={extracting} onClick={extractActions}>
              {extracting ? "뽑는 중…" : "✨ 회의록에서 뽑기"}</button>}
            <button type="button" className="btn ghost sm" data-testid="mt-action-add" onClick={addAction}>+ 추가</button>
          </div>
          {form.actions.map((a, i) => (
            <div key={i} data-testid={`mt-action-${i}`} style={{ display: "flex", gap: 6, marginBottom: 6 }}>
              <input placeholder="할 일" value={a.title} onChange={(e) => setAction(i, { title: e.target.value })} style={{ flex: 1, margin: 0, minWidth: 0 }} />
              <select value={a.assignee_id} onChange={(e) => setAction(i, { assignee_id: e.target.value })} style={{ flex: "0 0 130px", margin: 0, minWidth: 0 }}>
                <option value="">담당자</option>{users.filter((u) => u.role !== "admin" && u.active !== false).map((u) => <option key={u.id} value={u.id}>{u.name}</option>)}
              </select>
              <input type="date" value={a.due} onChange={(e) => setAction(i, { due: e.target.value })} style={{ flex: "0 0 150px", margin: 0 }} />
              <button type="button" className="btn ghost sm" onClick={() => delAction(i)}>✕</button>
            </div>
          ))}
          {!form.actions.length && <div className="muted small">액션아이템 없음 — “누가 언제까지 무엇을” 추가</div>}
        </Card>
        <div style={{ display: "flex", gap: 6, marginTop: 4, flexWrap: "wrap" }}>
          <button className="btn primary" data-testid="meeting-add-submit" onClick={save}>저장</button>
          <button className="btn ghost" onClick={() => setEditing(null)}>취소</button>
        </div>
      </div>
    );
  }

  // ===== 보기 페이지 =====
  if (open) {
    return (
      <div data-testid="page-meeting-view">
        <PageHeader crumb="소통 › 회의록" title={open.title} action={
          <span style={{ display: "flex", gap: 6 }}>
            {canEdit(open) && <button className="btn ghost" data-testid="meeting-edit" onClick={() => { openEdit(open); detail.hide(); setOpen(null); }}>수정</button>}
            <button className="btn ghost" data-testid="meeting-print" title="이 화면 인쇄·PDF 저장" onClick={printPage}>🖨 인쇄</button><button className="btn ghost" data-testid="meeting-back" onClick={detail.hide}>목록</button>
          </span>
        } />
        {err && <div className="form-err" data-testid="meeting-error">{err}</div>}
        <Card>
          <table className="metatbl"><tbody>
            <tr><th>일자</th><td>{open.date}</td></tr>
            <tr><th>작성·수정</th><td><AuthorMeta by={open.by_id} updatedBy={open.updated_by} createdAt={open.created_at} updatedAt={open.updated_at} nameOf={uname} className="" /></td></tr>
            <tr><th>참석자</th><td>{(open.attendees || []).map(uname).join(", ") || "—"}</td></tr>
            {open.project_id && <tr><th>관련 프로젝트</th><td>{projName(open.project_id) || "—"}</td></tr>}
          </tbody></table>
          {open.decisions ? <div style={{ margin: "0 0 12px", lineHeight: 1.7 }} dangerouslySetInnerHTML={{ __html: richHtml(open.decisions) }} /> : <div style={{ margin: "0 0 12px" }} className="muted">결정사항 없음</div>}
          <div style={{ marginTop: 16, paddingTop: 14, borderTop: "1px solid var(--line)" }}><b>액션아이템</b></div>
          {(open.actions || []).length ? (
            <table className="tbl" style={{ minWidth: 0, marginTop: 8 }}>
              <thead><tr><th style={{ width: 44 }}>완료</th><th>할 일</th><th style={{ width: 100 }}>담당자</th><th style={{ width: 120 }}>마감</th><th style={{ width: 110 }}>세부 업무</th></tr></thead>
              <tbody>
                {(open.actions || []).map((a) => {
                  const linked = a.task_id ? taskById[a.task_id] : null;
                  const done = isDone(a);
                  // 완료 처리 — 서버와 같은 규칙: 담당자, 담당 미정 항목은 누구나, 회의록 작성자, 교수·행정·위임
                  const canToggle = isMgr || !!me?.delegated_admin || !a.assignee_id || a.assignee_id === me?.id || open.by_id === me?.id;
                  return (
                    <tr key={a.id}>
                      <td><input type="checkbox" checked={done} disabled={!!a.task_id || !canToggle} onChange={() => { if (!a.task_id && canToggle) toggleAction(open, a); }} data-testid={`mt-action-toggle-${a.id}`} style={{ width: "auto", margin: 0 }} title={a.task_id ? "세부 업무 상태에 따라 자동 반영" : canToggle ? "클릭해 완료 처리" : "담당자·회의록 작성자·교수·행정만 완료 처리"} /></td>
                      <td style={{ whiteSpace: "normal", textDecoration: done ? "line-through" : "none", color: done ? "var(--sub)" : "inherit" }}>{a.title || "—"}</td>
                      <td className="small muted">{a.assignee_id ? uname(a.assignee_id) : "미정"}</td>
                      <td className="small muted">{a.due || "—"}</td>
                      <td className="small">{a.task_id ? (linked ? <span className={"badge " + (linked.status === "완료" ? "s-ok" : linked.status === "진행 중" ? "s-info" : "s-mute")}>{linked.status}</span> : <span className="muted">삭제됨</span>) : <span className="muted">—</span>}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          ) : <div className="muted small" style={{ marginTop: 8 }}>액션아이템 없음</div>}
        </Card>
        {canDelete(open) && (
          <div style={{ display: "flex", justifyContent: "flex-end", marginTop: 4 }}>
            <button data-testid="meeting-del" onClick={() => del(open)} style={{ background: "none", border: "none", color: "var(--bad-text)", fontSize: 11.5, padding: "2px 4px", textDecoration: "underline", opacity: 0.8 }}>회의록 삭제</button>
          </div>
        )}
      </div>
    );
  }

  // ===== 목록 =====
  return (
    <div data-testid="page-meetings">
      <div className="page-head">
        <div><div className="crumb">소통 › 회의록</div><h1>회의록</h1></div>
        <button className="btn primary" data-testid="meeting-add-open" onClick={openNew}>+ 회의록 작성</button>
      </div>
      {err && <div className="form-err" data-testid="meeting-error">{err}</div>}

      <div className="tbar"><input className="tsearch" data-testid="meeting-search" placeholder="제목·결정사항·프로젝트·작성자 검색…" value={q} onChange={(e) => setQ(e.target.value)} /><span className="muted small" style={{ marginLeft: "auto" }}>{shown.length}건</span></div>
      <div className="card" ref={listRef}>
        <table ref={tableRef} className="tbl fit" data-testid="meeting-table">
          <thead><tr>
            <th {...sort.th("date", "col-day")} style={{ width: 104 }}>일자{sort.mark("date")}</th>
            {hasCode && <th {...sort.th("code", "hide-sm")} style={{ width: 130 }}>관리코드{sort.mark("code")}</th>}
            <th {...sort.th("title")}>제목{sort.mark("title")}</th>
            <th {...sort.th("author", "hide-sm")} style={{ width: 100 }}>작성자{sort.mark("author")}</th>
            <th {...sort.th("att", "hide-sm")} style={{ width: 64 }}>참석{sort.mark("att")}</th>
            <th style={{ width: 104 }}>액션</th>
          </tr></thead>
          <tbody>
            {view.map((m) => {
              const done = (m.actions || []).filter((a) => isDone(a)).length;
              return (
                <tr key={m.id} style={{ cursor: "pointer" }} onClick={() => detail.show(m)}>
                  <td><span className="hide-sm">{m.date}</span><span className="show-sm">{shortDay(m.date)}</span></td>
                  {hasCode && <td className="small muted hide-sm">{projCode(m.project_id) || "-"}</td>}
                  <td><a style={{ cursor: "pointer", fontWeight: 600 }} data-testid={`mt-open-${m.id}`} onClick={(e) => { e.stopPropagation(); detail.show(m); }}>{m.title}</a></td>
                  <td className="small muted hide-sm">{uname(m.by_id)}</td>
                  <td className="hide-sm">{(m.attendees || []).length}명</td>
                  <td><span className={"badge " + (m.actions?.length && done === m.actions.length ? "s-ok" : "s-info")}>{done}/{m.actions?.length || 0}</span></td>
                </tr>
              );
            })}
            {!shown.length && <tr><td colSpan={6} className="muted">{!loaded ? "불러오는 중…" : items.length ? "검색 결과 없음" : "아직 등록된 회의록이 없습니다"}</td></tr>}
          </tbody>
        </table>
      </div>
      <Pager page={cur} pages={pages} set={setPage} />
    </div>
  );
}
