import React from "react";
import ReactDOM from "react-dom/client";
import App from "./App";
import { Boundary, isStaleChunk, reloadOnce } from "./ui/Boundary";
import "./styles.css";

// 화면 밖(이벤트 처리·지연 로드)에서 터지는 것은 경계 컴포넌트가 잡지 못한다.
// 배포로 조각이 사라져 생긴 오류면 조용히 한 번 다시 읽는다.
// 다시 읽을 때만 오류를 삼킨다 — 방금 다시 읽었는데 또 실패하면 오류를 그대로 흘려 경계가 '새 버전' 안내를 띄우게 한다
// (삼켜 버리면 빈 모듈로 계속 그리다 엉뚱한 오류로 터진다)
window.addEventListener("vite:preloadError", (e) => { if (reloadOnce()) e.preventDefault(); });
window.addEventListener("unhandledrejection", (e) => { if (isStaleChunk(e.reason)) reloadOnce(); });

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <Boundary>
      <App />
    </Boundary>
  </React.StrictMode>
);
