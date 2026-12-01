# 막힌 요청 집계 — 403·400·409·422 를 경로 틀·사유(숫자는 #)로 묶어 세고, 응답은 그대로 둔다.
import sys
from harness import SERVICES  # noqa: F401 — 경로 설정
import fakeredis
from fastapi import Depends, FastAPI, HTTPException
from fastapi.testclient import TestClient
from pydantic import BaseModel
from labmate_common import friction
from labmate_common.deps import CurrentUser, get_current_user
from labmate_common.security import create_access_token

fake = fakeredis.FakeRedis(decode_responses=True)
friction._r = fake

app = FastAPI()
friction.install(app, "demo")
app.include_router(friction.make_friction_router())

class Body(BaseModel):
    amount: int

@app.post("/items/{iid}/approve")
def approve(iid: str, u: CurrentUser = Depends(get_current_user)):
    raise HTTPException(403, f"{iid}번 문서는 지도교수만 승인할 수 있습니다")

@app.post("/items")
def create(b: Body, u: CurrentUser = Depends(get_current_user)):
    raise HTTPException(400, f"잔액({b.amount:,}원)을 넘습니다")

@app.get("/items/{iid}")
def get_one(iid: str, u: CurrentUser = Depends(get_current_user)):
    raise HTTPException(404, "없음")

def tok(uid, role):
    return {"Authorization": "Bearer " + create_access_token(sub=uid, role=role, name=uid, org="labF")}

c = TestClient(app)
ok = n = 0
def check(name, cond):
    global ok, n
    n += 1; ok += bool(cond)
    print(("PASS " if cond else "FAIL ") + name)

r = c.post("/items/7/approve", headers=tok("s1", "master"))
check("응답은 그대로(403·사유)", r.status_code == 403 and r.json()["detail"] == "7번 문서는 지도교수만 승인할 수 있습니다")
c.post("/items/8/approve", headers=tok("s1", "master"))
c.post("/items/9/approve", headers=tok("s2", "phd"))
c.post("/items", json={"amount": 120000}, headers=tok("s1", "master"))
c.post("/items", json={"amount": 5}, headers=tok("s3", "under"))
r = c.post("/items", json={"amount": "많이"}, headers=tok("s3", "under"))
check("검증 오류 응답도 그대로(422)", r.status_code == 422 and isinstance(r.json()["detail"], list))
c.get("/items/1", headers=tok("s1", "master"))           # 404 는 세지 않는다
c.get("/items/1")                                          # 401 도

s = friction.summarize("labF", 30, fake)
by = {(g["route"], g["status"]): g for g in s["items"]}
g = by.get(("/items/{iid}/approve", 403))
check("경로 틀로 묶음(/items/{iid}/approve)", g is not None)
check("숫자가 다른 같은 사유는 하나로", g and g["detail"] == "#번 문서는 지도교수만 승인할 수 있습니다" and g["count"] == 3)
check("사람 수·역할별 횟수", g and g["people"] == 2 and g["roles"] == {"master": 2, "phd": 1})
g4 = by.get(("/items", 400))
check("400 금액 사유 묶음", g4 and g4["count"] == 2 and g4["detail"] == "잔액(#원)을 넘습니다")
g22 = by.get(("/items", 422))
check("422 는 필드 이름으로", g22 and g22["detail"] == "입력 형식 오류: amount")
check("404·401 은 세지 않음", all(x["status"] in (400, 403, 409, 422) for x in s["items"]) and s["total"] == 6)
check("사람이 많이 막힌 것이 위로", s["items"][0]["people"] >= s["items"][-1]["people"])
check("다른 연구실(org)과 섞이지 않음", friction.summarize("other", 30, fake)["total"] == 0)
check("사용자 id 는 응답에 없음", "s1" not in str(s))

# 조회 권한: 지도교수·관리자만
check("학생은 집계 조회 403", c.get("/admin/friction", headers=tok("s1", "master")).status_code == 403)
r = c.get("/admin/friction?days=7", headers=tok("pf", "prof"))
check("교수 조회", r.status_code == 200 and r.json()["days"] == 7)

# Redis 장애여도 본 요청은 그대로
class Broken:
    def pipeline(self): raise ConnectionError("down")
friction._r = Broken()
r = c.post("/items/1/approve", headers=tok("s1", "master"))
check("집계 실패해도 응답은 그대로", r.status_code == 403)

print(f"\n{ok}/{n} checks passed")
sys.exit(0 if ok == n else 1)
