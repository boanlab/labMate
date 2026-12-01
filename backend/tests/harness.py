"""단위 테스트 도우미 — 서비스 하나를 메모리 SQLite 위에 띄우고 TestClient 를 돌려준다.

make("attendance") 처럼 부르면 그 서비스의 app 패키지를 새로 임포트한다(서비스마다 패키지 이름이 app 이라
한 프로세스에서 여러 서비스를 차례로 띄울 수 있게 sys.modules 를 비운다). 실행은 run.py 를 쓴다.
"""
import sys, importlib
from pathlib import Path

SERVICES = Path(__file__).resolve().parents[1] / "services"
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from fastapi import FastAPI
from fastapi.testclient import TestClient

def make(service):
    for m in [k for k in sys.modules if k == "app" or k.startswith("app.")]:
        del sys.modules[m]
    sys.path[:] = [p for p in sys.path if "/backend/services/" not in p]
    sys.path.insert(0, str(SERVICES / service))
    from labmate_common.db import Base, get_db
    from labmate_common.tenancy import OrgMiddleware
    importlib.import_module("labmate_common.push")   # 서비스 main 과 같이 — 비활성화 시 남은 구독 정리용 테이블
    importlib.import_module("app.models")
    router = importlib.import_module("app.routers").router
    eng = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(eng); S = sessionmaker(bind=eng)
    def _db():
        d = S()
        try: yield d
        finally: d.close()
    a = FastAPI(); a.add_middleware(OrgMiddleware); a.include_router(router); a.dependency_overrides[get_db] = _db
    return TestClient(a), S

from labmate_common.security import create_access_token
def H(uid, role, dele=False):
    return {"Authorization": "Bearer " + create_access_token(sub=uid, role=role, name=uid, delegated=dele)}
n = 0
def check(name, cond):
    global n
    print(("PASS " if cond else "FAIL ") + name)
    if not cond: raise SystemExit(1)
    n += 1
