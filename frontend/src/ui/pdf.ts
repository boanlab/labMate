import { escapeHtml, richHtml } from "./richHtml";

// 새 창 렌더링 + 브라우저 인쇄로 PDF 저장(별도 라이브러리 없음).
// innerHtml 은 호출부가 만든다 — 사용자 값은 escapeHtml, 본문 HTML 은 richHtml 로 거른 것만 넣을 것(같은 출처 창이다).
export function printDoc(title: string, innerHtml: string) {
  const w = window.open("", "_blank", "width=860,height=1000");
  if (!w) { alert("팝업이 차단되었습니다. 팝업을 허용해 주세요."); return; }
  w.document.write(`<!doctype html><html lang="ko"><head><meta charset="utf-8"><title>${escapeHtml(title)}</title>
  <style>
    *{box-sizing:border-box}
    body{font-family:-apple-system,"Segoe UI","Malgun Gothic",sans-serif;color:#1f2733;margin:0;padding:34px 42px;}
    .doc-title{font-size:22px;font-weight:800;letter-spacing:-.3px;margin:0 0 2px}
    .doc-sub{color:#6b7685;font-size:12.5px;margin-bottom:18px}
    table.kv{border-collapse:collapse;width:100%;font-size:13px;margin:8px 0 16px}
    table.kv th,table.kv td{border:1px solid #d9dee5;padding:7px 11px;text-align:left;vertical-align:top}
    table.kv th{background:#f5f7fa;color:#46505e;width:130px;font-weight:600}
    .sign{display:flex;gap:0;margin:0 0 18px;justify-content:flex-end}
    .sign .box{border:1px solid #444;border-left:0;min-width:96px;text-align:center}
    .sign .box:first-child{border-left:1px solid #444}
    .sign .box .h{background:#eef1f5;border-bottom:1px solid #444;padding:4px;font-size:11.5px;color:#46505e}
    .sign .box .b{height:60px;display:flex;flex-direction:column;align-items:center;justify-content:center;font-size:12px;gap:2px}
    .sign .ok{color:#1f8a55;font-weight:700}.sign .no{color:#c5453f;font-weight:700}.sign .wait{color:#9aa3ad}
    .doc-body{line-height:1.75;font-size:13.5px;margin-top:6px;border-top:1px solid #e4e7ec;padding-top:14px}
    .doc-body h3{font-size:15px;margin:8px 0}.doc-body ul{padding-left:20px}
    .doc-body table{border-collapse:collapse;margin:8px 0}.doc-body td,.doc-body th{border:1px solid #cfd5dd;padding:5px 9px;vertical-align:top}
    .doc-body img{max-width:100%}.doc-body figure{margin:8px 0}
    .files{font-size:12.5px;color:#46505e;margin-top:10px}
    @media print{ @page{size:A4;margin:14mm} .noprint{display:none} }
  </style></head><body>${innerHtml}
  <div class="noprint" style="margin-top:26px;text-align:center">
    <button id="lm-print" style="padding:9px 20px;border:1px solid #3f5d7d;background:#3f5d7d;color:#fff;border-radius:8px;font-size:14px;cursor:pointer">PDF로 저장 / 인쇄</button>
  </div>
  </body></html>`);
  w.document.close();
  // 새 창은 이 화면의 CSP(인라인 스크립트 금지)를 물려받는다 — 버튼·자동 인쇄는 여기서 붙인다
  w.document.getElementById("lm-print")?.addEventListener("click", () => w.print());
  setTimeout(() => { w.focus(); w.print(); }, 350);
}

// ── 서식 문서(연구노트·자료실 등) — 편집기 화면 대신 종이에 맞는 모양으로 ──
export interface SignBox { role: string; name: string; state?: string; at?: string; ok?: boolean }
export interface RecordDoc {
  title: string;
  kind: string;                         // 머리 아래 작은 글씨(예: "연구노트")
  meta: [string, string][];             // 표로 찍을 항목(글자 — 이스케이프한다)
  body?: string | null;                 // 본문 HTML(richHtml 로 거른다)
  files?: { name: string }[];
  signs?: SignBox[];                    // 오른쪽 위 서명칸(작성·확인 등)
  footer?: string;                      // 맨 아래 작은 글씨(예: 출력자·일시)
}

export function printRecord(d: RecordDoc) {
  const e = escapeHtml;
  const signs = (d.signs || []).map((s) =>
    `<div class="box"><div class="h">${e(s.role)}</div><div class="b"><div>${e(s.name || "")}</div>` +
    `<div class="${s.ok ? "ok" : "wait"}">${e(s.state || "")}</div><div style="color:#9aa3ad;font-size:10px">${e(s.at || "")}</div></div></div>`).join("");
  const rows = d.meta.filter(([, v]) => v !== "").map(([k, v]) => `<tr><th>${e(k)}</th><td>${e(v)}</td></tr>`).join("");
  const files = d.files?.length ? `<div class="files">첨부: ${d.files.map((f) => e(f.name)).join(", ")}</div>` : "";
  printDoc(d.title, `
    <div style="display:flex;justify-content:space-between;align-items:flex-end;gap:16px">
      <div><div class="doc-title">${e(d.title)}</div><div class="doc-sub">${e(d.kind)}</div></div>
      ${signs ? `<div class="sign">${signs}</div>` : ""}
    </div>
    <table class="kv"><tbody>${rows}</tbody></table>
    <div class="doc-body">${richHtml(d.body) || "<span style='color:#9aa3ad'>본문 없음</span>"}</div>
    ${files}
    ${d.footer ? `<div class="files" style="margin-top:22px;border-top:1px solid #e4e7ec;padding-top:8px">${e(d.footer)}</div>` : ""}`);
}

export const printedBy = (name: string) =>
  `출력: ${name} · ${new Date().toLocaleString("ko-KR", { timeZone: "Asia/Seoul", dateStyle: "medium", timeStyle: "short" })} · LabMate`;
