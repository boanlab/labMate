from __future__ import annotations

from datetime import date, datetime
from datetime import date as _date          # 필드명이 date 인 스키마에서 타입을 가리지 않게
from pydantic import BaseModel, Field
from labmate_common.uploads import SafeFiles, SafeFilesOpt, SafeLink  # 첨부는 /uploads/… 만, 링크는 http(s)·앱 경로만


class ProjectIn(BaseModel):
    kind: str = "grant"           # grant(연구과제)/activity(프로젝트)
    code: str
    name: str
    category: str = "과제"
    status: str = "진행 중"
    agency: str = ""
    program: str = ""
    agreement_no: str = ""
    lead_id: str = ""
    pm_id: str = ""
    members: list[str] = Field(default_factory=list)
    goals: dict[str, int] = Field(default_factory=dict)
    start: date | None = None
    end: date | None = None
    desc: str = ""
    meta: dict = Field(default_factory=dict)


class ProjectOut(ProjectIn):
    id: str
    model_config = {"from_attributes": True}


class TaskIn(BaseModel):
    title: str
    assignee_id: str = ""
    status: str = "예정"
    start: date | None = None
    due: date | None = None
    done_date: date | None = None   # 실제 마감일(완료 처리일)
    body: str = ""
    link: SafeLink = ""
    files: SafeFiles = Field(default_factory=list)


class TaskOut(TaskIn):
    id: str
    project_id: str
    by_id: str = ""
    project_kind: str = ""        # /tasks 에서만 채움(grant/activity) — 화면 링크용
    model_config = {"from_attributes": True}


class DailyLogIn(BaseModel):
    """개인 업무일지 한 줄."""
    date: _date
    done_date: _date | None = None
    title: str = Field(max_length=300)
    project_id: str = ""
    done: bool = False
    note: str = ""
    order: int = 0


class DailyLogPatch(BaseModel):
    date: _date | None = None
    done_date: _date | None = None       # 완료로 바꿀 때 끝낸 날(없으면 오늘). 완료를 풀면 서버가 비운다
    title: str | None = Field(default=None, max_length=300)
    project_id: str | None = None
    done: bool | None = None
    note: str | None = None
    order: int | None = None


class DailyLogOut(BaseModel):
    id: str
    date: _date
    done_date: _date | None = None
    title: str
    project_id: str = ""
    done: bool = False
    note: str = ""
    order: int = 0
    model_config = {"from_attributes": True}


class MilestoneIn(BaseModel):
    name: str
    due: date | None = None
    done: bool = False


class MilestonePatch(BaseModel):
    name: str | None = None
    due: date | None = None
    done: bool | None = None


class MilestoneOut(MilestoneIn):
    id: str
    project_id: str
    project_kind: str = ""        # /milestones 에서만 채움 — 화면 링크용
    project_code: str = ""
    model_config = {"from_attributes": True}


class PublicationIn(BaseModel):
    kind: str
    title: str
    project_id: str = ""
    scope: str = "국외"
    index_type: str = ""
    index_grade: str = ""
    authors: str = ""
    funding: str = ""
    status: str = "작성중"
    pub_date: date | None = None
    abstract: str = ""
    meta: dict = Field(default_factory=dict)
    files: SafeFiles = Field(default_factory=list)
    author_uids: list[str] = Field(default_factory=list)
    funding_ids: list[str] = Field(default_factory=list)


class PublicationOut(PublicationIn):
    id: str
    by_id: str = ""
    confirmed: bool = False
    confirmed_by: str = ""
    model_config = {"from_attributes": True}


class NotePageIn(BaseModel):
    parent_id: str = ""
    title: str = "제목 없음"
    icon: str = "📄"
    content: str = ""
    project_id: str = ""
    tags: list[str] = Field(default_factory=list)
    share_uids: list[str] = Field(default_factory=list)
    sort: float | None = None


class NotePagePatch(BaseModel):
    parent_id: str | None = None
    title: str | None = None
    icon: str | None = None
    content: str | None = None
    project_id: str | None = None
    tags: list[str] | None = None
    share_uids: list[str] | None = None
    sort: float | None = None


class NotePageOut(BaseModel):
    id: str
    parent_id: str
    sort: float
    title: str
    icon: str
    content: str
    project_id: str
    tags: list[str]
    owner_id: str
    updated_by: str = ""
    share_uids: list[str] = Field(default_factory=list)
    locked_by: str = ""
    locked_at: datetime | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None
    model_config = {"from_attributes": True}


class ArchiveIn(BaseModel):
    parent_id: str = ""
    title: str = "제목 없음"
    icon: str = "📄"
    content: str = ""
    tags: list[str] = Field(default_factory=list)
    files: SafeFiles = Field(default_factory=list)
    sort: float | None = None


class ArchivePatch(BaseModel):
    parent_id: str | None = None
    title: str | None = None
    icon: str | None = None
    content: str | None = None
    tags: list[str] | None = None
    files: SafeFilesOpt = None
    sort: float | None = None


class ArchiveOut(BaseModel):
    id: str
    parent_id: str
    sort: float
    title: str
    icon: str
    content: str
    tags: list[str]
    files: SafeFiles
    owner_id: str
    updated_by: str = ""
    created_at: datetime | None = None
    updated_at: datetime | None = None
    model_config = {"from_attributes": True}


# ── 목표(OKR) ──
class KeyResultPatch(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    unit: str | None = Field(default=None, max_length=20)
    target: float | None = None
    current: float | None = None
    order: int | None = None


class ObjectivePatch(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    note: str | None = Field(default=None, max_length=2000)
    period: str | None = Field(default=None, min_length=1, max_length=20)
    order: int | None = None


class ArchiveRevisionOut(BaseModel):
    id: str
    page_id: str
    title: str
    content: str
    files: list = Field(default_factory=list)
    by_id: str = ""
    at: datetime | None = None
    model_config = {"from_attributes": True}


class KeyResultIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    unit: str = Field(default="건", max_length=20)
    target: float = 1
    current: float = 0
    order: int = 0


class KeyResultOut(KeyResultIn):
    id: str
    objective_id: str

    model_config = {"from_attributes": True}


class ObjectiveIn(BaseModel):
    period: str = Field(min_length=1, max_length=20)
    title: str = Field(min_length=1, max_length=200)
    note: str = Field(default="", max_length=2000)
    owner_id: str = ""            # 비우면 본인
    order: int = 0


class ObjectiveOut(BaseModel):
    id: str
    owner_id: str
    period: str
    title: str
    note: str = ""
    order: int = 0
    key_results: list[KeyResultOut] = []

    model_config = {"from_attributes": True}
