import { createContext, useContext, useEffect, useState, ReactNode } from "react";
import { api, migrateLegacyTokens, session } from "../api/client";
import { clearDirectory } from "../api/directory";
import { clearMentorStatus } from "../ui/Mentor";
import { clearHints, clearPrefs } from "../api/prefs";
import { unregisterPush } from "../lib/push";
import { resetOnboardingCache } from "../ui/onboarding/state";

export interface Me {
  id: string;
  email: string;
  name: string;
  role: string;
  position: string;
  phone?: string;
  researcher_no?: string;
  delegated_admin: boolean;
  infra_manager?: boolean;
  must_change_password: boolean;
}

interface AuthCtx {
  me: Me | null;
  loading: boolean;
  login: (email: string, password: string) => Promise<{ mustChange: boolean }>;
  logout: () => Promise<void>;
  refreshMe: () => Promise<void>;
  canManageUsers: boolean;
}

const Ctx = createContext<AuthCtx>(null as any);
export const useAuth = () => useContext(Ctx);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [me, setMe] = useState<Me | null>(null);
  const [loading, setLoading] = useState(true);

  async function refreshMe() {
    if (!session.active) {
      setMe(null);
      return;
    }
    try {
      const { data } = await api.get<Me>("/members/me");
      setMe(data);
    } catch {
      setMe(null);
    }
  }

  useEffect(() => {
    migrateLegacyTokens().then(refreshMe).finally(() => setLoading(false));
  }, []);

  async function login(email: string, password: string) {
    const { data } = await api.post("/members/login", { email, password });
    // 로그아웃 없이 계정만 바뀌는 경우에도 앞사람 설정이 남지 않도록 여기서도 비운다.
    clearPrefs(); clearHints(); clearDirectory(); clearMentorStatus(); resetOnboardingCache();
    session.mark();          // 토큰은 서버가 httpOnly 쿠키로 심었다
    await refreshMe();
    return { mustChange: !!data.must_change_password };
  }

  async function logout() {
    setMe(null);
    clearPrefs(); clearHints(); clearDirectory(); clearMentorStatus(); resetOnboardingCache();   // 같은 PC 를 다른 사람이 쓸 때 앞사람 화면 설정이 남지 않도록
    if (session.active) {
      await unregisterPush();      // 이 기기의 푸시 구독 해제(세션 쿠키가 살아 있을 때)
      await api.post("/members/logout").catch(() => {});   // 서버가 쿠키를 지우고 갱신 토큰을 막는다
    }
    session.clear();
  }

  const canManageUsers = !!me && (me.role === "admin" || me.role === "staff" || me.role === "prof" || me.delegated_admin);

  return (
    <Ctx.Provider value={{ me, loading, login, logout, refreshMe, canManageUsers }}>
      {children}
    </Ctx.Provider>
  );
}
