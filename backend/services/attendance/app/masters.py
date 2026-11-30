"""근태(attendance) 도메인 마스터데이터 기본값."""
from __future__ import annotations

from typing import Any

DEFAULTS: dict[str, Any] = {
    # 휴가 종류: deduct=연차잔여 차감 여부, fraction=일수 환산(1/0.5/0.25)
    "leave_types": [
        {"name": "연차", "deduct": True, "fraction": 1.0},
        {"name": "반차", "deduct": True, "fraction": 0.5},
        {"name": "병가", "deduct": False, "fraction": 1.0},
        {"name": "공가", "deduct": False, "fraction": 1.0},
        {"name": "학회", "deduct": False, "fraction": 1.0},   # 화면 기본 목록과 맞춤(설정이 비어도 차감되지 않게)
        {"name": "출장", "deduct": False, "fraction": 1.0},
    ],
    # 연 부여 연차 기본 일수
    "annual_leave_default": 15,
    # 근태 상태 코드
    "attendance_states": ["업무 중", "자리비움", "출장", "휴가", "퇴근"],
    # 휴가 일수에서 빼는 공휴일(YYYY-MM-DD). 주말은 늘 뺀다. 관리자 환경설정에서 해마다 채운다.
    "holidays": [],
}
