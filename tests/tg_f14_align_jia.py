"""tileglaze-14 · 甲写法失败测：湿釉克重与回收克重必须在同一数据库事务里改写。

甲口径（不得与乙混用）：
- 同笔提交必须同时带湿重与回收克重，事务内一起落库；
- 对不齐 / 只改一边 / 数值对不上九十五档 → 整笔失败，正式两侧都不增；
- 淋釉线服务的单改湿重旧路径必须被拦在同笔对齐闸之外；
- 司磅席登录后只改一边同样被拒；口算差额不能代替同笔记账。

红阶段：backend.mes.wet_align 尚不存在、新路由尚未接通，本文件应整体跑红。
"""
from __future__ import annotations

import inspect

import pytest

from backend.mes import glaze_line, mutex_lane, reclaim, spray_booth


RUN_NO = "TG-2026-1204-01"
BATCH_NO = "RC-TG-01"
PAIL_NO = "PAIL-L1-09"
WET0, REC0 = 1280.0, 95.0  # 种子基线：一千二百八十克 / 回收匣九十五档
WET1 = 1300.0               # 复现用：湿重已改、回收仍旧数


def _wa():
    from backend.mes import wet_align

    return wet_align


def _pair(conn):
    return _wa().evaluate_pair(conn, run_id=1)


def test_jia_01_reproduce_wet_changed_reclaim_stale_is_red(conn):
    """先复现题面红态：湿重已改而回收克重仍是旧数 → 有效对齐灯必须灭。"""
    # 用直接 SQL 模拟旧松路径在生产里留下的分裂数据
    conn.execute("UPDATE glaze_runs SET wet_g=? WHERE id=1", (WET1,))
    conn.commit()

    run = glaze_line.get_run(conn, 1)
    rc = reclaim.list_reclaim(conn, q=BATCH_NO)[0]
    assert run["wet_g"] == WET1
    assert rc["wet_g"] == WET0 and rc["reclaim_g"] == REC0  # 回收仍是旧账

    st = _pair(conn)
    assert st["found"] is True
    assert st["cross_ledger_ok"] is False
    assert st["aligned"] is False
    assert st["lamp"] == "red"


def test_jia_02_glaze_line_service_wet_only_change_fails(conn):
    """失败测甲：淋釉线服务单改湿重、回收釉服务不在同一笔 → 整笔失败。"""
    wa = _wa()
    with pytest.raises(wa.WetAlignError):
        glaze_line.update_run(conn, 1, wet_g=WET1)

    # 正式两侧不增：批次账与回收批账都停在基线
    run = glaze_line.get_run(conn, 1)
    rc = reclaim.list_reclaim(conn, q=BATCH_NO)[0]
    assert (run["wet_g"], run["reclaim_g"]) == (WET0, REC0)
    assert (rc["wet_g"], rc["reclaim_g"]) == (WET0, REC0)
    assert _pair(conn)["lamp"] == "green"


def test_jia_03_scale_clerk_single_side_via_http_rejected(client, login):
    """司磅席 scale01 登录，只改湿重（不带回收）→ 400，两侧数字不变。"""
    token = login("scale01", "scale01")
    headers = {"X-Token": token}

    r = client.post("/api/mes/runs/1/wet-g", json={"wet_g": WET1}, headers=headers)
    assert r.status_code == 400, r.text
    assert r.json()["ok"] is False

    r2 = client.post(
        "/api/mes/wet-align/jia",
        json={"run_id": 1, "wet_g": WET1},  # 缺 reclaim_g
        headers=headers,
    )
    assert r2.status_code == 400, r2.text

    reclaim_items = client.get("/api/mes/reclaim", headers=headers).json()["items"]
    rc = next(x for x in reclaim_items if x["batch_no"] == BATCH_NO)
    assert (rc["wet_g"], rc["reclaim_g"]) == (WET0, REC0)

    runs = client.get("/api/mes/runs", headers=headers).json()["items"]
    run = next(x for x in runs if x["run_no"] == RUN_NO)
    assert (run["wet_g"], run["reclaim_g"]) == (WET0, REC0)


def test_jia_04_pair_commit_moves_both_sides_in_one_txn(conn):
    """甲正路：湿重与回收同笔事务一起变，三账（run/reclaim/align_journal）一致且灯绿。"""
    wa = _wa()
    res = wa.commit_jia_pair(
        conn, run_id=1, wet_g=WET1, reclaim_g=REC0,
        actor="scale01", route="jia_test",
    )
    assert res["ok"] is True and res["mode"] == "jia"

    run = glaze_line.get_run(conn, 1)
    rc = reclaim.list_reclaim(conn, q=BATCH_NO)[0]
    assert (run["wet_g"], run["reclaim_g"]) == (WET1, REC0)
    assert (rc["wet_g"], rc["reclaim_g"]) == (WET1, REC0)
    assert rc["pail_no"] == PAIL_NO

    st = _pair(conn)
    assert st["aligned"] is True and st["lamp"] == "green"
    assert st["cross_ledger_ok"] is True
    assert st["tier_ok"] is True
    assert abs(st["wet_minus_reclaim"] - (WET1 - REC0)) < 1e-9

    journal = conn.execute(
        "SELECT * FROM align_journal WHERE pair_key=? ORDER BY id DESC LIMIT 1",
        (f"{RUN_NO}|{BATCH_NO}",),
    ).fetchone()
    assert journal is not None
    assert journal["status"] == "committed" and journal["mode"] == "jia"
    assert abs(journal["wet_g"] - WET1) < 1e-9 and abs(journal["reclaim_g"] - REC0) < 1e-9

    pair_row = conn.execute(
        "SELECT * FROM align_pairs WHERE run_id=1 ORDER BY id DESC LIMIT 1"
    ).fetchone()
    assert pair_row["aligned"] == 1 and pair_row["mode"] == "jia" and pair_row["status"] == "committed"

    marks = mutex_lane.recent(conn)
    assert any(m["lock_name"].startswith("wet_align:") for m in marks)


def test_jia_05_tier_mismatch_aborts_whole_entry(conn):
    """湿重减回收对不上九十五档（回收腿 120 ≠ 桶档 95）→ 整笔失败，不写任何正式账/日记。"""
    wa = _wa()
    with pytest.raises(wa.WetAlignError):
        wa.commit_jia_pair(
            conn, run_id=1, wet_g=WET1, reclaim_g=120.0,
            actor="scale01", route="jia_tier_bad",
        )

    run = glaze_line.get_run(conn, 1)
    rc = reclaim.list_reclaim(conn, q=BATCH_NO)[0]
    assert (run["wet_g"], run["reclaim_g"]) == (WET0, REC0)
    assert (rc["wet_g"], rc["reclaim_g"]) == (WET0, REC0)
    assert conn.execute("SELECT COUNT(*) AS c FROM align_journal").fetchone()["c"] == 0
    assert conn.execute("SELECT COUNT(*) AS c FROM align_pairs").fetchone()["c"] == 0
    assert conn.execute("SELECT COUNT(*) AS c FROM shadow_bins").fetchone()["c"] == 0
    assert _pair(conn)["lamp"] == "green"  # 基线本身仍对齐


def test_jia_06_viewer_seat_cannot_write_pair(client, login):
    """只读席位不能发起同笔改写（401）。"""
    token = login("view01", "view01")
    r = client.post(
        "/api/mes/wet-align/jia",
        json={"run_id": 1, "wet_g": WET1, "reclaim_g": REC0},
        headers={"X-Token": token},
    )
    assert r.status_code == 401


def test_jia_07_mental_delta_cannot_replace_same_entry_booking(conn, client, login):
    """司磅不能用口算差额代替同笔记账：只报 gap_g 而无两侧克重 → 拒绝。"""
    wa = _wa()
    with pytest.raises(wa.WetAlignError):
        wa.commit_jia_pair(conn, run_id=1, wet_g=None, reclaim_g=None, actor="scale01")

    token = login("scale01", "scale01")
    r = client.post(
        "/api/mes/wet-align/jia",
        json={"run_no": RUN_NO, "gap_g": 95.0, "note": "司磅口算差额"},
        headers={"X-Token": token},
    )
    assert r.status_code == 400
    run = glaze_line.get_run(conn, 1)
    assert (run["wet_g"], run["reclaim_g"]) == (WET0, REC0)


def test_jia_08_spray_gun_weight_does_not_participate(conn):
    """喷釉位的枪重/对中/占用不参与这笔对齐：改动喷釉位后对齐判定不变。"""
    wa = _wa()
    before = wa.evaluate_pair(conn, run_id=1)

    spray_booth.set_centered(conn, "SP-02", False)
    spray_booth.hold_token(conn, "SP-02", "glaze01")
    conn.execute("UPDATE spray_booths SET gun_weight_g=? WHERE booth_code=?", (23.5, "SP-02"))
    conn.commit()

    after = wa.evaluate_pair(conn, run_id=1)
    assert after["aligned"] == before["aligned"] is True
    assert after["wet_g"] == before["wet_g"] == WET0
    assert after["reclaim_g"] == before["reclaim_g"] == REC0

    params = inspect.signature(wa.evaluate_numbers).parameters
    assert not any("gun" in name for name in params)
