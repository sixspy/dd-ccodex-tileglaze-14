"""tileglaze-14 · 五页/闸门补充测试。

覆盖题面收尾清单：
- 窑车不接收未对齐的车（/api/mes/cars/{car_no}/receive 闸）；
- 五个页面所需 API 面（回收釉对齐标记、淋釉批次湿重/灯、喷釉位只读枪重、
  窑车对齐态、登录席位含司磅席 scale01）；
- tileglaze-14 空桩 wet_align_stub 已接通（不再是 stub）。
"""
from __future__ import annotations

import pytest

BATCH_NO = "RC-TG-01"
RUN_NO = "TG-2026-1204-01"


def _wa():
    from backend.mes import wet_align

    return wet_align


def test_pages_01_scale_seat_login_and_role(client):
    r = client.post("/api/login", json={"username": "scale01", "password": "scale01"})
    assert r.status_code == 200, r.text
    user = r.json()["user"]
    assert user["username"] == "scale01" and user["role"] == "weigh"
    assert user["display_name"] == "司磅席"


def test_pages_02_reclaim_page_api_carries_effective_lamp(client, login):
    token = login("glaze01", "glaze01")
    r = client.get("/api/mes/reclaim", headers={"X-Token": token})
    assert r.status_code == 200
    rc = next(x for x in r.json()["items"] if x["batch_no"] == BATCH_NO)
    # 五页先看回收釉的对齐标记：基线三账一致 + 九十五档 → 绿
    assert rc["align_lamp"] == "green"
    assert rc["aligned_effective"] is True
    assert rc["aligned_label"] == "已对齐"
    assert rc["pail_no"] == "PAIL-L1-09"
    assert rc["tier_g"] == 95.0
    assert abs(rc["wet_minus_reclaim"] - (1280.0 - 95.0)) < 1e-9


def test_pages_03_runs_page_carries_wet_weight_and_lamp(client, login):
    token = login("glaze01", "glaze01")
    r = client.get("/api/mes/runs", headers={"X-Token": token})
    assert r.status_code == 200
    run = next(x for x in r.json()["items"] if x["run_no"] == RUN_NO)
    assert run["wet_g"] == 1280.0 and run["reclaim_g"] == 95.0
    assert run["align_lamp"] == "green" and run["aligned_effective"] is True


def test_pages_04_car_list_carries_alignment_and_receive_gate_green(conn, client, login):
    token = login("scale01", "scale01")
    cars = client.get("/api/mes/cars", headers={"X-Token": token}).json()["items"]
    k08 = next(c for c in cars if c["car_no"] == "K-08")
    assert k08["align_lamp"] == "green" and k08["aligned_run_no"] == RUN_NO

    # 基线绿：窑车 K-08 可接收
    r = client.post("/api/mes/cars/K-08/receive", json={"actor": "scale01"},
                    headers={"X-Token": token})
    assert r.status_code == 200, r.text
    assert r.json()["ok"] is True and r.json()["alignment"]["lamp"] == "green"

    car = client.get("/api/mes/cars", headers={"X-Token": token}).json()["items"]
    k08b = next(c for c in car if c["car_no"] == "K-08")
    assert k08b["load_status"] == "loaded" and k08b["last_run_id"] == 1


def test_pages_05_car_receive_blocked_when_pair_red(conn, client, login):
    # 制造湿重单改漂移（红态）
    conn.execute("UPDATE glaze_runs SET wet_g=1300.0 WHERE id=1")
    conn.commit()
    assert _wa().evaluate_pair(conn, run_id=1)["lamp"] == "red"

    token = login("scale01", "scale01")
    r = client.post("/api/mes/cars/K-08/receive", json={}, headers={"X-Token": token})
    assert r.status_code == 400, r.text
    assert "未对齐" in r.json()["error"] or "对齐" in r.json()["error"]

    # 未对齐的车不得被接收：last_run_id 不被本次闸口改写
    row = conn.execute("SELECT last_run_id, load_status FROM kiln_cars WHERE car_no='K-08'").fetchone()
    assert row["last_run_id"] is None  # 种子未挂 last_run_id；被拒后仍为空


def test_pages_06_booths_page_is_read_only_for_weights(client, login):
    token = login("glaze01", "glaze01")
    r = client.get("/api/mes/booths", headers={"X-Token": token})
    assert r.status_code == 200
    codes = {b["booth_code"] for b in r.json()["items"]}
    assert {"SP-01", "SP-02"} <= codes
    # 喷釉位服务没有克重写路由（枪重不参与 tileglaze-14 对齐）
    from app import app

    paths = {route.path for route in app.routes}
    assert not any("/booths" in p and ("wet" in p or "g" in p) for p in paths)


def test_pages_07_shadow_and_lane_apis_reachable(client, login):
    token = login("glaze01", "glaze01")
    for path in ("/api/mes/shadow", "/api/mes/mutex", "/api/mes/wet-align/pairs",
                 "/api/mes/wet-align/gaps", "/api/mes/stubs"):
        r = client.get(path, headers={"X-Token": token} if path != "/api/mes/stubs" else {})
        assert r.status_code == 200, (path, r.status_code, r.text)


def test_pages_08_wet_align_stub_cut14_is_implemented(client):
    r = client.get("/api/mes/stubs")
    assert r.status_code == 200
    wa_stub = next(i for i in r.json()["items"] if i["module"] == "wet_align_stub")
    assert wa_stub["stub"] is False
    assert wa_stub["implemented"] is True
    assert "同笔对齐" in wa_stub["cut"]
