"""백엔드 단위 테스트 실행기 — test_*.py 를 파일마다 따로 돌린다.

각 파일은 서비스 하나(또는 여럿)를 메모리 SQLite 위에 띄우고 API 를 직접 부르는 스크립트다. 서비스 패키지 이름이
모두 `app` 이라 한 프로세스에서 섞이면 임포트가 꼬이므로 파일마다 새 프로세스로 돌린다. DB·Redis 는 필요 없다.

  python backend/tests/run.py              # 전부
  python backend/tests/run.py att sync     # 이름에 att·sync 가 들어간 파일만
  python backend/tests/run.py -v           # 통과한 검사 줄도 보이기
  python backend/tests/run.py --today=2027-12-15   # 다른 날짜로
  python backend/tests/run.py --real-date  # 실제 오늘로(시계 고정 없이)

날짜: 테스트 데이터에 연차·휴가·마감 날짜가 박혀 있어서, 실제 오늘로 돌리면 해가 바뀌며 저절로 깨진다
(예: 2025~2027 과제의 '지금 연차'). 그래서 기본은 시계를 FIXED_TODAY(KST 10시)로 옮겨 놓고 돌린다(시간은 흐른다).
새 테스트도 이 날짜를 '오늘'로 보고 쓰면 된다.

필요한 것: backend/libs/common, 각 서비스 requirements, time-machine(requirements-test.txt) — CI 의 backend 잡과 같음.
"""
from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
FIXED_TODAY = "2026-11-25"      # 수요일, 12월 아님(연도 초기화의 '12월이면 다음 해' 규칙에 걸리지 않게)
# 시계를 옮긴 뒤 테스트 파일을 __main__ 으로 실행한다(파일 안의 import harness 등은 그대로 동작)
_PRELUDE = ("import os, runpy, sys, time_machine; "
            "time_machine.travel(os.environ['LM_TEST_TODAY'] + ' 10:00:00+09:00', tick=True).start(); "
            "sys.argv = sys.argv[1:]; runpy.run_path(sys.argv[0], run_name='__main__')")


def main(argv: list[str]) -> int:
    verbose = "-v" in argv
    real = "--real-date" in argv
    today = next((a.split("=", 1)[1] for a in argv if a.startswith("--today=")), FIXED_TODAY)
    pats = [a for a in argv if not a.startswith("-")]
    if not real:
        try:
            import time_machine  # noqa: F401
        except ImportError:
            print("time-machine 이 없습니다: pip install -r backend/tests/requirements-test.txt (또는 --real-date)")
            return 2
    files = sorted(p for p in HERE.glob("test_*.py") if not pats or any(k in p.stem for k in pats))
    if not files:
        print("돌릴 테스트가 없습니다.")
        return 2
    env = {**os.environ, "LM_EVENTS_OFF": "1", "PYTHONWARNINGS": "ignore",
           # 토큰 서명만 하면 되므로 테스트 전용 값(32바이트 이상 — 짧으면 PyJWT 가 경고)
           "JWT_SECRET": os.environ.get("JWT_SECRET") or "unit-test-secret-not-for-production-0123456789",
           "LM_TEST_TODAY": today}
    print(f"오늘 = {'실제 날짜' if real else today}\n")
    failed: list[str] = []
    t0 = time.monotonic()
    for f in files:
        t = time.monotonic()
        cmd = [sys.executable, f.name] if real else [sys.executable, "-c", _PRELUDE, f.name]
        r = subprocess.run(cmd, cwd=HERE, env=env, capture_output=True, text=True, timeout=600)
        out = (r.stdout + r.stderr).splitlines()
        n = sum(1 for line in out if line.startswith("PASS "))
        ok = r.returncode == 0
        print(f"{'ok  ' if ok else 'FAIL'} {f.stem:<22} {n:>3} checks  {time.monotonic() - t:5.1f}s")
        if verbose and ok:
            print("\n".join(f"       {line}" for line in out if line.startswith("PASS ")))
        if not ok:
            failed.append(f.stem)
            # 실패한 검사 줄과 마지막 출력(예외 추적)만 — 통과 줄은 길어서 뺀다
            tail = [line for line in out if not line.startswith("PASS ")][-25:]
            print("\n".join(f"       {line}" for line in tail))
    print(f"\n{len(files) - len(failed)}/{len(files)} files passed in {time.monotonic() - t0:.1f}s")
    if failed:
        print("failed: " + ", ".join(failed))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
