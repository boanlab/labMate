"""Pydantic 스키마."""
from __future__ import annotations

from datetime import date, datetime

from pydantic import BaseModel, EmailStr, Field


class LoginIn(BaseModel):
    email: EmailStr
    password: str


class TokenOut(BaseModel):
    # 화면(X-LM-Client: web)에는 빈 값 — 토큰은 httpOnly 쿠키로만 간다
    access: str
    refresh: str
    must_change_password: bool = False


class RefreshIn(BaseModel):
    refresh: str = ""          # 비우면 갱신 쿠키를 쓴다(화면)


class AccessOut(BaseModel):
    access: str


class ChangePasswordIn(BaseModel):
    current_password: str
    new_password: str = Field(min_length=8)


class ProfileFields(BaseModel):
    """구성원 프로필 공통 항목(과제 제안 정산용 포함)."""
    position: str = ""
    grade: str = ""
    phone: str = ""
    researcher_no: str = ""        # 과학기술인번호
    name_en: str = ""
    birth: date | None = None
    gender: str = ""
    join_date: date | None = None  # 입실(입사)일
    master_start: date | None = None   # 석사과정 입학일
    phd_start: date | None = None      # 박사과정 입학일
    degree: str = ""            # 최종학위
    major: str = ""             # 전공
    grad_year: str = ""         # 학위취득년도
    bank_account: str = ""           # 계좌
    dept: str = ""              # 학과
    student_id: str = ""        # 학번
    exit_date: date | None = None  # 퇴실(퇴사)일
    note: str = ""


class MeUpdate(BaseModel):
    """본인이 직접 수정 가능한 프로필 항목(역할·권한·이메일·입퇴실일·이름 제외).
    이름은 자산 책임자·시트 매칭의 기준이라 관리 측만 바꾼다(동명 위장·오연결 방지)."""
    bank_account: str | None = Field(default=None, max_length=60)   # 인건비 지급 계좌
    name_en: str | None = None
    gender: str | None = None
    birth: date | None = None
    phone: str | None = None
    dept: str | None = None
    student_id: str | None = None
    researcher_no: str | None = None
    degree: str | None = None
    major: str | None = None
    grad_year: str | None = None
    note: str | None = None


class UserOut(ProfileFields):
    id: str
    email: EmailStr
    name: str
    role: str
    delegated_admin: bool = False
    infra_manager: bool = False
    must_change_password: bool = False
    active: bool = True
    last_login_at: datetime | None = None

    model_config = {"from_attributes": True}


class DirectoryOut(BaseModel):
    """이름 표시 전용 — 퇴사자가 남긴 기록의 작성자·담당자도 이름으로 보여야 하므로
    비활성 구성원까지 포함한다. 연락처 등 민감한 항목은 담지 않는다."""
    id: str
    name: str
    role: str
    active: bool = True

    model_config = {"from_attributes": True}


class UserCreate(ProfileFields):
    """관리자가 사용자 추가(가입 없음, 임시 비밀번호 + 강제 변경)."""
    email: EmailStr
    name: str
    role: str
    # 기본값을 두지 않는다 — 모두가 아는 기본 비밀번호는 첫 로그인 전 계정을 남이 먼저 차지할 수 있게 한다.
    temp_password: str = Field(min_length=8, description="초기 임시 비밀번호(필수, 첫 로그인 시 변경 강제)")


class UserUpdate(BaseModel):
    name: str | None = None
    role: str | None = None
    position: str | None = None
    grade: str | None = None
    phone: str | None = None
    researcher_no: str | None = None
    name_en: str | None = None
    birth: date | None = None
    gender: str | None = None
    join_date: date | None = None
    master_start: date | None = None
    phd_start: date | None = None
    degree: str | None = None
    major: str | None = None
    grad_year: str | None = None
    bank_account: str | None = None
    dept: str | None = None
    student_id: str | None = None
    exit_date: date | None = None
    note: str | None = None
    delegated_admin: bool | None = None
    infra_manager: bool | None = None
    active: bool | None = None
    temp_password: str | None = None   # 입력 시 비밀번호 초기화(must_change 강제)


class ResetPasswordIn(BaseModel):
    """관리자 비밀번호 초기화 — 임시 비밀번호 지정 + 강제 변경."""
    temp_password: str = Field(min_length=8)


class MessageOut(BaseModel):
    detail: str


class PrefIn(BaseModel):
    """화면 설정 저장 — 값은 자유 형태(JSON)."""
    value: dict | list | str | int | float | bool | None = None
