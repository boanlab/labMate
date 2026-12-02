import { useEffect, useState } from "react";
import { pageSlice, usePrinting } from "../ui/print";
import { useDirectory } from "../api/directory";
import { api, apiError } from "../api/client";
import { dateKST } from "../lib/date";
import { useAuth } from "../auth/AuthContext";
import { useColumnResize, useTableSort } from "../ui/tableTools";
import { alertDialog, confirmDialog, promptDialog } from "../ui/dialog";
import { todayKST } from "../lib/date";

interface Att { id: string; uid: string; date: string; check_in: string; check_out: string; status: string; note: string; work_min?: number; session_start?: string; corrected?: boolean; }

const nowHM = () => new Date().toLocaleTimeString("en-GB", { timeZone: "Asia/Seoul", hour: "2-digit", minute: "2-digit" });
// 끝이 시작보다 앞서면 자정을 넘긴 것으로 본다(23:00~01:00 = 120분).
const minsBetween = (s: string, e: string) => { if (!s || !e) return 0; const d = (+e.slice(0, 2) * 60 + +e.slice(3, 5)) - (+s.slice(0, 2) * 60 + +s.slice(3, 5)); return d < 0 ? d + 1440 : d; };
// 근무시간 = 세션별 실근무 누적 + 지금 진행 중인 세션. 자리비움 구간은 빠진다.
const workMin = (a: { check_in?: string; check_out?: string; work_min?: number; session_start?: string }) => {
  if (!a.check_in) return 0;
  const acc = a.work_min || 0;
  const live = a.session_start ? minsBetween(a.session_start, nowHM()) : 0;
  if (acc || live) return acc + live;
  return minsBetween(a.check_in, a.check_out || "");   // 세션 기록 이전의 옛 자료
};
const fmtWork = (m: number) => m ? `${Math.floor(m / 60)}시간 ${m % 60}분` : "—";
interface Log { id: string; att_id: string; target_uid: string; by_id: string; before: any; after: any; reason: string; at?: string; }
interface Req { id: string; uid: string; date: string; check_in: string; check_out: string; requested_status: string; reason: string; status: string; decided_by: string; decided_at: string; decide_note: string; }

const REQB: Record<string, string> = { "대기": "s-wait", "승인": "s-ok", "반려": "s-bad" };
const PAGE = 10;
function Pager({ page, max, set }: { page: number; max: number; set: (p: number) => void }) {
  if (max <= 0) return null;
  return (
    <div className="pager" style={{ padding: 10 }}>
      <button className="btn ghost sm" disabled={page === 0} onClick={() => set(page - 1)}>◀</button>
      <span>{page + 1} / {max + 1}</span>
      <button className="btn ghost sm" disabled={page >= max} onClick={() => set(page + 1)}>▶</button>
    </div>
  );
}

export default function AttendanceAdmin() {
  const { me } = useAuth();
  // 근태 관리 — 지도교수·행정(+위임). 서버 HR_ADMIN 과 같은 범위(예전엔 화면만 교수 전용이었다)
  const isProf = !!me && (["prof", "staff"].includes(me.role) || !!me.delegated_admin);
  const [bals, setBals] = useState<{ uid: string; granted: number; used: number }[]>([]);
  const [leavesToday, setLeavesToday] = useState<any[]>([]);
  const [fix, setFix] = useState({ uid: "", date: todayKST(), check_in: "", check_out: "", status: "퇴근", reason: "" });
  const [users, setUsers] = useState<any[]>([]);
  const [atts, setAtts] = useState<Att[]>([]);
  const [logs, setLogs] = useState<Log[]>([]);
  const [reqs, setReqs] = useState<Req[]>([]);
  const [uid, setUid] = useState("");
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const [err, setErr] = useState("");
  const [reqPage, setReqPage] = useState(0);
  const [attPage, setAttPage] = useState(0);
  const [logPage, setLogPage] = useState(0);
  const [reqQ, setReqQ] = useState("");
  const [logQ, setLogQ] = useState("");
  useEffect(() => setReqPage(0), [reqQ]);
  useEffect(() => setLogPage(0), [logQ]);

  const members = users.filter((u) => !["admin", "prof"].includes(u.role));   // 근태 기록 대상만
  const uname = useDirectory();
  const pendingReqs = reqs.filter((r) => r.status === "대기");

  async function loadBase() {
    try {
      setUsers((await api.get<any[]>("/members/users")).data);
      setReqs((await api.get<Req[]>("/attendance/attendance/correct-requests")).data);
      setLogs((await api.get<Log[]>("/attendance/attendance/logs")).data);
      setBals((await api.get<any[]>("/attendance/leaves/balances")).data);
      const t = todayKST();   // 오늘 휴가자 — 근태 기록이 없어도 '미체크'가 아니라 휴가로 보이게
      setLeavesToday(((await api.get<any[]>("/attendance/leaves/approved")).data || []).filter((l) => l.start_date <= t && l.end_date >= t));
    } catch (e) { setErr(apiError(e)); }
  }
  async function loadAtts() {
    try {
      const qs = new URLSearchParams();
      if (uid) qs.set("uid", uid);
      if (from) qs.set("date_from", from);
      if (to) qs.set("date_to", to);
      setAtts((await api.get<Att[]>(`/attendance/attendance/all?${qs.toString()}`)).data);
    } catch (e) { setErr(apiError(e)); }
  }
  useEffect(() => { if (isProf) { loadBase(); } }, [isProf]);
  useEffect(() => { if (isProf) loadAtts(); /* eslint-disable-next-line */ }, [uid, from, to, isProf]);

  async function editBalance(u: any) {
    const b = bals.find((x) => x.uid === u.id) || { granted: 15, used: 0 };
    const g = await promptDialog(`${u.name} 부여 연차(일)`, String(b.granted), { title: "연차 조정" });
    if (g === null) return;
    const used = await promptDialog(`${u.name} 사용 연차(일)`, String(b.used), { title: "연차 조정" });
    if (used === null) return;
    const reason = await promptDialog("조정 사유(필수)", "", { title: "연차 조정" });
    if (!reason?.trim()) return setErr("조정 사유를 입력하세요");
    try { await api.patch(`/attendance/leaves/balances/${u.id}`, { granted: Number(g), used: Number(used), reason }); loadBase(); }
    catch (e) { setErr(apiError(e)); }
  }
  async function resetYear() {
    // 대상 연도: 12월에 누르면 다음 해(미리 준비), 그 외엔 올해. 기본 부여 일수는 설정값
    const t = todayKST(); const target = Number(t.slice(5, 7)) === 12 ? Number(t.slice(0, 4)) + 1 : Number(t.slice(0, 4));
    let def = "15";
    try { def = String((await api.get<any>("/attendance/config")).data?.annual_leave_default ?? 15); } catch { /* 기본값 */ }
    const g = await promptDialog(`${target}년 연차 초기화\n부여 연차(일) — 비우면 구성원별로 조정해 둔 부여 일수를 그대로 둡니다.\n사용 일수는 ${target}년에 걸친 승인 휴가만 남깁니다.`, def, { title: "연차 연도 초기화" });
    if (g === null) return;
    const keep = !g.trim();
    if (!await confirmDialog(`모든 구성원의 ${target}년 연차를 초기화할까요?`, { detail: `부여 ${keep ? "개인별 값 유지" : `${Number(g)}일`} · 사용은 ${target}년 승인 휴가만 셉니다.`, danger: true, ok: "초기화" })) return;
    try {
      const q = keep ? `keep_granted=true` : `granted=${Number(g)}`;
      const r = await api.post<{ detail: string }>(`/attendance/leaves/balances/reset-year?year=${target}&${q}`); setErr(""); alertDialog(r.data.detail); loadBase();
    } catch (e) { setErr(apiError(e)); }
  }
  async function submitFix() {
    if (!fix.uid || !fix.reason.trim()) return setErr("대상과 보정 사유를 입력하세요");
    try { await api.post("/attendance/attendance/correct", fix); setFix({ ...fix, reason: "" }); loadBase(); loadAtts(); }
    catch (e) { setErr(apiError(e)); }
  }
  async function decideReq(r: Req, decision: string) {
    try { await api.post(`/attendance/attendance/correct-requests/${r.id}/decide?decision=${encodeURIComponent(decision)}`); loadBase(); loadAtts(); }
    catch (e) { setErr(apiError(e)); }
  }

  const logDate = (l: Log) => dateKST(l.at);
  const sortedLogs = [...logs].sort((a, b) => logDate(b).localeCompare(logDate(a)))
    .filter((l) => !logQ.trim() || `${uname(l.target_uid)} ${uname(l.by_id)} ${l.reason || ""}`.toLowerCase().includes(logQ.trim().toLowerCase()));
  const shownAtts = atts;
  const reqHist = reqs.filter((r) => r.status !== "대기")
    .filter((r) => !reqQ.trim() || `${uname(r.uid)} ${r.reason || ""} ${r.date}`.toLowerCase().includes(reqQ.trim().toLowerCase()));
  const reqMax = Math.max(0, Math.ceil(reqHist.length / 3) - 1), reqPg = Math.min(reqPage, reqMax);
  const pendRef = useColumnResize("aa-pending");
  const histRef = useColumnResize("aa-req-history");
  const attRef = useColumnResize("aa-table");
  const logRef = useColumnResize("aa-logs");
  const pendSort = useTableSort(null, "aa-pending");
  const histSort = useTableSort(null, "aa-req-history");
  const attSort = useTableSort(null, "aa-table");
  const logSort = useTableSort(null, "aa-logs");
  const REQ_ACC = {
    who: (r: Req) => uname(r.uid), date: (r: Req) => r.date,
    req: (r: Req) => r.requested_status, reason: (r: Req) => r.reason, status: (r: Req) => r.status,
  };
  const pendView = pendSort.apply(pendingReqs, REQ_ACC);
  const histView = histSort.apply(reqHist, REQ_ACC);
  const attView = attSort.apply(shownAtts, {
    date: (a) => a.date, who: (a) => uname(a.uid), status: (a) => a.status,
    in: (a) => a.check_in || "", out: (a) => a.check_out || "", work: (a) => workMin(a), note: (a) => a.note || "",
  });
  const logView = logSort.apply(sortedLogs, {
    at: (l) => logDate(l), target: (l) => uname(l.target_uid), by: (l) => uname(l.by_id),
    chg: (l) => `${l.after?.status || ""} ${l.after?.check_in || ""}`, reason: (l) => l.reason,
  });
  const printing = usePrinting();   // 인쇄 중에는 전부
  const attMax = Math.max(0, Math.ceil(shownAtts.length / PAGE) - 1), attPg = Math.min(attPage, attMax);
  const logMax = Math.max(0, Math.ceil(sortedLogs.length / 3) - 1), logPg = Math.min(logPage, logMax);

  if (!isProf) {
    return (
      <div data-testid="page-att-admin">
        <div className="page-head"><div><div className="crumb">인사 › 근태 관리</div><h1>근태 관리</h1></div></div>
        <div className="card"><div className="bd muted">지도교수·행정(위임 포함)만 접근할 수 있습니다.</div></div>
      </div>
    );
  }

  return (
    <div data-testid="page-att-admin">
      <div className="page-head"><div><div className="crumb">인사 › 근태 관리</div><h1>근태 관리</h1></div></div>
      {err && <div className="form-err">{err}</div>}

      <div className="card">
        <div className="card-h"><b>출퇴근 시간 정정 요청</b>{pendingReqs.length > 0 ? <span className="badge s-wait">{pendingReqs.length} 대기</span> : <span className="muted small">대기 중인 요청 없음</span>}</div>
        <table ref={pendRef} className="tbl" data-testid="aa-pending">
          <thead><tr>
            <th {...pendSort.th("who")}>신청자{pendSort.mark("who")}</th>
            <th {...pendSort.th("date")}>일자{pendSort.mark("date")}</th>
            <th {...pendSort.th("req")}>요청 (상태 / 출근~퇴근){pendSort.mark("req")}</th>
            <th {...pendSort.th("reason")}>사유{pendSort.mark("reason")}</th>
            <th>처리</th>
          </tr></thead>
          <tbody>
            {pendView.map((r) => (
              <tr key={r.id}>
                <td><b>{uname(r.uid)}</b></td>
                <td>{r.date}</td>
                <td className="muted small">{r.requested_status} · {r.check_in || "—"}~{r.check_out || "—"}</td>
                <td>{r.reason}</td>
                <td>
                  {r.uid === me?.id && me?.role !== "prof"
                    ? <span className="muted small" title="본인 요청은 다른 관리자가 처리합니다">본인 요청</span>
                    : <><button className="btn ghost sm" data-testid={`aa-ok-${r.id}`} onClick={() => decideReq(r, "승인")}>승인</button>{" "}
                      <button className="btn ghost sm" style={{ color: "var(--bad-text)" }} onClick={() => decideReq(r, "반려")}>반려</button></>}
                </td>
              </tr>
            ))}
            {!pendingReqs.length && <tr><td colSpan={5} className="muted" style={{ textAlign: "center", padding: 12 }}>대기 중인 정정 요청이 없습니다</td></tr>}
          </tbody>
        </table>
      </div>

      {reqHist.length > 0 && (<>
        <div className="card">
          <div className="card-h" style={{ display: "flex", alignItems: "center", gap: 8 }}><b>정정 요청 처리 이력</b><input className="tsearch" data-testid="req-search" placeholder="신청자·사유·일자 검색" value={reqQ} onChange={(e) => setReqQ(e.target.value)} style={{ maxWidth: 220, marginLeft: "auto" }} /><span className="muted small">{reqHist.length}건</span></div>
          <table ref={histRef} className="tbl" data-testid="aa-req-history">
            <thead><tr>
              <th {...histSort.th("who")}>신청자{histSort.mark("who")}</th>
              <th {...histSort.th("date")}>일자{histSort.mark("date")}</th>
              <th {...histSort.th("req")}>요청 (상태 / 출근~퇴근){histSort.mark("req")}</th>
              <th {...histSort.th("reason")}>사유{histSort.mark("reason")}</th>
              <th {...histSort.th("status")}>결과{histSort.mark("status")}</th>
            </tr></thead>
            <tbody>
              {pageSlice(histView, reqPg, 3, printing).map((r) => (
                <tr key={r.id}>
                  <td>{uname(r.uid)}</td>
                  <td>{r.date}</td>
                  <td className="muted small">{r.requested_status} · {r.check_in || "—"}~{r.check_out || "—"}</td>
                  <td>{r.reason}</td>
                  <td><span className={"badge " + (REQB[r.status] || "s-mute")}>{r.status}</span> <span className="muted small">{r.decided_at}</span></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <Pager page={reqPg} max={reqMax} set={setReqPage} />
      </>)}

      <div className="card">
        <div className="card-h" style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 8 }}>
          <b>구성원 근태 현황 · 이력</b>
          <span style={{ display: "flex", gap: 6, alignItems: "center", flexWrap: "wrap" }}>
            <select data-testid="aa-uid" aria-label="대상 구성원" value={uid} onChange={(e) => setUid(e.target.value)} style={{ width: "auto", margin: 0 }}>
              <option value="">전체 구성원</option>
              {members.map((u) => <option key={u.id} value={u.id}>{u.name}</option>)}
            </select>
            <input type="date" data-testid="aa-from" aria-label="조회 시작일" value={from} onChange={(e) => setFrom(e.target.value)} style={{ width: 150, margin: 0 }} />
            <span className="muted small">~</span>
            <input type="date" data-testid="aa-to" aria-label="조회 종료일" value={to} onChange={(e) => setTo(e.target.value)} style={{ width: 150, margin: 0 }} />
            {(from || to || uid) ? <button type="button" className="btn ghost sm" onClick={() => { setFrom(""); setTo(""); setUid(""); }}>초기화</button> : <span className="muted small">{atts.length}건</span>}
          </span>
        </div>
        <table ref={attRef} className="tbl" data-testid="aa-table">
          <thead><tr>
            <th {...attSort.th("date")}>일자{attSort.mark("date")}</th>
            <th {...attSort.th("who")}>구성원{attSort.mark("who")}</th>
            <th {...attSort.th("status")}>상태{attSort.mark("status")}</th>
            <th {...attSort.th("in")}>출근{attSort.mark("in")}</th>
            <th {...attSort.th("out")}>퇴근{attSort.mark("out")}</th>
            <th {...attSort.th("work")}>근무{attSort.mark("work")}</th>
            <th {...attSort.th("note")}>비고{attSort.mark("note")}</th>
          </tr></thead>
          <tbody>
            {pageSlice(attView, attPg, PAGE, printing).map((a) => (
              <tr key={a.id}>
                <td>{a.date}{a.corrected && <span className="badge s-wait" style={{ marginLeft: 6 }}>보정</span>}</td>
                <td><b>{uname(a.uid)}</b></td>
                <td>{a.status}</td><td>{a.check_in || "—"}</td><td>{a.check_out || "—"}</td>
                <td className="small">{fmtWork(workMin(a))}</td>
                <td className="muted small">{a.note}</td>
              </tr>
            ))}
            {!shownAtts.length && <tr><td colSpan={7} className="muted">근태 기록 없음</td></tr>}
          </tbody>
        </table>
      </div>
      <Pager page={attPg} max={attMax} set={setAttPage} />

      <div className="card" data-testid="aa-leave-today">
        <div className="card-h"><b>오늘 휴가</b> <span className="muted small">{leavesToday.length}명</span></div>
        <div className="bd">{leavesToday.length ? leavesToday.map((l) => <span key={l.id} className="badge s-info" style={{ marginRight: 6 }}>{uname(l.uid)} · {l.type}</span>) : <span className="muted small">오늘 휴가자 없음</span>}</div>
      </div>
      <div className="card" data-testid="aa-balances">
        <div className="card-h" style={{ display: "flex", alignItems: "center", gap: 8 }}><b>연차 잔여</b>
          {(me?.role === "prof" || me?.role === "staff") && <button className="btn ghost sm" data-testid="aa-reset-year" style={{ marginLeft: "auto" }} onClick={resetYear}>새해 초기화</button>}
        </div>
        <table className="tbl">
          <thead><tr><th>구성원</th><th>부여</th><th>사용</th><th>잔여</th><th></th></tr></thead>
          <tbody>
            {members.map((u) => { const b = bals.find((x) => x.uid === u.id); return (
              <tr key={u.id}><td>{u.name}</td><td>{b ? b.granted : "—"}</td><td>{b ? b.used : "—"}</td><td>{b ? b.granted - b.used : "—"}</td>
                <td>{(u.id !== me?.id || me?.role === "prof") && <button className="btn ghost sm" data-testid={`aa-bal-${u.id}`} onClick={() => editBalance(u)}>조정</button>}</td></tr>
            ); })}
          </tbody>
        </table>
      </div>
      <div className="card" data-testid="aa-fix">
        <div className="card-h"><b>근태 직접 보정</b> <span className="muted small">퇴근 미기록 등 — 전/후 이력이 남습니다</span></div>
        <div className="bd" style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center" }}>
          <select aria-label="대상" value={fix.uid} onChange={(e) => setFix({ ...fix, uid: e.target.value })}><option value="">대상</option>{members.filter((u) => u.id !== me?.id || me?.role === "prof").map((u) => <option key={u.id} value={u.id}>{u.name}</option>)}</select>
          <input type="date" aria-label="날짜" value={fix.date} onChange={(e) => setFix({ ...fix, date: e.target.value })} style={{ width: "auto" }} />
          <input type="time" aria-label="출근" value={fix.check_in} onChange={(e) => setFix({ ...fix, check_in: e.target.value })} style={{ width: "auto" }} />
          <input type="time" aria-label="퇴근" value={fix.check_out} onChange={(e) => setFix({ ...fix, check_out: e.target.value })} style={{ width: "auto" }} />
          <select aria-label="상태" value={fix.status} onChange={(e) => setFix({ ...fix, status: e.target.value })}>{["업무 중", "퇴근", "출장", "휴가", "자리비움"].map((x) => <option key={x}>{x}</option>)}</select>
          <input aria-label="보정 사유" placeholder="보정 사유(필수)" value={fix.reason} onChange={(e) => setFix({ ...fix, reason: e.target.value })} style={{ flex: 1, minWidth: 160 }} />
          <button className="btn primary sm" data-testid="aa-fix-submit" onClick={submitFix}>보정</button>
        </div>
      </div>
      <div className="card">
        <div className="card-h" style={{ display: "flex", alignItems: "center", gap: 8 }}><b>출퇴근 시간 보정 이력</b><input className="tsearch" data-testid="log-search" aria-label="보정 이력 검색" placeholder="대상·보정자·사유 검색" value={logQ} onChange={(e) => setLogQ(e.target.value)} style={{ maxWidth: 220, marginLeft: "auto" }} /><span className="muted small">{sortedLogs.length}건</span></div>
        <table ref={logRef} className="tbl" data-testid="aa-logs">
          <thead><tr>
            <th {...logSort.th("at")}>보정일{logSort.mark("at")}</th>
            <th {...logSort.th("target")}>대상{logSort.mark("target")}</th>
            <th {...logSort.th("by")}>보정자{logSort.mark("by")}</th>
            <th {...logSort.th("chg")}>변경 전 → 후{logSort.mark("chg")}</th>
            <th {...logSort.th("reason")}>사유{logSort.mark("reason")}</th>
          </tr></thead>
          <tbody>
            {pageSlice(logView, logPg, 3, printing).map((l) => (
              <tr key={l.id}>
                <td className="small muted">{logDate(l) || "—"}</td>
                <td>{uname(l.target_uid)}</td><td>{uname(l.by_id)}</td>
                <td className="muted small">{l.before?.status || "—"} {l.before?.check_in || ""}~{l.before?.check_out || ""} → <b>{l.after?.status}</b> {l.after?.check_in}~{l.after?.check_out}</td>
                <td>{l.reason}</td>
              </tr>
            ))}
            {!sortedLogs.length && <tr><td colSpan={5} className="muted">보정 이력 없음</td></tr>}
          </tbody>
        </table>
      </div>
      <Pager page={logPg} max={logMax} set={setLogPage} />
    </div>
  );
}
