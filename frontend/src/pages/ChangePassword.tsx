import { useState, useId } from "react";
import { startOnboarding } from "../ui/onboarding/state";
import { takeNext } from "./OAuthAuthorize";
import { useNavigate } from "react-router-dom";
import { api, apiError } from "../api/client";
import { useAuth } from "../auth/AuthContext";

export default function ChangePassword() {
  const uid = useId();   // 라벨-입력 연결용 고유 접두사
  const { me, refreshMe, logout } = useAuth();
  const nav = useNavigate();
  const [cur, setCur] = useState("");
  const [pw, setPw] = useState("");
  const [pw2, setPw2] = useState("");
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const forced = !!me?.must_change_password;

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setErr("");
    if (pw.length < 8) return setErr("새 비밀번호는 8자 이상이어야 합니다");
    if (pw !== pw2) return setErr("새 비밀번호 확인이 일치하지 않습니다");
    setBusy(true);
    try {
      // 변경하면 다른 기기의 세션은 끊기고, 이 기기에는 새 세션 쿠키가 온다(임시 비밀번호 상태 해제)
      await api.post("/members/change-password", { current_password: cur, new_password: pw });
      if (forced) startOnboarding();      // 첫 로그인(임시 비밀번호) — 투어·시작하기 목록을 띄운다
      await refreshMe();
      nav(takeNext() || "/");
    } catch (e) {
      setErr(apiError(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="login-wrap">
      <form className="login-card" onSubmit={submit}>
        <div className="brand"><span className="brand-badge">L</span>비밀번호 변경</div>
        <div className="muted" style={{ marginBottom: 16 }}>
          {forced ? "첫 로그인입니다. 보안을 위해 비밀번호를 변경하세요." : "비밀번호를 변경합니다."}
        </div>
        <label htmlFor={`${uid}-1`}>현재 비밀번호</label>
        <input id={`${uid}-1`} data-testid="cp-current" type="password" value={cur} onChange={(e) => setCur(e.target.value)} />
        <label htmlFor={`${uid}-2`}>새 비밀번호 (8자 이상)</label>
        <input id={`${uid}-2`} data-testid="cp-new" type="password" value={pw} onChange={(e) => setPw(e.target.value)} />
        <label htmlFor={`${uid}-3`}>새 비밀번호 확인</label>
        <input id={`${uid}-3`} data-testid="cp-new2" type="password" value={pw2} onChange={(e) => setPw2(e.target.value)} />
        {err && <div className="form-err" data-testid="cp-error">{err}</div>}
        <button className="btn primary" data-testid="cp-submit" disabled={busy} style={{ marginTop: 12, width: "100%" }}>
          {busy ? "변경 중…" : "비밀번호 변경"}
        </button>
        {forced && <button type="button" className="btn ghost" data-testid="cp-logout" onClick={async () => { await logout(); nav("/login"); }} style={{ marginTop: 8, width: "100%" }}>다른 계정으로 로그인</button>}
      </form>
    </div>
  );
}
