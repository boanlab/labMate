// 본문(HTML) 보기용 — 1) 위험한 것을 걷어내고 2) 미디어 임베드(<oembed>)를 반응형 iframe 으로 바꾼다.
//
// 본문은 사용자가 쓴 HTML 이다(CKEditor 화면, API·Claude 로도 들어온다). 서버는 HTML 을 거르지 않으므로
// 화면에 넣기 전 여기서 반드시 거른다 — 그러지 않으면 학생이 쓴 글의 <img onerror=…> 가 교수 화면에서
// 실행되어 로그인 토큰(localStorage)을 가져갈 수 있다. dangerouslySetInnerHTML·인쇄 창은 모두 이 함수를 거친다.
import DOMPurify from "dompurify";

function embedSrc(url: string): string {
  const yt = url.match(/(?:youtu\.be\/|[?&]v=|youtube\.com\/embed\/)([\w-]{11})/);
  if (yt) return `https://www.youtube.com/embed/${yt[1]}`;
  const vimeo = url.match(/vimeo\.com\/(\d+)/);
  if (vimeo) return `https://player.vimeo.com/video/${vimeo[1]}`;
  return "";
}

const esc = (s: string) => s.replace(/&/g, "&amp;").replace(/"/g, "&quot;").replace(/</g, "&lt;").replace(/>/g, "&gt;");

function iframeBlock(raw: string): string {
  const url = raw.replace(/&amp;/g, "&");
  const src = embedSrc(url);                       // 유튜브·비메오 주소만 우리가 만든다
  if (!src) {
    const ok = /^https?:\/\//i.test(url);
    return ok ? `<a href="${esc(url)}" target="_blank" rel="noopener noreferrer">${esc(url)}</a>` : esc(url);
  }
  return (
    `<div style="position:relative;padding-bottom:56.25%;height:0;overflow:hidden;max-width:100%;margin:10px 0;border-radius:8px;">` +
    `<iframe src="${src}" style="position:absolute;top:0;left:0;width:100%;height:100%;border:0;" ` +
    `allow="accelerometer; autoplay; clipboard-write; encrypted-media; gyroscope; picture-in-picture" allowfullscreen></iframe></div>`
  );
}

// 새 창 링크는 opener 를 끊는다
DOMPurify.addHook("afterSanitizeAttributes", (node) => {
  if (node.tagName === "A" && node.getAttribute("target") === "_blank") node.setAttribute("rel", "noopener noreferrer");
});

/** 위험한 태그·속성(script, on*, javascript: 주소, iframe·form 등)을 걷어낸 HTML. 미디어 임베드용 <oembed url> 은 남긴다. */
export function sanitizeHtml(html?: string | null): string {
  if (!html) return "";
  return DOMPurify.sanitize(html, {
    ADD_TAGS: ["oembed"],
    ADD_ATTR: ["url", "target"],
    FORBID_TAGS: ["style", "form", "input", "button", "textarea", "select"],
  }) as string;
}

// <figure class="media">…<oembed url="…"></oembed>…</figure> 또는 단독 <oembed> 를 iframe 으로 치환(거른 뒤에).
export function richHtml(html?: string | null): string {
  const clean = sanitizeHtml(html);
  if (clean.indexOf("oembed") === -1) return clean;
  return clean
    .replace(/<figure[^>]*class="[^"]*\bmedia\b[^"]*"[^>]*>\s*<oembed[^>]*url="([^"]+)"[^>]*>\s*<\/oembed>\s*<\/figure>/gi, (_m, url) => iframeBlock(url))
    .replace(/<oembed[^>]*url="([^"]+)"[^>]*>\s*<\/oembed>/gi, (_m, url) => iframeBlock(url));
}

/** 인쇄 창 등에 글자로 넣을 값(제목·이름) — HTML 로 해석되지 않게. */
export function escapeHtml(s?: string | number | null): string {
  return esc(String(s ?? ""));
}
