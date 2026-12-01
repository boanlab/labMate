"""1회용 업로드 링크 — Claude 가 바이트를 옮길 수 없는 파일(PDF·HWP·이미지 등)을 사용자가 직접 올린다.

get_upload_link 도구가 `/mcp-upload/<토큰>` 주소를 만든다. 토큰은 서명된 짧은 JWT 로,
누가(그 사용자의 권한 그대로) 어디에(대상 종류·id) 올리는지만 담는다.
  - 15분 뒤 만료, 한 번 올리면 끝(Redis 로 표시)
  - aud 가 달라 일반 API·MCP 토큰으로는 통하지 않고, 이 링크로는 그 항목에 파일을 붙이는 일만 할 수 있다
  - 연결을 끊으면(마이페이지·환경설정) 아직 쓰지 않은 링크도 막힌다
GET 은 파일을 고르는 작은 화면, POST(multipart)는 올리기 — 브라우저와 curl 이 같은 주소를 쓴다.
"""
from __future__ import annotations

import html
import secrets
from datetime import datetime, timedelta, timezone

import jwt
import redis
from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, JSONResponse
from starlette.datastructures import UploadFile

from labmate_common.config import settings

from .tools import ATTACH_TARGETS, ToolError, attach_uploaded
from .upstream import Ctx, UpstreamError

UPLOAD_AUD = "labmate-mcp-upload"
UPLOAD_TTL_MIN = 15
USED_PREFIX = "mcp:upload:used:"
REVOKED_PREFIX = "oauth:revoked:"
MAX_FILES = 20

router = APIRouter()
_redis = redis.from_url(settings.redis_url, decode_responses=True)


def make_upload_token(ctx: Ctx, target: str, tid: str) -> str:
    now = datetime.now(timezone.utc)
    return jwt.encode({"sub": ctx.uid, "role": ctx.role, "name": ctx.name, "delegated": ctx.delegated, "infra": ctx.infra,
                       "org": ctx.org, "tv": ctx.tv, "gid": ctx.gid, "target": target, "tid": tid,
                       "jti": secrets.token_urlsafe(12), "aud": UPLOAD_AUD, "iat": now,
                       "exp": now + timedelta(minutes=UPLOAD_TTL_MIN)},
                      settings.jwt_secret, algorithm=settings.jwt_algorithm)


def _check(token: str) -> tuple[dict | None, str]:
    try:
        c = jwt.decode(token, settings.jwt_secret, algorithms=[settings.jwt_algorithm], audience=UPLOAD_AUD)
    except jwt.ExpiredSignatureError:
        return None, "링크가 만료되었습니다 — Claude 에게 새 업로드 링크를 요청하세요."
    except jwt.PyJWTError:
        return None, "올바르지 않은 업로드 링크입니다."
    if c.get("target") not in ATTACH_TARGETS:
        return None, "올바르지 않은 업로드 링크입니다."
    try:
        if _redis.exists(USED_PREFIX + c["jti"]):
            return None, "이미 사용한 링크입니다 — 더 올리려면 Claude 에게 새 링크를 요청하세요."
        if c.get("gid") and _redis.exists(REVOKED_PREFIX + c["gid"]):
            return None, "끊긴 Claude 연결의 링크입니다."
    except redis.RedisError:
        pass
    return c, ""


def _ctx(c: dict) -> Ctx:
    return Ctx(uid=c["sub"], role=c.get("role", ""), name=c.get("name", ""), delegated=bool(c.get("delegated")),
               infra=bool(c.get("infra")), org=c.get("org", "lab1"), tv=int(c.get("tv", 0) or 0), gid=c.get("gid", ""))


_PAGE = """<!doctype html><html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>LabMate 파일 올리기</title><meta name="robots" content="noindex">
<style>body{{font:15px/1.6 system-ui,-apple-system,"Apple SD Gothic Neo","Malgun Gothic",sans-serif;background:#f5f6f8;color:#1f2937;margin:0;padding:24px 16px}}
.c{{max-width:460px;margin:40px auto;background:#fff;border:1px solid #e5e7eb;border-radius:12px;padding:24px}}
h1{{font-size:18px;margin:0 0 6px}}.m{{color:#6b7280;font-size:13px}}button{{margin-top:14px;width:100%;padding:10px;border:0;border-radius:8px;background:#2563eb;color:#fff;font-size:15px;cursor:pointer}}
button:disabled{{background:#9ca3af}}.ok{{color:#15803d}}.err{{color:#b91c1c}}input{{margin-top:12px;width:100%}}</style></head>
<body><div class="c"><h1>LabMate 파일 올리기</h1>{body}</div>{script}</body></html>"""

_SCRIPT = """<script>
const f=document.getElementById('f'),b=document.getElementById('b'),o=document.getElementById('o');
f.addEventListener('submit',async(e)=>{e.preventDefault();const fs=document.getElementById('x').files;if(!fs.length)return;
b.disabled=true;o.className='m';o.textContent='올리는 중…';const d=new FormData();for(const x of fs)d.append('files',x);
try{const r=await fetch(location.href,{method:'POST',body:d});const j=await r.json();
if(r.ok){o.className='ok';o.textContent='올렸습니다: '+j.attached.join(', ')+' — 이 창을 닫고 Claude 로 돌아가세요.';f.querySelector('input').disabled=true;}
else{o.className='err';o.textContent=j.detail||'올리지 못했습니다';b.disabled=false;}}catch(_){o.className='err';o.textContent='네트워크 오류';b.disabled=false;}});
</script>"""


@router.get("/mcp-upload/{token}", response_class=HTMLResponse)
def upload_page(token: str):
    c, why = _check(token)
    headers = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer", "X-Frame-Options": "DENY"}
    if not c:
        return HTMLResponse(_PAGE.format(body=f'<p class="err">{html.escape(why)}</p>', script=""), status_code=410, headers=headers)
    who = html.escape(c.get("name", ""))
    what = html.escape(ATTACH_TARGETS[c["target"]].split("(")[0])
    body = (f'<p class="m">{who} 님 계정으로 <b>{what}</b>에 붙입니다. 링크는 {UPLOAD_TTL_MIN}분 동안 한 번만 쓸 수 있습니다.</p>'
            '<form id="f"><input id="x" type="file" multiple required><button id="b">올리기</button></form><p id="o" class="m"></p>'
            '<p class="m">문서·이미지·압축 파일을 올릴 수 있습니다(그 밖의 형식은 zip 으로 묶어서).</p>')
    return HTMLResponse(_PAGE.format(body=body, script=_SCRIPT), headers=headers)


@router.post("/mcp-upload/{token}")
async def upload(token: str, request: Request):
    c, why = _check(token)
    if not c:
        return JSONResponse({"detail": why}, status_code=410)
    form = await request.form()
    files = [v for _, v in form.multi_items() if isinstance(v, UploadFile) and v.filename]
    if not files:
        return JSONResponse({"detail": "파일이 없습니다(필드 이름은 file 또는 files)."}, status_code=400)
    if len(files) > MAX_FILES:
        return JSONResponse({"detail": f"한 번에 {MAX_FILES}개까지 올릴 수 있습니다."}, status_code=400)
    ctx = _ctx(c)
    try:
        payload = [(f.filename or "file", await f.read()) for f in files]
        up = await ctx.call("projects", "POST", "/uploads", files=payload)
        out = await attach_uploaded(ctx, c["target"], c["tid"], up)
    except UpstreamError as e:
        return JSONResponse({"detail": e.detail}, status_code=e.status if 400 <= e.status < 500 else 502)
    except ToolError as e:
        return JSONResponse({"detail": str(e)}, status_code=409)
    try:
        _redis.setex(USED_PREFIX + c["jti"], UPLOAD_TTL_MIN * 60 + 60, "1")
    except redis.RedisError:
        pass
    return out
