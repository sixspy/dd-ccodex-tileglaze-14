"""tileglaze-14 · 乙写法失败测：对不齐的差额只进影子扣留匣。

乙口径（不得与甲混用）：
- 单边/对不齐的改写不直接动正式两栏，差额写入 shadow_bins(kind='wet_align_gap')；
- 两侧栏升正前保持旧值，对齐标记必须保持未齐（禁止把未对齐显示成已对齐假绿）；
- 差额补平（提交完整且勾稽通过的同笔 pair）后，在一个事务里原子升正；
- 仍对不上九十五档的补平不得升正，扣留匣记录保持未 promoted。

假绿三层都要红：淋釉线服务（单改路径）、回收釉服务（无条件 aligned=1）、
回收釉页（只信存储旗）。
"""
from __future__ import annotations

import pytest

from backend.mes import glaze_line, reclaim, shadow_hold


RUN_NO = "TG-2026-1204-01"
BATCH_NO = "RC-TG-01"
PAIL_NO = "PAIL-L1-09"
WET0, REC0 = 1280.0, 95.0
WET1 = 1300.0
REC_NEW = 100.0


def _wa():
    from backend.mes import wet_align

    return wet_align


def test_yi_01_reclaim_page_must_not_show_fake_green_after_wet_drift(conn, client, login):
    """失败测乙（回收釉页 + 回收釉服务）：湿重漂移后，回收釉不得显示已对齐假绿。"""
    conn.execute("UPDATE glaze_runs SET wet_g=? WHERE id=1", (WET1,))
    conn.commit()

    wa = _wa()
    st = wa.evaluate_pair(conn, run_id=1)
    assert st["aligned"] is False and st["lamp"] == "red"

    token = login("glaze01", "glaze01")
    headers = {"X-Token": token}
    items = client.get("/api/mes/reclaim", headers=headers).json()["items"]
    rc = next(x for x in items if x["batch_no"] == BATCH_NO)
    assert rc["aligned_effective"] is False
    assert rc["align_lamp"] == "red"
    assert rc["aligned_label"] == "未对齐"  # 格式化层不得再只信 aligned 存储旗

    runs = client.get("/api/mes/runs", headers=headers).json()["items"]
    run = next(x for x in runs if x["run_no"] == RUN_NO)
    assert run["aligned_effective"] is False and run["align_lamp"] == "red"


def test_yi_02_reclaim_only_change_parks_gap_and_keeps_old_values(conn):
    """只改回收不改湿重：差额入影子扣留匣；正式两栏保持旧值；对齐灯保持灭。"""
    wa = _wa()
    res = wa.hold_yi_gap(
        conn, batch_no=BATCH_NO, side="reclaim", value=REC_NEW,
        actor="scale01", route="reclaim_service",
    )
    assert res["held"] is True
    gap_id = res["gap_id"]
    assert abs(res["gap_g"] - (REC_NEW - REC0)) < 1e-9  # 5g 差额

    # 影子扣留匣里恰有这笔差额，且未升正
    bins = shadow_hold.list_bins(conn, kind="wet_align_gap")
    assert len(bins) == 1
    bin_row = bins[0]
    assert bin_row["id"] == gap_id and bin_row["promoted"] == 0
    payload = bin_row["payload_obj"]
    assert payload["mode"] == "yi"
    assert payload["side"] == "reclaim"
    assert payload["pail_no"] == PAIL_NO
    assert payload["proposed"]["reclaim_g"] == REC_NEW
    assert payload["formal"]["reclaim_g"] == REC0

    # 不能只改看得见的那一栏：正式回收批与批次账仍是旧数
    rc = reclaim.list_reclaim(conn, q=BATCH_NO)[0]
    assert (rc["wet_g"], rc["reclaim_g"]) == (WET0, REC0)
    run = glaze_line.get_run(conn, 1)
    assert (run["wet_g"], run["reclaim_g"]) == (WET0, REC0)

    # 对齐标记必须保持未齐（即使 reclaim_batches.aligned 存储旗仍是旧的 1）
    st = wa.evaluate_pair(conn, run_id=1)
    assert st["aligned"] is False and st["lamp"] == "red"
    assert st["open_gap"] is not None and st["open_gap"]["id"] == gap_id

    journal = conn.execute(
        "SELECT * FROM align_journal WHERE status='held' ORDER BY id DESC LIMIT 1"
    ).fetchone()
    assert journal is not None and journal["mode"] == "yi" and journal["shadow_bin_id"] == gap_id


def test_yi_03_unbalanced_reconcile_stays_held(conn):
    """补平的 pair 仍对不上九十五档（回收 120）→ 拒绝升正，扣留匣保持未 promoted。"""
    wa = _wa()
    held = wa.hold_yi_gap(
        conn, batch_no=BATCH_NO, side="reclaim", value=120.0,
        actor="scale01", route="reclaim_service",
    )
    with pytest.raises(wa.WetAlignError):
        wa.reconcile_yi(conn, gap_id=held["gap_id"], actor="scale01")

    bin_row = conn.execute("SELECT promoted FROM shadow_bins WHERE id=?", (held["gap_id"],)).fetchone()
    assert bin_row["promoted"] == 0
    rc = reclaim.list_reclaim(conn, q=BATCH_NO)[0]
    assert (rc["wet_g"], rc["reclaim_g"]) == (WET0, REC0)
    assert wa.evaluate_pair(conn, run_id=1)["lamp"] == "red"


def test_yi_04_balanced_reconcile_atomically_promotes(conn):
    """差额补平（湿改 1300、回收仍九十五档 95）→ 原子升正：三账一起变、扣留匣销项、灯绿。"""
    wa = _wa()
    held = wa.hold_yi_gap(
        conn, run_id=1, side="wet", value=WET1,
        actor="glaze01", route="glaze_line_service",
    )
    assert held["pair"]["lamp"] == "red"

    promoted = wa.reconcile_yi(
        conn, gap_id=held["gap_id"], wet_g=WET1, reclaim_g=REC0,
        actor="scale01", route="yi_promote",
    )
    assert promoted["promoted"] is True

    run = glaze_line.get_run(conn, 1)
    rc = reclaim.list_reclaim(conn, q=BATCH_NO)[0]
    assert (run["wet_g"], run["reclaim_g"]) == (WET1, REC0)
    assert (rc["wet_g"], rc["reclaim_g"]) == (WET1, REC0)
    assert rc["aligned"] == 1

    st = wa.evaluate_pair(conn, run_id=1)
    assert st["aligned"] is True and st["lamp"] == "green" and st["open_gap"] is None

    bin_row = conn.execute("SELECT promoted FROM shadow_bins WHERE id=?", (held["gap_id"],)).fetchone()
    assert bin_row["promoted"] == 1
    gaps = wa.list_gaps(conn, open_only=True)
    assert gaps == []

    journal = conn.execute(
        "SELECT * FROM align_journal WHERE status='promoted' ORDER BY id DESC LIMIT 1"
    ).fetchone()
    assert journal is not None and journal["mode"] == "yi"
    pair_row = conn.execute(
        "SELECT * FROM align_pairs WHERE run_id=1 ORDER BY id DESC LIMIT 1"
    ).fetchone()
    assert pair_row["aligned"] == 1 and pair_row["status"] == "promoted"


def test_yi_05_http_hold_then_reconcile_page_lamp_flips(client, login):
    """HTTP 全链路：回收单改 96 入匣 → 回收页红；补平回 1280/95 档 → 回收页转绿。"""
    token = login("scale01", "scale01")
    headers = {"X-Token": token}

    r = client.post(
        "/api/mes/wet-align/yi/hold",
        json={"batch_no": BATCH_NO, "side": "reclaim", "value": 96.0, "actor": "scale01"},
        headers=headers,
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["held"] is True
    gap_id = body["gap_id"]
    assert body["pair"]["align_lamp" if "align_lamp" in body["pair"] else "lamp"] == "red"

    rc = next(x for x in client.get("/api/mes/reclaim", headers=headers).json()["items"]
              if x["batch_no"] == BATCH_NO)
    assert rc["aligned_effective"] is False and rc["aligned_label"] == "未对齐"

    r2 = client.post(
        "/api/mes/wet-align/yi/reconcile",
        json={"gap_id": gap_id, "wet_g": WET0, "reclaim_g": REC0, "actor": "scale01"},
        headers=headers,
    )
    assert r2.status_code == 200, r2.text
    assert r2.json()["pair"]["lamp"] == "green"

    rc2 = next(x for x in client.get("/api/mes/reclaim", headers=headers).json()["items"]
               if x["batch_no"] == BATCH_NO)
    assert rc2["aligned_effective"] is True and rc2["aligned_label"] == "已对齐"
    assert (rc2["wet_g"], rc2["reclaim_g"]) == (WET0, REC0)

    gaps = client.get("/api/mes/wet-align/gaps", headers=headers).json()["items"]
    assert any(g["id"] == gap_id and g["promoted"] == 1 for g in gaps)


def test_yi_06_modes_must_not_be_mixed(conn):
    """口径隔离：乙的单边请求入匣而非抛整笔失败；甲的失败绝不写影子匣。"""
    wa = _wa()
    held = wa.hold_yi_gap(conn, run_id=1, side="wet", value=WET1, actor="glaze01")
    assert held["held"] is True
    assert conn.execute("SELECT COUNT(*) AS c FROM shadow_bins WHERE kind='wet_align_gap'").fetchone()["c"] == 1

    with pytest.raises(wa.WetAlignError):
        wa.commit_jia_pair(conn, run_id=1, wet_g=WET1)  # 甲缺回收腿 → 失败

    # 甲失败没有把差额偷偷塞进影子匣，也没有动正式栏
    assert conn.execute("SELECT COUNT(*) AS c FROM shadow_bins WHERE kind='wet_align_gap'").fetchone()["c"] == 1
    run = glaze_line.get_run(conn, 1)
    assert (run["wet_g"], run["reclaim_g"]) == (WET0, REC0)


def test_yi_07_legacy_reclaim_align_no_longer_fakes_green(conn):
    """回收釉服务旧入口 align_wet_reclaim 曾无条件 aligned=1 且漏更新回收批；
    接通同笔引擎后：对不齐九十五档抛错，合规同笔才落 aligned=1 且两账齐变。"""
    wa = _wa()
    with pytest.raises(wa.WetAlignError):
        reclaim.align_wet_reclaim(conn, 1, WET1, 120.0)

    row = reclaim.align_wet_reclaim(conn, 1, WET1, REC0)
    assert row["aligned"] == 1
    rc = reclaim.list_reclaim(conn, q=BATCH_NO)[0]
    assert (rc["wet_g"], rc["reclaim_g"]) == (WET1, REC0)
    assert wa.evaluate_pair(conn, run_id=1)["lamp"] == "green"


def test_yi_08_shadow_service_lists_detained_gap(conn, client, login):
    """影子扣留服务 /api/mes/shadow 能看到 wet_align_gap 差额匣。"""
    wa = _wa()
    wa.hold_yi_gap(conn, pail_no=PAIL_NO, side="reclaim", value=97.0, actor="scale01")

    token = login("glaze01", "glaze01")
    bins = client.get("/api/mes/shadow", headers={"X-Token": token}).json()["items"]
    gap_bins = [b for b in bins if b["kind"] == "wet_align_gap"]
    assert len(gap_bins) == 1
    assert gap_bins[0]["payload_obj"]["pail_no"] == PAIL_NO
