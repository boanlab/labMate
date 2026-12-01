import { useEffect, useState } from "react";
import { Navigate, useLocation } from "react-router-dom";
import { api, apiError } from "../api/client";
import { useAuth } from "../auth/AuthContext";

/** 로그인 뒤 돌아올 곳 — Claude 연결처럼 로그인 화면을 거쳐 원래 요청으로 돌아가야 할 때 쓴다. */
export const NEXT_KEY = "lm_next";
export function takeNext(): string | null {
  try {
    const v = sessionStorage.getItem(NEXT_KEY);
    sessionStorage.removeItem(NEXT_KEY);
    return v && v.startsWith("/") && !v.startsWith("//") ? v : null;   // 같은 사이트 경로만
  } catch { return null; }
}

const ROLE_KO: Record<string, string> = { prof: "지도교수", phd: "박사과정", master: "석사과정", under: "학부연구생", staff: "행정", admin: "관리자" };

/**
 * Claude 연결 허용 화면(OAuth 인가 엔드포인트).
 * Claude 가 사용자를 이 주소로 보내면, 로그인한 사용자가 허용·거부를 고른다. 허용하면 서버가 1회용 코드를 만들어
 * Claude 가 준 주소(등록된 주소만)로 돌려보낸다. 비밀번호는 Claude 에 넘어가지 않는다.
 */
export default function OAuthAuthorize() {
  const { me, loading } = useAuth();
  const loc = useLocation();
  const q = new URLSearchParams(loc.search);
  const [client, setClient] = useState<{ name: string; redirect_host: string } | null>(null);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const p = {
    client_id: q.get("client_id") || "",
    redirect_uri: q.get("redirect_uri") || "",
    code_challenge: q.get("code_challenge") || "",
    code_challenge_method: q.get("code_challenge_method") || "S256",
    state: q.get("state") || "",
    scope: q.get("scope") || "",
    resource: q.get("resource") || "",
  };
  const badRequest = q.get("response_type") !== "code" || !p.client_id || !p.redirect_uri || !p.code_challenge;

  useEffect(() => {
    if (!me || me.must_change_password || badRequest) return;
    api.get(`/members/oauth/clients/${encodeURIComponent(p.client_id)}`, { params: { redirect_uri: p.redirect_uri } })
      .then((r) => setClient(r.data)).catch((e) => setErr(apiError(e)));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [me]);

  if (loading) return <div className="center muted">불러오는 중…</div>;
  if (!me || me.must_change_password) {
    try { sessionStorage.setItem(NEXT_KEY, loc.pathname + loc.search); } catch { /* 저장 못 하면 로그인 뒤 홈으로 */ }
    return <Navigate to={me ? "/change-password" : "/login"} replace />;
  }

  async function decide(deny: boolean) {
    setBusy(true); setErr("");
    try {
      const { data } = await api.post("/members/oauth/approve", { ...p, deny });
      window.location.href = data.redirect;
    } catch (e) { setErr(apiError(e)); setBusy(false); }
  }

  return (
    <div className="login-wrap" data-testid="page-oauth">
      <div className="login-card" style={{ maxWidth: 440 }}>
        <div className="brand"><span className="brand-badge">L</span>LabMate</div>
        <h2 style={{ margin: "14px 0 6px", fontSize: 18 }}>Claude 연결</h2>
        {badRequest ? (
          <div className="form-err">잘못된 연결 요청입니다 — Claude 에서 연결을 다시 시작하세요.</div>
        ) : err ? (
          <div className="form-err" data-testid="oauth-error">{err}</div>
        ) : !client ? (
          <div className="muted">확인 중…</div>
        ) : (
          <>
            <p style={{ margin: "6px 0 10px" }}>
              <b data-testid="oauth-client">{client.name}</b>이(가) <b>{me.name}</b>({ROLE_KO[me.role] || me.role}) 계정으로
              LabMate 에 접근하려고 합니다.
            </p>
            <ul className="small" style={{ margin: "0 0 10px", paddingLeft: 18, lineHeight: 1.7 }}>
              <li>내가 화면에서 할 수 있는 일을 <b>내 권한 그대로</b> 합니다 — 업무·일지·연구노트·자료실·결재·휴가·예약·공지·파일 첨부 등</li>
              <li>결재 승인, 휴가 신청처럼 기록이 남는 일은 Claude 가 실행 전에 확인을 묻습니다</li>
              <li>비밀번호는 Claude 에 전달되지 않습니다. 연결은 <b>마이페이지</b>에서 언제든 끊을 수 있습니다</li>
            </ul>
            <p className="muted small" style={{ margin: "0 0 14px" }}>돌아갈 주소: {client.redirect_host}</p>
            <div style={{ display: "flex", gap: 8 }}>
              <button className="btn primary" data-testid="oauth-allow" disabled={busy} onClick={() => decide(false)} style={{ flex: 1 }}>허용</button>
              <button className="btn ghost" data-testid="oauth-deny" disabled={busy} onClick={() => decide(true)} style={{ flex: 1 }}>거부</button>
            </div>
          </>
        )}
      </div>
    </div>
  );
}
