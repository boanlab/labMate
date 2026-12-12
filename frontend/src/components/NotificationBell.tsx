// 인앱 알림 센터 — 처리 대기 항목을 주기적으로 종(bell)에 표시, 새 항목은 브라우저 데스크톱 알림
import { useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { api, silent } from "../api/client";
import { usePref, peekPref } from "../api/prefs";
import { confirmDialog } from "../ui/dialog";
import { useAuth } from "../auth/AuthContext";
import { Icon } from "../ui/icons";
import { registerServiceWorker } from "../lib/push";
import { isMuted } from "../lib/notifTypes";

interface Noti { id: string; kind?: string; title: string; sub: string; link: string; icon: string; svc?: string; read?: boolean; derived?: boolean; at?: string; actor?: string; }
// 데스크톱 알림 중복 방지용 — 이것만은 기기별이어야 한다(PC 마다 한 번씩 떠야 하므로 계정에 두지 않는다).
const SEEN_KEY = "labmate.notif.seen";
// 영구 알림을 조회할 서비스와 kind→아이콘 매핑
const NOTIF_SVCS = ["projects", "boards", "attendance", "funds", "resource"];   // funds: 지급·마감 해제, resource: 예약 변경·취소
const KIND_ICON: Record<string, string> = {
  project: "folder", task: "clipboard", note: "book", notice: "bell", meeting: "users",
  comment: "chat", event: "calendar", approval: "doc", leave: "sun", attendance: "clock", booking: "pin",
};

/** 얼마 전 — 방금·n분·n시간·n일 전, 일주일이 넘으면 날짜 */
function ago(iso?: string): string {
  if (!iso) return "";
  const t = Date.parse(iso);
  if (Number.isNaN(t)) return "";
  const m = Math.floor((Date.now() - t) / 60000);
  if (m < 1) return "방금";
  if (m < 60) return `${m}분 전`;
  if (m < 1440) return `${Math.floor(m / 60)}시간 전`;
  if (m < 10080) return `${Math.floor(m / 1440)}일 전`;
  return new Date(t).toLocaleDateString("ko-KR", { timeZone: "Asia/Seoul", month: "numeric", day: "numeric" });
}

export function NotificationBell() {
  const { me } = useAuth();
  const nav = useNavigate();
  const [items, setItems] = useState<Noti[]>([]);
  const [open, setOpen] = useState(false);
  // 파생 리마인더를 읽거나 지운 기록도 계정에 둔다 — 노트북에서 닫은 것이 데스크톱에서 되살아나지 않도록
  const [read, setRead] = usePref<string[]>("notif_read", []);        // 읽음 — 배지에서만 빠진다
  const [hidden, setHidden] = usePref<string[]>("notif_hidden", []);  // 지움 — 목록에서도 빠진다
  // 끈 알림 종류(내 정보 › 알림 종류) — 종·배지·데스크톱 팝업 모두에서 뺀다. 받은 기록은 남아 있어 다시 켜면 보인다.
  const [mute] = usePref<string[]>("notif_mute", []);
  const muteRef = useRef(mute); muteRef.current = mute;   // 폴링 콜백이 최신 설정을 보도록
  const shown = items.filter((i) => !isMuted(i.kind, mute) && !(i.derived && hidden.includes(i.id)));
  // 읽음 판정 — 저장 알림은 서버 read_at, 파생 리마인더는 계정 설정(임시로 닫아 둘 수 있게).
  const isRead = (i: Noti) => (i.derived ? read.includes(i.id) : !!i.read);
  const unread = shown.filter((i) => !isRead(i));
  const ref = useRef<HTMLDivElement>(null);
  /** 모두 읽음 — 배지만 지운다. 처리할 일은 목록에 그대로 남는다. */
  function markAllRead() {
    setRead([...new Set([...read, ...shown.filter((i) => i.derived).map((i) => i.id)])]);
    setItems((list) => list.map((i) => (i.derived ? i : { ...i, read: true })));   // 저장 알림 낙관적 읽음
    NOTIF_SVCS.forEach((s) => { api.post(`/${s}/notifications/read`, {}).catch(() => { /* */ }); });
  }

  /** 하나만 읽음 — 눌러서 들어간 항목. */
  function markRead(n: Noti) {
    if (n.derived) { if (!read.includes(n.id)) setRead([...read, n.id]); return; }
    if (n.read) return;
    setItems((list) => list.map((i) => (i.id === n.id ? { ...i, read: true } : i)));
    if (n.svc) api.post(`/${n.svc}/notifications/read`, { ids: [n.id.slice(2)] }).catch(() => { /* */ });
  }

  /** 모두 지우기 — 받은 알림은 서버에서 지우고, 계산해서 나오는 처리할 일은 닫아 둔 것으로 기록한다.
   *  (닫아 둔 기록은 그 일이 끝나 목록에서 사라질 때 함께 정리된다.) */
  async function clearAll() {
    setOpen(false);
    if (!await confirmDialog("알림을 모두 지울까요?", { detail: "처리할 일 자체는 각 화면에 그대로 남습니다.", ok: "모두 지우기" })) return;
    setHidden([...new Set([...hidden, ...items.filter((i) => i.derived).map((i) => i.id)])]);
    setItems((list) => list.filter((i) => i.derived));
    await Promise.all(NOTIF_SVCS.map((s) => api.delete(`/${s}/notifications`).catch(() => { /* */ })));
    poll();
  }

  useEffect(() => {
    registerServiceWorker();
    // 알림은 앱 안(종)으로만 — 휴대폰 푸시는 쓰지 않는다. PC 에서는 창을 열어 둔 동안 새 항목을 데스크톱 팝업으로도
    // 알려 주므로 권한을 묻는다. 휴대폰·태블릿(터치 화면)에서는 묻지 않는다(허용해도 받을 알림이 없어 헷갈린다).
    if (!("Notification" in window) || !window.matchMedia?.("(pointer: fine)").matches) return;
    if (Notification.permission === "default") {
      try { Notification.requestPermission(); } catch { /* */ }
    }
  }, []);

  useEffect(() => {
    function onDoc(e: MouseEvent) { if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false); }
    document.addEventListener("mousedown", onDoc);
    return () => document.removeEventListener("mousedown", onDoc);
  }, []);

  async function poll() {
    if (!me) return;
    // 각 서비스가 저장 알림 + 파생 항목을 /notifications 로 함께 내려준다(3개 서비스 병렬 조회).
    const results = await Promise.all(NOTIF_SVCS.map((s) =>
      api.get<any[]>(`/${s}/notifications`, silent).then((r) => ({ s, rows: r.data || [] })).catch(() => ({ s, rows: [] as any[] }))));
    const out: Noti[] = [];
    for (const { s, rows } of results) {
      rows.forEach((n) => out.push({
        id: n.derived ? n.id : "n-" + n.id, kind: n.kind,
        title: n.title, sub: n.body, link: n.link,
        icon: KIND_ICON[n.kind] || "bell", svc: s,
        read: !!n.read_at, derived: !!n.derived,
        at: n.derived ? "" : (n.created_at || ""), actor: n.actor_name || "",
      }));
    }
    // 처리할 일(마감·확인 대기 등)을 위에, 받은 알림은 최근 순 — 예전엔 서비스 순서대로 이어 붙여 할 일이 맨 끝에 묻혔다
    out.sort((a, b) => (a.derived === b.derived ? (b.at || "").localeCompare(a.at || "") : a.derived ? -1 : 1));
    setItems(out);
    // 처리된 항목은 읽음·지움 기록에서도 뺀다. 폴링은 화면이 처음 그려질 때의 함수를 계속 다시 부르므로
    // 여기서 read 상태변수를 쓰면 옛 목록(첫 렌더의 빈 값)으로 계정 기록을 덮어써, 새로고침하면 읽음이 되살아났다.
    // 계정에 저장된 최신 값을 직접 읽는다(아직 못 받았으면 건드리지 않는다).
    const prune = (key: string, put: (v: string[]) => void) => {
      const cur = peekPref<string[]>(key);
      if (!cur) return;
      const keep = cur.filter((id) => out.some((o) => o.id === id));
      if (keep.length !== cur.length) put(keep);
    };
    prune("notif_read", setRead);
    prune("notif_hidden", setHidden);
    // 새 항목 → 데스크톱 알림
    let seen: string[] = [];
    try { seen = JSON.parse(localStorage.getItem(SEEN_KEY) || "[]"); } catch { /* */ }
    const fresh = out.filter((o) => !seen.includes(o.id) && !(o.svc && o.read) && !isMuted(o.kind, muteRef.current));
    // 창을 열어 둔 PC 에서만 데스크톱 팝업(휴대폰 푸시는 쓰지 않는다)
    if (fresh.length && !inDeepWork() && "Notification" in window && Notification.permission === "granted") {
      const n = fresh[0];
      try { new Notification("LabMate 알림", { body: n.title + " · " + n.sub + (fresh.length > 1 ? ` 외 ${fresh.length - 1}건` : ""), tag: "labmate" }); } catch { /* */ }
    }
    localStorage.setItem(SEEN_KEY, JSON.stringify(out.map((o) => o.id)));
  }

  useEffect(() => {
    poll();
    // 폴링 45초 — 화면이 보일 때만, 탭 복귀 시 즉시 1회.
    const tick = () => { if (!document.hidden) poll(); };
    const t = setInterval(tick, 45000);
    const onFocus = () => poll();                 // 탭 복귀/처리 후 즉시 갱신
    const onVis = () => { if (!document.hidden) poll(); };
    window.addEventListener("focus", onFocus);
    document.addEventListener("visibilitychange", onVis);
    return () => { clearInterval(t); window.removeEventListener("focus", onFocus); document.removeEventListener("visibilitychange", onVis); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [me?.id]);

  /** 지금이 딥워크 시간인지 — 자정을 넘기는 설정도 처리한다. */
  function inDeepWork(): boolean {
    // 딥워크 시간에는 데스크톱 팝업을 띄우지 않는다(종 배지는 그대로). 폴링이 옛 설정을 쥐지 않도록 최신 값을 읽는다.
    const deep = peekPref<{ on: boolean; from: string; to: string }>("deep_work");
    if (!deep?.on || !deep.from || !deep.to) return false;
    const now = new Date().toTimeString().slice(0, 5);
    return deep.from <= deep.to ? now >= deep.from && now < deep.to : now >= deep.from || now < deep.to;
  }

  // 종을 열기만 해서는 읽음 처리하지 않는다 — 열어 보는 순간 숫자가 사라지면 무엇이 새 알림이었는지 알 수 없다.
  // 눌러 들어간 항목만 읽음, 나머지는 '모두 읽음'으로.
  function go(n: Noti) { markRead(n); setOpen(false); nav(n.link); }
  function toggle() { setOpen((v) => !v); }
  const todo = shown.filter((i) => i.derived);
  const got = shown.filter((i) => !i.derived);
  const row = (n: Noti) => {
    const isNew = !isRead(n);
    return (
      <button key={n.id} role="menuitem" data-testid="notif-item" data-new={isNew ? "1" : "0"} onClick={() => go(n)}
        className={"notif-row" + (isNew ? " is-new" : "")} style={{ display: "flex", gap: 9, alignItems: "flex-start" }}>
        <span style={{ opacity: .7, marginTop: 1 }}><Icon name={n.icon} size={15} /></span>
        <span style={{ flex: 1, minWidth: 0 }}>
          <div className="notif-title">{n.title}</div>
          <div className="muted small" style={{ whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis" }}>{n.sub}</div>
          {(n.at || n.actor) && <div className="muted small">{[n.actor, ago(n.at)].filter(Boolean).join(" · ")}</div>}
        </span>
        {isNew && <span className="notif-dot" aria-label="새 알림" />}
      </button>
    );
  };

  return (
    <div className="usermenu" ref={ref}>
      <button className="appbar-icon" data-testid="notif-bell" aria-label="알림" onClick={toggle} style={{ position: "relative" }}>
        <Icon name="bell" size={17} />
        {unread.length > 0 && <span className="notif-badge" data-testid="notif-count">{unread.length > 9 ? "9+" : unread.length}</span>}
      </button>
      {open && (
        <div className="menu-pop" role="menu" data-testid="notif-pop" style={{ width: 320 }}>
          <div className="menu-head notif-head">
            <span><b>알림</b><span className="muted small" data-testid="notif-summary"> 새 알림 {unread.length}건 · 처리할 일 {todo.length}건</span></span>
            {shown.length > 0 && (
              <span className="notif-acts">
                <button type="button" className="lnk small" data-testid="notif-read-all" disabled={!unread.length} onClick={markAllRead}>모두 읽음</button>
                <button type="button" className="lnk small" data-testid="notif-clear-all" onClick={clearAll}>모두 지우기</button>
              </span>
            )}
          </div>
          {todo.length > 0 && <div className="notif-sec" data-testid="notif-sec-todo">처리할 일</div>}
          {todo.map(row)}
          {got.length > 0 && <div className="notif-sec" data-testid="notif-sec-got">받은 알림</div>}
          {got.map(row)}
          {!shown.length && <div className="muted small" style={{ padding: "10px 12px", textAlign: "center" }}>새 알림이 없습니다 🎉</div>}
          <button className="notif-foot muted small" data-testid="notif-settings" onClick={() => { setOpen(false); nav("/mypage#notif-types"); }}>
            {mute.length ? `꺼 둔 알림 종류 ${mute.length}개 · ` : ""}알림 종류 설정
          </button>
        </div>
      )}
    </div>
  );
}
