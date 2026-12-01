// 시작하기 — 처음 온 구성원이 첫 주에 해 볼 일. 실제로 해 보면 저절로 체크된다(서버 기록·들른 화면으로 판정).
// '처리 대기 0건' 같은 항목은 그 화면에 한 번 들른 뒤에만 완료로 본다(아무것도 안 했는데 체크되지 않게).
import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { api, silent } from "../../api/client";
import { useAuth } from "../../auth/AuthContext";
import { dateKST } from "../../lib/date";
import { CHECKLIST } from "./content";
import { audienceOf, updateOnboarding, useOnboarding } from "./state";

type Check = (ctx: { uid: string; visited: (p: string) => boolean }) => Promise<boolean>;
const get = async (url: string) => (await api.get(url, silent)).data;
const firstPending = (a: any) => (a.steps || []).find((s: any) => !s.decision);

const CHECKS: Record<string, Check> = {
  profile: async () => { const m = await get("/members/me"); return !!(m.phone && (m.role === "staff" || (m.student_id && m.bank_account))); },
  checkin: async () => (await get("/attendance/attendance/me")).some((a: any) => !!a.check_in),
  daily: async () => {
    const end = dateKST(new Date().toISOString()), start = dateKST(new Date(Date.now() - 120 * 864e5).toISOString());
    return (await get(`/projects/dailylogs?start=${start}&end=${end}`)).length > 0;
  },
  notices: async ({ uid, visited }) => visited("/notices") && !(await get("/boards/notices")).some((n: any) =>
    n.required && (!(n.target_user_ids || []).length || n.target_user_ids.includes(uid)) && !(n.acked_user_ids || []).includes(uid)),
  note: async ({ uid }) => (await get("/projects/notes")).some((n: any) => n.owner_id === uid),
  goal: async ({ uid }) => (await get("/projects/objectives")).some((o: any) => o.owner_id === uid),
  inbox: async ({ uid, visited }) => visited("/approvals") && !(await get("/boards/approvals/inbox")).some((a: any) =>
    a.status === "진행" && firstPending(a)?.uid === uid),
  "notes-confirm": async ({ uid, visited }) => visited("/notes") && !(await get("/projects/notes")).some((n: any) =>
    n.locked_at && n.locked_by === n.owner_id && n.owner_id !== uid),
  "pubs-confirm": async ({ visited }) => visited("/publications") && !(await get("/projects/publications")).some((p: any) => p.confirmed === false),
  "att-requests": async ({ uid, visited }) => visited("/att-admin") && !(await get("/attendance/attendance/correct-requests")).some((r: any) =>
    r.status === "대기" && r.uid !== uid),
  philosophy: async () => (await get("/mentor/philosophy/principles")).some((p: any) => p.approved),
};

export default function StartChecklist() {
  const { me } = useAuth();
  const nav = useNavigate();
  const { ready, state } = useOnboarding();
  const audience = audienceOf(me?.role);
  const items = audience ? CHECKLIST[audience] : [];
  const [done, setDone] = useState<Record<string, boolean>>({});
  const show = ready && state.checklist === "on" && items.length > 0;
  const visitedKey = (state.visited || []).join(",");

  useEffect(() => {
    if (!show || !me) return;
    const visited = (p: string) => (state.visited || []).includes(p);
    let alive = true;
    Promise.all(items.map(async (it) => {
      const fn = CHECKS[it.id];
      try { return [it.id, fn ? await fn({ uid: me.id, visited }) : visited(it.to)] as const; }
      catch { return [it.id, visited(it.to)] as const; }           // 조회가 막히면 들른 것으로라도
    })).then((rs) => { if (alive) setDone(Object.fromEntries(rs)); });
    return () => { alive = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [show, me?.id, visitedKey]);

  if (!show) return null;
  const n = items.filter((it) => done[it.id]).length;
  const all = n === items.length;
  return (
    <div className="card noprint" data-testid="onb-checklist" style={{ marginBottom: 12 }}>
      <div className="card-h" style={{ display: "flex", alignItems: "center", gap: 10, flexWrap: "wrap" }}>
        <b>{all ? "🎉 시작하기를 모두 마쳤어요" : "시작하기"}</b>
        <span className="muted small">{n}/{items.length}</span>
        <div className="onb-bar" style={{ flex: 1, minWidth: 80 }}><i style={{ width: `${(n / items.length) * 100}%` }} /></div>
        <button className="btn ghost sm" data-testid="onb-tour-again" onClick={() => updateOnboarding({ tour: "pending" })}>둘러보기 다시</button>
        <button className="btn ghost sm" data-testid="onb-hide" onClick={() => updateOnboarding({ checklist: "off" })}>{all ? "닫기" : "숨기기"}</button>
      </div>
      <div className="bd">
        {!all && <div className="muted small" style={{ marginBottom: 6 }}>처음 한 주에 해 보면 좋은 일이에요. 해 보면 저절로 체크돼요. 화면마다 위쪽의 <b>?</b> 를 누르면 그 화면 안내가 나와요.</div>}
        <ul className="onb-list">
          {items.map((it) => (
            <li key={it.id} data-testid={`onb-item-${it.id}`} data-done={done[it.id] ? "1" : "0"}>
              <span className={"onb-check" + (done[it.id] ? " on" : "")} aria-hidden="true">{done[it.id] ? "✓" : ""}</span>
              <span style={{ flex: 1, minWidth: 0 }}>
                <span style={{ textDecoration: done[it.id] ? "line-through" : "none", color: done[it.id] ? "var(--sub)" : "inherit" }}>{it.label}</span>
                {!done[it.id] && <div className="muted small">{it.how}</div>}
                <span className="sr-only">{done[it.id] ? "완료" : "미완료"}</span>
              </span>
              {!done[it.id] && <button className="btn ghost sm" data-testid={`onb-go-${it.id}`} onClick={() => nav(it.to)}>가기</button>}
            </li>
          ))}
        </ul>
      </div>
    </div>
  );
}
