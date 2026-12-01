import sys
from harness import SERVICES
sys.path.insert(0, str(SERVICES / "attendance"))
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from fastapi import FastAPI
from fastapi.testclient import TestClient
from labmate_common.db import Base, get_db
from labmate_common.security import create_access_token
import app.models  # noqa
from app.routers import router
eng = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
Base.metadata.create_all(eng); S = sessionmaker(bind=eng)
def _db():
    d = S()
    try: yield d
    finally: d.close()
a = FastAPI(); a.include_router(router); a.dependency_overrides[get_db] = _db
c = TestClient(a)
H = lambda uid, role, dele=False: {"Authorization": "Bearer " + create_access_token(sub=uid, role=role, name=uid, delegated=dele)}
from datetime import date, timedelta
from harness import check


def wd(n):
    """오늘 이후 n번째 평일(날짜가 지나도 깨지지 않게)."""
    d, k = date.today(), 0
    while True:
        d += timedelta(days=1)
        if d.weekday() < 5:
            k += 1
            if k == n:
                return d


mon = wd(5)
while mon.weekday() != 0:
    mon += timedelta(days=1)
r = c.post("/leaves", json={"type": "연차", "start_date": mon.isoformat(), "end_date": (mon + timedelta(days=2)).isoformat(), "days": -3},
           headers=H("s1", "master"))
check("휴가 일수는 서버가 근무일로 계산(보낸 음수 days 무시)", r.status_code == 201 and r.json()["days"] == 3.0)
r2 = c.post("/leaves", json={"type": "반차", "start_date": (mon + timedelta(days=7)).isoformat(), "end_date": (mon + timedelta(days=7)).isoformat(), "days": 0},
            headers=H("s1", "master"))
check("반차는 0.5일", r2.status_code == 201 and r2.json()["days"] == 0.5)
import app.sync as sy  # noqa: E402
from app.models import Leave  # noqa: E402
r3 = c.post("/leaves", json={"type": "연차", "start_date": (mon + timedelta(days=14)).isoformat(), "end_date": (mon + timedelta(days=14)).isoformat()},
            headers=H("st", "staff")).json()


def ev(lid, uid, did, role, seq):
    return {"org": None, "approval_id": "A" + lid, "source_ref": "leave:" + lid, "status": "승인", "drafter_id": uid,
            "decider": {"id": did, "role": role, "delegated": False}, "seq": seq}


with S() as d:
    sy.on_approval(d, ev(r3["id"], "st", "st", "staff", 1)); d.commit()
    check("행정 본인 휴가를 본인이 최종 승인해도 반영 안 함(대기 유지)", d.get(Leave, r3["id"]).status == "대기")
with S() as d:
    sy.on_approval(d, ev(r.json()["id"], "s1", "st", "staff", 2)); d.commit()
    check("행정이 학생 휴가를 최종 승인하면 승인 반영", d.get(Leave, r.json()["id"]).status == "승인")
print("4 checks passed")
