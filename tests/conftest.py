"""tg_f14（tileglaze-14 同笔对齐）测试公共夹具。

每个测试使用独立临时库（从 fixtures/seed.json 播种），
HTTP 测试把 app 的全局连接临时指向该库，结束后还原，
绝不污染 data/tileglaze.db。
"""
from __future__ import annotations

import sqlite3

import pytest
from fastapi.testclient import TestClient

from backend.bootstrap.db import SCHEMA, seed


@pytest.fixture
def conn(tmp_path):
    db_path = tmp_path / "tg_f14_align.db"
    c = sqlite3.connect(db_path, check_same_thread=False)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA foreign_keys=ON")
    for ddl in SCHEMA:
        c.execute(ddl)
    c.commit()
    # tileglaze-14 新增表/列迁移（实现前此导入会失败 —— 红阶段预期）
    from backend.mes import wet_align

    wet_align.ensure_schema(c)
    seed(c)
    c.commit()
    yield c
    c.close()


@pytest.fixture
def client(conn):
    import app as app_module

    old_conn = app_module._conn
    app_module._conn = conn
    test_client = TestClient(app_module.app)
    yield test_client
    app_module._conn = old_conn


@pytest.fixture
def login(client):
    def _login(username: str, password: str) -> str:
        r = client.post("/api/login", json={"username": username, "password": password})
        assert r.status_code == 200, r.text
        return r.json()["token"]

    return _login


TOKEN_HEADERS = {"X-Token": ""}


def auth(token: str) -> dict[str, str]:
    return {"X-Token": token}
