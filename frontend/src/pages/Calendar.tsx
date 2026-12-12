import { useEffect, useState, useId } from "react";
import { usePrinting } from "../ui/print";
import { useDirectory } from "../api/directory";
import { richHtml } from "../ui/richHtml";
import { api, apiError } from "../api/client";
import { confirmDialog } from "../ui/dialog";
import { useAuth } from "../auth/AuthContext";
import { PageHeader, Card, Req } from "../ui/kit";
import { useConfig, names } from "../api/config";
import { todayKST } from "../lib/date";
import { usePref } from "../api/prefs";
import HtmlEditor from "../ui/HtmlEditorLazy";
import { MentorButton } from "../ui/Mentor";
import { safeLink } from "../lib/safeUrl";
import { selectable } from "../lib/members";

interface Item { id: string; title: string; date: string; time?: string; type: string; scope?: string; detail?: string; link?: string; attendees?: string[]; start?: string; end?: string; src: string; recurring?: boolean; by_id?: string; repeat?: string; until?: string; seriesDate?: string; seriesEnd?: string; }
const SCOPES = ["개인", "전체 구성원", "구성원 선택"];
const REPEATS = ["없음", "매주", "격주", "매월"];
const LAYERS = ["업무", "회의", "마감", "예약", "출장", "휴가", "개인", "기타"];
// 일정 칩 배경색 — 흰 글자 대비 4.5:1(WCAG AA) 이상이 되도록 맞춘 값.
const TCOL: Record<string, string> = {
  "업무": "#3f5d7d", "회의": "#284072", "마감": "#c4382f", "출장": "#2a7676", "개인": "#7b66c4", "기타": "#5a6478",
  "휴가": "#9c6d13", "예약": "#22855a",
};

const leaveLayer = (t: string) => (LAYERS.includes(t) ? t : "휴가");

// 로컬 날짜 기준 yyyy-mm-dd (toISOString의 UTC 변환은 KST에서 하루 밀림)
function ymd(d: Date) { return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`; }
function eachDay(start: string, end: string): string[] {
  const out: string[] = []; const s = new Date(start); const e = new Date(end);
  for (let d = new Date(s); d <= e && out.length < 92; d.setDate(d.getDate() + 1)) out.push(ymd(new Date(d)));
  return out;
}
function monthDays(year: number, month: number) {
  const first = new Date(year, month, 1);
  const start = new Date(first); start.setDate(1 - first.getDay());
  const days: Date[] = [];
  for (let i = 0; i < 42; i++) { const d = new Date(start); d.setDate(start.getDate() + i); days.push(d); }
  return days;
}

const HOUR_PX = 44;                       // 시간 한 칸 높이
/** "09:30" → 570분. "10:00~11:00" 처럼 범위로 오는 것(자원예약)도 받는다. */
function minsOf(t?: string): number | null {
  const m = /^(\d{2}):(\d{2})/.exec(t || "");
  return m ? +m[1] * 60 + +m[2] : null;
}
function spanOf(t?: string): [number, number] | null {
  const from = minsOf(t);
  if (from === null) return null;
  const to = minsOf((t || "").split("~")[1]);
  return [from, to !== null && to > from ? to : from + 60];   // 끝 시각이 없으면 한 시간짜리로 본다
}
/** 겹치는 일정을 옆으로 나눠 놓는다 — 겹치면 뒤엣것이 앞엣것을 덮어 안 보인다. */
function lanesOf<T extends { s: number; e: number }>(list: T[]): (T & { lane: number; lanes: number })[] {
  const sorted = [...list].sort((a, b) => a.s - b.s || a.e - b.e);
  const ends: number[] = [];
  const put = sorted.map((x) => {
    let lane = ends.findIndex((end) => end <= x.s);
    if (lane < 0) { lane = ends.length; ends.push(x.e); } else { ends[lane] = x.e; }
    return { ...x, lane, lanes: 1 };
  });
  return put.map((x) => ({ ...x, lanes: ends.length }));
}

/** 기준일이 속한 주(일~토) 7일. 달력 격자와 요일 순서를 맞춘다. */
function weekDays(ref: Date) {
  const start = new Date(ref); start.setDate(ref.getDate() - ref.getDay());
  return Array.from({ length: 7 }, (_, i) => { const d = new Date(start); d.setDate(start.getDate() + i); return d; });
}

export default function Calendar() {
  const uid = useId();   // 라벨-입력 연결용 고유 접두사
  const { me } = useAuth();
  const printing = usePrinting();   // 인쇄 중에는 날짜 칸의 일정을 모두
  const today = new Date();
  const EVTYPES = names(useConfig<any[]>("event_types", ["업무", "회의", "마감", "출장", "개인", "기타"]));
  // 일정 수정: 교수·행정은 전부 / 개인=작성자 / 구성원 선택=참석(담당)자·작성자 / 전체 구성원=관리자만
  // 삭제: 수정 범위 + 만든 사람(전체 구성원 일정도 올린 사람은 지울 수 있다) — boards 와 같은 규칙
  const isMgr = !!me && (["prof", "staff"].includes(me.role) || !!me.delegated_admin);
  const canEditEvent = (e: Item) => isMgr
    || (e.scope === "개인" && e.by_id === me?.id)
    || (e.scope === "구성원 선택" && ((e.attendees || []).includes(me?.id || "") || e.by_id === me?.id));
  const canDeleteEvent = (e: Item) => canEditEvent(e) || (!!me && e.by_id === me.id);
  const [items, setItems] = useState<Item[]>([]);
  const [users, setUsers] = useState<any[]>([]);
  const [err, setErr] = useState("");
  const [ref, setRef] = useState(new Date(today.getFullYear(), today.getMonth(), 1));
  const [view, setView] = usePref<"month" | "week">("cal_view", "month");
  const [hidden, setHidden] = useState<Record<string, boolean>>({});
  const [dayModal, setDayModal] = useState<string | null>(null);
  const [adding, setAdding] = useState(false);
  const empty = { id: "", title: "", date: ymd(today), end: "", time: "", type: "업무", scope: "개인", attendees: [] as string[], link: "", repeat: "없음", until: "" };
  const [form, setForm] = useState(empty);
  const [detail, setDetail] = useState("");

  function toggleAttendee(uid: string) {
    setForm((f) => ({ ...f, attendees: f.attendees.includes(uid) ? f.attendees.filter((x) => x !== uid) : [...f.attendees, uid] }));
  }
  const uname = useDirectory("");
  // 딥워크 — 평일 같은 시각에 확보해 둔 집중 시간. 일정이 아니라 표시만 한다.
  const [deep] = usePref<{ on: boolean; from: string; to: string }>("deep_work", { on: false, from: "", to: "" });
  const evLabel = (e: Item) => {
    const n = uname(e.by_id || "");
    if (!n) return e.title;
    if (e.src === "leave") return `${n} · ${e.title}`;
    if (e.src === "booking") return `${e.title} · ${n}`;
    return e.title;
  };
  const canSeeLeaveReason = (uid: string) => isMgr || uid === me?.id;

  async function load() {
    setErr("");
    try {
      const out: Item[] = [];
      const evs = (await api.get<any[]>("/boards/events")).data;
      evs.forEach((e) => {
        const span = e.end_date && e.end_date > e.date ? eachDay(e.date, e.end_date) : [e.date];
        span.forEach((d) => out.push({ id: e.id, title: e.title, date: d, time: e.time, type: e.type, scope: e.scope, detail: e.detail, link: e.link, attendees: e.attendees, start: e.date, end: e.end_date || "", src: "event", recurring: e.recurring, by_id: e.by_id,
          repeat: e.repeat || "없음", until: e.until || "", seriesDate: e.series_date || e.date, seriesEnd: e.end_date || "" }));
      });
      try {
        const lvs = (await api.get<any[]>("/attendance/leaves/approved")).data;
        lvs.forEach((l) => eachDay(l.start_date, l.end_date).forEach((d) => out.push({
          id: `lv-${l.id}-${d}`, title: l.type, date: d, type: leaveLayer(l.type), src: "leave",
          by_id: l.uid, start: l.start_date, end: l.end_date,
          detail: canSeeLeaveReason(l.uid) ? l.reason : "",
        })));
      } catch { /* optional */ }
      try {
        const bks = (await api.get<any[]>("/resource/bookings")).data;
        // 여러 날 예약은 기간의 모든 날에 올린다(예전엔 첫날만 보였다)
        bks.forEach((b) => eachDay(b.date, b.end_date || b.date).forEach((d) => out.push({
          id: `bk-${b.id}-${d}`, title: b.resource, date: d, type: "예약", src: "booking",
          time: b.end_date ? "종일" : b.end ? `${b.start}~${b.end}` : (b.start || "종일"), by_id: b.by_id, detail: b.purpose,
        })));
      } catch { /* optional */ }
      // 일정·휴가·예약에 더해 과제·업무 마감도 함께 올린다.
      try {
        const ts = (await api.get<any[]>("/projects/tasks")).data || [];
        ts.forEach((t) => {
          if (!t.due || t.status === "완료") return;
          if (!isMgr && t.assignee_id !== me?.id) return;         // 학생은 본인 업무만
          out.push({
            id: `td-${t.id}`, title: t.title, date: t.due, type: "마감", src: "task",
            by_id: t.assignee_id, detail: "세부업무 마감",
          });
        });
      } catch { /* optional */ }
      // 과제 마일스톤 — 참여 과제(교수·행정·위임은 전체)의 미완료 마일스톤 마감
      try {
        const ms = (await api.get<any[]>("/projects/milestones")).data || [];
        const canOpenProjects = !["staff", "admin"].includes(me?.role || "");   // 행정·관리자는 /projects 화면을 못 연다
        ms.forEach((m) => {
          if (!m.due || m.done) return;
          if (m.project_kind !== "grant" && !canOpenProjects) return;
          out.push({
            id: `ms-${m.id}`, title: `◆ ${m.name}`, date: m.due, type: "마감", src: "milestone",
            by_id: "", detail: `마일스톤 · ${m.project_code}`,
            link: `${m.project_kind === "grant" ? "/grants" : "/projects"}?open=${m.project_id}`,
          });
        });
      } catch { /* optional */ }
      try {
        const mts = (await api.get<any[]>("/boards/meetings")).data || [];
        mts.forEach((m) => (m.actions || []).forEach((a: any) => {
          // 세부업무로 넘어간 액션은 업무 쪽 마감으로 이미 보인다(두 번 뜨고, 업무를 끝내도 액션은 남았다)
          if (!a.due || a.done || a.task_id) return;
          if (!isMgr && a.assignee_id !== me?.id) return;
          out.push({
            id: `ac-${m.id}-${a.id || a.title}`, title: a.title, date: a.due, type: "마감", src: "action",
            by_id: a.assignee_id, detail: `회의록 액션 · ${m.title}`, link: `/meetings?open=${m.id}`,
          });
        }));
      } catch { /* optional */ }
      setItems(out);
    } catch (e) { setErr(apiError(e)); }
  }
  useEffect(() => {
    load();
    api.get<any[]>("/members/users").then((r) => setUsers(r.data)).catch(() => {});
    // 탭 복귀·포커스 시 재조회 — 휴가 승인/취소 등 외부 변경을 실시간 반영
    const onFocus = () => load();
    const onVis = () => { if (document.visibilityState === "visible") load(); };
    window.addEventListener("focus", onFocus);
    document.addEventListener("visibilitychange", onVis);
    return () => { window.removeEventListener("focus", onFocus); document.removeEventListener("visibilitychange", onVis); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  async function save(e: React.FormEvent) {
    e.preventDefault(); setErr("");
    if (!form.title.trim()) return setErr("제목을 입력하세요");
    if (!form.date) return setErr("시작일을 입력하세요");
    const payload = { title: form.title, date: form.date, end_date: form.end && form.end > form.date ? form.end : null, time: form.time, type: form.type, scope: form.scope, detail, link: form.link, repeat: form.repeat, until: form.until || null, attendees: form.scope === "구성원 선택" ? form.attendees : [] };
    try {
      if (form.id) await api.put(`/boards/events/${form.id}`, payload);
      else await api.post("/boards/events", payload);
      setAdding(false); setForm(empty); load();
    } catch (e) { setErr(apiError(e)); }
  }
  async function delEvent(id: string) {
    if (!await confirmDialog("일정을 삭제할까요?", { danger: true, ok: "삭제" })) return;
    try { await api.delete(`/boards/events/${id}`); setDayModal(null); load(); } catch (e) { setErr(apiError(e)); }
  }
  function openNew(date?: string) { setForm({ ...empty, date: date || empty.date }); setDayModal(null); setAdding(true); setDetail(""); }
  function editEvent(it: Item) {
    // 반복 일정은 누른 회차가 아니라 시리즈 전체를 고친다 — 시작일·반복·종료일을 그대로 싣는다.
    // (예전엔 반복을 '없음'으로, 시작일을 그 회차로 바꿔 보내 장소 하나만 고쳐도 반복이 풀리고 지난 회차가 사라졌다)
    const rec = !!it.repeat && it.repeat !== "없음";
    setForm({ id: it.id, title: it.title, date: rec ? (it.seriesDate || it.date) : (it.start || it.date), end: rec ? (it.seriesEnd || "") : (it.end || ""),
      time: it.time || "", type: it.type, scope: it.scope || "개인", attendees: it.attendees || [], link: it.link || "",
      repeat: it.repeat || "없음", until: it.until || "" });
    setDayModal(null); setAdding(true); setDetail(it.detail || "");
  }

  const visible = items.filter((e) => !hidden[e.type]);
  const byDate: Record<string, Item[]> = {};
  visible.forEach((e) => { (byDate[e.date] = byDate[e.date] || []).push(e); });

  const y = ref.getFullYear(), m = ref.getMonth();
  const week = view === "week";
  // 주간 보기는 그 주 7일만, 월간은 6주 격자. 주간에서는 달을 넘나들어도 모두 '이 기간'이다.
  const days = week ? weekDays(ref) : monthDays(y, m);
  const inRange = (d: Date) => week || d.getMonth() === m;
  const step = (n: number) => setRef(week
    ? new Date(ref.getFullYear(), ref.getMonth(), ref.getDate() + n * 7)
    : new Date(y, m + n, 1));
  // 시간 격자 범위 — 그 주 일정이 든 시간대를 감싸되 기본은 8~20시.
  const weekSpans = week ? days.flatMap((d) => (byDate[ymd(d)] || []).map((e) => spanOf(e.time)).filter(Boolean) as [number, number][]) : [];
  const fromH = Math.max(0, Math.min(8, ...weekSpans.map(([a]) => Math.floor(a / 60))));
  const toH = Math.min(24, Math.max(20, ...weekSpans.map(([, b]) => Math.ceil(b / 60))));
  const hours = Array.from({ length: toH - fromH }, (_, i) => fromH + i);
  const heading = week
    ? `${ymd(days[0]).replace(/-/g, ".")} ~ ${ymd(days[6]).replace(/-/g, ".")}`
    : `${y}년 ${m + 1}월`;
  const todayStr = ymd(today);

  return (
    <div data-testid="page-calendar">
      <PageHeader crumb="메인 › 캘린더" title="캘린더" action={
        <button className="btn primary" data-testid="event-add-open" onClick={() => (adding ? setAdding(false) : openNew())}>+ 일정 추가</button>
      } />
      {err && <div className="form-err" data-testid="event-error">{err}</div>}
      {adding && (
        <form className="card" onSubmit={save} data-testid="event-form">
          <div className="bd grid3">
            <div><label htmlFor={`${uid}-1`}>구분</label><select id={`${uid}-1`} data-testid="ev-type" value={form.type} onChange={(e) => setForm({ ...form, type: e.target.value })}>{EVTYPES.map((t) => <option key={t}>{t}</option>)}</select></div>
            <div style={{ gridColumn: "span 2" }}><label htmlFor={`${uid}-2`}>제목<Req/></label><input id={`${uid}-2`} data-testid="ev-title" value={form.title} onChange={(e) => setForm({ ...form, title: e.target.value })} /></div>
            <div><label htmlFor={`${uid}-3`}>시작일<Req/></label><input id={`${uid}-3`} data-testid="ev-date" type="date" value={form.date} onChange={(e) => setForm({ ...form, date: e.target.value })} /></div>
            <div><label htmlFor={`${uid}-4`}>종료일(선택)</label><input id={`${uid}-4`} data-testid="ev-end" type="date" min={form.date} value={form.end} onChange={(e) => setForm({ ...form, end: e.target.value })} /></div>
            <div><label htmlFor={`${uid}-5`}>시간(선택)</label><input id={`${uid}-5`} data-testid="ev-time" type="time" value={form.time} onChange={(e) => setForm({ ...form, time: e.target.value })} /></div>
            <div style={{ gridColumn: "1 / -1", display: "grid", gridTemplateColumns: "1fr 1fr", gap: "0 14px" }}>
              <div><label htmlFor={`${uid}-6`}>반복</label><select id={`${uid}-6`} data-testid="ev-repeat" value={form.repeat} onChange={(e) => setForm({ ...form, repeat: e.target.value })}>{REPEATS.map((r) => <option key={r}>{r}</option>)}</select></div>
              <div><label htmlFor={`${uid}-7`}>참석·공유</label><select id={`${uid}-7`} data-testid="ev-scope" value={form.scope} onChange={(e) => setForm({ ...form, scope: e.target.value })}>{SCOPES.map((s) => <option key={s}>{s}</option>)}</select></div>
            </div>
            {form.repeat !== "없음" && (
              <div style={{ gridColumn: "1 / -1", display: "grid", gridTemplateColumns: "1fr 1fr", gap: "0 14px" }}>
                <div><label htmlFor={`${uid}-8`}>반복 종료일</label><input id={`${uid}-8`} data-testid="ev-until" type="date" value={form.until} onChange={(e) => setForm({ ...form, until: e.target.value })} /></div>
                {form.id && <div className="muted small" data-testid="ev-series-note" style={{ alignSelf: "end", paddingBottom: 10 }}>반복 일정은 모든 회차가 함께 바뀝니다(시작일은 첫 회차).</div>}
              </div>
            )}
            {form.scope === "구성원 선택" && (
              <div style={{ gridColumn: "1 / -1" }}>
                <label>구성원 선택{form.attendees.length ? ` · ${form.attendees.length}명` : ""}</label>
                <div className="fchips" data-testid="ev-attendees">
                  {selectable(users, form.attendees).filter((u) => u.role !== "admin").map((u) => <button type="button" key={u.id} className={"chip" + (form.attendees.includes(u.id) ? " on" : "")} onClick={() => toggleAttendee(u.id)}>{u.name}</button>)}
                  {!users.length && <span className="muted small">구성원 목록을 불러오는 중…</span>}
                </div>
              </div>
            )}
            <div style={{ gridColumn: "1 / -1" }}><label htmlFor={`${uid}-9`}>링크(선택)</label><input id={`${uid}-9`} data-testid="ev-link" type="url" placeholder="https://… 관련 자료·회의 링크" value={form.link} onChange={(e) => setForm({ ...form, link: e.target.value })} /></div>
            <div style={{ gridColumn: "1 / -1" }}><label>상세(선택)</label><HtmlEditor value={detail} onChange={setDetail} testid="ev-detail" minHeight={120} /></div>
          </div>
          <div className="bd" style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
            <button className="btn primary" data-testid="event-add-submit">{form.id ? "저장" : "추가"}</button>
            <button type="button" className="btn ghost" onClick={() => { setAdding(false); setForm(empty); }}>취소</button>
            <MentorButton feature="schedule" label="마일스톤 제안" collect={() => ({
              title: form.title,
              body: detail.replace(/<[^>]*>/g, " ").replace(/\s+/g, " ").trim(),
              context: { 구분: form.type, 시작: form.date, 종료: form.end || form.date, 오늘: todayKST() },
            })} />
          </div>
        </form>
      )}

      <div className="callayout">
        <Card title={heading} extra={
          <span style={{ display: "flex", gap: 6, alignItems: "center" }}>
            <span style={{ display: "flex", gap: 4, marginRight: 4 }}>
              <button className={"btn sm " + (week ? "ghost" : "primary")} data-testid="cal-view-month" onClick={() => setView("month")}>월간</button>
              <button className={"btn sm " + (week ? "primary" : "ghost")} data-testid="cal-view-week" onClick={() => setView("week")}>주간</button>
            </span>
            <button className="btn ghost sm" data-testid="cal-prev" onClick={() => step(-1)}>◀</button>
            <button className="btn ghost sm" onClick={() => setRef(week ? new Date(today) : new Date(today.getFullYear(), today.getMonth(), 1))}>오늘</button>
            <button className="btn ghost sm" data-testid="cal-next" onClick={() => step(1)}>▶</button>
          </span>
        }>
          {week ? (
            <div className="wk" data-testid="cal-week" style={{ ["--wk-h" as any]: `${HOUR_PX}px` }}>
              <div className="wk-row wk-head">
                <div className="wk-gut" />
                {days.map((d, i) => (
                  <div key={i} className={"wk-dow" + (ymd(d) === todayStr ? " today" : "")}
                    onClick={() => setDayModal(ymd(d))}>{d.getDate()}일 ({["일", "월", "화", "수", "목", "금", "토"][d.getDay()]})</div>
                ))}
              </div>
              {/* 시간이 없는 일정(연차·마감 등)은 위에 따로 모은다 — 격자 어디에도 놓을 수 없다 */}
              <div className="wk-row wk-allday">
                <div className="wk-gut">하루 종일</div>
                {days.map((d, i) => (
                  <div key={i} className="wk-col" onClick={() => setDayModal(ymd(d))}>
                    {(byDate[ymd(d)] || []).filter((e) => !spanOf(e.time)).map((e) => (
                      <span key={e.id} className="ev" style={{ background: TCOL[e.type] || "#5a6478" }} title={evLabel(e)}>{e.title}</span>
                    ))}
                  </div>
                ))}
              </div>
              <div className="wk-row wk-body" style={{ height: hours.length * HOUR_PX }}>
                <div className="wk-gut">
                  {hours.map((h) => <div key={h} className="wk-hour">{h === 12 ? "정오" : h < 12 ? `오전 ${h}시` : `오후 ${h - 12}시`}</div>)}
                </div>
                {days.map((d, i) => {
                  const ds = ymd(d);
                  // lanesOf 는 s(시작)·e(끝) 분으로 겹침을 본다. 일정 자체는 ev 로 들고 다닌다.
                  const timed = (byDate[ds] || []).flatMap((it) => { const sp = spanOf(it.time); return sp ? [{ ev: it, s: sp[0], e: sp[1] }] : []; });
                  return (
                    <div key={i} className={"wk-col wk-day" + (ds === todayStr ? " today" : "")} onClick={() => setDayModal(ds)}>
                      {lanesOf(timed).map((x) => (
                        <span key={x.ev.id} className="ev wk-ev" title={evLabel(x.ev)}
                          style={{ background: TCOL[x.ev.type] || "#5a6478",
                            top: (x.s - fromH * 60) / 60 * HOUR_PX,
                            height: Math.max(20, (x.e - x.s) / 60 * HOUR_PX - 2),
                            left: `calc(${(x.lane / x.lanes) * 100}% + 2px)`, width: `calc(${100 / x.lanes}% - 4px)` }}>
                          {x.ev.time?.slice(0, 5)} {x.ev.title}
                        </span>
                      ))}
                    </div>
                  );
                })}
              </div>
            </div>
          ) : (
          <div className="cal" data-testid="cal-grid">
            {["일", "월", "화", "수", "목", "금", "토"].map((d) => <div className="dow" key={d}>{d}</div>)}
            {days.map((d, i) => {
              const ds = ymd(d); const inMonth = inRange(d); const evs = byDate[ds] || [];
              const cap = week ? evs.length : 4;      // 주간은 칸이 넓어 다 보여 준다
              return (
                <div key={i} className={"day" + (!inMonth ? " off" : "") + (ds === todayStr ? " today" : "")} onClick={() => inMonth && setDayModal(ds)}>
                  <div className="dn">{d.getDate()}</div>
                  {deep?.on && inMonth && d.getDay() !== 0 && d.getDay() !== 6 && (
                    <span className="ev deep" title={`딥워크 ${deep.from}~${deep.to}`}>🎧 {deep.from}~{deep.to}</span>
                  )}
                  {(printing ? evs : evs.slice(0, cap)).map((e) => <span key={e.id} className="ev" style={{ background: TCOL[e.type] || "#5a6478" }} title={evLabel(e)}>{e.recurring ? "🔁 " : ""}{evLabel(e)}</span>)}
                  {!printing && evs.length > cap && <span className="more">+{evs.length - cap}건</span>}
                </div>
              );
            })}
          </div>
          )}
        </Card>

        {/* 제목 없이 토글만 — 무엇을 켜고 끄는지는 항목 이름으로 충분하다 */}
        <Card>
          <div className="layer-rows">
            {LAYERS.map((t) => (
              <div className="layer-row" key={t}>
                <span className="layer-dot" style={{ background: TCOL[t] || "#5a6478" }} />
                <span>{t}</span>
                <button className={"switch" + (!hidden[t] ? " on" : "")} data-testid={`layer-${t}`} onClick={() => setHidden((l) => ({ ...l, [t]: !l[t] }))} />
              </div>
            ))}
          </div>
        </Card>
      </div>

      {dayModal && (
        <div className="modal-ovl" onClick={(e) => { if (e.target === e.currentTarget) setDayModal(null); }}>
          <div className="modal" data-testid="day-modal">
            <div className="modal-h"><b>{dayModal} 일정 <span className="muted small" style={{ fontWeight: 400 }}>· {(byDate[dayModal] || []).length}건</span></b><button className="btn ghost sm" onClick={() => setDayModal(null)}>✕</button></div>
            <div className="modal-b" style={{ display: "flex", flexDirection: "column", gap: 10 }}>
              {(byDate[dayModal] || []).map((e) => {
                const col = TCOL[e.type] || "#5a6478";
                return (
                  <div key={e.id} style={{ border: "1px solid var(--line)", borderLeft: `3px solid ${col}`, borderRadius: 10, padding: "12px 14px", background: "var(--soft)" }}>
                    <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", gap: 10 }}>
                      <div style={{ minWidth: 0 }}>
                        <div style={{ fontWeight: 700, fontSize: 14.5, lineHeight: 1.3 }}>{e.recurring ? "🔁 " : ""}{evLabel(e)}</div>
                        <div style={{ display: "flex", alignItems: "center", gap: 8, marginTop: 6, flexWrap: "wrap" }}>
                          <span className="badge" style={{ background: col + "1f", color: col }}>{e.type}</span>
                          {e.time && <span className="muted small">🕘 {e.time}</span>}
                          {e.scope && <span className="muted small">{e.scope}</span>}
                        </div>
                        {e.end && e.start && e.end > e.start && <div className="muted small" style={{ marginTop: 4 }}>📅 {e.start} ~ {e.end}</div>}
                        {e.attendees && e.attendees.length > 0 && <div className="muted small" style={{ marginTop: 4 }}>👥 {e.attendees.map((id) => uname(id) || id.slice(0, 6)).join(", ")}</div>}
                      </div>
                      {e.src === "event" && canDeleteEvent(e) && <div style={{ display: "flex", gap: 6, flexShrink: 0 }}>
                        {canEditEvent(e) && <button className="btn ghost sm" data-testid={`ev-edit-${e.id}`} onClick={() => editEvent(e)}>수정</button>}
                        <button className="del-link" data-testid={`ev-del-${e.id}`} onClick={() => delEvent(e.id)}>삭제</button>
                      </div>}
                    </div>
                    {e.detail && <div className="small" style={{ marginTop: 10, lineHeight: 1.6, color: "var(--ink)" }} dangerouslySetInnerHTML={{ __html: richHtml(e.detail) }} />}
                    {e.link && <div style={{ marginTop: 10 }}><a className="btn ghost sm" href={safeLink(e.link)} target="_blank" rel="noreferrer" style={{ textDecoration: "none" }}>🔗 링크 열기</a></div>}
                  </div>
                );
              })}
              {!(byDate[dayModal] || []).length && <div className="muted" style={{ padding: 24, textAlign: "center" }}>등록된 일정이 없습니다</div>}
              <button className="btn primary sm" style={{ marginTop: 4, alignSelf: "flex-start" }} onClick={() => openNew(dayModal)}>+ 이 날짜에 추가</button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
