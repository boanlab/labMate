// 화면 안내 — 상단 막대의 ? 를 누르면 '이 화면에서 하는 일'을 펼친다.
// 처음 쓰는 동안(온보딩 중)에는 그 화면에 처음 들를 때 한 번 저절로 펼친다.
import { useEffect, useRef, useState } from "react";
import { useLocation } from "react-router-dom";
import { PAGE_GUIDES } from "./content";
import { markGuideShown, useOnboarding } from "./state";

export function useGuide() {
  const { pathname } = useLocation();
  const guide = PAGE_GUIDES[pathname];
  const { ready, state, active } = useOnboarding();
  const [open, setOpen] = useState(false);
  // 화면이 바뀌면 접고, 처음 쓰는 동안 그 화면에 처음 들른 것이면 한 번 펼친다(투어가 먼저)
  const auto = !!guide && ready && active && state.tour !== "pending" && !(state.guides || []).includes(pathname);
  const lastPath = useRef("");
  useEffect(() => {
    const moved = lastPath.current !== pathname;
    lastPath.current = pathname;
    if (auto) { setOpen(true); markGuideShown(pathname); }   // 기록되면 auto 가 꺼지지만 펼친 채로 둔다
    else if (moved) setOpen(false);
  }, [pathname, auto]);
  return { guide, open, setOpen };
}

export function GuideButton({ open, onClick }: { open: boolean; onClick: () => void }) {
  return (
    <button type="button" className={"appbar-icon guide-btn noprint" + (open ? " on" : "")} data-testid="guide-toggle" aria-expanded={open}
      aria-label="이 화면 안내" title="이 화면에서 하는 일" onClick={onClick}>?</button>
  );
}

export function GuidePanel({ onClose }: { onClose: () => void }) {
  const { pathname } = useLocation();
  const g = PAGE_GUIDES[pathname];
  if (!g) return null;
  return (
    <div className="guide-panel noprint" data-testid="guide-panel" role="note">
      <div className="guide-h">
        <b>{g.title}</b>
        <button type="button" className="guide-x" data-testid="guide-close" aria-label="안내 닫기" onClick={onClose}>✕</button>
      </div>
      <ul>{g.does.map((d, i) => <li key={i}>{d}</li>)}</ul>
      {!!g.tips?.length && <div className="guide-tips">{g.tips.map((t, i) => <div key={i}>💡 {t}</div>)}</div>}
    </div>
  );
}
