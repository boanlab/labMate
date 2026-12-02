import { useEffect, useState, useId } from "react";
import { useDirectory } from "../api/directory";
import { todayKST } from "../lib/date";
import { api, apiError } from "../api/client";
import { Chips, formSnapshot, confirmDiscard } from "../ui/kit";
import { useColumnResize, useTableSort } from "../ui/tableTools";
import { useAuth } from "../auth/AuthContext";
import { useConfig } from "../api/config";
import { confirmDialog } from "../ui/dialog";

interface Bk { id: string; resource: string; date: string; end_date: string | null; start: string; end: string; purpose: string; by_id: string; }
const RESOURCES_FB = ["세미나실", "회의실", "GPU 서버", "공용 워크스테이션", "실험장비"];

/** 반복 예약 날짜 — 시작일부터 step 일마다, 종료일까지(포함). 날짜 문자열(YYYY-MM-DD)로 계산해 시간대 영향 없음. */
function repeatDates(from: string, until: string, step: number): string[] {
  const out: string[] = [];
  const d = new Date(from + "T00:00:00Z");
  const end = new Date(until + "T00:00:00Z");
  for (let k = 0; d <= end && k < 200; k++) { out.push(d.toISOString().slice(0, 10)); d.setUTCDate(d.getUTCDate() + step); }
  return out;
}

export default function Booking() {
  const tableRef = useColumnResize("booking");   // 컬럼 폭 조절
  const sort = useTableSort(null, "booking");   // 머리글 클릭 정렬
  const uid = useId();   // 라벨-입력 연결용 고유 접두사
  const { me } = useAuth();
  const RESOURCE_MASTERS = useConfig<string[]>("booking_resources", RESOURCES_FB);
  const [items, setItems] = useState<Bk[]>([]);
  const [users, setUsers] = useState<{ id: string; name: string }[]>([]);
  const [bookableAssets, setBookableAssets] = useState<string[]>([]);   // 자산에서 '예약 대상'으로 표시한 장비
  const [err, setErr] = useState("");
  const [adding, setAdding] = useState(false);
  const [editId, setEditId] = useState("");
  const today = todayKST();
  const empty = { resource: "세미나실", date: today, end_date: "", start: "10:00", end: "11:00", purpose: "", repeat: "없음", until: "" };
  const [notice, setNotice] = useState("");      // 반복 예약 결과(몇 건 잡혔고 어느 날이 겹쳤는지)
  const [form, setForm] = useState(empty);
  const multiDay = !!form.end_date && form.end_date > form.date;   // 종료일이 있으면 여러 날 예약
  const [snap, setSnap] = useState("");   // 폼 초기 상태 — 작성 중 이탈 경고 판정용
  const [view, setView] = useState<"예정" | "지난" | "전체">("예정");   // 예약 화면의 관심사는 '앞으로'다
  const [resFilter, setResFilter] = useState("전체");
  const RESOURCES = [...new Set([...RESOURCE_MASTERS, ...bookableAssets])];
  // 본인 예약 또는 조정 권한자(교수·행정·위임) — 서버 _can_edit_booking 과 같은 기준
  const canEdit = (b: Bk) => !!me && (b.by_id === me.id || ["prof", "staff"].includes(me.role) || !!me.delegated_admin);
  const uname = useDirectory();

  // 정렬 — 예정은 가까운 순, 지난 예약은 최근 순. 기본 뷰는 '예정'.
  const key = (b: Bk) => `${b.date} ${b.start}`;
  // 끝난 시점 기준 — 여러 날 예약이 진행 중인데 '지난' 탭으로 가지 않게(종일·여러 날은 그날 끝까지)
  const endKey = (b: Bk) => `${b.end_date || b.date} ${b.end_date || !b.end ? "24:00" : b.end}`;
  const nowHM = new Date().toLocaleTimeString("en-GB", { timeZone: "Asia/Seoul", hour: "2-digit", minute: "2-digit" });   // KST(브라우저 시간대와 무관)
  const isPast = (b: Bk) => endKey(b) <= `${today} ${nowHM}`;
  const upcoming = items.filter((b) => !isPast(b)).sort((a, c) => key(a).localeCompare(key(c)));
  const past = items.filter(isPast).sort((a, c) => key(c).localeCompare(key(a)));
  const byView = view === "예정" ? upcoming : view === "지난" ? past : [...upcoming, ...past];
  const shown = sort.apply(byView.filter((b) => resFilter === "전체" || b.resource === resFilter),
    { resource: (b) => b.resource, date: (b) => `${b.date} ${b.start}`, time: (b) => b.start,
      by: (b) => uname(b.by_id), purpose: (b) => b.purpose });

  const [loaded, setLoaded] = useState(false);   // 첫 조회 완료 여부 — "없음"과 "불러오는 중"을 구분
  async function load() {
    try {
      setItems((await api.get<Bk[]>("/resource/bookings")).data);
      api.get<{ id: string; name: string }[]>("/members/users").then((r) => setUsers(r.data)).catch(() => {});
      // 예약 대상 = 마스터데이터 목록 + 자산에서 예약 가능으로 표시한 장비
      api.get<any[]>("/resource/assets")
        .then((r) => setBookableAssets((r.data || []).filter((a) => a.bookable).map((a) => a.name)))
        .catch(() => {});
    } catch (e) { setErr(apiError(e)); } finally { setLoaded(true); }
  }
  useEffect(() => { load(); }, []);

  function openNew() { setEditId(""); setForm(empty); setAdding(true); setSnap(formSnapshot(empty)); setNotice(""); }
  function closeForm() { setAdding(false); setEditId(""); setForm(empty); setSnap(""); }
  // 상단 토글 — 작성 중이면 확인 후 닫는다
  async function toggleForm() {
    if (!adding) return openNew();
    if (!(await confirmDiscard(formSnapshot(form) !== snap))) return;
    closeForm();
  }
  function startEdit(b: Bk) { const f = { resource: b.resource, date: b.date, end_date: b.end_date || "", start: b.start, end: b.end, purpose: b.purpose, repeat: "없음", until: "" }; setEditId(b.id); setForm(f); setAdding(true); setSnap(formSnapshot(f)); }

  async function add(e: React.FormEvent) {
    e.preventDefault(); setErr("");
    // 종료가 시작보다 빠르면 길이가 음수인 예약이 만들어진다 — 저장 전에 막는다.
    if (!form.date) return setErr("시작일을 선택하세요");
    if (multiDay) {
      if (form.end_date < form.date) return setErr("종료일이 시작일보다 빠릅니다");
    } else if (form.start || form.end) {            // 시간을 비우면 하루 종일(서버도 같은 규칙)
      if (!form.start || !form.end) return setErr("시작·종료 시간을 함께 입력하거나 둘 다 비우세요(종일)");
      if (form.end <= form.start) return setErr("종료 시간이 시작 시간보다 빠르거나 같습니다");
    }
    if (!editId && form.date < today) return setErr("지난 날짜는 예약할 수 없습니다");
    const repeating = !editId && !multiDay && form.repeat !== "없음";
    if (repeating && (!form.until || form.until <= form.date)) return setErr("반복 종료일을 시작일 뒤로 정하세요");
    setNotice("");
    // 여러 날 예약은 시간이 의미가 없다 — 비워 보내 목록·충돌 검사가 헷갈리지 않게 한다.
    const { repeat: _r, until: _u, ...base } = form;
    const payload = multiDay ? { ...base, start: "", end: "" } : { ...base, end_date: null };
    if (repeating) {
      // 반복 예약(매주·격주) — 날짜마다 따로 잡는다. 겹치는 날만 건너뛰고 나머지는 잡은 뒤 알려 준다.
      const dates = repeatDates(form.date, form.until, form.repeat === "격주" ? 14 : 7);
      if (dates.length > 60) return setErr("반복 예약은 한 번에 60회까지 잡을 수 있습니다 — 종료일을 줄이세요");
      const failed: string[] = [];
      for (const d of dates) {
        try { await api.post("/resource/bookings", { ...payload, date: d }); }
        catch (e) { failed.push(`${d}(${apiError(e)})`); }
      }
      const ok = dates.length - failed.length;
      if (ok) { setAdding(false); setForm(empty); }
      setNotice(`${form.resource} ${form.repeat} 반복 예약 ${ok}건을 잡았습니다` + (failed.length ? ` — 잡지 못한 날 ${failed.length}건: ${failed.join(", ")}` : ""));
      load();
      return;
    }
    try {
      if (editId) await api.patch(`/resource/bookings/${editId}`, payload);
      else await api.post("/resource/bookings", payload);
      setAdding(false); setEditId(""); setForm(empty); load();
    } catch (e) { setErr(apiError(e)); }
  }
  async function del(b: Bk): Promise<boolean> {
    const when = b.end_date && b.end_date > b.date ? `${b.date} ~ ${b.end_date}` : `${b.date} ${b.start}~${b.end}`;
    if (!await confirmDialog(`${b.resource} 예약(${when})을 삭제할까요?`, { danger: true, ok: "삭제" })) return false;
    try { await api.delete(`/resource/bookings/${b.id}`); load(); return true; }
    catch (e) { setErr(apiError(e)); return false; }
  }

  return (
    <div data-testid="page-booking">
      <div className="page-head">
        <div><div className="crumb">업무 › 자원예약</div><h1>자원예약</h1></div>
        <button className={"btn " + (adding ? "ghost" : "primary")} data-testid="booking-add-open" onClick={toggleForm}>{adding ? "닫기" : "+ 예약"}</button>
      </div>
      {err && <div className="form-err" data-testid="booking-error">{err}</div>}
      {notice && <div className="io" data-testid="booking-notice" style={{ whiteSpace: "normal" }}>{notice}</div>}
      {adding && (
        <form className="card" onSubmit={add} data-testid="booking-form">
          {editId && <div className="card-h"><b>예약 수정</b></div>}
          <div className="bd grid2">
            <div style={{ gridColumn: "1 / -1" }}><label htmlFor={`${uid}-1`}>자원</label><select id={`${uid}-1`} data-testid="bk-resource" value={form.resource} onChange={(e) => setForm({ ...form, resource: e.target.value })}>{[...RESOURCES, ...(form.resource && !RESOURCES.includes(form.resource) ? [form.resource] : [])].map((r) => <option key={r}>{r}</option>)}</select></div>
            <div><label htmlFor={`${uid}-2`}>시작일</label><input id={`${uid}-2`} data-testid="bk-date" type="date" min={editId ? undefined : today} value={form.date} onChange={(e) => setForm({ ...form, date: e.target.value })} /></div>
            {/* 여러 날 빌리는 자원(장비 등)은 종료일을 준다. 비우면 하루짜리다. */}
            <div><label htmlFor={`${uid}-6`}>종료일 <span className="muted small">(여러 날 빌릴 때만)</span></label>
              <input id={`${uid}-6`} data-testid="bk-end-date" type="date" min={form.date} value={form.end_date}
                onChange={(e) => setForm({ ...form, end_date: e.target.value })} /></div>
            {multiDay ? (
              <div style={{ gridColumn: "1 / -1" }} className="muted small" data-testid="bk-allday">
                {form.date} ~ {form.end_date} · 이 기간 동안 종일 잡힙니다(시간 지정 없음)
              </div>
            ) : (<>
              <div><label htmlFor={`${uid}-3`}>시작</label><input id={`${uid}-3`} type="time" data-testid="bk-start" value={form.start} onChange={(e) => setForm({ ...form, start: e.target.value })} /></div>
              <div><label htmlFor={`${uid}-4`}>종료</label><input id={`${uid}-4`} type="time" data-testid="bk-end" value={form.end} onChange={(e) => setForm({ ...form, end: e.target.value })} /></div>
              <div style={{ gridColumn: "1 / -1" }} className="muted small">시간을 둘 다 비우면 하루 종일 예약입니다.</div>
              {!editId && (<>
                <div><label htmlFor={`${uid}-7`}>반복</label>
                  <select id={`${uid}-7`} data-testid="bk-repeat" value={form.repeat} onChange={(e) => setForm({ ...form, repeat: e.target.value })}>
                    {["없음", "매주", "격주"].map((r) => <option key={r}>{r}</option>)}</select></div>
                {form.repeat !== "없음" && <div><label htmlFor={`${uid}-8`}>반복 종료일</label>
                  <input id={`${uid}-8`} data-testid="bk-until" type="date" min={form.date} value={form.until} onChange={(e) => setForm({ ...form, until: e.target.value })} /></div>}
                {form.repeat !== "없음" && form.until > form.date && <div style={{ gridColumn: "1 / -1" }} className="muted small" data-testid="bk-repeat-hint">
                  {repeatDates(form.date, form.until, form.repeat === "격주" ? 14 : 7).length}회 예약합니다. 다른 예약과 겹치는 날은 건너뛰고 알려 드려요.</div>}
              </>)}
            </>)}
            <div style={{ gridColumn: "1 / -1" }}><label htmlFor={`${uid}-5`}>용도</label><input id={`${uid}-5`} data-testid="bk-purpose" value={form.purpose} onChange={(e) => setForm({ ...form, purpose: e.target.value })} /></div>
          </div>
          <div className="bd" style={{ display: "flex", gap: 8, alignItems: "center" }}>
            <button className="btn primary" data-testid="booking-add-submit">{editId ? "저장" : "예약"}</button>
            <button type="button" className="btn ghost" onClick={toggleForm}>취소</button>
            {editId && <button type="button" data-testid="bk-del" onClick={async () => { const b = items.find((x) => x.id === editId); if (b && await del(b)) closeForm(); }}
              style={{ marginLeft: "auto", background: "none", border: "none", color: "var(--bad-text)", fontSize: 11.5, textDecoration: "underline", cursor: "pointer", opacity: 0.85 }}>삭제</button>}
          </div>
        </form>
      )}
      <div className="tbar">
        <Chips testid="bk-view" value={view} onChange={(v) => setView(v as any)}
          items={[{ key: "예정", count: upcoming.length }, { key: "지난", count: past.length }, { key: "전체", count: items.length }]} />
        <select aria-label="자원 필터" data-testid="bk-res-filter" value={resFilter} onChange={(e) => setResFilter(e.target.value)} style={{ width: "auto", margin: 0 }}>
          {["전체", ...RESOURCES].map((r) => <option key={r}>{r}</option>)}
        </select>
        <span className="muted small" style={{ marginLeft: "auto" }}>{shown.length}건</span>
      </div>
      <div className="card">
        <table ref={tableRef} className="tbl fit" data-testid="booking-table">
          <thead><tr>
            <th {...sort.th("resource")} style={{ width: 180 }}>자원{sort.mark("resource")}</th>
            <th {...sort.th("date")} style={{ width: 128 }}>일자{sort.mark("date")}</th>
            <th {...sort.th("time")} style={{ width: 116 }}>시간{sort.mark("time")}</th>
            <th {...sort.th("by", "hide-sm")} style={{ width: 92 }}>예약자{sort.mark("by")}</th>
            <th {...sort.th("purpose", "hide-sm")}>용도{sort.mark("purpose")}</th>
            <th className="hide-sm" style={{ width: 124 }}>작업</th>
          </tr></thead>
          <tbody>
            {shown.map((b) => (
              // 휴대폰에서는 용도·작업 열을 숨기고, 내가 고칠 수 있는 예약은 행을 눌러 바로 수정한다(버튼이 화면 밖에 있었다)
              <tr key={b.id} data-testid={`bk-row-${b.id}`} className={canEdit(b) ? "bk-row-edit" : undefined}
                onClick={() => { if (canEdit(b) && window.matchMedia("(max-width: 560px)").matches) startEdit(b); }}
                style={b.date === today ? { background: "var(--bsoft)" } : undefined}>
                <td className="wrap-sm">{b.resource}{canEdit(b) && <span className="show-sm muted small"> · 수정 ›</span>}{b.purpose && <div className="show-sm muted small">{b.purpose}</div>}</td>
                <td>{b.end_date && b.end_date > b.date ? `${b.date} ~ ${b.end_date}` : b.date}{b.date === today && <span className="badge s-ok" style={{ marginLeft: 6 }}>오늘</span>}</td>
                <td>{b.end_date && b.end_date > b.date ? <span className="muted">종일</span> : `${b.start}~${b.end}`}</td><td className="hide-sm">{uname(b.by_id)}</td><td className="hide-sm">{b.purpose}</td>
                <td className="hide-sm" style={{ whiteSpace: "nowrap" }}>
                  {canEdit(b)
                    ? <button className="btn ghost sm" data-testid={`bk-edit-${b.id}`} onClick={() => startEdit(b)}>수정</button>
                    : <span className="muted small">—</span>}
                </td>
              </tr>
            ))}
            {!shown.length && (
              <tr><td colSpan={6} className="muted" style={{ textAlign: "center", padding: 20 }}>
                {items.length === 0
                  ? <>아직 등록된 예약이 없습니다 — 위 <b>+ 예약</b>으로 세미나실·장비를 잡아보세요.</>
                  : view === "예정" ? "예정된 예약이 없습니다 — 지금 비어 있습니다." : "해당 조건의 예약이 없습니다."}
              </td></tr>
            )}
          </tbody>
        </table>
      </div>
    </div>
  );
}
