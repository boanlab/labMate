"""MCP 도구 — 연구실 구성원이 Claude 에서 하는 일상 업무.

각 도구는 화면이 부르는 API 를 같은 순서로 부른다(휴가 신청 = 휴가 생성 → 결재 상신, 실패하면 휴가 취소 등).
권한은 각 서비스가 판단하고, 여기서는 도구 목록에서 쓸 수 없는 도구를 숨기는 정도만 한다(visible).
읽기 결과는 토큰을 아끼려고 필요한 필드만 남기고, 사람 id 옆에 이름을 붙이고, HTML 은 글자로 바꾼다.
"""
from __future__ import annotations

import html
import json
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any, Awaitable, Callable

from .upstream import Ctx, UpstreamError

KST = timezone(timedelta(hours=9))
MANAGER_ROLES = ("prof", "staff")


def today() -> date:
    return datetime.now(KST).date()


# ───────────────────────── 등록 ─────────────────────────
@dataclass
class Tool:
    name: str
    title: str
    description: str
    params: dict[str, dict]
    required: list[str]
    fn: Callable[[Ctx, dict], Awaitable[Any]]
    read_only: bool = True
    destructive: bool = False
    who: Callable[[Ctx], bool] | None = None      # None = 모두

    def visible(self, ctx: Ctx) -> bool:
        return self.who is None or self.who(ctx)

    def spec(self) -> dict:
        return {
            "name": self.name,
            "title": self.title,
            "description": self.description,
            "inputSchema": {"type": "object", "properties": self.params, "required": self.required,
                            "additionalProperties": False},
            "annotations": {"title": self.title, "readOnlyHint": self.read_only,
                            "destructiveHint": self.destructive, "idempotentHint": self.read_only,
                            "openWorldHint": False},
        }


TOOLS: dict[str, Tool] = {}


def tool(name: str, title: str, description: str, params: dict | None = None, required: list[str] | None = None,
         *, read_only: bool = True, destructive: bool = False, who: Callable[[Ctx], bool] | None = None):
    def deco(fn):
        TOOLS[name] = Tool(name, title, description, params or {}, required or [], fn, read_only, destructive, who)
        return fn
    return deco


def S(desc: str, **kw) -> dict:
    return {"type": "string", "description": desc, **kw}


def I(desc: str, **kw) -> dict:
    return {"type": "integer", "description": desc, **kw}


def B(desc: str) -> dict:
    return {"type": "boolean", "description": desc}


def L(desc: str) -> dict:
    return {"type": "array", "items": {"type": "string"}, "description": desc}


DATE = "날짜 YYYY-MM-DD(KST)"


def manager(ctx: Ctx) -> bool:
    return ctx.role in MANAGER_ROLES or ctx.delegated


def fin_admin(ctx: Ctx) -> bool:
    return ctx.role in ("prof", "staff", "admin") or ctx.delegated


def researcher(ctx: Ctx) -> bool:
    return ctx.role != "admin"


class ToolError(Exception):
    pass


async def run_tool(t: Tool, ctx: Ctx, args: dict) -> dict:
    missing = [k for k in t.required if args.get(k) in (None, "")]
    if missing:
        return _text(f"필수 입력이 빠졌습니다: {', '.join(missing)}", error=True)
    unknown = [k for k in args if k not in t.params]
    if unknown:
        return _text(f"알 수 없는 입력: {', '.join(unknown)}", error=True)
    try:
        out = await t.fn(ctx, args)
    except UpstreamError as e:
        return _text(f"LabMate 가 거절했습니다(HTTP {e.status}): {e.detail}", error=True)
    except ToolError as e:
        return _text(str(e), error=True)
    except (ValueError, TypeError, KeyError) as e:
        return _text(f"입력을 처리하지 못했습니다: {e}", error=True)
    return _text(out if isinstance(out, str) else json.dumps(out, ensure_ascii=False, default=str))


def _text(s: str, error: bool = False) -> dict:
    return {"content": [{"type": "text", "text": s}], "isError": error}


# ───────────────────────── 공통 도우미 ─────────────────────────
_TAG = re.compile(r"<[^>]+>")
_BLOCK = re.compile(r"</?(p|div|br|li|h[1-6]|tr|ul|ol|blockquote)[^>]*>", re.I)


def plain(h: str | None, limit: int = 0) -> str:
    """HTML → 읽을 글자(블록은 줄바꿈)."""
    if not h:
        return ""
    t = html.unescape(_TAG.sub("", _BLOCK.sub("\n", h)))
    t = re.sub(r"\n\s*\n+", "\n", t).strip()
    return (t[:limit] + "…") if limit and len(t) > limit else t


def to_html(s: str) -> str:
    """사용자가 준 글을 본문 HTML 로. 이미 HTML 이면 그대로(서버가 정리한다)."""
    if not s:
        return ""
    if re.search(r"<(p|div|ul|ol|h[1-6]|br|table|strong|em)\b", s, re.I):
        return s
    return "".join(f"<p>{html.escape(line)}</p>" if line.strip() else "<p><br></p>" for line in s.split("\n"))


def d(v: str | None, name: str = "날짜") -> str | None:
    if v in (None, ""):
        return None
    try:
        return date.fromisoformat(str(v)[:10]).isoformat()
    except ValueError:
        raise ToolError(f"{name}는 YYYY-MM-DD 형식이어야 합니다: {v}")


async def names(ctx: Ctx) -> dict[str, str]:
    cache = getattr(ctx, "_names", None)
    if cache is None:
        rows = await ctx.get("members", "/directory")
        cache = {u["id"]: u["name"] + ("" if u.get("active", True) else "(퇴실)") for u in rows}
        ctx._names = cache  # type: ignore[attr-defined]
    return cache


async def projects_map(ctx: Ctx) -> dict[str, dict]:
    cache = getattr(ctx, "_projects", None)
    if cache is None:
        rows = (await ctx.get("projects", "/projects", kind="grant")) + (await ctx.get("projects", "/projects", kind="activity"))
        cache = {p["id"]: p for p in rows}
        ctx._projects = cache  # type: ignore[attr-defined]
    return cache


def pname(pm: dict[str, dict], pid: str | None) -> str:
    p = pm.get(pid or "")
    return f"{p['code']} {p['name']}" if p else ""


def pick(row: dict, *keys: str) -> dict:
    return {k: row.get(k) for k in keys if row.get(k) not in (None, "", [], {})}


def _in_range(v: str | None, start: str | None, end: str | None) -> bool:
    if not v:
        return False
    v = v[:10]
    return (not start or v >= start) and (not end or v <= end)


# ───────────────────────── 나·구성원·알림 ─────────────────────────
@tool("whoami", "내 정보", "연결된 LabMate 계정(이름·역할·위임 여부)과 오늘 날짜(KST)를 알려 준다. 다른 도구 전에 한 번 부르면 좋다.")
async def whoami(ctx: Ctx, a: dict):
    me = await ctx.get("members", "/me")
    role_ko = {"prof": "지도교수", "phd": "박사과정", "master": "석사과정", "under": "학부연구생", "staff": "행정", "admin": "관리자"}
    return {"id": me["id"], "name": me["name"], "email": me["email"], "role": me["role"],
            "role_name": role_ko.get(me["role"], me["role"]), "delegated_admin(랩장 위임)": me.get("delegated_admin"),
            "today": today().isoformat(), "weekday": "월화수목금토일"[today().weekday()]}


@tool("list_members", "구성원 목록", "연구실 구성원의 id·이름·역할. 사람을 지정해야 하는 도구(담당자·결재자·참석자) 전에 id 를 찾는 데 쓴다.",
      {"include_inactive": B("퇴실한 사람도 포함(기본 false)")})
async def list_members(ctx: Ctx, a: dict):
    rows = await ctx.get("members", "/users")
    out = [pick(u, "id", "name", "role", "position", "delegated_admin", "email") for u in rows
           if a.get("include_inactive") or u.get("active", True)]
    return out


NOTIF_SVCS = ("projects", "boards", "attendance", "funds")


@tool("get_notifications", "알림", "내 알림(결재 요청·업무 배정·마감 임박·공지 등)을 모아 보여 준다. id 는 mark_notifications_read 에 쓴다.",
      {"unread_only": B("안 읽은 것만(기본 true)")})
async def get_notifications(ctx: Ctx, a: dict):
    unread = a.get("unread_only", True)
    try:
        dismissed = set((await ctx.get("members", "/prefs")).get("notif_read") or [])
    except UpstreamError:
        dismissed = set()
    out = []
    for svc in NOTIF_SVCS:
        try:
            rows = await ctx.get(svc, "/notifications")
        except UpstreamError:
            continue
        for n in rows:
            if n.get("derived") and n["id"] in dismissed:
                continue
            if unread and n.get("read_at"):
                continue
            out.append({"id": f"{svc}:{n['id']}", **pick(n, "kind", "title", "body", "link", "actor_name", "created_at"),
                        "auto": bool(n.get("derived"))})
    out.sort(key=lambda n: n.get("created_at") or "", reverse=True)
    return out or "새 알림이 없습니다."


@tool("mark_notifications_read", "알림 읽음 처리", "알림을 읽음으로 표시한다. ids 를 비우면 저장된 알림 전부. 마감 임박 같은 자동 알림은 숨김 처리된다.",
      {"ids": L("get_notifications 가 준 id 목록(예: 'boards:abc...')")}, read_only=False)
async def mark_notifications_read(ctx: Ctx, a: dict):
    ids = a.get("ids") or []
    by: dict[str, list[str]] = {}
    derived: list[str] = []
    for x in ids:
        svc, _, nid = x.partition(":")
        if svc not in NOTIF_SVCS or not nid:
            raise ToolError(f"알 수 없는 알림 id: {x}")
        (derived if not re.fullmatch(r"[0-9a-f]{32}", nid) else by.setdefault(svc, [])).append(nid)
    if not ids:
        for svc in NOTIF_SVCS:
            await ctx.call(svc, "POST", "/notifications/read", json={})
        return "저장된 알림을 모두 읽음으로 표시했습니다."
    for svc, lst in by.items():
        await ctx.call(svc, "POST", "/notifications/read", json={"ids": lst})
    if derived:
        cur = (await ctx.get("members", "/prefs")).get("notif_read") or []
        await ctx.call("members", "PUT", "/prefs/notif_read", json={"value": list(dict.fromkeys([*cur, *derived]))[-300:]})
    return f"{len(ids)}건 읽음 처리했습니다."


@tool("my_briefing", "오늘 브리핑", "오늘 할 일 요약 — 내 마감 임박 업무, 내 결재 차례 문서, 오늘 근태, 연차 잔여, 다가오는 예약·일정, 안 읽은 알림 수.")
async def my_briefing(ctx: Ctx, a: dict):
    t = today()
    nm = await names(ctx)
    out: dict[str, Any] = {"today": t.isoformat()}
    if researcher(ctx):
        tasks = await ctx.get("projects", "/tasks")
        mine = [x for x in tasks if x.get("assignee_id") == ctx.uid and x.get("status") != "완료"]
        soon = [x for x in mine if x.get("due") and x["due"] <= (t + timedelta(days=7)).isoformat()]
        out["my_open_tasks"] = len(mine)
        out["tasks_due_7d"] = [pick(x, "id", "title", "due", "status") for x in soon]
    inbox = await ctx.get("boards", "/approvals/inbox")
    out["approvals_waiting_me"] = [{"id": x["id"], "doc_no": x.get("doc_no"), "title": x["title"], "by": nm.get(x["by_id"], "")}
                                   for x in inbox if _my_turn(x, ctx.uid)]
    if ctx.role != "admin":
        try:
            bal = await ctx.get("attendance", "/leaves/balance")
            out["annual_leave_left"] = bal["granted"] - bal["used"]
        except UpstreamError:
            pass
    if ctx.role in ("phd", "master", "under", "staff"):
        hist = await ctx.get("attendance", "/attendance/me")
        rec = next((r for r in hist if r.get("date") == t.isoformat()), None)
        out["attendance_today"] = pick(rec, "status", "check_in", "check_out") if rec else "아직 출근 기록 없음"
    bks = await ctx.get("resource", "/bookings")
    out["my_bookings"] = [pick(b, "id", "resource", "date", "start", "end", "purpose") for b in bks
                          if b.get("by_id") == ctx.uid and (b.get("end_date") or b["date"]) >= t.isoformat()]
    ev = await ctx.get("boards", "/events", expand="true")
    out["events_7d"] = [pick(e, "title", "date", "time", "type") for e in ev
                        if _in_range(e.get("date"), t.isoformat(), (t + timedelta(days=7)).isoformat())][:20]
    n = 0
    for svc in NOTIF_SVCS:
        try:
            n += sum(1 for x in await ctx.get(svc, "/notifications") if not x.get("read_at") and not x.get("derived"))
        except UpstreamError:
            pass
    out["unread_notifications"] = n
    return out


# ───────────────────────── 검색 ─────────────────────────
@tool("search", "통합 검색", "과제·프로젝트·업무·연구노트·실적·자료실·공지·게시판·회의록을 제목으로 찾는다.",
      {"query": S("찾을 낱말")}, ["query"])
async def search(ctx: Ctx, a: dict):
    q = a["query"].strip().lower()
    out: dict[str, list] = {}

    async def grab(key: str, svc: str, path: str, title: str, keys: tuple, **params):
        try:
            rows = await ctx.get(svc, path, **params)
        except UpstreamError:
            return
        hit = [pick(r, "id", *keys) for r in rows if q in (str(r.get(title) or "") + " " + str(r.get("code") or "")).lower()]
        if hit:
            out[key] = hit[:15]

    await grab("grants", "projects", "/projects", "name", ("code", "name", "status"), kind="grant")
    await grab("projects", "projects", "/projects", "name", ("code", "name", "status"), kind="activity")
    await grab("tasks", "projects", "/tasks", "title", ("title", "project_id", "status", "due"))
    await grab("notes", "projects", "/notes", "title", ("title", "updated_at"))
    await grab("publications", "projects", "/publications", "title", ("title", "kind", "status"))
    await grab("archive", "projects", "/archive", "title", ("title", "updated_at"))
    await grab("notices", "boards", "/notices", "title", ("title", "created_at"))
    await grab("posts", "boards", "/posts", "title", ("title", "cat", "created_at"))
    await grab("meetings", "boards", "/meetings", "title", ("title", "date"))
    return out or f"'{a['query']}' 에 해당하는 항목이 없습니다."


# ───────────────────────── 과제·프로젝트·업무 ─────────────────────────
@tool("list_projects", "과제·프로젝트 목록", "내가 볼 수 있는 연구과제(grant)·활동 프로젝트(activity) 목록.",
      {"kind": S("grant(연구과제) | activity(논문·활동 프로젝트) | 비우면 둘 다", enum=["grant", "activity", ""]),
       "include_closed": B("종료·완료된 것도 포함(기본 false)")})
async def list_projects(ctx: Ctx, a: dict):
    nm = await names(ctx)
    pm = await projects_map(ctx)
    out = []
    for p in pm.values():
        if a.get("kind") and p.get("kind") != a["kind"]:
            continue
        done = p.get("status") in ("종료", "완료") or (p.get("meta") or {}).get("manual_status") == "완료"
        if done and not a.get("include_closed"):
            continue
        out.append({**pick(p, "id", "kind", "code", "name", "status", "agency", "start", "end"),
                    "lead": nm.get(p.get("lead_id") or "", ""), "pm": nm.get(p.get("pm_id") or "", ""),
                    "members": [nm.get(u, u) for u in p.get("members") or []]})
    return out


@tool("get_project", "과제 상세", "과제·프로젝트 하나의 정보와 세부업무·마일스톤.", {"project_id": S("과제 id")}, ["project_id"])
async def get_project(ctx: Ctx, a: dict):
    pid = a["project_id"]
    nm = await names(ctx)
    p = await ctx.get("projects", f"/projects/{pid}")
    tasks = await ctx.get("projects", f"/projects/{pid}/tasks")
    ms = await ctx.get("projects", f"/projects/{pid}/milestones")
    return {**pick(p, "id", "kind", "code", "name", "status", "category", "agency", "program", "start", "end"),
            "desc": plain(p.get("desc"), 1500), "lead": nm.get(p.get("lead_id") or ""), "pm": nm.get(p.get("pm_id") or ""),
            "members": [{"id": u, "name": nm.get(u, u)} for u in p.get("members") or []],
            "tasks": [{**pick(t, "id", "title", "status", "start", "due"), "assignee": nm.get(t.get("assignee_id") or "", "")} for t in tasks],
            "milestones": [pick(m, "id", "name", "due", "done") for m in ms]}


@tool("list_tasks", "업무 목록", "세부업무 목록. 기본은 내가 담당한 미완료 업무.",
      {"scope": S("mine(내 담당, 기본) | all(볼 수 있는 전체)", enum=["mine", "all"]),
       "project_id": S("이 과제의 업무만"), "include_done": B("완료 업무 포함(기본 false)")})
async def list_tasks(ctx: Ctx, a: dict):
    nm = await names(ctx)
    pm = await projects_map(ctx)
    rows = await ctx.get("projects", "/tasks")
    out = []
    for t in rows:
        if a.get("scope", "mine") == "mine" and t.get("assignee_id") != ctx.uid:
            continue
        if a.get("project_id") and t["project_id"] != a["project_id"]:
            continue
        if t.get("status") == "완료" and not a.get("include_done"):
            continue
        out.append({**pick(t, "id", "title", "status", "start", "due", "project_id"), "project": pname(pm, t["project_id"]),
                    "assignee": nm.get(t.get("assignee_id") or "", "")})
    return out or "해당하는 업무가 없습니다."


TASK_STATUS = ["예정", "진행 중", "완료"]


@tool("create_task", "업무 추가", "과제·프로젝트에 세부업무를 추가한다. 담당자는 그 과제 참여자여야 한다(배정되면 담당자에게 알림).",
      {"project_id": S("과제 id"), "title": S("업무 제목"), "assignee_id": S("담당자 id(비우면 미지정)"),
       "status": S("상태", enum=TASK_STATUS), "start": S("시작 " + DATE), "due": S("마감 " + DATE), "body": S("설명(글 또는 HTML)")},
      ["project_id", "title"], read_only=False, who=researcher)
async def create_task(ctx: Ctx, a: dict):
    body = {"title": a["title"], "assignee_id": a.get("assignee_id", ""), "status": a.get("status") or "예정",
            "start": d(a.get("start"), "시작일"), "due": d(a.get("due"), "마감일"), "body": to_html(a.get("body", ""))}
    t = await ctx.call("projects", "POST", f"/projects/{a['project_id']}/tasks", json=body)
    return {"created": pick(t, "id", "title", "status", "due", "assignee_id")}


@tool("update_task", "업무 수정", "세부업무의 상태·마감·담당자·제목을 바꾼다(주지 않은 항목은 그대로).",
      {"task_id": S("업무 id"), "title": S("새 제목"), "status": S("상태", enum=TASK_STATUS), "assignee_id": S("담당자 id"),
       "start": S("시작 " + DATE), "due": S("마감 " + DATE), "body": S("설명(글 또는 HTML) — 주면 통째로 바뀐다")},
      ["task_id"], read_only=False, who=researcher)
async def update_task(ctx: Ctx, a: dict):
    rows = await ctx.get("projects", "/tasks")
    cur = next((t for t in rows if t["id"] == a["task_id"]), None)
    if not cur:
        raise ToolError("업무를 찾을 수 없습니다(볼 권한이 없거나 삭제됨)")
    body = {k: cur.get(k) for k in ("title", "assignee_id", "status", "start", "due", "done_date", "body", "link", "files")}
    for k in ("title", "assignee_id", "status"):
        if a.get(k) is not None:
            body[k] = a[k]
    for k in ("start", "due"):
        if k in a:
            body[k] = d(a[k])
    if "body" in a:
        body["body"] = to_html(a["body"])
    body["link"] = body.get("link") or ""
    body["files"] = body.get("files") or []
    t = await ctx.call("projects", "PATCH", f"/tasks/{a['task_id']}", json=body)
    return {"updated": pick(t, "id", "title", "status", "due", "assignee_id", "done_date")}


@tool("set_milestone_done", "마일스톤 완료", "과제 마일스톤을 완료(또는 미완료)로 표시한다.",
      {"milestone_id": S("마일스톤 id"), "done": B("완료 여부(기본 true)")}, ["milestone_id"], read_only=False, who=researcher)
async def set_milestone_done(ctx: Ctx, a: dict):
    m = await ctx.call("projects", "PATCH", f"/milestones/{a['milestone_id']}", json={"done": a.get("done", True)})
    return {"updated": pick(m, "id", "name", "due", "done")}


# ───────────────────────── 업무일지 ─────────────────────────
@tool("list_daily_logs", "업무일지", "내 개인 업무일지(할 일·한 일). 기본은 오늘.",
      {"start": S("시작 " + DATE), "end": S("끝 " + DATE)}, who=researcher)
async def list_daily_logs(ctx: Ctx, a: dict):
    pm = await projects_map(ctx)
    rows = await ctx.get("projects", "/dailylogs", start=d(a.get("start")), end=d(a.get("end")))
    return [{**pick(r, "id", "date", "title", "note"), "done": r.get("done", False), "project": pname(pm, r.get("project_id"))}
            for r in rows] or "기록이 없습니다."


@tool("add_daily_log", "업무일지 추가", "업무일지에 항목을 적는다(오늘 할 일·한 일).",
      {"title": S("내용(한 줄)"), "date": S(DATE + " — 기본 오늘"), "project_id": S("관련 과제 id"),
       "done": B("이미 한 일이면 true"), "note": S("메모")}, ["title"], read_only=False, who=researcher)
async def add_daily_log(ctx: Ctx, a: dict):
    r = await ctx.call("projects", "POST", "/dailylogs", json={
        "date": d(a.get("date")) or today().isoformat(), "title": a["title"], "project_id": a.get("project_id", ""),
        "done": bool(a.get("done")), "note": a.get("note", "")})
    return {"created": pick(r, "id", "date", "title", "done")}


@tool("update_daily_log", "업무일지 수정", "업무일지 항목을 완료 표시하거나 고친다.",
      {"log_id": S("항목 id"), "done": B("완료 여부"), "title": S("내용"), "note": S("메모")},
      ["log_id"], read_only=False, who=researcher)
async def update_daily_log(ctx: Ctx, a: dict):
    body = {k: a[k] for k in ("done", "title", "note") if k in a}
    r = await ctx.call("projects", "PATCH", f"/dailylogs/{a['log_id']}", json=body)
    return {"updated": pick(r, "id", "date", "title", "done")}


# ───────────────────────── 연구노트 ─────────────────────────
@tool("list_notes", "연구노트 목록", "내가 볼 수 있는 연구노트(제목·제출 상태). 본문은 get_note.",
      {"query": S("제목에 이 낱말이 든 것만")}, who=lambda c: c.role in ("prof", "phd", "master", "under"))
async def list_notes(ctx: Ctx, a: dict):
    nm = await names(ctx)
    rows = await ctx.get("projects", "/notes")
    q = (a.get("query") or "").lower()
    return [{**pick(n, "id", "parent_id", "title", "updated_at", "project_id"), "owner": nm.get(n["owner_id"], ""),
             "submitted": bool(n.get("locked_by"))} for n in rows if q in (n.get("title") or "").lower()]


@tool("get_note", "연구노트 읽기", "연구노트 한 편의 본문.", {"note_id": S("노트 id")}, ["note_id"],
      who=lambda c: c.role in ("prof", "phd", "master", "under"))
async def get_note(ctx: Ctx, a: dict):
    rows = await ctx.get("projects", "/notes")
    n = next((x for x in rows if x["id"] == a["note_id"]), None)
    if not n:
        raise ToolError("노트를 찾을 수 없습니다(볼 권한이 없거나 삭제됨)")
    nm = await names(ctx)
    return {**pick(n, "id", "title", "tags", "project_id", "updated_at"), "owner": nm.get(n["owner_id"], ""),
            "submitted": bool(n.get("locked_by")), "content": plain(n.get("content"), 20000)}


@tool("write_note", "연구노트 쓰기", "연구노트를 새로 만들거나(note_id 없음) 기존 노트에 덧붙이거나 고친다. 제출된 노트는 고칠 수 없다.",
      {"note_id": S("고칠 노트 id(비우면 새 노트)"), "title": S("제목"), "content": S("본문(글 또는 HTML)"),
       "mode": S("기존 노트일 때 append(뒤에 덧붙임, 기본) | replace(통째로 바꿈)", enum=["append", "replace"]),
       "parent_id": S("새 노트를 넣을 상위 노트 id"), "project_id": S("관련 과제 id"), "tags": L("태그")},
      read_only=False, who=lambda c: c.role in ("prof", "phd", "master", "under"))
async def write_note(ctx: Ctx, a: dict):
    if not a.get("note_id"):
        n = await ctx.call("projects", "POST", "/notes", json={
            "title": a.get("title") or "제목 없음", "content": to_html(a.get("content", "")), "parent_id": a.get("parent_id", ""),
            "project_id": a.get("project_id", ""), "tags": a.get("tags") or []})
        return {"created": pick(n, "id", "title")}
    body: dict[str, Any] = {}
    if a.get("content"):
        if a.get("mode", "append") == "append":
            rows = await ctx.get("projects", "/notes")
            cur = next((x for x in rows if x["id"] == a["note_id"]), None)
            if not cur:
                raise ToolError("노트를 찾을 수 없습니다")
            body["content"] = (cur.get("content") or "") + to_html(a["content"])
        else:
            body["content"] = to_html(a["content"])
    for k in ("title", "project_id", "tags"):
        if k in a:
            body[k] = a[k]
    n = await ctx.call("projects", "PATCH", f"/notes/{a['note_id']}", json=body)
    return {"updated": pick(n, "id", "title", "updated_at")}


# ───────────────────────── 실적 ─────────────────────────
PUB_STATUS = ["작성중", "투고", "심사중", "게재확정", "게재완료"]


@tool("list_publications", "논문·실적", "연구실 실적(논문·학회·특허). 확인 대기(confirmed=false)는 교수·행정 확인 전이라 과제 실적에 아직 안 잡힌다.",
      {"mine": B("내가 등록했거나 저자인 것만"), "status": S("이 상태만", enum=PUB_STATUS)}, who=researcher)
async def list_publications(ctx: Ctx, a: dict):
    rows = await ctx.get("projects", "/publications")
    out = []
    for p in rows:
        if a.get("mine") and ctx.uid not in [p.get("by_id"), *(p.get("author_uids") or [])]:
            continue
        if a.get("status") and p.get("status") != a["status"]:
            continue
        out.append({**pick(p, "id", "kind", "title", "authors", "status", "scope", "index_type", "pub_date", "funding_ids"),
                    "confirmed": p.get("confirmed", True)})
    return out


@tool("add_publication", "실적 등록", "논문·학회·특허 실적을 등록한다. 학생이 등록하면 교수·행정 확인 후 집계된다.",
      {"kind": S("종류: 국제논문지·국내논문지·국제학술대회·국내학술대회·국제특허·국내특허·기타"), "title": S("제목"),
       "authors": S("저자 표기(예: 홍길동, 김철수)"), "status": S("상태", enum=PUB_STATUS), "scope": S("국내 | 국외", enum=["국내", "국외"]),
       "venue_index": S("SCI(E) | KCI | 기타"), "pub_date": S("게재일 " + DATE), "funding_ids": L("사사한 연구과제 id 목록"),
       "author_uids": L("저자인 연구실 구성원 id 목록")}, ["kind", "title"], read_only=False, who=researcher)
async def add_publication(ctx: Ctx, a: dict):
    p = await ctx.call("projects", "POST", "/publications", json={
        "kind": a["kind"], "title": a["title"], "authors": a.get("authors", ""), "status": a.get("status") or "작성중",
        "scope": a.get("scope") or "국외", "index_type": a.get("venue_index", ""), "pub_date": d(a.get("pub_date")),
        "funding_ids": a.get("funding_ids") or [], "author_uids": a.get("author_uids") or []})
    return {"created": pick(p, "id", "title", "status"), "confirmed": p.get("confirmed")}


# ───────────────────────── 회의록 ─────────────────────────
@tool("list_meetings", "회의록", "회의록 목록(최근 순). 액션아이템 포함.",
      {"limit": I("최대 건수(기본 10)"), "project_id": S("이 과제 회의만")}, who=lambda c: c.role != "staff")
async def list_meetings(ctx: Ctx, a: dict):
    nm = await names(ctx)
    rows = await ctx.get("boards", "/meetings")
    if a.get("project_id"):
        rows = [m for m in rows if m.get("project_id") == a["project_id"]]
    return [{**pick(m, "id", "date", "title", "project_id"), "attendees": [nm.get(u, u) for u in m.get("attendees") or []],
             "decisions": plain(m.get("decisions"), 2000),
             "actions": [{**pick(x, "id", "title", "due", "done"), "assignee": nm.get(x.get("assignee_id") or "", "")}
                         for x in m.get("actions") or []]}
            for m in rows[: int(a.get("limit") or 10)]]


@tool("create_meeting", "회의록 작성", "회의록을 남긴다. 액션아이템 담당자에게 알림이 간다.",
      {"date": S(DATE + " — 기본 오늘"), "title": S("회의 제목"), "project_id": S("관련 과제 id"),
       "attendee_ids": L("참석자 id 목록"), "decisions": S("논의·결정 사항(글 또는 HTML)"),
       "actions": {"type": "array", "description": "액션아이템",
                   "items": {"type": "object", "properties": {"title": S("할 일"), "assignee_id": S("담당자 id"), "due": S("기한 " + DATE)},
                             "required": ["title"]}}},
      ["title"], read_only=False, who=lambda c: c.role != "staff")
async def create_meeting(ctx: Ctx, a: dict):
    acts = [{"title": x["title"], "assignee_id": x.get("assignee_id", ""), "due": d(x.get("due")), "done": False}
            for x in a.get("actions") or []]
    m = await ctx.call("boards", "POST", "/meetings", json={
        "date": d(a.get("date")) or today().isoformat(), "title": a["title"], "project_id": a.get("project_id", ""),
        "attendees": a.get("attendee_ids") or [], "decisions": to_html(a.get("decisions", "")), "actions": acts})
    return {"created": pick(m, "id", "date", "title"), "actions": len(acts)}


@tool("toggle_meeting_action", "액션아이템 완료", "회의 액션아이템의 완료 여부를 뒤집는다.",
      {"meeting_id": S("회의 id"), "action_id": S("액션아이템 id")}, ["meeting_id", "action_id"], read_only=False,
      who=lambda c: c.role != "staff")
async def toggle_meeting_action(ctx: Ctx, a: dict):
    m = await ctx.call("boards", "POST", f"/meetings/{a['meeting_id']}/actions/{a['action_id']}/toggle")
    act = next((x for x in m.get("actions") or [] if x["id"] == a["action_id"]), {})
    return {"action": pick(act, "id", "title", "done")}


# ───────────────────────── 전자결재 ─────────────────────────
def _my_turn(doc: dict, uid: str) -> bool:
    if doc.get("status") != "진행":
        return False
    cur = next((s for s in doc.get("steps") or [] if not s.get("decision")), None)
    return bool(cur and cur.get("uid") == uid)


def _doc(doc: dict, nm: dict, full: bool = False) -> dict:
    out = {**pick(doc, "id", "doc_no", "type", "title", "status", "amount", "project_id", "created_at", "period_start", "period_end"),
           "drafter": nm.get(doc.get("by_id") or "", ""),
           "line": [f"{nm.get(s['uid'], s['uid'])}:{s.get('decision') or '대기'}" for s in doc.get("steps") or []]}
    if full:
        out["content"] = plain(doc.get("content"), 8000)
        out["version"] = doc.get("version")
        out["comments"] = [f"{nm.get(s['uid'], '')}: {s['comment']}" for s in doc.get("steps") or [] if s.get("comment")]
        out["cc"] = [nm.get(u, u) for u in doc.get("cc_uids") or []]
        out["files"] = [f.get("name") for f in doc.get("files") or []]
    return out


@tool("list_approvals", "결재 문서함", "전자결재 문서 목록. box: todo(내 결재 차례, 기본) | inbox(내가 결재선에 있는 전체) | mine(내가 올린) | cc(참조)",
      {"box": S("문서함", enum=["todo", "inbox", "mine", "cc"]), "status": S("이 상태만: 임시저장·진행·승인·반려·회수")})
async def list_approvals(ctx: Ctx, a: dict):
    box = a.get("box") or "todo"
    nm = await names(ctx)
    rows = await ctx.get("boards", "/approvals/" + {"todo": "inbox", "inbox": "inbox", "mine": "mine", "cc": "cc"}[box])
    if box == "todo":
        rows = [x for x in rows if _my_turn(x, ctx.uid)]
    if a.get("status"):
        rows = [x for x in rows if x.get("status") == a["status"]]
    return [_doc(x, nm) for x in rows[:50]] or "해당하는 문서가 없습니다."


async def _find_doc(ctx: Ctx, aid: str) -> dict:
    for box in ("inbox", "mine", "cc"):
        for x in await ctx.get("boards", f"/approvals/{box}"):
            if x["id"] == aid or x.get("doc_no") == aid:
                return x
    raise ToolError("결재 문서를 찾을 수 없습니다(내가 기안·결재·참조한 문서만 볼 수 있습니다)")


@tool("get_approval", "결재 문서 보기", "결재 문서 한 건의 본문·결재선·의견.", {"approval_id": S("문서 id 또는 문서번호")}, ["approval_id"])
async def get_approval(ctx: Ctx, a: dict):
    return _doc(await _find_doc(ctx, a["approval_id"]), await names(ctx), full=True)


@tool("decide_approval", "결재 승인·반려", "내 차례인 결재 문서를 승인하거나 반려한다. 반려에는 의견이 필요하다. 실행 전 사용자에게 문서와 결정을 확인받을 것.",
      {"approval_id": S("문서 id 또는 문서번호"), "decision": S("승인 | 반려", enum=["승인", "반려"]), "comment": S("의견")},
      ["approval_id", "decision"], read_only=False)
async def decide_approval(ctx: Ctx, a: dict):
    doc = await _find_doc(ctx, a["approval_id"])
    if not _my_turn(doc, ctx.uid):
        raise ToolError("지금 내 결재 차례인 문서가 아닙니다")
    r = await ctx.call("boards", "POST", f"/approvals/{doc['id']}/decide",
                       json={"decision": a["decision"], "comment": a.get("comment", ""), "version": doc.get("version")})
    return {"decided": a["decision"], "doc_no": r.get("doc_no"), "status": r.get("status")}


@tool("create_approval", "결재 상신", "보고서·사유서·구매 품의·출장 품의 등 결재 문서를 올린다. 휴가는 request_leave 를 쓴다. "
      "type 은 get_lab_settings 의 approval_types 이름. 구매·출장 품의는 승인되면 집행 초안(출장은 출장 근태도)이 자동으로 생긴다.",
      {"type": S("문서 종류(예: 주간보고·월간보고·일반보고·사유서·구매 품의·출장 품의)"), "title": S("제목"),
       "content": S("본문(글 또는 HTML)"), "approver_ids": L("결재선 — 결재할 순서대로 사람 id"), "cc_ids": L("참조자 id"),
       "project_id": S("관련 과제 id(품의는 필수)"), "amount": I("금액(원, 품의)"), "budget_category": S("비목(품의, 예: 재료비)"),
       "period_start": S("출장 시작 " + DATE), "period_end": S("출장 끝 " + DATE), "draft": B("임시저장만(상신하지 않음)")},
      ["type", "title"], read_only=False)
async def create_approval(ctx: Ctx, a: dict):
    if not a.get("draft") and not a.get("approver_ids"):
        raise ToolError("결재선(approver_ids)이 필요합니다 — list_members 로 결재자 id 를 찾으세요")
    r = await ctx.call("boards", "POST", "/approvals", json={
        "type": a["type"], "title": a["title"], "content": to_html(a.get("content", "")),
        "approver_ids": a.get("approver_ids") or [], "cc_uids": a.get("cc_ids") or [], "project_id": a.get("project_id", ""),
        "amount": int(a.get("amount") or 0), "deduct_account": a.get("budget_category", ""),
        "period_start": d(a.get("period_start")), "period_end": d(a.get("period_end")), "draft": bool(a.get("draft"))})
    return {"created": pick(r, "id", "doc_no", "status", "title")}


@tool("recall_approval", "결재 회수", "내가 올린 문서를 회수한다(아직 아무도 결재하지 않았을 때).",
      {"approval_id": S("문서 id 또는 문서번호")}, ["approval_id"], read_only=False)
async def recall_approval(ctx: Ctx, a: dict):
    doc = await _find_doc(ctx, a["approval_id"])
    r = await ctx.call("boards", "POST", f"/approvals/{doc['id']}/recall", json={})
    return {"recalled": pick(r, "doc_no", "status")}


# ───────────────────────── 근태·휴가 ─────────────────────────
@tool("attendance", "출퇴근", "출근·자리비움·복귀·퇴근을 찍거나(action) 오늘 상태를 본다(status). 교수·행정은 status 로 연구실 전체 오늘 근태를 본다.",
      {"action": S("status(기본) | check_in | away | back | check_out", enum=["status", "check_in", "away", "back", "check_out"]),
       "note": S("출근 메모")}, read_only=False, who=lambda c: c.role != "admin")
async def attendance(ctx: Ctx, a: dict):
    act = a.get("action") or "status"
    if act == "status":
        rows = await ctx.get("attendance", "/attendance/today")
        nm = await names(ctx)
        return [{**pick(r, "date", "status", "check_in", "check_out", "work_min"), "who": nm.get(r["uid"], r["uid"])} for r in rows] \
            or "오늘 출근 기록이 없습니다."
    path = {"check_in": "/attendance/check-in", "away": "/attendance/away", "back": "/attendance/back", "check_out": "/attendance/check-out"}[act]
    r = await ctx.call("attendance", "POST", path, json={"note": a.get("note", "")} if act == "check_in" else None)
    return pick(r, "date", "status", "check_in", "check_out", "work_min")


@tool("leave_status", "휴가 현황", "내 연차 잔여와 휴가 신청 내역.", who=lambda c: c.role != "admin")
async def leave_status(ctx: Ctx, a: dict):
    bal = await ctx.get("attendance", "/leaves/balance")
    rows = await ctx.get("attendance", "/leaves/me")
    return {"granted": bal["granted"], "used": bal["used"], "left": bal["granted"] - bal["used"],
            "leaves": [pick(x, "id", "type", "start_date", "end_date", "days", "status", "reason") for x in rows[:30]]}


@tool("request_leave", "휴가 신청", "휴가를 신청하고 결재를 올린다(결재자: 지도교수 → 행정 → 위임 순 자동). 일수는 서버가 근무일로 계산한다. "
      "실행 전 사용자에게 종류·기간을 확인받을 것.",
      {"type": S("휴가 종류(연차·반차·병가·공가·학회·출장 등)"), "start_date": S("시작 " + DATE), "end_date": S("끝 " + DATE + "(반차는 시작일과 같게)"),
       "reason": S("사유")}, ["type", "start_date", "end_date"], read_only=False, who=lambda c: c.role != "admin")
async def request_leave(ctx: Ctx, a: dict):
    users = await ctx.get("members", "/users")
    ok = [u for u in users if u["id"] != ctx.uid and u.get("active", True)]
    approver = next((u for u in ok if u["role"] == "prof"), None) or next((u for u in ok if u["role"] == "staff"), None) \
        or next((u for u in ok if u.get("delegated_admin") and u["role"] != "admin"), None)
    if not approver:
        raise ToolError("결재할 사람을 찾지 못했습니다 — 지도교수·행정 계정이 필요합니다")
    s, e = d(a["start_date"], "시작일"), d(a["end_date"], "종료일")
    lv = await ctx.call("attendance", "POST", "/leaves", json={"type": a["type"], "start_date": s, "end_date": e, "days": 0,
                                                                 "reason": a.get("reason", "")})
    try:
        doc = await ctx.call("boards", "POST", "/approvals", json={
            "type": "휴가", "title": f"휴가 신청 · {a['type']} ({s}~{e}, {lv['days']}일)",
            "content": f"<p>{html.escape(a.get('reason') or '(사유 없음)')}</p>", "approver_ids": [approver["id"]],
            "source_ref": f"leave:{lv['id']}"})
    except UpstreamError:
        # 결재 문서가 없으면 아무도 처리할 수 없는 '대기'로 남는다 — 화면과 같이 거둔다
        try:
            await ctx.call("attendance", "POST", f"/leaves/{lv['id']}/cancel")
        except UpstreamError:
            pass
        raise
    return {"leave": pick(lv, "id", "type", "start_date", "end_date", "days", "status"), "approval_doc": doc.get("doc_no"),
            "approver": approver["name"]}


@tool("cancel_leave", "휴가 취소", "내 휴가를 취소한다(대기 중이면 결재 문서도 회수, 승인된 휴가는 시작 전까지·잔여 복원).",
      {"leave_id": S("휴가 id(leave_status)")}, ["leave_id"], read_only=False, destructive=True, who=lambda c: c.role != "admin")
async def cancel_leave(ctx: Ctx, a: dict):
    rows = await ctx.get("attendance", "/leaves/me")
    lv = next((x for x in rows if x["id"] == a["leave_id"]), None)
    if not lv:
        raise ToolError("내 휴가에서 찾을 수 없습니다")
    await ctx.call("attendance", "POST", f"/leaves/{lv['id']}/cancel")
    note = ""
    if lv["status"] == "대기":
        mine = await ctx.get("boards", "/approvals/mine")
        doc = next((x for x in mine if x.get("source_ref") == f"leave:{lv['id']}" and x.get("status") in ("진행", "임시저장")), None)
        if doc:
            if any(s.get("decision") for s in doc.get("steps") or []):
                note = "결재가 이미 진행 중이라 결재 문서는 회수하지 못했습니다 — 결재자에게 반려를 요청하세요"
            else:
                await ctx.call("boards", "POST", f"/approvals/{doc['id']}/recall", json={})
                note = "결재 문서도 회수했습니다"
    return {"cancelled": pick(lv, "type", "start_date", "end_date"), "note": note}


@tool("request_attendance_fix", "근태 정정 요청", "출퇴근 기록 정정을 요청한다(교수·행정이 승인).",
      {"date": S(DATE), "check_in": S("출근 시각 HH:MM"), "check_out": S("퇴근 시각 HH:MM"), "reason": S("사유")},
      ["date", "reason"], read_only=False, who=lambda c: c.role in ("phd", "master", "under", "staff"))
async def request_attendance_fix(ctx: Ctx, a: dict):
    r = await ctx.call("attendance", "POST", "/attendance/correct-requests", json={
        "date": d(a["date"]), "check_in": a.get("check_in", ""), "check_out": a.get("check_out", ""), "reason": a["reason"]})
    return {"requested": pick(r, "id", "date", "check_in", "check_out", "status")}


@tool("pending_hr_requests", "근태·휴가 처리 대기", "교수·행정: 승인 기다리는 휴가와 근태 정정 요청.", who=manager)
async def pending_hr_requests(ctx: Ctx, a: dict):
    nm = await names(ctx)
    lv = await ctx.get("attendance", "/leaves/inbox")
    cr = await ctx.get("attendance", "/attendance/correct-requests")
    return {"leaves": [{**pick(x, "id", "type", "start_date", "end_date", "days", "reason"), "who": nm.get(x["uid"], "")} for x in lv],
            "attendance_fixes": [{**pick(x, "id", "date", "check_in", "check_out", "reason"), "who": nm.get(x["uid"], "")}
                                 for x in cr if x.get("status") == "대기"],
            "hint": "휴가 승인·반려는 결재 문서(list_approvals)로, 근태 정정은 decide_attendance_fix 로 한다."}


@tool("decide_attendance_fix", "근태 정정 처리", "교수·행정: 근태 정정 요청을 승인·반려한다.",
      {"request_id": S("요청 id"), "decision": S("승인 | 반려", enum=["승인", "반려"]), "note": S("메모")},
      ["request_id", "decision"], read_only=False, who=manager)
async def decide_attendance_fix(ctx: Ctx, a: dict):
    r = await ctx.call("attendance", "POST", f"/attendance/correct-requests/{a['request_id']}/decide",
                       params={"decision": a["decision"], "note": a.get("note", "")})
    return {"decided": pick(r, "id", "date", "status")}


# ───────────────────────── 연구비 ─────────────────────────
@tool("budget_status", "연구비 잔액", "교수·행정: 과제별 이번 연차 비목 예산·집행·잔액.", {"project_id": S("이 과제만")}, who=fin_admin)
async def budget_status(ctx: Ctx, a: dict):
    pm = await projects_map(ctx)
    rows = await ctx.get("funds", "/budgets", current="true", project_id=a.get("project_id"))
    out: dict[str, list] = {}
    for b in rows:
        bal = b["allocated"] + b.get("carry_in", 0) - b.get("carry_out", 0) - b["spent"]
        out.setdefault(pname(pm, b["project_id"]) or b["project_id"], []).append(
            {"비목": b["category"], "연차": b.get("year_no"), "예산": b["allocated"] + b.get("carry_in", 0) - b.get("carry_out", 0),
             "집행": b["spent"], "잔액": bal})
    return out or "예산이 없습니다."


@tool("list_expenses", "연구비 집행 내역", "집행 내역(교수·행정은 전체, 그 외는 본인 것).",
      {"project_id": S("이 과제만"), "status": S("작성중·상신·승인·반려·집행·지급"), "limit": I("최대 건수(기본 30)")})
async def list_expenses(ctx: Ctx, a: dict):
    pm = await projects_map(ctx)
    rows = await ctx.get("funds", "/expenses")
    out = [{**pick(x, "id", "claim_date", "category", "subcategory", "title", "amount", "status"),
            "project": pname(pm, x["project_id"]), "품의초안": (x.get("source_ref") or "").startswith("request:") and not x.get("by_id")}
           for x in rows if (not a.get("project_id") or x["project_id"] == a["project_id"]) and (not a.get("status") or x["status"] == a["status"])]
    return out[: int(a.get("limit") or 30)] or "내역이 없습니다."


@tool("create_expense", "연구비 집행 등록", "교수·행정: 과제 연구비 집행을 등록한다(잔액 초과·마감 연차는 거절).",
      {"project_id": S("연구과제 id"), "category": S("비목(예: 재료비·연구활동비)"), "subcategory": S("세목"), "title": S("내용"),
       "amount": I("금액(원)"), "claim_date": S("집행일 " + DATE + " — 기본 오늘"), "evidence": S("증빙 종류")},
      ["project_id", "category", "title", "amount"], read_only=False, who=fin_admin)
async def create_expense(ctx: Ctx, a: dict):
    r = await ctx.call("funds", "POST", "/expenses", json={
        "project_id": a["project_id"], "category": a["category"], "subcategory": a.get("subcategory", ""), "title": a["title"],
        "amount": int(a["amount"]), "claim_date": d(a.get("claim_date")) or today().isoformat(), "evidence": a.get("evidence", "")})
    return {"created": pick(r, "id", "title", "amount", "status", "year_no")}


@tool("my_payroll", "내 인건비", "내 학생인건비 지급 내역과 과제별 참여율.", {"year": I("연도(기본 올해)")},
      who=lambda c: c.role in ("phd", "master", "under", "prof"))
async def my_payroll(ctx: Ctx, a: dict):
    y = int(a.get("year") or today().year)
    pm = await projects_map(ctx)
    pay = [x for x in await ctx.get("funds", "/payslips", year=y) if x.get("uid") == ctx.uid]
    part = [x for x in await ctx.get("funds", "/participations/all") if x.get("uid") == ctx.uid and str(x.get("month", "")).startswith(str(y))]
    return {"payslips": [{**pick(x, "month", "amount", "status"), "project": pname(pm, x["project_id"])} for x in pay],
            "participation": [{**pick(x, "month", "rate_pct"), "project": pname(pm, x["project_id"])} for x in part]}


# ───────────────────────── 일정·예약 ─────────────────────────
@tool("list_events", "일정", "연구실 캘린더 일정(내가 볼 수 있는 것)과 승인된 휴가.",
      {"start": S("시작 " + DATE + " — 기본 오늘"), "end": S("끝 " + DATE + " — 기본 2주 뒤")})
async def list_events(ctx: Ctx, a: dict):
    s = d(a.get("start")) or today().isoformat()
    e = d(a.get("end")) or (date.fromisoformat(s) + timedelta(days=14)).isoformat()
    nm = await names(ctx)
    ev = [pick(x, "id", "title", "date", "end_date", "time", "type", "scope") for x in await ctx.get("boards", "/events", expand="true")
          if (x.get("end_date") or x["date"]) >= s and x["date"] <= e]
    lv = []
    try:
        lv = [{"who": nm.get(x["uid"], ""), **pick(x, "type", "start_date", "end_date")} for x in await ctx.get("attendance", "/leaves/approved")
              if x["end_date"] >= s and x["start_date"] <= e]
    except UpstreamError:
        pass
    return {"events": sorted(ev, key=lambda x: (x["date"], x.get("time") or "")), "leaves": lv}


@tool("create_event", "일정 추가", "캘린더에 일정을 추가한다. 기본은 나만 보는 개인 일정.",
      {"title": S("제목"), "date": S(DATE), "end_date": S("끝 " + DATE), "time": S("시각 HH:MM"),
       "type": S("업무·회의·마감·출장·개인·기타"), "scope": S("개인 | 구성원 선택 | 전체 구성원", enum=["개인", "구성원 선택", "전체 구성원"]),
       "attendee_ids": L("구성원 선택일 때 참석자 id"), "detail": S("메모")}, ["title", "date"], read_only=False)
async def create_event(ctx: Ctx, a: dict):
    r = await ctx.call("boards", "POST", "/events", json={
        "title": a["title"], "date": d(a["date"]), "end_date": d(a.get("end_date")), "time": a.get("time", ""),
        "type": a.get("type") or "업무", "scope": a.get("scope") or "개인", "attendees": a.get("attendee_ids") or [],
        "detail": a.get("detail", ""), "link": "", "repeat": "없음"})
    return {"created": pick(r, "id", "title", "date", "time", "scope")}


async def _bookables(ctx: Ctx) -> list[str]:
    cfg = await ctx.get("resource", "/config")
    assets = await ctx.get("resource", "/assets")
    return list(dict.fromkeys([*(cfg.get("booking_resources") or []), *[x["name"] for x in assets if x.get("bookable")]]))


@tool("list_bookings", "자원 예약 현황", "세미나실·장비 예약 현황과 예약 가능한 자원 목록.",
      {"start": S("시작 " + DATE + " — 기본 오늘"), "end": S("끝 " + DATE + " — 기본 1주 뒤"), "resource": S("이 자원만")},
      who=lambda c: c.role != "admin")
async def list_bookings(ctx: Ctx, a: dict):
    s = d(a.get("start")) or today().isoformat()
    e = d(a.get("end")) or (date.fromisoformat(s) + timedelta(days=7)).isoformat()
    nm = await names(ctx)
    rows = [{**pick(b, "id", "resource", "date", "end_date", "start", "end", "purpose"), "by": nm.get(b["by_id"], ""), "mine": b["by_id"] == ctx.uid}
            for b in await ctx.get("resource", "/bookings")
            if (b.get("end_date") or b["date"]) >= s and b["date"] <= e and (not a.get("resource") or b["resource"] == a["resource"])]
    return {"bookable": await _bookables(ctx), "bookings": sorted(rows, key=lambda b: (b["date"], b.get("start") or ""))}


@tool("book_resource", "자원 예약", "세미나실·장비를 예약한다(겹치면 거절). 시간을 비우면 종일.",
      {"resource": S("자원 이름(list_bookings 의 bookable)"), "date": S(DATE), "start": S("시작 HH:MM"), "end": S("끝 HH:MM"),
       "end_date": S("여러 날이면 마지막 날 " + DATE), "purpose": S("용도")}, ["resource", "date"], read_only=False,
      who=lambda c: c.role != "admin")
async def book_resource(ctx: Ctx, a: dict):
    r = await ctx.call("resource", "POST", "/bookings", json={
        "resource": a["resource"], "date": d(a["date"]), "end_date": d(a.get("end_date")), "start": a.get("start", ""),
        "end": a.get("end", ""), "purpose": a.get("purpose", "")})
    return {"booked": pick(r, "id", "resource", "date", "end_date", "start", "end")}


@tool("cancel_booking", "예약 취소", "예약을 취소한다(본인 예약, 교수·행정은 조정 가능).", {"booking_id": S("예약 id")}, ["booking_id"],
      read_only=False, destructive=True, who=lambda c: c.role != "admin")
async def cancel_booking(ctx: Ctx, a: dict):
    await ctx.call("resource", "DELETE", f"/bookings/{a['booking_id']}")
    return "예약을 취소했습니다."


# ───────────────────────── 공지·게시판 ─────────────────────────
@tool("list_notices", "공지", "공지사항. 필독인데 아직 확인하지 않은 것이 위로 온다.",
      {"unacked_only": B("필독 중 내가 확인 안 한 것만"), "limit": I("최대 건수(기본 15)")}, who=researcher)
async def list_notices(ctx: Ctx, a: dict):
    rows = await ctx.get("boards", "/notices")
    out = []
    for n in rows:
        acked = ctx.uid in (n.get("acked_user_ids") or [])
        if a.get("unacked_only") and (not n.get("required") or acked):
            continue
        out.append({**pick(n, "id", "title", "due", "created_at"), "required": n.get("required", False), "acked": acked,
                    "body": plain(n.get("body"), 1500)})
    return out[: int(a.get("limit") or 15)] or "해당하는 공지가 없습니다."


@tool("ack_notice", "공지 확인", "필독 공지를 읽었다고 표시한다.", {"notice_id": S("공지 id")}, ["notice_id"], read_only=False, who=researcher)
async def ack_notice(ctx: Ctx, a: dict):
    await ctx.call("boards", "POST", f"/notices/{a['notice_id']}/ack")
    return "확인 처리했습니다."


@tool("create_notice", "공지 작성", "교수·행정: 공지를 올린다(대상 비우면 전원).",
      {"title": S("제목"), "body": S("본문(글 또는 HTML)"), "required": B("필독 여부"), "due": S("확인 기한 " + DATE),
       "target_ids": L("대상자 id(비우면 전원)")}, ["title"], read_only=False, who=manager)
async def create_notice(ctx: Ctx, a: dict):
    r = await ctx.call("boards", "POST", "/notices", json={
        "title": a["title"], "body": to_html(a.get("body", "")), "required": bool(a.get("required")), "due": d(a.get("due")),
        "link": "", "files": [], "target_user_ids": a.get("target_ids") or [], "notify_uids": []})
    return {"created": pick(r, "id", "title", "required")}


@tool("list_posts", "게시판", "게시판 글(정보공유·논문리뷰·자유게시판).",
      {"category": S("정보공유 | 논문리뷰 | 자유게시판"), "limit": I("최대 건수(기본 15)")}, who=lambda c: c.role in ("prof", "phd", "master", "under"))
async def list_posts(ctx: Ctx, a: dict):
    nm = await names(ctx)
    rows = await ctx.get("boards", "/posts", cat=a.get("category"))
    return [{**pick(p, "id", "cat", "title", "created_at"), "by": nm.get(p["by_id"], ""), "comments": len(p.get("comments") or []),
             "body": plain(p.get("body"), 600)} for p in rows[: int(a.get("limit") or 15)]]


@tool("create_post", "게시글 작성", "게시판에 글을 쓴다.",
      {"category": S("정보공유 | 논문리뷰 | 자유게시판"), "title": S("제목"), "body": S("본문(글 또는 HTML)"), "link": S("관련 링크(http/https)")},
      ["title"], read_only=False, who=lambda c: c.role in ("prof", "phd", "master", "under"))
async def create_post(ctx: Ctx, a: dict):
    r = await ctx.call("boards", "POST", "/posts", json={
        "cat": a.get("category") or "정보공유", "title": a["title"], "body": to_html(a.get("body", "")), "link": a.get("link", ""),
        "files": [], "min_role": ""})
    return {"created": pick(r, "id", "cat", "title")}


# ───────────────────────── 목표(OKR) ─────────────────────────
@tool("list_goals", "목표(OKR)", "내 목표와 핵심결과(교수는 전체, owner_id 로 사람 지정).",
      {"period": S("기간(예: 2026-H2)"), "owner_id": S("교수만: 이 사람 것")}, who=lambda c: c.role in ("prof", "phd", "master", "under"))
async def list_goals(ctx: Ctx, a: dict):
    nm = await names(ctx)
    rows = await ctx.get("projects", "/objectives", period=a.get("period"), owner_id=a.get("owner_id"))
    return [{**pick(o, "id", "period", "title"), "owner": nm.get(o["owner_id"], ""),
             "key_results": [pick(k, "id", "title", "current", "target", "unit") for k in o.get("key_results") or []]} for o in rows]


@tool("update_key_result", "핵심결과 진척", "핵심결과의 현재 값을 갱신한다.", {"key_result_id": S("핵심결과 id"), "current": {"type": "number", "description": "현재 값"}},
      ["key_result_id", "current"], read_only=False, who=lambda c: c.role in ("prof", "phd", "master", "under"))
async def update_key_result(ctx: Ctx, a: dict):
    r = await ctx.call("projects", "PATCH", f"/key-results/{a['key_result_id']}", json={"current": float(a["current"])})
    return {"updated": pick(r, "id", "title", "current", "target", "unit")}


# ───────────────────────── 설정값 ─────────────────────────
@tool("get_lab_settings", "연구실 기준값", "결재 문서 종류, 휴가 종류, 비목, 실적 종류, 예약 자원 같은 연구실 기준값.")
async def get_lab_settings(ctx: Ctx, a: dict):
    out: dict[str, Any] = {}
    for svc, keys in (("boards", ("approval_types", "post_types", "event_types")), ("attendance", ("leave_types",)),
                      ("funds", ("budget_types",)), ("projects", ("pub_types", "project_types")), ("resource", ("booking_resources",))):
        try:
            cfg = await ctx.get(svc, "/config")
        except UpstreamError:
            continue
        for k in keys:
            if k in cfg:
                out[k] = cfg[k]
    if "approval_types" in out:
        out["approval_types"] = [t["name"] if isinstance(t, dict) else t for t in out["approval_types"]]
    return out
