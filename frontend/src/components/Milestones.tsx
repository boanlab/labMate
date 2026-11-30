// 과제·프로젝트 마일스톤 — 과제 일정의 큰 마디(중간보고·시제품·학회 제출 등).
// 세부 업무보다 굵은 단위라 상세 화면 위쪽에 짧게 보여 주고, 마감이 다가오면 알림·캘린더에도 뜬다.
import { useEffect, useId, useState } from "react";
import { api, apiError } from "../api/client";
import { todayKST } from "../lib/date";
import { confirmDialog, promptDialog } from "../ui/dialog";
import { Card } from "../ui/kit";

export interface Milestone { id: string; project_id: string; name: string; due: string | null; done: boolean; }

const daysLeft = (due: string, today: string) =>
  Math.round((new Date(due + "T00:00:00Z").getTime() - new Date(today + "T00:00:00Z").getTime()) / 86400000);

/** 마감까지 남은 날 표시 — 지남(빨강) · 14일 이내(주황) · 그 외(회색). */
function DueBadge({ m, today }: { m: Milestone; today: string }) {
  if (m.done) return <span className="badge s-ok">완료</span>;
  if (!m.due) return <span className="badge s-mute">마감 미정</span>;
  const left = daysLeft(m.due, today);
  const cls = left < 0 ? "s-bad" : left <= 14 ? "s-wait" : "s-mute";
  return <span className={"badge " + cls}>{left < 0 ? `${-left}일 지남` : left === 0 ? "오늘" : `D-${left}`}</span>;
}

export function Milestones({ projectId, start, end, canEdit }: { projectId: string; start?: string | null; end?: string | null; canEdit: boolean }) {
  const uid = useId();
  const today = todayKST();
  const [items, setItems] = useState<Milestone[]>([]);
  const [name, setName] = useState("");
  const [due, setDue] = useState("");
  const [err, setErr] = useState("");
  const [loaded, setLoaded] = useState(false);

  async function load() {
    try { setItems((await api.get<Milestone[]>(`/projects/projects/${projectId}/milestones`)).data); setErr(""); }
    catch (e) { setErr(apiError(e)); } finally { setLoaded(true); }
  }
  useEffect(() => { setItems([]); setLoaded(false); load(); /* eslint-disable-next-line */ }, [projectId]);

  async function add(e: React.FormEvent) {
    e.preventDefault();
    if (!name.trim()) return setErr("마일스톤 이름을 입력하세요");
    try {
      await api.post(`/projects/projects/${projectId}/milestones`, { name: name.trim(), due: due || null, done: false });
      setName(""); setDue(""); load();
    } catch (e2) { setErr(apiError(e2)); }
  }
  // 화면을 먼저 바꾸고 저장한다(체크가 서버 응답을 기다리며 굳어 보이지 않게) — 실패하면 다시 불러와 되돌린다
  async function patch(m: Milestone, body: Partial<Milestone>) {
    setItems((xs) => xs.map((x) => (x.id === m.id ? { ...x, ...body } : x)));
    try { await api.patch(`/projects/milestones/${m.id}`, body); setErr(""); load(); }
    catch (e) { setErr(apiError(e)); load(); }
  }
  async function rename(m: Milestone) {
    const v = await promptDialog("마일스톤 이름", m.name, { title: "마일스톤 수정" });
    if (v === null || !v.trim() || v.trim() === m.name) return;
    patch(m, { name: v.trim() });
  }
  async function del(m: Milestone) {
    if (!await confirmDialog(`마일스톤 '${m.name}'을(를) 삭제할까요?`, { danger: true })) return;
    try { await api.delete(`/projects/milestones/${m.id}`); load(); } catch (e) { setErr(apiError(e)); }
  }

  const doneN = items.filter((m) => m.done).length;
  const overdue = items.filter((m) => !m.done && m.due && m.due < today).length;

  return (
    <Card title="마일스톤" testid="milestones" extra={
      <span style={{ display: "flex", gap: 6, alignItems: "center" }}>
        {overdue > 0 && <span className="badge s-bad" data-testid="ms-overdue">지연 {overdue}</span>}
        <span className="pill" data-testid="ms-count">{doneN}/{items.length} 완료</span>
      </span>
    }>
      {err && <div className="form-err" data-testid="ms-error">{err}</div>}
      {!items.length && <div className="muted small" data-testid="ms-empty">{!loaded ? "불러오는 중…" : "마일스톤이 없습니다 — 중간보고·시제품·논문 제출처럼 과제의 큰 마디를 적어 두면 마감 전에 알려 줍니다."}</div>}
      {!!items.length && (
        <ul className="ms-list" style={{ listStyle: "none", margin: 0, padding: 0, display: "grid", gap: 6 }}>
          {items.map((m) => (
            <li key={m.id} data-testid={`ms-${m.id}`} style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
              <input type="checkbox" checked={m.done} disabled={!canEdit} aria-label={`${m.name} 완료`} data-testid={`ms-done-${m.id}`}
                onChange={() => patch(m, { done: !m.done })} style={{ width: "auto", margin: 0 }} />
              <span style={{ flex: 1, minWidth: 120, textDecoration: m.done ? "line-through" : "none", color: m.done ? "var(--sub)" : "inherit" }}>{m.name}</span>
              {canEdit
                ? <input type="date" aria-label={`${m.name} 마감일`} data-testid={`ms-due-${m.id}`} defaultValue={m.due || ""} key={`${m.id}-${m.due}`}
                    min={start || undefined} max={end || undefined}
                    // 칸을 벗어날 때 저장 — 키보드로 연도를 치는 중간값(0002…)이 서버로 가지 않게
                    onBlur={(e) => { const v = e.target.value || null; if (v !== (m.due || null)) patch(m, { due: v }); }} style={{ width: "auto", margin: 0 }} />
                : <span className="muted small">{m.due || "—"}</span>}
              <DueBadge m={m} today={today} />
              {canEdit && <>
                <button type="button" className="btn ghost sm" data-testid={`ms-rename-${m.id}`} onClick={() => rename(m)}>이름</button>
                <button type="button" className="btn ghost sm" aria-label="마일스톤 삭제" data-testid={`ms-del-${m.id}`} onClick={() => del(m)}>✕</button>
              </>}
            </li>
          ))}
        </ul>
      )}
      {canEdit && (
        <form onSubmit={add} style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center", marginTop: items.length ? 12 : 8 }} data-testid="ms-form">
          <input id={`${uid}-n`} aria-label="새 마일스톤 이름" data-testid="ms-name" placeholder="예: 1차년도 중간보고" value={name} onChange={(e) => setName(e.target.value)} style={{ flex: 1, minWidth: 160, margin: 0 }} />
          <input id={`${uid}-d`} type="date" aria-label="새 마일스톤 마감일" data-testid="ms-new-due" value={due} min={start || undefined} max={end || undefined} onChange={(e) => setDue(e.target.value)} style={{ width: "auto", margin: 0 }} />
          <button className="btn primary sm" data-testid="ms-add">+ 추가</button>
        </form>
      )}
    </Card>
  );
}
