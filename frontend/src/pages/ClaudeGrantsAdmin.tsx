import { useEffect, useMemo, useState } from "react";
import { api, apiError } from "../api/client";
import { confirmDialog } from "../ui/dialog";
import { Card } from "../ui/kit";

const ROLE_KO: Record<string, string> = { prof: "지도교수", phd: "박사과정", master: "석사과정", under: "학부연구생", staff: "행정", admin: "관리자" };

type Grant = {
  id: string; user_id: string; user_name: string; role: string; active: boolean;
  client_name: string; created_at: string; last_used_at?: string | null;
};

/**
 * 환경설정 › Claude 연결 — 구성원이 허용해 둔 Claude 연결을 보고 끊는다.
 * 보이는 범위는 구성원 관리와 같다(관리자: 모두, 교수: 관리자 제외, 행정: 학생). 본인 연결은 마이페이지에서.
 */
export function ClaudeGrantsPanel() {
  const [rows, setRows] = useState<Grant[] | null>(null);
  const [err, setErr] = useState("");
  const [q, setQ] = useState("");
  const load = () => api.get("/members/oauth/admin/grants").then((r) => setRows(r.data)).catch((e) => setErr(apiError(e)));
  useEffect(() => { load(); }, []);

  const shown = useMemo(() => (rows || []).filter((g) => !q || g.user_name.includes(q) || g.client_name.toLowerCase().includes(q.toLowerCase())), [rows, q]);
  const perUser = useMemo(() => {
    const m = new Map<string, number>();
    (rows || []).forEach((g) => m.set(g.user_id, (m.get(g.user_id) || 0) + 1));
    return m;
  }, [rows]);
  const when = (v?: string | null) => (v ? new Date(v).toLocaleString("ko-KR", { dateStyle: "short", timeStyle: "short" }) : "—");

  async function drop(g: Grant) {
    if (!(await confirmDialog(`${g.user_name} 님의 '${g.client_name}' 연결을 끊을까요?`, { detail: "다시 허용할 때까지 Claude에서 LabMate를 쓸 수 없습니다.", danger: true, ok: "연결 끊기" }))) return;
    setErr("");
    try { await api.delete(`/members/oauth/admin/grants/${g.id}`); load(); } catch (e) { setErr(apiError(e)); }
  }
  async function dropAll(g: Grant) {
    if (!(await confirmDialog(`${g.user_name} 님의 Claude 연결 ${perUser.get(g.user_id)}개를 모두 끊을까요?`, { danger: true, ok: "모두 끊기" }))) return;
    setErr("");
    try { await api.delete(`/members/oauth/admin/users/${g.user_id}/grants`); load(); } catch (e) { setErr(apiError(e)); }
  }

  return (
    <Card title="Claude 연결" testid="admin-claude">
      <p className="muted small" style={{ marginTop: 0 }}>
        구성원이 Claude 에서 <b>자기 계정으로</b> LabMate 를 쓰도록 허용한 연결입니다. 끊으면 그 연결은 즉시 막히고,
        다시 쓰려면 본인이 Claude 에서 다시 허용해야 합니다. 비밀번호 초기화·비활성화 때는 자동으로 끊깁니다.
        본인 연결은 마이페이지에서 관리합니다.
      </p>
      <div style={{ display: "flex", gap: 8, alignItems: "center", marginBottom: 10 }}>
        <input placeholder="이름·클라이언트 검색" value={q} onChange={(e) => setQ(e.target.value)} data-testid="admin-claude-q" style={{ maxWidth: 240, margin: 0 }} />
        {rows && <span className="muted small" data-testid="admin-claude-count">연결 {rows.length}개 · 구성원 {perUser.size}명</span>}
      </div>
      {err && <div className="form-err">{err}</div>}
      {!rows ? <div className="muted">불러오는 중…</div> : shown.length === 0 ? (
        <div className="muted" data-testid="admin-claude-empty">{rows.length ? "검색 결과가 없습니다." : "연결된 구성원이 없습니다."}</div>
      ) : (
        <div style={{ overflowX: "auto" }}>
          <table className="tbl" data-testid="admin-claude-list">
            <thead><tr><th>구성원</th><th>역할</th><th>클라이언트</th><th>연결한 때</th><th>마지막 사용</th><th /></tr></thead>
            <tbody>
              {shown.map((g) => (
                <tr key={g.id} data-testid="admin-claude-row">
                  <td>{g.user_name}{!g.active && <span className="muted small"> (비활성)</span>}</td>
                  <td>{ROLE_KO[g.role] || g.role}</td>
                  <td>{g.client_name}</td>
                  <td>{when(g.created_at)}</td>
                  <td>{when(g.last_used_at)}</td>
                  <td style={{ whiteSpace: "nowrap", textAlign: "right" }}>
                    <button className="btn ghost sm" data-testid="admin-claude-drop" onClick={() => drop(g)}>끊기</button>
                    {(perUser.get(g.user_id) || 0) > 1 && (
                      <button className="btn ghost sm" data-testid="admin-claude-dropall" onClick={() => dropAll(g)} style={{ marginLeft: 4 }}>이 사람 모두</button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Card>
  );
}
