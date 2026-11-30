/** 추측할 수 없는 임시 비밀번호 — 모두가 아는 기본값은 첫 로그인 전에 남이 계정을 차지할 수 있다. */
export function randomTempPassword(): string {
  const abc = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnpqrstuvwxyz23456789";
  const buf = new Uint32Array(12);
  crypto.getRandomValues(buf);
  return Array.from(buf, (n) => abc[n % abc.length]).join("");
}
