// 첫 로그인 투어 — 메뉴·버튼을 하나씩 밝게 비추며 '이게 무엇인지' 알려 준다.
// 대상이 화면에 없으면(모바일에서 접힌 메뉴 등) 가운데 카드로 보여 준다. Esc 로 닫고, ←/→ 로 넘긴다.
import { useCallback, useEffect, useLayoutEffect, useState } from "react";
import { createPortal } from "react-dom";

export interface TourStep { target: string; title: string; body: string }

function findTarget(sel: string): HTMLElement | null {
  if (!sel) return null;
  try {
    const el = document.querySelector(sel) as HTMLElement | null;
    if (!el) return null;
    const r = el.getBoundingClientRect();
    if (r.width < 2 || r.height < 2) return null;                  // 접힌 메뉴·숨은 요소
    const cs = getComputedStyle(el);
    if (cs.visibility === "hidden" || cs.display === "none") return null;
    return el;
  } catch { return null; }
}

export default function Tour({ steps, onClose, onBeforeStep }: {
  steps: TourStep[];
  onClose: (finished: boolean) => void;
  onBeforeStep?: (s: TourStep) => void;          // 대상이 접힌 메뉴 안이면 펼치는 등
}) {
  const [i, setI] = useState(0);
  const [rect, setRect] = useState<DOMRect | null>(null);
  const step = steps[i];

  const measure = useCallback(() => {
    const el = findTarget(step?.target || "");
    if (el) el.scrollIntoView({ block: "nearest", inline: "nearest" });
    setRect(el ? el.getBoundingClientRect() : null);
  }, [step]);

  useLayoutEffect(() => {
    if (step && onBeforeStep) onBeforeStep(step);
    // 메뉴를 펼친 뒤 그려지도록 한 박자 늦게 잰다
    const t = window.setTimeout(measure, 60);
    return () => window.clearTimeout(t);
  }, [i, step, measure, onBeforeStep]);

  useEffect(() => {
    const on = () => measure();
    window.addEventListener("resize", on);
    window.addEventListener("scroll", on, true);
    return () => { window.removeEventListener("resize", on); window.removeEventListener("scroll", on, true); };
  }, [measure]);

  const last = i === steps.length - 1;
  const next = useCallback(() => (last ? onClose(true) : setI((v) => v + 1)), [last, onClose]);
  const prev = useCallback(() => setI((v) => Math.max(0, v - 1)), []);
  useEffect(() => {
    const k = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose(false);
      else if (e.key === "ArrowRight" || e.key === "Enter") next();
      else if (e.key === "ArrowLeft") prev();
    };
    window.addEventListener("keydown", k);
    return () => window.removeEventListener("keydown", k);
  }, [next, prev, onClose]);

  if (!step) return null;

  // 말풍선 위치 — 대상 오른쪽, 자리가 없으면 아래, 그것도 없으면 위. 화면 안으로 자른다.
  const W = Math.min(340, window.innerWidth - 24);
  const pad = 8;
  let box: React.CSSProperties;
  if (rect) {
    const vw = window.innerWidth, vh = window.innerHeight;
    let left: number, top: number;
    if (rect.right + 14 + W <= vw) { left = rect.right + 14; top = rect.top; }
    else if (rect.bottom + 14 + 170 <= vh) { left = rect.left; top = rect.bottom + 14; }
    else { left = rect.left; top = rect.top - 14 - 170; }
    left = Math.max(12, Math.min(left, vw - W - 12));
    top = Math.max(12, Math.min(top, vh - 190));
    box = { position: "fixed", left, top, width: W };
  } else {
    box = { position: "fixed", left: "50%", top: "50%", transform: "translate(-50%, -50%)", width: W };
  }

  return createPortal(
    <div className="tour" data-testid="tour" role="dialog" aria-modal="true" aria-labelledby="tour-title">
      {rect
        ? <div className="tour-spot" style={{ left: rect.left - pad, top: rect.top - pad, width: rect.width + pad * 2, height: rect.height + pad * 2 }} />
        : <div className="tour-dim" />}
      <div className="tour-card" style={box}>
        <div className="tour-count muted small">{i + 1} / {steps.length}</div>
        <h3 id="tour-title" className="tour-title">{step.title}</h3>
        <p className="tour-body">{step.body}</p>
        <div className="tour-actions">
          <button className="btn ghost sm" data-testid="tour-skip" onClick={() => onClose(false)}>건너뛰기</button>
          <span style={{ flex: 1 }} />
          {i > 0 && <button className="btn ghost sm" data-testid="tour-prev" onClick={prev}>이전</button>}
          <button className="btn primary sm" data-testid="tour-next" onClick={next} autoFocus>{last ? "시작하기" : "다음"}</button>
        </div>
      </div>
    </div>,
    document.body,
  );
}
