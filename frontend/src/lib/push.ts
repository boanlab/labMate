// 서비스 워커(오프라인 캐시·앱 설치) 등록과, 예전 휴대폰 푸시 구독 정리.
//
// 알림은 앱 안 알림(종)만 쓴다 — 휴대폰 푸시(Web Push)는 쓰지 않기로 했다.
// 예전 버전에서 푸시를 허용해 둔 기기는 다음 접속·로그아웃 때 구독을 지운다(서버도 더는 푸시를 보내지 않는다).
import { api } from "../api/client";

const SVCS = ["projects", "boards", "attendance"];

async function dropSubscription(): Promise<void> {
  try {
    if (!("serviceWorker" in navigator)) return;
    const reg = await navigator.serviceWorker.getRegistration();
    const sub = await reg?.pushManager?.getSubscription();
    if (!sub) return;
    await Promise.all(SVCS.map((s) => api.post(`/${s}/push/unsubscribe`, { endpoint: sub.endpoint }).catch(() => { /* */ })));
    await sub.unsubscribe();
  } catch { /* 미지원 등 */ }
}

/** 로그인 상태에서 한 번 — 서비스 워커만 등록하고, 남은 푸시 구독은 지운다. */
export async function registerServiceWorker(): Promise<void> {
  try {
    if (!("serviceWorker" in navigator)) return;
    await navigator.serviceWorker.register("/sw.js");
    await dropSubscription();
  } catch { /* 미지원 등 */ }
}

/** 로그아웃 시 — 예전 푸시 구독이 남아 있으면 지운다(세션 쿠키가 지워지기 전에 부를 것). */
export async function unregisterPush(): Promise<void> {
  await dropSubscription();
}
