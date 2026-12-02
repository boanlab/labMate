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


@dataclass
class Content:
    """글 말고 MCP content 블록을 그대로 돌려줄 때(예: 첨부 이미지)."""
    blocks: list[dict]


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
    if isinstance(out, Content):
        return {"content": out.blocks, "isError": False}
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
        raise ToolError(f"{name} 형식이 틀렸습니다(YYYY-MM-DD): {v}")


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


NOTIF_SVCS = ("projects", "boards", "attendance", "funds", "resource")
# 알림 종류 묶음 — 화면(frontend/src/lib/notifTypes.ts)과 같게. 구성원이 끈 종류(prefs 'notif_mute')는 보여 주지 않는다.
NOTIF_TYPES = {
    "work": ("task", "project"), "approval": ("approval",), "notice": ("notice",), "meeting": ("meeting",),
    "note": ("note",), "board": ("comment", "post"), "event": ("event",), "leave": ("leave", "attendance"),
    "funds": ("expense", "budget", "payroll"), "booking": ("booking",),
}


@tool("get_notifications", "알림", "내 알림(결재 요청·업무 배정·마감 임박·공지 등)을 모아 보여 준다. id 는 mark_notifications_read 에 쓴다.",
      {"unread_only": B("안 읽은 것만(기본 true)")})
async def get_notifications(ctx: Ctx, a: dict):
    unread = a.get("unread_only", True)
    try:
        prefs = await ctx.get("members", "/prefs")
    except UpstreamError:
        prefs = {}
    dismissed = set(prefs.get("notif_read") or [])
    muted = {k for t in (prefs.get("notif_mute") or []) for k in NOTIF_TYPES.get(t, ())}
    out = []
    for svc in NOTIF_SVCS:
        try:
            rows = await ctx.get(svc, "/notifications")
        except UpstreamError:
            continue
        for n in rows:
            if n.get("derived") and n["id"] in dismissed:
                continue
            if n.get("kind") in muted:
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


@tool("create_task", "업무 추가", "과제·프로젝트에 세부업무를 추가한다. 연구과제는 참여자만 추가하고 맡을 수 있고, 활동 프로젝트는 구성원 누구나(배정되면 담당자에게 알림).",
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
            "submitted": bool(n.get("locked_by")), "locked_by": nm.get(n.get("locked_by") or "", ""),
            "shared_with": [nm.get(u, u) for u in n.get("share_uids") or []],
            "files": [f.get("name") for f in n.get("files") or [] if isinstance(f, dict)], "content": plain(n.get("content"), 20000)}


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
      {"limit": I("최대 건수(기본 10)"), "project_id": S("이 과제 회의만")})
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


@tool("create_notice", "공지 작성", "공지를 올린다(대상 비우면 전원). 구성원 누구나 — 고치거나 지우는 것은 작성자와 교수·행정·위임.",
      {"title": S("제목"), "body": S("본문(글 또는 HTML)"), "required": B("필독 여부"), "due": S("확인 기한 " + DATE),
       "target_ids": L("대상자 id(비우면 전원)")}, ["title"], read_only=False, who=researcher)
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
      {"period": S("분기(예: 2026-4분기) — 비우면 전체"), "owner_id": S("교수만: 이 사람 것")}, who=lambda c: c.role in ("prof", "phd", "master", "under"))
async def list_goals(ctx: Ctx, a: dict):
    nm = await names(ctx)
    rows = await ctx.get("projects", "/objectives", period=a.get("period"), owner_id=a.get("owner_id"))
    return [{**pick(o, "id", "period", "title"), "owner": nm.get(o["owner_id"], ""),
             "key_results": [pick(k, "id", "title", "current", "target", "unit") for k in o.get("key_results") or []]} for o in rows]


@tool("update_key_result", "핵심결과 수정", "핵심결과의 현재 값(진척)이나 이름·목표 값·단위를 바꾼다(준 항목만).",
      {"key_result_id": S("핵심결과 id"), "current": {"type": "number", "description": "현재 값"}, "title": S("이름"),
       "target": {"type": "number", "description": "목표 값"}, "unit": S("단위")},
      ["key_result_id"], read_only=False, who=lambda c: c.role in ("prof", "phd", "master", "under"))
async def update_key_result(ctx: Ctx, a: dict):
    body: dict[str, Any] = {k: a[k] for k in ("title", "unit") if a.get(k)}
    for k in ("current", "target"):
        if a.get(k) is not None:
            body[k] = float(a[k])
    if not body:
        raise ToolError("바꿀 항목이 없습니다.")
    r = await ctx.call("projects", "PATCH", f"/key-results/{a['key_result_id']}", json=body)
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


# ═════════════════════════ 추가 기능 ═════════════════════════
STUDENT_PROF = ("prof", "phd", "master", "under")


def asset_admin(ctx: Ctx) -> bool:
    """자산·인프라 등록·수정 — 교수·행정·관리자·위임·인프라담당(resource 서비스와 같은 범위)."""
    return ctx.role in ("prof", "staff", "admin") or ctx.delegated or ctx.infra


def pub_admin(ctx: Ctx) -> bool:
    return ctx.role in ("prof", "staff", "admin") or ctx.delegated


def project_admin(ctx: Ctx) -> bool:
    return ctx.role in ("prof", "staff", "admin") or ctx.delegated


async def _find(ctx: Ctx, svc: str, path: str, rid: str, what: str, **params) -> dict:
    row = next((x for x in await ctx.get(svc, path, **params) if x.get("id") == rid), None)
    if not row:
        raise ToolError(f"{what}을(를) 찾을 수 없습니다(또는 볼 권한이 없습니다): {rid}")
    return row


# ───────────────────────── 자료실(위키) ─────────────────────────
def _arch_path(pages: dict[str, dict], pid: str) -> str:
    parts, seen = [], set()
    while pid and pid in pages and pid not in seen:
        seen.add(pid)
        parts.append(pages[pid]["title"])
        pid = pages[pid].get("parent_id") or ""
    return " / ".join(reversed(parts))


@tool("list_archive", "자료실", "자료실(연구실 위키) 문서 목록 — 폴더 경로·태그 포함. query 로 제목·태그·본문을 찾는다. 본문은 get_archive_page.",
      {"query": S("찾을 말(제목·태그·본문)"), "parent_id": S("이 문서 바로 아래만")})
async def list_archive(ctx: Ctx, a: dict):
    rows = await ctx.get("projects", "/archive")
    pages = {p["id"]: p for p in rows}
    q = (a.get("query") or "").strip().lower()
    out = []
    for p in rows:
        if a.get("parent_id") and p.get("parent_id") != a["parent_id"]:
            continue
        if q and q not in (p["title"] + " " + " ".join(p.get("tags") or []) + " " + plain(p.get("content"))).lower():
            continue
        out.append({"id": p["id"], "path": _arch_path(pages, p["id"]), **pick(p, "tags", "updated_at"),
                    "children": sum(1 for x in rows if x.get("parent_id") == p["id"])})
    return out or "해당하는 자료가 없습니다."


@tool("get_archive_page", "자료실 문서 읽기", "자료실 문서 한 편의 본문과 첨부 이름.", {"page_id": S("문서 id")}, ["page_id"])
async def get_archive_page(ctx: Ctx, a: dict):
    rows = await ctx.get("projects", "/archive")
    pages = {p["id"]: p for p in rows}
    p = pages.get(a["page_id"])
    if not p:
        raise ToolError(f"자료를 찾을 수 없습니다: {a['page_id']}")
    nm = await names(ctx)
    return {"id": p["id"], "path": _arch_path(pages, p["id"]), "tags": p.get("tags") or [], "content": plain(p.get("content"), 12000),
            "files": [f.get("name") for f in p.get("files") or []], "owner": nm.get(p.get("owner_id") or "", ""),
            "updated_by": nm.get(p.get("updated_by") or "", ""), "updated_at": p.get("updated_at"),
            "children": [{"id": x["id"], "title": x["title"]} for x in rows if x.get("parent_id") == p["id"]]}


@tool("write_archive_page", "자료실 문서 쓰기", "자료실 문서를 새로 만들거나(page_id 없음, parent_id 로 폴더 아래에) 기존 문서에 덧붙이거나(mode=append) "
      "바꾼다(mode=replace). 이전 내용은 버전 기록에 남는다. 다른 사람 문서도 내용은 고칠 수 있다(위키).",
      {"page_id": S("고칠 문서 id(비우면 새 문서)"), "parent_id": S("새 문서를 넣을 상위 문서 id(비우면 최상위)"), "title": S("제목"),
       "content": S("본문(글 또는 HTML)"), "mode": S("append(기본, 끝에 덧붙임) | replace", enum=["append", "replace"]),
       "tags": L("태그(주면 통째로 바뀜)")}, read_only=False)
async def write_archive_page(ctx: Ctx, a: dict):
    body = to_html(a.get("content", ""))
    if not a.get("page_id"):
        if not a.get("title"):
            raise ToolError("새 문서에는 title 이 필요합니다.")
        p = await ctx.call("projects", "POST", "/archive", json={"parent_id": a.get("parent_id", ""), "title": a["title"],
                                                                 "content": body, "tags": a.get("tags") or []})
        return {"created": pick(p, "id", "title")}
    cur = await _find(ctx, "projects", "/archive", a["page_id"], "자료")
    patch: dict[str, Any] = {}
    if a.get("title"):
        patch["title"] = a["title"]
    if a.get("tags") is not None:
        patch["tags"] = a["tags"]
    if a.get("content"):
        patch["content"] = body if a.get("mode") == "replace" else (cur.get("content") or "") + body
    if not patch:
        raise ToolError("바꿀 내용(title·content·tags)이 없습니다.")
    p = await ctx.call("projects", "PATCH", f"/archive/{a['page_id']}", json=patch)
    return {"updated": pick(p, "id", "title", "updated_at")}


# ───────────────────────── 자산·인프라 ─────────────────────────
ASSET_FIELDS = {"name": S("자산명"), "asset_no": S("자산번호"), "asset_class": S("구분(예: 연구실·학과·과제)"), "model": S("모델"),
                "spec": S("사양"), "owner_id": S("관리 책임자 id"), "project_id": S("구입 과제 id"), "building": S("건물"),
                "floor": S("층"), "room": S("호실"), "location": S("세부 위치"), "buy_date": S("구입일 " + DATE),
                "note": S("메모"), "bookable": B("자원예약 대상으로 노출")}


@tool("list_assets", "자산", "연구실 자산(장비·비품) 목록. query 로 이름·자산번호·모델·위치를 찾는다.",
      {"query": S("찾을 말"), "owner_id": S("이 사람이 관리하는 것만")})
async def list_assets(ctx: Ctx, a: dict):
    nm = await names(ctx)
    q = (a.get("query") or "").strip().lower()
    out = []
    for x in await ctx.get("resource", "/assets"):
        if a.get("owner_id") and x.get("owner_id") != a["owner_id"]:
            continue
        hay = " ".join(str(x.get(k) or "") for k in ("name", "asset_no", "model", "spec", "building", "room", "location", "note")).lower()
        if q and q not in hay:
            continue
        out.append({**pick(x, "id", "asset_no", "name", "asset_class", "model", "spec", "building", "floor", "room", "location",
                           "buy_date", "note", "bookable"), "owner": nm.get(x.get("owner_id") or "", "")})
    return out or "해당하는 자산이 없습니다."


@tool("save_asset", "자산 등록·수정", "교수·행정·위임·인프라담당: 자산을 등록하거나(asset_id 없음) 고친다(준 항목만 바뀜).",
      {"asset_id": S("고칠 자산 id(비우면 새로 등록)"), **ASSET_FIELDS}, read_only=False, who=asset_admin)
async def save_asset(ctx: Ctx, a: dict):
    fields = {k: (d(v, k) if k == "buy_date" else v) for k, v in a.items() if k in ASSET_FIELDS}
    if not a.get("asset_id"):
        if not fields.get("name"):
            raise ToolError("새 자산에는 name 이 필요합니다.")
        r = await ctx.call("resource", "POST", "/assets", json=fields)
        return {"created": pick(r, "id", "asset_no", "name")}
    cur = await _find(ctx, "resource", "/assets", a["asset_id"], "자산")
    body = {k: cur.get(k) for k in ASSET_FIELDS if k in cur} | fields   # PATCH 가 전체를 받으므로 기존 값에 덮어쓴다
    r = await ctx.call("resource", "PATCH", f"/assets/{a['asset_id']}", json=body)
    return {"updated": pick(r, "id", "asset_no", "name")}


@tool("list_infra", "서버·인프라", "서버랙별 장비(서버·스위치·스토리지) 배치 — 랙 위치(U), IP, 사양.", {"query": S("장비 이름·IP·종류로 찾기")})
async def list_infra(ctx: Ctx, a: dict):
    q = (a.get("query") or "").strip().lower()
    racks = await ctx.get("resource", "/racks")
    devs = await ctx.get("resource", "/devices")
    out = []
    for r in racks:
        items = sorted([x for x in devs if x.get("rack") == r["name"]], key=lambda x: -int(x.get("pos") or 0))
        if q:
            items = [x for x in items if q in " ".join(str(x.get(k) or "") for k in ("name", "ip", "type", "note", "asset_no")).lower()]
            if not items:
                continue
        out.append({"rack": r["name"], "rack_id": r["id"], "u_height": r.get("u_height"),
                    "devices": [{**pick(x, "id", "name", "type", "pos", "size", "ip", "asset_no", "note"),
                                 **({"spec": x["spec"]} if x.get("spec") else {})} for x in items]})
    return out or "해당하는 장비가 없습니다."


@tool("save_device", "인프라 장비 등록·수정", "교수·행정·위임·인프라담당: 랙에 장비를 등록하거나(device_id 없음) 옮기거나 고친다(겹치는 위치는 거절).",
      {"device_id": S("고칠 장비 id(비우면 새로 등록)"), "rack": S("랙 이름(list_infra 의 rack)"), "pos": I("시작 U(아래가 1)"),
       "size": I("높이 U(기본 1)"), "type": S("서버 | 스위치 | 스토리지 | 기타"), "name": S("장비 이름"), "ip": S("IP"), "note": S("메모")},
      read_only=False, who=asset_admin)
async def save_device(ctx: Ctx, a: dict):
    keys = ("rack", "pos", "size", "type", "name", "ip", "note")
    fields = {k: a[k] for k in keys if k in a}
    if not a.get("device_id"):
        if not fields.get("name") or not fields.get("rack"):
            raise ToolError("새 장비에는 name 과 rack 이 필요합니다.")
        r = await ctx.call("resource", "POST", "/devices", json={"pos": 1, "size": 1, "type": "서버", **fields, "spec": {}})
        return {"created": pick(r, "id", "rack", "pos", "name")}
    if not fields:
        raise ToolError("바꿀 항목이 없습니다.")
    r = await ctx.call("resource", "PATCH", f"/devices/{a['device_id']}", json=fields)
    return {"updated": pick(r, "id", "rack", "pos", "size", "name", "ip")}


# ───────────────────────── AI 멘토 ─────────────────────────
@tool("get_lab_principles", "지도 지침", "지도교수가 정한 연구실 지도 지침(연구 철학·글쓰기·소통 등 분야별). 조언·검토 때 이 기준을 따르면 좋다.",
      who=lambda c: c.role in STUDENT_PROF + ("admin",))
async def get_lab_principles(ctx: Ctx, a: dict):
    rows = await ctx.get("mentor", "/philosophy/principles")
    out: dict[str, list] = {}
    for p in rows:
        if not p.get("approved", True):
            continue
        out.setdefault(p.get("category") or "기타", []).append({"text": p.get("text"), **pick(p, "rationale")})
    return out or "등록된 지도 지침이 없습니다."


@tool("ask_mentor", "AI 멘토에게 묻기", "연구실 AI 멘토(지도교수 지침을 아는 연구실 설정 모델)에게 묻는다. 연구실 비용으로 쓰이며 관리자가 끄거나 역할을 제한했을 수 있다. "
      "사용자가 'AI 멘토'·'멘토'에게 물어 달라고 할 때만 쓴다.",
      {"question": S("질문"), "history": {"type": "array", "description": "이전 대화(선택)",
                                          "items": {"type": "object", "properties": {"role": S("user | assistant", enum=["user", "assistant"]),
                                                                                    "content": S("내용")}, "required": ["role", "content"]}}},
      ["question"], who=lambda c: c.role in STUDENT_PROF)
async def ask_mentor(ctx: Ctx, a: dict):
    hist = [h for h in a.get("history") or [] if isinstance(h, dict)] + [{"role": "user", "content": a["question"]}]
    r = await ctx.call("mentor", "POST", "/chat", json={"history": hist, "screen": "Claude"})
    return r.get("text") or ""


@tool("mentor_review", "AI 멘토 점검", "연구실 AI 멘토가 글을 점검한다(지도교수 지침 기준). kind: note(연구노트)·meeting(회의록)·task(업무)·report(보고서·제안서)·post(공지·게시글). "
      "연구실 비용으로 쓰인다 — 사용자가 멘토 점검을 원할 때만.",
      {"kind": S("점검 종류", enum=["note", "meeting", "task", "report", "post"]), "title": S("제목"), "body": S("점검할 본문")},
      ["kind", "body"], who=lambda c: c.role in STUDENT_PROF)
async def mentor_review(ctx: Ctx, a: dict):
    r = await ctx.call("mentor", "POST", "/review", json={"feature": a["kind"], "title": a.get("title", ""), "body": a["body"][:20000]})
    return r.get("text") or ""


@tool("mentor_weekly_review", "주간 회고 초안", "이번 주 업무일지·완료 업무·회의 액션을 모아 연구실 AI 멘토에게 회고 초안을 받는다(연구실 비용).",
      who=lambda c: c.role in STUDENT_PROF)
async def mentor_weekly_review(ctx: Ctx, a: dict):
    t = today()
    mon = t - timedelta(days=t.weekday())
    s, e = mon.isoformat(), (mon + timedelta(days=6)).isoformat()
    logs = await ctx.get("projects", "/dailylogs", start=s, end=e)
    tasks = await ctx.get("projects", "/tasks")
    mine = [x for x in tasks if x.get("assignee_id") == ctx.uid]
    facts = {
        "한 일(업무일지)": [x["title"] for x in logs if x.get("done")][:30],
        "남은 일(업무일지)": [x["title"] for x in logs if not x.get("done")][:30],
        "완료한 업무": [x["title"] for x in mine if x.get("status") == "완료" and _in_range(x.get("updated_at") or x.get("due"), s, e)][:30],
        "진행 중 업무": [f"{x['title']}(마감 {x.get('due') or '-'})" for x in mine if x.get("status") not in ("완료", "보류")][:30],
    }
    iso = t.isocalendar()
    r = await ctx.call("mentor", "POST", "/weekly-review", json={"week": f"{iso[0]}-W{iso[1]:02d}", "facts": facts})
    return r.get("text") or ""


# ───────────────────────── 게시글 읽기·댓글 ─────────────────────────
@tool("get_post", "게시글 읽기", "게시글 본문과 댓글.", {"post_id": S("글 id")}, ["post_id"], who=lambda c: c.role in STUDENT_PROF)
async def get_post(ctx: Ctx, a: dict):
    p = await ctx.get("boards", f"/posts/{a['post_id']}")
    nm = await names(ctx)
    return {**pick(p, "id", "cat", "title", "link", "created_at"), "by": nm.get(p.get("by_id") or "", ""), "body": plain(p.get("body"), 8000),
            "files": [f.get("name") for f in p.get("files") or []],
            "comments": [{**pick(c, "id", "parent", "at"), "by": c.get("name") or nm.get(c.get("by") or "", ""), "text": c.get("text")}
                         for c in p.get("comments") or []]}


@tool("add_comment", "댓글 달기", "게시글에 댓글(또는 parent_id 로 대댓글)을 단다. 글쓴이에게 알림이 간다.",
      {"post_id": S("글 id"), "text": S("댓글"), "parent_id": S("대댓글이면 부모 댓글 id")}, ["post_id", "text"], read_only=False,
      who=lambda c: c.role in STUDENT_PROF)
async def add_comment(ctx: Ctx, a: dict):
    p = await ctx.call("boards", "POST", f"/posts/{a['post_id']}/comments", json={"text": a["text"], "parent": a.get("parent_id", "")})
    return {"post": pick(p, "id", "title"), "comments": len(p.get("comments") or [])}


# ───────────────────────── 공지·회의록·일정 수정 ─────────────────────────
@tool("update_notice", "공지 수정", "교수·행정·작성자: 공지를 고친다(준 항목만). 필독 공지의 내용을 바꾸면 이미 확인한 사람에게 다시 확인을 받는다.",
      {"notice_id": S("공지 id"), "title": S("제목"), "body": S("본문(글 또는 HTML) — 통째로 바뀜"), "required": B("필독 여부"),
       "due": S("확인 기한 " + DATE + " (빈 문자열이면 없앰)"), "target_ids": L("대상자 id(빈 목록이면 전원)")},
      ["notice_id"], read_only=False, who=researcher)
async def update_notice(ctx: Ctx, a: dict):
    n = await _find(ctx, "boards", "/notices", a["notice_id"], "공지")
    body = {k: n.get(k) for k in ("title", "body", "required", "due", "link", "files", "target_user_ids")}
    if a.get("title"):
        body["title"] = a["title"]
    if "body" in a:
        body["body"] = to_html(a["body"])
    if "required" in a:
        body["required"] = bool(a["required"])
    if "due" in a:
        body["due"] = d(a["due"])
    if "target_ids" in a:
        body["target_user_ids"] = a["target_ids"] or []
    r = await ctx.call("boards", "PATCH", f"/notices/{a['notice_id']}", json={**body, "notify_uids": [], "base_updated_at": n.get("updated_at")})
    return {"updated": pick(r, "id", "title", "required", "due")}


@tool("update_meeting", "회의록 수정", "작성자·참석자·교수·행정·위임: 회의록을 고친다(준 항목만). decisions 는 mode 에 따라 덧붙이거나 바꾸고, add_actions 로 액션아이템을 더한다.",
      {"meeting_id": S("회의 id"), "title": S("제목"), "date": S(DATE), "project_id": S("관련 과제 id"),
       "attendee_ids": L("참석자 id(통째로 바뀜)"), "decisions": S("논의·결정 사항(글 또는 HTML)"),
       "mode": S("decisions 를 append(기본) | replace", enum=["append", "replace"]),
       "add_actions": {"type": "array", "description": "추가할 액션아이템",
                       "items": {"type": "object", "properties": {"title": S("할 일"), "assignee_id": S("담당자 id"), "due": S("기한 " + DATE)},
                                 "required": ["title"]}},
       "remove_action_ids": L("뺄 액션아이템 id")},
      ["meeting_id"], read_only=False)
async def update_meeting(ctx: Ctx, a: dict):
    m = await _find(ctx, "boards", "/meetings", a["meeting_id"], "회의록")
    acts = [x for x in m.get("actions") or [] if x.get("id") not in set(a.get("remove_action_ids") or [])]
    acts += [{"title": x["title"], "assignee_id": x.get("assignee_id", ""), "due": d(x.get("due")), "done": False}
             for x in a.get("add_actions") or []]
    dec = m.get("decisions") or ""
    if a.get("decisions"):
        dec = to_html(a["decisions"]) if a.get("mode") == "replace" else dec + to_html(a["decisions"])
    body = {"date": d(a.get("date")) or m["date"], "title": a.get("title") or m["title"],
            "project_id": a.get("project_id", m.get("project_id") or ""), "attendees": a.get("attendee_ids", m.get("attendees") or []),
            "decisions": dec, "actions": acts, "base_updated_at": m.get("updated_at")}
    r = await ctx.call("boards", "PUT", f"/meetings/{a['meeting_id']}", json=body)
    return {"updated": pick(r, "id", "date", "title"), "actions": len(r.get("actions") or [])}


EVENT_KEYS = ("title", "date", "end_date", "time", "type", "scope", "attendees", "detail", "link", "repeat", "until")


@tool("update_event", "일정 수정", "일정을 고친다(준 항목만). 개인 일정은 본인, 구성원 일정은 참석자, 전체 일정·남의 일정은 교수·행정. 반복 일정은 전체가 바뀐다.",
      {"event_id": S("일정 id(list_events 의 id)"), "title": S("제목"), "date": S(DATE), "end_date": S("끝 " + DATE),
       "time": S("시각 HH:MM"), "type": S("업무·회의·마감·출장·개인·기타"),
       "scope": S("개인 | 구성원 선택 | 전체 구성원", enum=["개인", "구성원 선택", "전체 구성원"]),
       "attendee_ids": L("참석자 id(통째로 바뀜)"), "detail": S("메모")}, ["event_id"], read_only=False)
async def update_event(ctx: Ctx, a: dict):
    eid = a["event_id"]
    e = await _find(ctx, "boards", "/events", eid, "일정")
    body = {k: e.get(k) for k in EVENT_KEYS}
    for k in ("title", "time", "type", "scope", "detail"):
        if k in a:
            body[k] = a[k]
    for k in ("date", "end_date"):
        if k in a:
            body[k] = d(a[k], k)
    if "attendee_ids" in a:
        body["attendees"] = a["attendee_ids"] or []
    body["link"] = body.get("link") or ""
    body["repeat"] = body.get("repeat") or "없음"
    r = await ctx.call("boards", "PUT", f"/events/{eid}", json=body)
    return {"updated": pick(r, "id", "title", "date", "end_date", "time", "scope")}


@tool("delete_event", "일정 삭제", "일정을 지운다(수정 권한 범위 + 만든 사람). 구성원 일정이면 참석자에게 알림이 간다. 실행 전 사용자에게 확인받을 것.",
      {"event_id": S("일정 id")}, ["event_id"], read_only=False, destructive=True)
async def delete_event(ctx: Ctx, a: dict):
    eid = a["event_id"]
    e = await _find(ctx, "boards", "/events", eid, "일정")
    await ctx.call("boards", "DELETE", f"/events/{eid}")
    return f"일정 '{e['title']}'({e['date']})을 지웠습니다."


# ───────────────────────── 과제·프로젝트 ─────────────────────────
PROJECT_FIELDS = {"name": S("이름"), "code": S("관리 코드(비우면 자동)"), "category": S("분류"), "status": S("상태(예: 진행 중·준비·보류) — 종료는 화면의 과제 종료 절차로"),
                  "agency": S("전문기관·발주처"), "program": S("사업명"), "lead_id": S("책임자 id"), "pm_id": S("실무 담당자 id"),
                  "member_ids": L("참여자 id(통째로 바뀜)"), "start": S("시작 " + DATE), "end": S("종료 " + DATE), "desc": S("설명(글 또는 HTML)")}


def _project_body(a: dict) -> dict:
    out: dict[str, Any] = {}
    for k in PROJECT_FIELDS:
        if k not in a:
            continue
        if k == "member_ids":
            out["members"] = a[k] or []
        elif k in ("start", "end"):
            out[k] = d(a[k], k)
        elif k == "desc":
            out[k] = to_html(a[k])
        else:
            out[k] = a[k]
    if out.get("status") == "종료":
        raise ToolError("과제 종료는 연차 마감과 함께 도는 절차라 LabMate 화면에서 하세요.")
    return out


@tool("create_project", "과제·프로젝트 만들기", "활동 프로젝트(activity: 논문·스터디 등 — 누구나)나 연구과제(grant — 교수·행정·위임만)를 만든다. 참여자에게 알림이 간다.",
      {"kind": S("activity | grant", enum=["activity", "grant"]), **PROJECT_FIELDS}, ["kind", "name"], read_only=False, who=researcher)
async def create_project(ctx: Ctx, a: dict):
    body = {"kind": a["kind"], "code": "", **_project_body(a)}
    r = await ctx.call("projects", "POST", "/projects", json=body)
    return {"created": pick(r, "id", "kind", "code", "name", "status")}


@tool("update_project", "과제·프로젝트 수정", "과제·프로젝트 정보를 고친다(준 항목만). 책임자·담당자·교수·행정·위임이 할 수 있고, 연구과제 기간은 교수·행정·위임만.",
      {"project_id": S("과제 id"), **PROJECT_FIELDS}, ["project_id"], read_only=False, who=researcher)
async def update_project(ctx: Ctx, a: dict):
    cur = await ctx.get("projects", f"/projects/{a['project_id']}")
    body = {"kind": cur["kind"], "code": cur["code"], "name": cur["name"], **_project_body(a)}
    if len(body) == 3 and "name" not in a:
        raise ToolError("바꿀 항목이 없습니다.")
    r = await ctx.call("projects", "PATCH", f"/projects/{a['project_id']}", json=body)
    return {"updated": pick(r, "id", "code", "name", "status", "start", "end")}


@tool("add_milestone", "마일스톤 추가", "과제·프로젝트에 마일스톤을 추가한다.", {"project_id": S("과제 id"), "name": S("이름"), "due": S("기한 " + DATE)},
      ["project_id", "name"], read_only=False, who=researcher)
async def add_milestone(ctx: Ctx, a: dict):
    r = await ctx.call("projects", "POST", f"/projects/{a['project_id']}/milestones", json={"name": a["name"], "due": d(a.get("due")), "done": False})
    return {"created": pick(r, "id", "name", "due")}


# ───────────────────────── 실적 수정·확인 ─────────────────────────
@tool("update_publication", "실적 수정", "실적을 고친다(준 항목만 — 상태 진행 등). 등록자·저자 또는 교수·행정·위임. 학생이 확인된 실적을 고치면 다시 확인을 받는다.",
      {"publication_id": S("실적 id"), "title": S("제목"), "kind": S("종류"), "authors": S("저자 표기"), "status": S("상태", enum=PUB_STATUS),
       "scope": S("국내 | 국외", enum=["국내", "국외"]), "venue_index": S("SCI(E) | KCI | 기타"), "pub_date": S("게재일 " + DATE),
       "funding_ids": L("사사 과제 id(통째로 바뀜)"), "author_uids": L("저자인 구성원 id(통째로 바뀜)")},
      ["publication_id"], read_only=False, who=researcher)
async def update_publication(ctx: Ctx, a: dict):
    cur = await _find(ctx, "projects", "/publications", a["publication_id"], "실적")
    body: dict[str, Any] = {"kind": a.get("kind") or cur["kind"], "title": a.get("title") or cur["title"]}
    for k in ("authors", "status", "scope", "funding_ids", "author_uids"):
        if k in a:
            body[k] = a[k]
    if "venue_index" in a:
        body["index_type"] = a["venue_index"]
    if "pub_date" in a:
        body["pub_date"] = d(a["pub_date"])
    r = await ctx.call("projects", "PATCH", f"/publications/{a['publication_id']}", json=body)
    return {"updated": pick(r, "id", "title", "status"), "confirmed": r.get("confirmed")}


@tool("confirm_publication", "실적 확인", "교수·행정·위임: 학생이 등록한 실적을 확인(또는 확인 취소)한다. 확인된 게재 실적만 과제 성과에 잡힌다. 실행 전 사용자 확인.",
      {"publication_id": S("실적 id"), "confirm": B("true=확인(기본), false=확인 취소")}, ["publication_id"], read_only=False, who=pub_admin)
async def confirm_publication(ctx: Ctx, a: dict):
    ok = a.get("confirm", True) is not False
    r = await ctx.call("projects", "POST", f"/publications/{a['publication_id']}/confirm", params={"ok": "true" if ok else "false"})
    return {"publication": pick(r, "id", "title", "status"), "confirmed": r.get("confirmed")}


# ───────────────────────── 목표(OKR) 만들기 ─────────────────────────
def _quarter() -> str:
    t = today()
    return f"{t.year}-{(t.month - 1) // 3 + 1}분기"


@tool("create_goal", "목표 만들기", "목표(Objective)와 핵심결과(Key Result)를 만든다. 기간 기본은 이번 분기. 교수는 owner_id 로 학생 목표를 만들 수 있다.",
      {"title": S("목표"), "period": S("분기(예: 2026-4분기) — 기본 이번 분기"), "note": S("메모"), "owner_id": S("교수만: 이 사람의 목표로"),
       "key_results": {"type": "array", "description": "핵심결과",
                       "items": {"type": "object", "properties": {"title": S("핵심결과"), "target": {"type": "number", "description": "목표 값(기본 1)"},
                                                                 "unit": S("단위(기본 건)")}, "required": ["title"]}}},
      ["title"], read_only=False, who=lambda c: c.role in STUDENT_PROF)
async def create_goal(ctx: Ctx, a: dict):
    o = await ctx.call("projects", "POST", "/objectives", json={"period": a.get("period") or _quarter(), "title": a["title"],
                                                                "note": a.get("note", ""), "owner_id": a.get("owner_id", "")})
    krs = []
    for i, k in enumerate(a.get("key_results") or []):
        r = await ctx.call("projects", "POST", f"/objectives/{o['id']}/key-results",
                           json={"title": k["title"], "target": float(k.get("target") or 1), "unit": k.get("unit") or "건", "current": 0, "order": i})
        krs.append(pick(r, "id", "title", "target", "unit"))
    return {"created": pick(o, "id", "period", "title"), "key_results": krs}


@tool("add_key_result", "핵심결과 추가", "기존 목표에 핵심결과를 더한다.",
      {"objective_id": S("목표 id"), "title": S("핵심결과"), "target": {"type": "number", "description": "목표 값(기본 1)"}, "unit": S("단위(기본 건)")},
      ["objective_id", "title"], read_only=False, who=lambda c: c.role in STUDENT_PROF)
async def add_key_result(ctx: Ctx, a: dict):
    r = await ctx.call("projects", "POST", f"/objectives/{a['objective_id']}/key-results",
                       json={"title": a["title"], "target": float(a.get("target") or 1), "unit": a.get("unit") or "건", "current": 0, "order": 99})
    return {"created": pick(r, "id", "title", "target", "unit")}


# ═════════════════════════ 첨부 파일 ═════════════════════════
# LabMate 의 첨부는 모두 projects /uploads 로 올린 뒤({name,url}) 각 항목의 files 에 붙인다(화면과 같은 순서).
# 두 길을 둔다:
#   attach_file      — Claude 가 내용을 직접 넘긴다(글 파일은 text, 작은 이진 파일은 base64)
#   get_upload_link  — 15분짜리 1회용 업로드 주소. 사용자가 브라우저에서 파일을 고르거나, Claude Code 가 curl 로 올린다.
#                      PDF·HWP·이미지처럼 Claude 가 바이트를 그대로 옮길 수 없는 파일은 이쪽이다.
import base64 as _b64  # noqa: E402
import binascii as _binascii  # noqa: E402

ATTACH_TARGETS = {"archive": "자료실 문서", "post": "게시글", "notice": "공지", "task": "세부업무",
                  "publication": "실적", "expense": "연구비 집행", "approval": "결재 문서(아직 아무도 결재하지 않은 내 문서)"}
INLINE_MAX = 8 * (1 << 20)      # attach_file 로 직접 넘기는 크기 상한(그보다 크면 업로드 링크)


def _deny(ok: bool, what: str) -> None:
    # 서비스의 수정 권한과 같은 규칙 — 파일을 올리기 전에 막아 붙지 못할 파일이 남지 않게(최종 판단은 서비스가 한다)
    if not ok:
        raise ToolError(f"{what}에 파일을 붙일 권한이 없습니다.")


async def _target_row(ctx: Ctx, target: str, tid: str) -> dict:
    if target == "archive":                                   # 위키 — 누구나 첨부를 더할 수 있다(빼기는 작성자·교수·위임)
        return await _find(ctx, "projects", "/archive", tid, "자료")
    if target == "post":
        row = await ctx.get("boards", f"/posts/{tid}")
        _deny(row.get("by_id") == ctx.uid or ctx.role in ("prof", "admin"), "남의 게시글")
        return row
    if target == "notice":
        row = await _find(ctx, "boards", "/notices", tid, "공지")
        _deny(row.get("by_id") == ctx.uid or ctx.manager, "이 공지")
        return row
    if target == "task":
        return await _find(ctx, "projects", "/tasks", tid, "업무")
    if target == "publication":
        row = await _find(ctx, "projects", "/publications", tid, "실적")
        _deny(pub_admin(ctx) or ctx.uid in [row.get("by_id"), *(row.get("author_uids") or [])], "남의 실적")
        return row
    if target == "expense":
        row = await _find(ctx, "funds", "/expenses", tid, "집행 내역")
        _deny(row.get("by_id") == ctx.uid or fin_admin(ctx), "남의 집행 건")
        return row
    if target == "approval":
        doc = await _find_doc(ctx, tid)
        if doc.get("by_id") != ctx.uid:
            raise ToolError("내가 올린 결재 문서에만 첨부할 수 있습니다.")
        if doc.get("status") not in ("임시저장", "진행") or any(s.get("decision") for s in doc.get("steps") or []):
            raise ToolError("이미 결재가 시작된(또는 끝난) 문서에는 첨부할 수 없습니다 — 회수 후 다시 올리세요.")
        return doc
    raise ToolError(f"첨부할 수 없는 대상입니다: {target} (가능: {', '.join(ATTACH_TARGETS)})")


async def attach_uploaded(ctx: Ctx, target: str, tid: str, new: list[dict]) -> dict:
    """이미 올린 파일({name,url})을 대상의 files 에 덧붙인다 — 최신 상태를 다시 읽어 덮어쓰지 않게."""
    cur = await _target_row(ctx, target, tid)
    files = list(cur.get("files") or []) + new
    if target == "archive":
        r = await ctx.call("projects", "PATCH", f"/archive/{tid}", json={"files": files})
    elif target == "post":
        r = await ctx.call("boards", "PUT", f"/posts/{tid}", json={
            "cat": cur["cat"], "title": cur["title"], "body": cur.get("body") or "", "link": cur.get("link") or "",
            "files": files, "min_role": cur.get("min_role") or "", "base_updated_at": cur.get("updated_at")})
    elif target == "notice":
        r = await ctx.call("boards", "PATCH", f"/notices/{tid}", json={
            **{k: cur.get(k) for k in ("title", "body", "required", "due", "link", "target_user_ids")},
            "files": files, "notify_uids": [], "base_updated_at": cur.get("updated_at")})
    elif target == "task":
        body = {k: cur.get(k) for k in ("title", "assignee_id", "status", "start", "due", "done_date", "body", "link")}
        r = await ctx.call("projects", "PATCH", f"/tasks/{tid}", json={**body, "link": body.get("link") or "", "files": files})
    elif target == "publication":
        r = await ctx.call("projects", "PATCH", f"/publications/{tid}", json={"kind": cur["kind"], "title": cur["title"], "files": files})
    elif target == "expense":
        keys = ("project_id", "category", "subcategory", "title", "claim_date", "amount", "evidence", "evidence_checked", "body")
        r = await ctx.call("funds", "PUT", f"/expenses/{tid}", json={**{k: cur.get(k) for k in keys if k in cur}, "files": files})
    else:  # approval — 결재선은 그대로(approver_ids 비움), 임시저장이면 임시저장 그대로
        r = await ctx.call("boards", "PUT", f"/approvals/{cur['id']}", json={
            **{k: cur.get(k) for k in ("type", "title", "project_id", "amount", "deduct_account", "content", "cc_uids", "period_start", "period_end")},
            "files": files, "approver_ids": [], "draft": cur.get("status") == "임시저장"})
    return {"target": target, "id": tid, "title": r.get("title") or r.get("name") or "",
            "attached": [f["name"] for f in new], "files_now": [f.get("name") for f in r.get("files") or []]}


TARGET_PARAMS = {"target": S("붙일 곳: " + ", ".join(f"{k}({v})" for k, v in ATTACH_TARGETS.items()), enum=list(ATTACH_TARGETS)),
                 "target_id": S("그 항목의 id(결재는 문서번호도 됨)")}


@tool("attach_file", "파일 첨부", "파일을 올려 자료실·게시글·공지·업무·실적·집행·결재 문서에 붙인다. 글 파일(.md .txt .csv .json .bib 등)은 text 로, "
      "작은 이진 파일은 content_base64 로 넘긴다. PDF·HWP·이미지처럼 바이트를 그대로 갖고 있지 않은 파일은 get_upload_link 를 쓴다. "
      "새 항목에 붙이려면 먼저 그 항목을 만든다.",
      {**TARGET_PARAMS, "filename": S("확장자를 포함한 파일 이름(예: 실험결과.csv)"), "text": S("글 파일 내용(UTF-8)"),
       "content_base64": S("이진 파일 내용(base64, 8MB 이하)")},
      ["target", "target_id", "filename"], read_only=False, who=researcher)
async def attach_file(ctx: Ctx, a: dict):
    if bool(a.get("text")) == bool(a.get("content_base64")):
        raise ToolError("text 와 content_base64 중 하나만 주세요.")
    if a.get("text"):
        data = a["text"].encode("utf-8")
    else:
        try:
            data = _b64.b64decode(a["content_base64"], validate=True)
        except (_binascii.Error, ValueError):
            raise ToolError("content_base64 가 올바른 base64 가 아닙니다.")
    if not data:
        raise ToolError("빈 파일입니다.")
    if len(data) > INLINE_MAX:
        raise ToolError("파일이 커서 직접 넘길 수 없습니다 — get_upload_link 로 올리세요.")
    await _target_row(ctx, a["target"], a["target_id"])                 # 붙일 수 있는지 먼저(올려 놓고 실패해 고아 파일이 생기지 않게)
    up = await ctx.call("projects", "POST", "/uploads", files=[(a["filename"], data)])
    return await attach_uploaded(ctx, a["target"], a["target_id"], up)


@tool("get_upload_link", "파일 업로드 링크", "PDF·HWP·이미지 등 파일을 올릴 1회용 주소(15분)를 만든다. 사용자가 브라우저로 열어 파일을 고르면 그 항목에 바로 붙는다. "
      "Claude Code 에서는 응답의 curl 명령으로 로컬 파일을 올릴 수 있다(여러 개면 -F 를 반복). 링크는 이 사용자 권한으로만 동작한다.",
      TARGET_PARAMS, ["target", "target_id"], read_only=False, who=researcher)
async def get_upload_link(ctx: Ctx, a: dict):
    row = await _target_row(ctx, a["target"], a["target_id"])
    tid = row.get("id") or a["target_id"]                               # 결재는 문서번호로 와도 id 로
    from .uploadlink import make_upload_token, UPLOAD_TTL_MIN           # 순환 import 를 피해 지연 import
    if not ctx.base:
        raise ToolError("외부 주소를 알 수 없어 링크를 만들 수 없습니다(운영자: PUBLIC_URL 설정).")
    url = f"{ctx.base}/mcp-upload/{make_upload_token(ctx, a['target'], tid)}"
    title = row.get("title") or row.get("name") or ""
    return {"upload_url": url, "expires_in_minutes": UPLOAD_TTL_MIN, "target": f"{ATTACH_TARGETS[a['target']]} '{title}'",
            "browser": "이 주소를 열고 파일을 고른 뒤 '올리기'를 누르면 됩니다(한 번만 쓸 수 있음).",
            "curl": f"curl -sS -F file=@<파일경로> '{url}'"}


# ═════════════════════════ 업무 흐름 마무리 ═════════════════════════
# ───────────────────────── 연구노트 제출·확인 ─────────────────────────
@tool("submit_note", "연구노트 제출", "내 연구노트를 제출해 잠근다(이후 고칠 수 없음). 확인받을 사람(보통 지도교수)에게 공유돼 있어야 하며, "
      "아직이면 share_ids 로 함께 공유한다. cancel=true 면 아직 확인받지 않은 제출을 취소한다. 실행 전 사용자 확인.",
      {"note_id": S("노트 id"), "share_ids": L("확인받을 사람 id(아직 공유하지 않았다면)"), "cancel": B("제출 취소")},
      ["note_id"], read_only=False, who=lambda c: c.role in STUDENT_PROF)
async def submit_note(ctx: Ctx, a: dict):
    cancel = bool(a.get("cancel"))
    p = await ctx.call("projects", "POST", f"/notes/{a['note_id']}/lock",
                       params={"lock": "false" if cancel else "true", "share": ",".join(a.get("share_ids") or [])})
    nm = await names(ctx)
    return {"note": pick(p, "id", "title"), "submitted": bool(p.get("locked_at")),
            "shared_with": [nm.get(u, u) for u in p.get("share_uids") or []]}


@tool("confirm_note", "연구노트 확인", "지도교수: 학생이 제출한(또는 공유받은) 연구노트를 확인해 잠근다. cancel=true 면 확인을 푼다. 실행 전 사용자 확인.",
      {"note_id": S("노트 id"), "cancel": B("확인 해제")}, ["note_id"], read_only=False, who=lambda c: c.role == "prof")
async def confirm_note(ctx: Ctx, a: dict):
    cancel = bool(a.get("cancel"))
    p = await ctx.call("projects", "POST", f"/notes/{a['note_id']}/lock", params={"lock": "false" if cancel else "true"})
    return {"note": pick(p, "id", "title"), "confirmed": bool(p.get("locked_at")) and p.get("locked_by") == ctx.uid}


# ───────────────────────── 결재 후속 ─────────────────────────
@tool("resubmit_approval", "결재 재상신", "반려·회수된 내 문서를 보강해 다시 올린다(같은 문서, 결재선 처음부터). 주지 않은 항목은 그대로, 결재선 기본은 이전과 같다.",
      {"approval_id": S("문서 id 또는 문서번호"), "title": S("제목"), "content": S("본문(글 또는 HTML) — 통째로 바뀜"),
       "approver_ids": L("결재선(순서대로)"), "amount": I("금액")}, ["approval_id"], read_only=False)
async def resubmit_approval(ctx: Ctx, a: dict):
    doc = await _find_doc(ctx, a["approval_id"])
    if doc.get("by_id") != ctx.uid:
        raise ToolError("내가 올린 문서만 재상신할 수 있습니다.")
    if doc.get("status") not in ("반려", "회수"):
        raise ToolError(f"반려·회수된 문서만 재상신할 수 있습니다(지금: {doc.get('status')}).")
    body = {k: doc.get(k) for k in ("type", "title", "project_id", "amount", "deduct_account", "content", "files", "cc_uids",
                                    "period_start", "period_end")}
    body["approver_ids"] = a.get("approver_ids") or [s["uid"] for s in doc.get("steps") or []]
    if a.get("title"):
        body["title"] = a["title"]
    if a.get("content"):
        body["content"] = to_html(a["content"])
    if a.get("amount") is not None:
        body["amount"] = int(a["amount"])
    r = await ctx.call("boards", "POST", f"/approvals/{doc['id']}/resubmit", json={**body, "files": body.get("files") or [],
                                                                                   "cc_uids": body.get("cc_uids") or []})
    return {"resubmitted": _doc(r, await names(ctx))}


@tool("undo_decision", "결재 취소", "내가 한 승인·반려를 취소하고 내 차례로 되돌린다(다음 결재자가 아직 결재하지 않았을 때만). 실행 전 사용자 확인.",
      {"approval_id": S("문서 id 또는 문서번호")}, ["approval_id"], read_only=False, destructive=True)
async def undo_decision(ctx: Ctx, a: dict):
    doc = await _find_doc(ctx, a["approval_id"])
    r = await ctx.call("boards", "POST", f"/approvals/{doc['id']}/undo")
    return {"undone": _doc(r, await names(ctx))}


@tool("approval_away", "결재 부재·대결", "부재 기간과 대결자를 보거나(status) 정하거나(set) 푼다(clear). 부재 중 내 차례가 오는 결재는 대결자에게 넘어간다.",
      {"action": S("status(기본) | set | clear", enum=["status", "set", "clear"]), "start": S("부재 시작 " + DATE), "end": S("부재 끝 " + DATE),
       "delegate_id": S("대결자 id")}, read_only=False, who=lambda c: c.role != "admin")
async def approval_away(ctx: Ctx, a: dict):
    act = a.get("action") or "status"
    nm = await names(ctx)
    if act == "clear":
        await ctx.call("boards", "DELETE", "/approvals/away")
        return "부재 설정을 풀었습니다."
    if act == "set":
        if not (a.get("start") and a.get("end") and a.get("delegate_id")):
            raise ToolError("start, end, delegate_id 가 필요합니다.")
        r = await ctx.call("boards", "PUT", "/approvals/away", json={"start": d(a["start"]), "end": d(a["end"]), "to_uid": a["delegate_id"]})
    else:
        r = await ctx.get("boards", "/approvals/away")
        if not r:
            return "부재 설정이 없습니다."
    return {**pick(r, "start", "end", "active"), "delegate": nm.get(r.get("to_uid") or "", "")}


# ───────────────────────── 연구비 집행 상신·지급 ─────────────────────────
async def _pick_approver(ctx: Ctx) -> dict | None:
    users = [u for u in await ctx.get("members", "/users") if u["id"] != ctx.uid and u.get("active", True)]
    return (next((u for u in users if u["role"] == "prof"), None) or next((u for u in users if u["role"] == "staff"), None)
            or next((u for u in users if u.get("delegated_admin") and u["role"] != "admin"), None))


@tool("submit_expense", "집행 결재 상신", "작성중·반려된 내 집행 건을 전자결재(구매)로 올린다(화면의 '상신'과 같음). 증빙 파일이 붙어 있어야 한다 — "
      "없으면 attach_file/get_upload_link 로 먼저 붙인다. 결재자 기본: 지도교수 → 행정 → 위임. 실행 전 사용자 확인.",
      {"expense_id": S("집행 id"), "approver_id": S("결재자 id(기본 자동)")}, ["expense_id"], read_only=False, who=fin_admin)
async def submit_expense(ctx: Ctx, a: dict):
    e = await _find(ctx, "funds", "/expenses", a["expense_id"], "집행 내역")
    await ctx.call("funds", "POST", f"/expenses/{e['id']}/submit")        # 상신 가능 여부 확인(상태는 결재 이벤트로 바뀐다)
    if a.get("approver_id"):
        ap = {"id": a["approver_id"]}
    else:
        ap = await _pick_approver(ctx)
        if not ap:
            raise ToolError("결재할 사람을 찾지 못했습니다 — 지도교수·행정 계정이 필요합니다.")
    pm = await projects_map(ctx)
    code = (pm.get(e["project_id"]) or {}).get("code", "")
    r = await ctx.call("boards", "POST", "/approvals", json={
        "type": "구매", "title": f"연구비 집행 · {e['title']} ({e['amount']:,}원)",
        "content": f"<p>과제 {html.escape(code)} · {html.escape(e['category'])}{' · ' + html.escape(e['subcategory']) if e.get('subcategory') else ''}</p>"
                   f"<p>집행일자 {e.get('claim_date') or '-'}</p>",
        "project_id": e["project_id"], "amount": e["amount"], "files": e.get("files") or [],
        "approver_ids": [ap["id"]], "source_ref": f"expense:{e['id']}"})
    nm = await names(ctx)
    return {"approval": pick(r, "id", "doc_no", "status"), "approver": nm.get(ap["id"], ap["id"]),
            "note": "결재가 진행되면 집행 상태가 '상신'으로 바뀝니다."}


@tool("pay_expense", "집행 지급 처리", "교수·행정·위임: 결재 승인된 집행 건을 지급 완료로 표시한다(청구자에게 알림). 실행 전 사용자 확인.",
      {"expense_id": S("집행 id")}, ["expense_id"], read_only=False, who=fin_admin)
async def pay_expense(ctx: Ctx, a: dict):
    r = await ctx.call("funds", "POST", f"/expenses/{a['expense_id']}/pay")
    return {"paid": pick(r, "id", "title", "amount", "status")}


# ───────────────────────── 예약 변경 ─────────────────────────
@tool("update_booking", "예약 변경", "예약의 날짜·시간·자원·용도를 바꾼다(준 항목만, 겹치면 거절). 본인 예약, 교수·행정·위임은 남의 것도.",
      {"booking_id": S("예약 id"), "resource": S("자원 이름"), "date": S(DATE), "end_date": S("여러 날이면 마지막 날 " + DATE),
       "start": S("시작 HH:MM(빈 문자열이면 종일)"), "end": S("끝 HH:MM"), "purpose": S("용도")},
      ["booking_id"], read_only=False, who=lambda c: c.role != "admin")
async def update_booking(ctx: Ctx, a: dict):
    b = await _find(ctx, "resource", "/bookings", a["booking_id"], "예약")
    body = {k: b.get(k) for k in ("resource", "date", "end_date", "start", "end", "purpose")}
    for k in ("resource", "start", "end", "purpose"):
        if k in a:
            body[k] = a[k]
    for k in ("date", "end_date"):
        if k in a:
            body[k] = d(a[k], k)
    for k in ("start", "end", "purpose"):
        body[k] = body.get(k) or ""
    r = await ctx.call("resource", "PATCH", f"/bookings/{a['booking_id']}", json=body)
    return {"updated": pick(r, "id", "resource", "date", "end_date", "start", "end", "purpose")}


# ───────────────────────── 첨부 파일 읽기 ─────────────────────────
# 첨부는 게이트웨이가 /uploads/<서비스>/<uuid.확장자> 로 서빙하는 파일이다. MCP 서버는 같은 폴더를 읽기 전용으로 받아,
# 사용자가 볼 수 있는 항목(서비스가 돌려준 것)의 files 에 있는 파일만 연다 — 권한은 항목을 읽는 API 가 판단한다.
import io as _io  # noqa: E402
import os as _os  # noqa: E402
import zipfile as _zip  # noqa: E402

UPLOADS_DIR = _os.environ.get("MCP_UPLOADS_DIR", "/srv/uploads")
READ_MAX = 20 * (1 << 20)
TEXT_MAX = 60000
_UP_RE = re.compile(r"^/uploads/([a-z]+)/([A-Za-z0-9_-]+\.[A-Za-z0-9]+)$")
TEXT_EXT = {".txt", ".md", ".csv", ".tsv", ".json", ".yaml", ".yml", ".bib", ".log"}
IMAGE_MIME = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif", ".webp": "image/webp"}
READ_TARGETS = {**{k: v for k, v in ATTACH_TARGETS.items() if k != "approval"}, "approval": "결재 문서", "note": "연구노트"}


async def _readable_row(ctx: Ctx, target: str, tid: str) -> dict:
    if target == "approval":
        return await _find_doc(ctx, tid)                       # 기안·결재·참조한 문서면 읽기 가능
    if target == "note":
        return await _find(ctx, "projects", "/notes", tid, "연구노트")
    if target in ATTACH_TARGETS:
        if target == "post":
            return await ctx.get("boards", f"/posts/{tid}")
        return await _find(ctx, *{"archive": ("projects", "/archive"), "notice": ("boards", "/notices"), "task": ("projects", "/tasks"),
                                  "publication": ("projects", "/publications"), "expense": ("funds", "/expenses")}[target], tid, "항목")
    raise ToolError(f"읽을 수 없는 대상입니다: {target} (가능: {', '.join(READ_TARGETS)})")


def _xml_text(data: bytes, tags: tuple[str, ...]) -> str:
    """docx·pptx·xlsx·hwpx 의 XML 에서 글자 요소만 모은다(문단 끝은 줄바꿈)."""
    s = data.decode("utf-8", "ignore")
    s = re.sub(r"</(w:p|a:p|hp:p|row)>", "\n", s)
    out = []
    for m in re.finditer(r"<(" + "|".join(tags) + r")(?:\s[^>]*)?>([^<]*)</\1>|\n", s):
        out.append("\n" if m.group(0) == "\n" else html.unescape(m.group(2)))
    return re.sub(r"\n{3,}", "\n\n", "".join(out)).strip()


def _office_text(raw: bytes, ext: str) -> str:
    z = _zip.ZipFile(_io.BytesIO(raw))
    names_ = z.namelist()
    if ext == ".docx":
        return _xml_text(z.read("word/document.xml"), ("w:t",))
    if ext == ".pptx":
        slides = sorted([n for n in names_ if re.match(r"ppt/slides/slide\d+\.xml$", n)], key=lambda n: int(re.findall(r"\d+", n)[-1]))
        return "\n\n".join(f"[슬라이드 {i}]\n" + _xml_text(z.read(n), ("a:t",)) for i, n in enumerate(slides, 1))
    if ext in (".xlsx", ".xlsm"):
        shared = re.findall(r"<t(?:\s[^>]*)?>([^<]*)</t>", z.read("xl/sharedStrings.xml").decode("utf-8", "ignore")) if "xl/sharedStrings.xml" in names_ else []
        out = []
        for n in sorted(n for n in names_ if re.match(r"xl/worksheets/sheet\d+\.xml$", n)):
            rows = []
            for row in re.findall(r"<row[^>]*>(.*?)</row>", z.read(n).decode("utf-8", "ignore"), re.S):
                cells = []
                for attrs, body in re.findall(r"<c([^>]*)>(.*?)</c>", row, re.S):
                    v = re.search(r"<v>([^<]*)</v>", body)
                    t = re.search(r"<t[^>]*>([^<]*)</t>", body)
                    if 't="s"' in attrs and v:
                        cells.append(html.unescape(shared[int(v.group(1))]) if int(v.group(1)) < len(shared) else "")
                    else:
                        cells.append(html.unescape((t or v).group(1)) if (t or v) else "")
                rows.append("\t".join(cells))
            out.append(f"[{n.rsplit('/', 1)[-1][:-4]}]\n" + "\n".join(rows))
        return "\n\n".join(out)
    if ext == ".hwpx":
        secs = sorted(n for n in names_ if re.match(r"Contents/section\d+\.xml$", n))
        return "\n".join(_xml_text(z.read(n), ("hp:t",)) for n in secs)
    raise ToolError("지원하지 않는 형식")


@tool("read_attachment", "첨부 파일 읽기", "항목에 붙은 첨부 파일을 연다. 글 파일·PDF·Word·PowerPoint·Excel·HWPX 는 글자로, 이미지는 그림으로 돌려준다. "
      "HWP(구형)·압축 파일은 열 수 없다. file 을 비우면 첨부 목록만 보여 준다.",
      {"target": S("항목 종류: " + ", ".join(f"{k}({v})" for k, v in READ_TARGETS.items()), enum=list(READ_TARGETS)),
       "target_id": S("그 항목의 id(결재는 문서번호도 됨)"), "file": S("파일 이름 또는 순번(1부터)")}, ["target", "target_id"])
async def read_attachment(ctx: Ctx, a: dict):
    row = await _readable_row(ctx, a["target"], a["target_id"])
    files = [f for f in row.get("files") or [] if isinstance(f, dict)]
    # 본문에 끼워 넣은 그림·파일(연구노트·자료실·게시글 편집기)도 첨부로 본다
    seen = {f.get("url") for f in files}
    for body_key in ("content", "body", "decisions"):
        for m_ in re.finditer(r'<(?:img|a)\b[^>]*?(?:src|href)="(/uploads/[^"]+)"[^>]*>([^<]*)', row.get(body_key) or ""):
            url = html.unescape(m_.group(1))
            if url not in seen:
                seen.add(url)
                files.append({"name": html.unescape(m_.group(2)).strip() or url.rsplit("/", 1)[-1], "url": url})
    if not files:
        return "첨부 파일이 없습니다."
    if not a.get("file"):
        return [{"no": i, "name": f.get("name")} for i, f in enumerate(files, 1)]
    key = str(a["file"]).strip()
    f = (files[int(key) - 1] if key.isdigit() and 0 < int(key) <= len(files)
         else next((x for x in files if x.get("name") == key), None))
    if not f:
        raise ToolError("그 첨부를 찾지 못했습니다. 있는 파일: " + ", ".join(x.get("name", "") for x in files))
    m = _UP_RE.match(f.get("url") or "")
    if not m:
        raise ToolError("이 첨부는 열 수 없는 위치에 있습니다.")
    path = _os.path.join(UPLOADS_DIR, m.group(1), m.group(2))
    if not _os.path.isfile(path):
        raise ToolError("파일이 서버에 없습니다(지워졌거나 이 서버에서 볼 수 없음).")
    if _os.path.getsize(path) > READ_MAX:
        raise ToolError(f"파일이 너무 큽니다({_os.path.getsize(path) >> 20}MB) — LabMate 화면에서 내려받으세요.")
    with open(path, "rb") as fh:
        raw = fh.read()
    name, ext = f.get("name") or m.group(2), _os.path.splitext(m.group(2))[1].lower()
    if ext in IMAGE_MIME:
        if len(raw) > 5 * (1 << 20):
            raise ToolError("이미지가 커서(5MB 초과) 보여 줄 수 없습니다.")
        return Content([{"type": "text", "text": f"{name}"}, {"type": "image", "data": _b64.b64encode(raw).decode(), "mimeType": IMAGE_MIME[ext]}])
    try:
        if ext in TEXT_EXT:
            try:
                text = raw.decode("utf-8")
            except UnicodeDecodeError:
                text = raw.decode("cp949", "replace")          # 한글 윈도우에서 만든 csv·txt
        elif ext == ".pdf":
            from pypdf import PdfReader
            pages = PdfReader(_io.BytesIO(raw)).pages
            text = "\n\n".join(f"[{i}쪽]\n{(p.extract_text() or '').strip()}" for i, p in enumerate(pages, 1))
            if not re.sub(r"\[\d+쪽\]|\s", "", text):
                return f"{name}: 글자를 뽑을 수 없는 PDF 입니다(스캔 이미지일 수 있음)."
        elif ext in (".docx", ".pptx", ".xlsx", ".xlsm", ".hwpx"):
            text = _office_text(raw, ext)
        else:
            return f"{name}: 이 형식({ext})은 열 수 없습니다. LabMate 화면에서 내려받으세요" + (" — HWP 는 HWPX·PDF 로 저장해 올리면 읽을 수 있습니다." if ext == ".hwp" else ".")
    except ToolError:
        raise
    except Exception:  # noqa: BLE001 — 깨진 파일이어도 도구가 죽지 않게
        return f"{name}: 파일을 읽지 못했습니다(손상되었거나 암호가 걸렸을 수 있음)."
    cut = len(text) > TEXT_MAX
    return f"[{name}]\n{text[:TEXT_MAX]}" + ("\n…(뒷부분 생략 — 너무 깁니다)" if cut else "")


# ═════════════════════════ 조회·정리 보강 ═════════════════════════
def hr_admin(ctx: Ctx) -> bool:
    return ctx.role in ("prof", "staff") or ctx.delegated


# ───────────────────────── 근태 기록 ─────────────────────────
@tool("attendance_history", "근태 기록", "기간의 출퇴근 기록(기본 이번 달)과 합계. 교수·행정·위임은 member_id 로 다른 사람, all_members=true 로 전체를 본다.",
      {"start": S("시작 " + DATE + " — 기본 이번 달 1일"), "end": S("끝 " + DATE + " — 기본 오늘"),
       "member_id": S("교수·행정·위임: 이 사람"), "all_members": B("교수·행정·위임: 전체")}, who=lambda c: c.role != "admin")
async def attendance_history(ctx: Ctx, a: dict):
    t = today()
    s = d(a.get("start")) or t.replace(day=1).isoformat()
    e = d(a.get("end")) or t.isoformat()
    other = a.get("all_members") or (a.get("member_id") and a["member_id"] != ctx.uid)
    if other:
        if not hr_admin(ctx):
            raise ToolError("다른 사람의 근태는 교수·행정·위임만 볼 수 있습니다.")
        rows = await ctx.get("attendance", "/attendance/all", uid=None if a.get("all_members") else a["member_id"], date_from=s, date_to=e)
    else:
        rows = [r for r in await ctx.get("attendance", "/attendance/me") if s <= str(r["date"])[:10] <= e]
    nm = await names(ctx)
    out: dict[str, Any] = {"period": f"{s} ~ {e}", "records": []}
    per: dict[str, dict] = {}
    for r in sorted(rows, key=lambda x: (x["date"], x["uid"])):
        who = nm.get(r["uid"], r["uid"])
        out["records"].append({**({"who": who} if other else {}), **pick(r, "date", "status", "check_in", "check_out", "note"),
                               "work_h": round((r.get("work_min") or 0) / 60, 1), **({"corrected": True} if r.get("corrected") else {})})
        agg = per.setdefault(who, {"days": 0, "work_h": 0.0, "by_status": {}})
        agg["days"] += 1
        agg["work_h"] = round(agg["work_h"] + (r.get("work_min") or 0) / 60, 1)
        agg["by_status"][r.get("status") or "-"] = agg["by_status"].get(r.get("status") or "-", 0) + 1
    out["summary"] = per if other else per.get(nm.get(ctx.uid, ctx.uid), {"days": 0, "work_h": 0, "by_status": {}})
    return out


@tool("list_attendance_fixes", "내 근태 정정 요청", "내가 낸 근태 정정 요청과 처리 상태(대기·승인·반려).", who=lambda c: c.role != "admin")
async def list_attendance_fixes(ctx: Ctx, a: dict):
    rows = [r for r in await ctx.get("attendance", "/attendance/correct-requests") if r["uid"] == ctx.uid]
    return [pick(r, "id", "date", "check_in", "check_out", "requested_status", "reason", "status", "decide_note") for r in rows] \
        or "정정 요청이 없습니다."


@tool("cancel_attendance_fix", "근태 정정 요청 철회", "처리 대기 중인 내 근태 정정 요청을 철회한다.", {"request_id": S("요청 id")}, ["request_id"],
      read_only=False, destructive=True, who=lambda c: c.role != "admin")
async def cancel_attendance_fix(ctx: Ctx, a: dict):
    await ctx.call("attendance", "DELETE", f"/attendance/correct-requests/{a['request_id']}")
    return "정정 요청을 철회했습니다."


@tool("leave_balances", "전체 휴가 잔여", "교수·행정·위임: 구성원별 연차 부여·사용·잔여.", who=hr_admin)
async def leave_balances(ctx: Ctx, a: dict):
    nm = await names(ctx)
    rows = await ctx.get("attendance", "/leaves/balances")
    return sorted([{"who": nm.get(r["uid"], r["uid"]), "granted": r["granted"], "used": r["used"], "left": r["granted"] - r["used"]}
                   for r in rows if r["uid"] in nm], key=lambda x: x["who"]) or "잔여 정보가 없습니다."


# ───────────────────────── 마일스톤 한눈에 ─────────────────────────
@tool("upcoming_milestones", "다가오는 마일스톤", "내가 볼 수 있는 모든 과제·프로젝트의 마일스톤 — 기본은 지난 마감 미완료 + 앞으로 30일.",
      {"days": I("앞으로 며칠까지(기본 30)"), "include_done": B("완료한 것도")}, who=researcher)
async def upcoming_milestones(ctx: Ctx, a: dict):
    until = (today() + timedelta(days=int(a.get("days") or 30))).isoformat()
    pm = await projects_map(ctx)
    out = []
    for m in await ctx.get("projects", "/milestones"):
        if m.get("done") and not a.get("include_done"):
            continue
        due = str(m.get("due") or "")[:10]
        if due and due > until:
            continue
        out.append({**pick(m, "id", "name", "due", "done"), "project": pname(pm, m["project_id"]) or m.get("project_code", ""),
                    "project_id": m["project_id"], **({"overdue": True} if due and due < today().isoformat() and not m.get("done") else {})})
    return sorted(out, key=lambda x: str(x.get("due") or "9999")) or "다가오는 마일스톤이 없습니다."


# ───────────────────────── 자료실 버전 ─────────────────────────
@tool("archive_history", "자료실 버전 기록", "자료실 문서의 이전 판 목록(최근 30개) — 누가 언제 고치기 전 내용인지와 앞부분.",
      {"page_id": S("문서 id"), "revision_id": S("이 판의 본문 전체 보기")}, ["page_id"])
async def archive_history(ctx: Ctx, a: dict):
    nm = await names(ctx)
    revs = await ctx.get("projects", f"/archive/{a['page_id']}/revisions")
    if a.get("revision_id"):
        r = next((x for x in revs if x["id"] == a["revision_id"]), None)
        if not r:
            raise ToolError("그 판을 찾지 못했습니다.")
        return {**pick(r, "id", "title", "at"), "by": nm.get(r.get("by_id") or "", ""), "content": plain(r.get("content"), 12000),
                "files": [f.get("name") for f in r.get("files") or []]}
    return [{**pick(r, "id", "title", "at"), "by": nm.get(r.get("by_id") or "", ""), "preview": plain(r.get("content"), 160),
             "files": len(r.get("files") or [])} for r in revs] or "이전 판이 없습니다."


@tool("restore_archive_version", "자료실 이전 판 복원", "자료실 문서를 이전 판으로 되돌린다(지금 내용도 한 판으로 남는다). 실행 전 사용자 확인.",
      {"page_id": S("문서 id"), "revision_id": S("되돌릴 판 id(archive_history)")}, ["page_id", "revision_id"], read_only=False, destructive=True)
async def restore_archive_version(ctx: Ctx, a: dict):
    r = await ctx.call("projects", "POST", f"/archive/{a['page_id']}/restore/{a['revision_id']}")
    return {"restored": pick(r, "id", "title", "updated_at")}


# ───────────────────────── 목표·댓글 수정 ─────────────────────────
@tool("update_goal", "목표 수정", "목표의 이름·메모·분기를 바꾼다(본인 또는 지도교수).",
      {"objective_id": S("목표 id"), "title": S("목표"), "note": S("메모"), "period": S("분기(예: 2026-4분기)")},
      ["objective_id"], read_only=False, who=lambda c: c.role in STUDENT_PROF)
async def update_goal(ctx: Ctx, a: dict):
    body = {k: a[k] for k in ("title", "note", "period") if k in a and (a[k] or k == "note")}
    if not body:
        raise ToolError("바꿀 항목이 없습니다.")
    r = await ctx.call("projects", "PATCH", f"/objectives/{a['objective_id']}", json=body)
    return {"updated": pick(r, "id", "period", "title", "note")}


@tool("edit_comment", "댓글 수정", "내 댓글 내용을 고친다.", {"post_id": S("글 id"), "comment_id": S("댓글 id(get_post)"), "text": S("새 내용")},
      ["post_id", "comment_id", "text"], read_only=False, who=lambda c: c.role in STUDENT_PROF)
async def edit_comment(ctx: Ctx, a: dict):
    p = await ctx.call("boards", "PATCH", f"/posts/{a['post_id']}/comments/{a['comment_id']}", json={"text": a["text"]})
    cm = next((c for c in p.get("comments") or [] if c.get("id") == a["comment_id"]), {})
    return {"updated": pick(cm, "id", "text")}


@tool("delete_comment", "댓글 삭제", "댓글을 지운다(대댓글도 함께). 본인 댓글, 교수·행정·위임은 남의 것도(관리 삭제 — 기록이 남는다). 실행 전 사용자 확인.",
      {"post_id": S("글 id"), "comment_id": S("댓글 id")}, ["post_id", "comment_id"], read_only=False, destructive=True)
async def delete_comment(ctx: Ctx, a: dict):
    p = await ctx.call("boards", "DELETE", f"/posts/{a['post_id']}/comments/{a['comment_id']}")
    return {"post": pick(p, "id", "title"), "comments_left": len(p.get("comments") or [])}


# ───────────────────────── 지우기 ─────────────────────────
# (대상, 찾을 목록[서비스, 경로] — None 이면 찾지 않고 바로, 지울 경로, 이름 필드, 한국어 이름)
DELETE_TARGETS: dict[str, tuple] = {
    "task": (("projects", "/tasks"), "projects", "/tasks/{id}", "title", "업무"),
    "milestone": (("projects", "/milestones"), "projects", "/milestones/{id}", "name", "마일스톤"),
    "note": (("projects", "/notes"), "projects", "/notes/{id}", "title", "연구노트"),
    "daily_log": (None, "projects", "/dailylogs/{id}", "title", "일일 기록"),
    "publication": (("projects", "/publications"), "projects", "/publications/{id}", "title", "실적"),
    "goal": (("projects", "/objectives"), "projects", "/objectives/{id}", "title", "목표"),
    "post": (None, "boards", "/posts/{id}", "title", "게시글"),
    "meeting": (("boards", "/meetings"), "boards", "/meetings/{id}", "title", "회의록"),
    "notice": (("boards", "/notices"), "boards", "/notices/{id}", "title", "공지"),
    "approval": (None, "boards", "/approvals/{id}", "title", "결재 문서"),
    "expense": (("funds", "/expenses"), "funds", "/expenses/{id}", "title", "집행 건"),
}


@tool("delete_item", "항목 지우기", "잘못 만들었거나 필요 없어진 항목을 지운다. 권한은 화면과 같다(보통 작성자, 교수·행정·위임은 남의 것도 — "
      "남의 회의록은 교수만). 활동 프로젝트 업무는 구성원 누구나 더하고 맡지만 지우기는 작성자·담당자·관리자. 연구노트는 내 하위 노트도 함께 지워지고 확인(잠금)된 노트는 못 지운다. "
      "결재 문서는 아무도 결재하지 않은 내 문서만, 집행 건은 결재에 올라가지 않은 것만. "
      "일정·예약·댓글·근태 정정 요청은 각각 delete_event·cancel_booking·delete_comment·cancel_attendance_fix 를 쓴다. "
      "반드시 실행 전에 무엇을 지우는지 사용자에게 보여 주고 확인받을 것.",
      {"target": S("지울 것: " + ", ".join(f"{k}({v[4]})" for k, v in DELETE_TARGETS.items()), enum=list(DELETE_TARGETS)),
       "target_id": S("그 항목의 id(결재는 문서번호도 됨)")}, ["target", "target_id"], read_only=False, destructive=True)
async def delete_item(ctx: Ctx, a: dict):
    if a["target"] not in DELETE_TARGETS:
        raise ToolError(f"지울 수 없는 대상입니다: {a['target']} (가능: {', '.join(DELETE_TARGETS)})")
    find, svc, path, label, what = DELETE_TARGETS[a["target"]]
    rid, title = a["target_id"], ""
    if a["target"] == "approval":
        doc = await _find_doc(ctx, rid)
        rid, title = doc["id"], f"{doc.get('doc_no', '')} {doc.get('title', '')}".strip()
    elif a["target"] == "post":
        title = (await ctx.get("boards", f"/posts/{rid}")).get("title", "")
    elif find:
        title = (await _find(ctx, *find, rid, what)).get(label, "")    # 일부 서비스는 없는 id 도 204 로 답한다 — 먼저 확인
    await ctx.call(svc, "DELETE", path.format(id=rid))
    return f"{what} '{title}'을(를) 지웠습니다." if title else f"{what}({rid})을(를) 지웠습니다."


# ───────────────────────── 교수·행정 조회 ─────────────────────────
@tool("participation_overview", "연간 참여율", "교수·행정·위임: 연도의 구성원별·과제별 월 참여율(%). 같은 달 합계가 100%를 넘으면 표시한다.",
      {"year": I("연도(기본 올해)"), "project_id": S("이 과제만")}, who=fin_admin)
async def participation_overview(ctx: Ctx, a: dict):
    y = str(a.get("year") or today().year)
    nm, pm = await names(ctx), await projects_map(ctx)
    rows = await ctx.get("funds", "/participations/year", year=y, project_id=a.get("project_id"))
    table: dict[str, dict[str, dict[str, float]]] = {}
    totals: dict[tuple[str, str], float] = {}
    for r in rows:
        who = nm.get(r["uid"], r["uid"])
        table.setdefault(who, {}).setdefault(pname(pm, r["project_id"]) or r["project_id"], {})[r["month"]] = r["rate_pct"]
        totals[(who, r["month"])] = totals.get((who, r["month"]), 0) + r["rate_pct"]
    over = sorted({f"{w} {m}: {t:g}%" for (w, m), t in totals.items() if t > 100})
    return {"year": y, "by_member": table, **({"over_100": over} if over else {})} if table else f"{y}년 참여율 기록이 없습니다."


@tool("budget_settlement", "연구비 정산", "교수·행정·위임: 과제 한 연차의 비목별 편성·이월·집행·잔액, 결재 중 집행 수, 월별 인건비, 마감 여부.",
      {"project_id": S("과제 id"), "year_no": I("연차(기본 지금 연차)"), "with_expenses": B("집행 내역도(기본 false)")}, ["project_id"], who=fin_admin)
async def budget_settlement(ctx: Ctx, a: dict):
    yr = a.get("year_no")
    if yr is None:
        periods = await ctx.get("funds", "/budgets/periods", project_id=a["project_id"])
        cur = next((p for p in periods if p.get("current")), None) or (periods[-1] if periods else None)
        if not cur:
            raise ToolError("이 과제의 연차 정보가 없습니다(기간이 정해진 연구과제인지 확인).")
        yr = cur["year_no"]
    r = await ctx.get("funds", "/budgets/settlement", project_id=a["project_id"], year_no=int(yr))
    pm = await projects_map(ctx)
    out = {"project": pname(pm, a["project_id"]), **pick(r, "year_no", "start", "end", "closed", "closed_at"),
           "rows": [pick(x, "category", "allocated", "carry_in", "carry_out", "spent", "balance") for x in r.get("rows") or []],
           "total": {k: sum(int(x.get(k) or 0) for x in r.get("rows") or []) for k in ("allocated", "spent", "balance")},
           "pending_expenses": r.get("pending", 0), "payroll": r.get("payroll") or [],
           **({"unconfirmed_payroll_months": r["pending_payroll"]} if r.get("pending_payroll") else {})}
    if a.get("with_expenses"):
        out["expenses"] = r.get("expenses") or []
    return out
