"""tileglaze-14 主链路：淋釉克重与回收釉须同笔对齐。

编号 tileglaze-14；锚点批次 TG-2026-1204-01 ↔ 回收批 RC-TG-01
（桶 PAIL-L1-09 / 线 L1，回收九十五档 TIER_G=95.0g，湿重基线 1280g）。

两套正确性口径严格分开，不得混用：

- 甲（jia，``commit_jia_pair``）：湿釉克重与回收克重的改写放进同一数据库
  事务、同笔提交；缺腿 / 数值非法 / 对不上九十五档 → 整笔失败并回滚，
  正式两侧（glaze_runs、reclaim_batches）都不增不改。
- 乙（yi，``hold_yi_gap`` / ``reconcile_yi``）：对不齐的差额只写入影子
  扣留匣（shadow_bins.kind='wet_align_gap'），正式两栏升正前保持旧值、
  对齐灯保持灭；差额补平且勾稽通过后，在一个事务里原子升正两栏并销项。

对齐灯（``evaluate_pair`` 的 lamp/aligned）永远按库内三账实况重算，
不直接信任 reclaim_batches.aligned 存储旗 —— 存储旗会在单改后变成假绿。
"""
from __future__ import annotations

import json
import secrets
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Iterator

from backend.mes import mutex_lane

CUT_ID = "tileglaze-14"
CUT_NAME = "淋釉克重与回收釉须同笔对齐"

#: 九十五这一档：PAIL-L1-09（L1 线回收匣）登记的回收克重档。
TIER_G = 95.0
TIER_TOL_G = 0.01
WET_G_MAX = 2500.0
NUM_EPS = 1e-6

GAP_KIND = "wet_align_gap"
PAIR_SEP = "|"


class WetAlignError(Exception):
    """同笔对齐口径冲突（HTTP 层映射为 400）。"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _txn_id() -> str:
    return "tg14-" + datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S") + "-" + secrets.token_hex(4)


def _add_column(conn: sqlite3.Connection, table: str, column: str, decl: str) -> None:
    cols = [r[1] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()]
    if column not in cols:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {decl}")


def ensure_schema(conn: sqlite3.Connection) -> None:
    """tileglaze-14 落库结构：同笔日记账 + 既有表的口径列（幂等迁移）。"""
    conn.execute(
        """CREATE TABLE IF NOT EXISTS align_journal (
            id INTEGER PRIMARY KEY,
            txn_id TEXT,
            pair_key TEXT,
            run_id INTEGER,
            batch_id INTEGER,
            run_no TEXT,
            batch_no TEXT,
            pail_no TEXT,
            line_code TEXT,
            mode TEXT,
            route TEXT,
            actor TEXT,
            wet_g REAL,
            reclaim_g REAL,
            tier_g REAL,
            gap_g REAL,
            status TEXT,
            shadow_bin_id INTEGER,
            detail TEXT,
            created_at TEXT
        )"""
    )
    _add_column(conn, "align_pairs", "mode", "TEXT")
    _add_column(conn, "align_pairs", "status", "TEXT")
    _add_column(conn, "align_pairs", "gap_g", "REAL")
    _add_column(conn, "align_pairs", "txn_id", "TEXT")
    _add_column(conn, "align_pairs", "actor", "TEXT")
    _add_column(conn, "align_pairs", "route", "TEXT")
    _add_column(conn, "reclaim_batches", "tier_g", "REAL")
    _add_column(conn, "reclaim_batches", "gap_g", "REAL")
    _add_column(conn, "reclaim_batches", "hold_bin_id", "INTEGER")
    _add_column(conn, "spray_booths", "gun_weight_g", "REAL DEFAULT 0")
    conn.commit()


@contextmanager
def _immediate_txn(conn: sqlite3.Connection) -> Iterator[None]:
    """优先 BEGIN IMMEDIATE 拿写锁；调用方已开事务时退化为 SAVEPOINT。"""
    if conn.in_transaction:
        conn.execute("SAVEPOINT tg_f14_txn")
        try:
            yield
            conn.execute("RELEASE SAVEPOINT tg_f14_txn")
        except Exception:
            conn.execute("ROLLBACK TO SAVEPOINT tg_f14_txn")
            conn.execute("RELEASE SAVEPOINT tg_f14_txn")
            raise
    else:
        conn.execute("BEGIN IMMEDIATE")
        try:
            yield
            conn.commit()
        except Exception:
            conn.rollback()
            raise


def evaluate_numbers(
    wet_g: float | None,
    reclaim_g: float | None,
    tier_g: float = TIER_G,
    tol: float = TIER_TOL_G,
) -> dict[str, Any]:
    """同笔克重勾稽（甲/乙共用的唯一定义，口径不随写法混用）。

    对齐要求：两侧克重都是正数且湿重不超上限；湿重减回收为正（净施釉量）；
    回收腿必须对得上桶号登记的九十五档（容差 tol）。对不上则灯灭。
    """
    reasons: list[str] = []
    if wet_g is None or reclaim_g is None:
        return {
            "ok": False, "numbers_ok": False, "tier_ok": False,
            "wet_minus_reclaim": None,
            "reasons": ["缺少湿重或回收克重，无法同笔勾稽（禁止口算差额顶替）"],
        }
    try:
        w = float(wet_g)
        r = float(reclaim_g)
        tier = float(tier_g)
    except (TypeError, ValueError):
        return {
            "ok": False, "numbers_ok": False, "tier_ok": False,
            "wet_minus_reclaim": None, "reasons": ["克重读数不是数值"],
        }

    numbers_ok = True
    if not (w > 0):
        numbers_ok = False
        reasons.append(f"湿釉克重 {w:g}g 须大于零")
    if r < 0:
        numbers_ok = False
        reasons.append(f"回收克重 {r:g}g 不能为负")
    if w > WET_G_MAX:
        numbers_ok = False
        reasons.append(f"湿釉克重 {w:g}g 超上限 {WET_G_MAX:g}g")
    net = w - r
    if net <= 0:
        numbers_ok = False
        reasons.append(f"湿重减回收={net:g}g 非正，两数不能构成同笔勾稽")

    tier_ok = abs(r - tier) <= tol
    if not tier_ok:
        reasons.append(
            f"湿重 {w:g}g 减回收 {r:g}g 的同笔勾稽中，回收腿 {r:g}g "
            f"对不上九十五这一档 {tier:g}g（容差 {tol:g}g），对齐灯保持灭"
        )

    return {
        "ok": numbers_ok and tier_ok,
        "numbers_ok": numbers_ok,
        "tier_ok": tier_ok,
        "wet_minus_reclaim": net if numbers_ok else net,
        "reasons": reasons,
    }


def _resolve_pair(
    conn: sqlite3.Connection,
    *,
    run_id: int | None = None,
    run_no: str | None = None,
    batch_no: str | None = None,
    pail_no: str | None = None,
) -> tuple[sqlite3.Row | None, sqlite3.Row | None]:
    run: sqlite3.Row | None = None
    rb: sqlite3.Row | None = None

    if run_id is not None:
        run = conn.execute("SELECT * FROM glaze_runs WHERE id=?", (run_id,)).fetchone()
    elif run_no:
        run = conn.execute("SELECT * FROM glaze_runs WHERE run_no=?", (run_no,)).fetchone()

    if batch_no:
        rb = conn.execute("SELECT * FROM reclaim_batches WHERE batch_no=?", (batch_no,)).fetchone()
    elif pail_no:
        rb = conn.execute(
            "SELECT * FROM reclaim_batches WHERE pail_no=? ORDER BY id DESC LIMIT 1", (pail_no,)
        ).fetchone()

    if rb is not None and run is None and rb["run_id"] is not None:
        run = conn.execute("SELECT * FROM glaze_runs WHERE id=?", (rb["run_id"],)).fetchone()
    if run is not None and rb is None:
        rb = conn.execute(
            "SELECT * FROM reclaim_batches WHERE run_id=? ORDER BY id DESC LIMIT 1", (run["id"],)
        ).fetchone()

    if run is None and rb is None:
        raise WetAlignError(
            "找不到 tileglaze-14 对齐笔：需提供 run_id/run_no（淋釉批次）"
            "或 batch_no/pail_no（回收批/桶号）"
        )
    return run, rb


def _pair_key(run: sqlite3.Row | None, rb: sqlite3.Row | None) -> str:
    run_label = run["run_no"] if run is not None else (rb["batch_no"] if rb is not None else "?")
    batch_label = rb["batch_no"] if rb is not None else "NO-RC"
    return f"{run_label}{PAIR_SEP}{batch_label}"


def _gap_view(row: sqlite3.Row, payload: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "promoted": row["promoted"],
        "kind": row["kind"],
        "gap_g": payload.get("gap_g"),
        "side": payload.get("side"),
        "pair_key": payload.get("pair_key"),
        "payload": payload,
    }


def _open_gap_for(
    conn: sqlite3.Connection,
    pair_key: str,
    *,
    run_id: int | None,
    batch_no: str | None,
) -> dict[str, Any] | None:
    rows = conn.execute(
        "SELECT * FROM shadow_bins WHERE kind=? AND promoted=0 ORDER BY id DESC",
        (GAP_KIND,),
    ).fetchall()
    for row in rows:
        try:
            payload = json.loads(row["payload"] or "{}")
        except json.JSONDecodeError:
            payload = {}
        if payload.get("pair_key") == pair_key:
            return _gap_view(row, payload)
        if run_id is not None and payload.get("run_id") == run_id:
            return _gap_view(row, payload)
        if batch_no and payload.get("batch_no") == batch_no:
            return _gap_view(row, payload)
    return None


def evaluate_pair(
    conn: sqlite3.Connection,
    *,
    run_id: int | None = None,
    run_no: str | None = None,
    batch_no: str | None = None,
    pail_no: str | None = None,
) -> dict[str, Any]:
    """按库内实况重算某一对的对齐灯（页面/闸口/测试唯一权威口径）。"""
    run, rb = _resolve_pair(
        conn, run_id=run_id, run_no=run_no, batch_no=batch_no, pail_no=pail_no
    )
    pair_key = _pair_key(run, rb)

    wet = run["wet_g"] if run is not None else (rb["wet_g"] if rb is not None else None)
    rec = run["reclaim_g"] if run is not None else (rb["reclaim_g"] if rb is not None else None)
    ledger_wet = rb["wet_g"] if rb is not None else None
    ledger_rec = rb["reclaim_g"] if rb is not None else None
    tier_g = TIER_G
    if rb is not None:
        try:
            col_tier = rb["tier_g"]
        except (IndexError, KeyError):
            col_tier = None
        if col_tier is not None:
            tier_g = float(col_tier)

    reasons: list[str] = []
    cross_ok = True
    if rb is None:
        cross_ok = False
        reasons.append("该淋釉批次没有关联回收批（RC 账缺失），不构成同笔对齐")
    else:
        if wet is None or ledger_wet is None or abs(float(wet) - float(ledger_wet)) > NUM_EPS:
            cross_ok = False
            reasons.append(
                f"淋釉批次湿重 {wet}g 与回收批 {rb['batch_no']} 账上湿重 {ledger_wet}g "
                "不一致：两笔记成了两笔账"
            )
        if rec is None or ledger_rec is None or abs(float(rec) - float(ledger_rec)) > NUM_EPS:
            cross_ok = False
            reasons.append(
                f"淋釉批次回收 {rec}g 与桶 {rb['pail_no']} 回收账 {ledger_rec}g 不一致"
            )

    numbers = evaluate_numbers(wet, rec, tier_g=tier_g)
    reasons.extend(numbers["reasons"])

    open_gap = _open_gap_for(
        conn, pair_key,
        run_id=run["id"] if run is not None else None,
        batch_no=rb["batch_no"] if rb is not None else None,
    )
    if open_gap is not None:
        gap_g = open_gap.get("gap_g")
        reasons.append(
            f"差额 {gap_g:g}g 仍在影子扣留匣 #{open_gap['id']} 未补平原子升正，对齐标记保持未齐"
            if isinstance(gap_g, (int, float))
            else f"影子扣留匣 #{open_gap['id']} 差额未补平，对齐标记保持未齐"
        )

    has_object = run is not None or rb is not None
    aligned = bool(has_object and rb is not None and cross_ok and numbers["ok"] and open_gap is None)
    if not has_object:
        lamp = "gray"
    elif aligned:
        lamp = "green"
    elif rb is None:
        lamp = "gray"
    else:
        lamp = "red"

    return {
        "found": has_object,
        "cut": CUT_ID,
        "pair_key": pair_key,
        "run_id": run["id"] if run is not None else (rb["run_id"] if rb is not None else None),
        "run_no": run["run_no"] if run is not None else None,
        "car_no": run["car_no"] if run is not None else None,
        "batch_id": rb["id"] if rb is not None else None,
        "batch_no": rb["batch_no"] if rb is not None else None,
        "pail_no": rb["pail_no"] if rb is not None else None,
        "line_code": rb["line_code"] if rb is not None else None,
        "tier_g": tier_g,
        "wet_g": wet,
        "reclaim_g": rec,
        "ledger_wet_g": ledger_wet,
        "ledger_reclaim_g": ledger_rec,
        "wet_minus_reclaim": numbers["wet_minus_reclaim"],
        "cross_ledger_ok": cross_ok,
        "tier_ok": numbers["tier_ok"],
        "numbers_ok": numbers["numbers_ok"],
        "aligned": aligned,
        "lamp": lamp,
        "reasons": reasons,
        "open_gap": open_gap,
    }


def list_pair_statuses(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """五页/脚本核对用：所有回收批对齐态 + 无回收批的淋釉批次（灰灯）。"""
    out: list[dict[str, Any]] = []
    linked_run_ids: set[int] = set()
    for rb in conn.execute("SELECT * FROM reclaim_batches ORDER BY id").fetchall():
        linked_run_ids.add(rb["run_id"])
        try:
            out.append(evaluate_pair(conn, batch_no=rb["batch_no"]))
        except WetAlignError:
            continue
    for run in conn.execute("SELECT * FROM glaze_runs ORDER BY id").fetchall():
        if run["id"] not in linked_run_ids:
            try:
                out.append(evaluate_pair(conn, run_id=run["id"]))
            except WetAlignError:
                continue
    return out


def list_gaps(conn: sqlite3.Connection, *, open_only: bool = False) -> list[dict[str, Any]]:
    sql = "SELECT * FROM shadow_bins WHERE kind=?"
    params: list[Any] = [GAP_KIND]
    if open_only:
        sql += " AND promoted=0"
    sql += " ORDER BY id DESC"
    out = []
    for row in conn.execute(sql, params).fetchall():
        item = dict(row)
        try:
            item["payload_obj"] = json.loads(row["payload"] or "{}")
        except json.JSONDecodeError:
            item["payload_obj"] = {}
        out.append(item)
    return out


def _write_lane_mark(conn: sqlite3.Connection, pair_key: str, actor: str, route: str) -> None:
    mutex_lane.insert_mark(
        conn,
        f"{mutex_lane.WET_ALIGN_LANE_PREFIX}{pair_key}",
        f"{actor or 'anon'}:{route or 'wet_align'}",
        loser="same_entry",
    )


def commit_jia_pair(
    conn: sqlite3.Connection,
    *,
    run_id: int | None = None,
    run_no: str | None = None,
    batch_no: str | None = None,
    pail_no: str | None = None,
    wet_g: float | None = None,
    reclaim_g: float | None = None,
    actor: str = "",
    route: str = "jia",
) -> dict[str, Any]:
    """甲写法：两侧克重同事务同笔提交。任何不齐 → 整笔失败，正式两侧不增。"""
    gate = evaluate_numbers(wet_g, reclaim_g)
    if not gate["ok"]:
        raise WetAlignError("甲写法同笔对齐整笔失败：" + "；".join(gate["reasons"]))
    wet = float(wet_g)  # type: ignore[arg-type]
    rec = float(reclaim_g)  # type: ignore[arg-type]

    run, rb = _resolve_pair(
        conn, run_id=run_id, run_no=run_no, batch_no=batch_no, pail_no=pail_no
    )
    pair_key = _pair_key(run, rb)
    txn_id = _txn_id()

    with mutex_lane.pair_lane(pair_key, actor=actor, route=route):
        with _immediate_txn(conn):
            now = _now()
            conn.execute(
                "UPDATE glaze_runs SET wet_g=?, reclaim_g=?, updated_at=? WHERE id=?",
                (wet, rec, now, run["id"]),
            )
            if rb is not None:
                conn.execute(
                    "UPDATE reclaim_batches SET wet_g=?, reclaim_g=?, aligned=1, tier_g=? WHERE id=?",
                    (wet, rec, TIER_G, rb["id"]),
                )

            cur_pair = conn.execute(
                """INSERT INTO align_pairs
                   (run_id, wet_g, reclaim_g, aligned, written_at, mode, status,
                    gap_g, txn_id, actor, route)
                   VALUES (?,?,?,1,?,?,?,?,?,?,?)""",
                (run["id"], wet, rec, now, "jia", "committed", 0.0, txn_id, actor, route),
            )
            pair_id = int(cur_pair.lastrowid)

            detail = json.dumps(
                {"wet_minus_reclaim": gate["wet_minus_reclaim"], "pair_id": pair_id},
                ensure_ascii=False,
            )
            cur_j = conn.execute(
                """INSERT INTO align_journal
                   (txn_id, pair_key, run_id, batch_id, run_no, batch_no, pail_no, line_code,
                    mode, route, actor, wet_g, reclaim_g, tier_g, gap_g, status,
                    shadow_bin_id, detail, created_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    txn_id, pair_key, run["id"], rb["id"] if rb is not None else None,
                    run["run_no"] if run is not None else None,
                    rb["batch_no"] if rb is not None else None,
                    rb["pail_no"] if rb is not None else None,
                    rb["line_code"] if rb is not None else None,
                    "jia", route, actor, wet, rec, TIER_G, 0.0, "committed",
                    None, detail, now,
                ),
            )
            journal_id = int(cur_j.lastrowid)

            conn.execute(
                "INSERT INTO run_events(run_id, event_type, detail, created_at) VALUES (?,?,?,?)",
                (
                    run["id"], "wet_align_jia",
                    f"甲同笔对齐 {pair_key}：湿重 {wet:g}g 与回收 {rec:g}g 同一事务落账 "
                    f"txn={txn_id} actor={actor or 'unknown'}",
                    now,
                ),
            )
            _write_lane_mark(conn, pair_key, actor, route)

    status = evaluate_pair(conn, run_id=run["id"])
    return {
        "ok": True, "mode": "jia", "txn_id": txn_id,
        "journal_id": journal_id, "pair_id": pair_id, "pair": status,
    }


def hold_yi_gap(
    conn: sqlite3.Connection,
    *,
    side: str,
    value: float,
    run_id: int | None = None,
    run_no: str | None = None,
    batch_no: str | None = None,
    pail_no: str | None = None,
    actor: str = "",
    route: str = "yi_hold",
) -> dict[str, Any]:
    """乙写法：单边/对不齐的改写只把差额放进影子扣留匣；正式两栏保持旧值。"""
    if side not in ("wet", "reclaim"):
        raise WetAlignError("乙扣留只接受 side='wet'（湿重路）或 side='reclaim'（回收路）")
    try:
        val = float(value)
    except (TypeError, ValueError):
        raise WetAlignError("扣留克重不是数值") from None
    if not (val > 0):
        raise WetAlignError("扣留的克重须大于零")

    run, rb = _resolve_pair(
        conn, run_id=run_id, run_no=run_no, batch_no=batch_no, pail_no=pail_no
    )
    pair_key = _pair_key(run, rb)

    formal_wet = (
        float(run["wet_g"]) if run is not None and run["wet_g"] is not None
        else (float(rb["wet_g"]) if rb is not None and rb["wet_g"] is not None else None)
    )
    formal_rec = (
        float(run["reclaim_g"]) if run is not None and run["reclaim_g"] is not None
        else (float(rb["reclaim_g"]) if rb is not None and rb["reclaim_g"] is not None else None)
    )
    if formal_wet is None or formal_rec is None:
        raise WetAlignError("正式两侧基线克重缺失，无法计算扣留差额")

    if side == "wet":
        proposed_wet, proposed_rec = val, formal_rec
        gap_g = val - formal_wet
        side_zh = "湿重"
    else:
        proposed_wet, proposed_rec = formal_wet, val
        gap_g = val - formal_rec
        side_zh = "回收"

    gate = evaluate_numbers(proposed_wet, proposed_rec)
    reasons = list(gate["reasons"])
    reasons.append(
        f"{side_zh}单边改写（{val:g}g）未与另一侧在同一笔提交，差额 {gap_g:+.2f}g "
        "只进影子扣留匣；正式两栏升正前保持旧值、对齐灯保持灭"
    )

    payload: dict[str, Any] = {
        "cut": CUT_ID,
        "cut_name": CUT_NAME,
        "mode": "yi",
        "status": "held",
        "pair_key": pair_key,
        "run_id": run["id"] if run is not None else None,
        "run_no": run["run_no"] if run is not None else None,
        "batch_id": rb["id"] if rb is not None else None,
        "batch_no": rb["batch_no"] if rb is not None else None,
        "pail_no": rb["pail_no"] if rb is not None else None,
        "line_code": rb["line_code"] if rb is not None else None,
        "side": side,
        "submitted_value": val,
        "formal": {"wet_g": formal_wet, "reclaim_g": formal_rec},
        "proposed": {"wet_g": proposed_wet, "reclaim_g": proposed_rec},
        "gap_g": gap_g,
        "tier_g": TIER_G,
        "reasons": reasons,
        "actor": actor,
        "route": route,
        "at": _now(),
    }

    with mutex_lane.pair_lane(pair_key, actor=actor, route=route):
        with _immediate_txn(conn):
            now = _now()
            txn_id = _txn_id()
            cur_bin = conn.execute(
                "INSERT INTO shadow_bins(kind, payload, promoted) VALUES (?, ?, 0)",
                (GAP_KIND, json.dumps(payload, ensure_ascii=False)),
            )
            gap_id = int(cur_bin.lastrowid)

            conn.execute(
                """INSERT INTO align_pairs
                   (run_id, wet_g, reclaim_g, aligned, written_at, mode, status,
                    gap_g, txn_id, actor, route)
                   VALUES (?,?,?,0,?, 'yi','held', ?,?,?,?)""",
                (run["id"], proposed_wet, proposed_rec, now, gap_g, txn_id, actor, route),
            )
            conn.execute(
                """INSERT INTO align_journal
                   (txn_id, pair_key, run_id, batch_id, run_no, batch_no, pail_no, line_code,
                    mode, route, actor, wet_g, reclaim_g, tier_g, gap_g, status,
                    shadow_bin_id, detail, created_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    txn_id, pair_key, run["id"], rb["id"] if rb is not None else None,
                    run["run_no"] if run is not None else None,
                    rb["batch_no"] if rb is not None else None,
                    rb["pail_no"] if rb is not None else None,
                    rb["line_code"] if rb is not None else None,
                    "yi", route, actor, proposed_wet, proposed_rec, TIER_G, gap_g,
                    "held", gap_id,
                    json.dumps({"side": side, "submitted_value": val}, ensure_ascii=False),
                    now,
                ),
            )
            if rb is not None:
                conn.execute("UPDATE reclaim_batches SET hold_bin_id=? WHERE id=?", (gap_id, rb["id"]))
            conn.execute(
                "INSERT INTO run_events(run_id, event_type, detail, created_at) VALUES (?,?,?,?)",
                (
                    run["id"], "wet_align_yi_hold",
                    f"乙差额扣留 {pair_key}：{side_zh}单边 {val:g}g，差额 {gap_g:+.2f}g "
                    f"入匣 #{gap_id}，正式栏保持旧值 actor={actor or 'unknown'}",
                    now,
                ),
            )
            _write_lane_mark(conn, pair_key, actor, route)

    status = evaluate_pair(conn, run_id=run["id"])
    return {"ok": True, "mode": "yi", "held": True, "gap_id": gap_id, "gap_g": gap_g, "pair": status}


def reconcile_yi(
    conn: sqlite3.Connection,
    *,
    gap_id: int | None = None,
    run_id: int | None = None,
    run_no: str | None = None,
    batch_no: str | None = None,
    pail_no: str | None = None,
    wet_g: float | None = None,
    reclaim_g: float | None = None,
    actor: str = "",
    route: str = "yi_promote",
) -> dict[str, Any]:
    """乙补平：把扣留差额补成完整同笔 pair，勾稽通过后事务内原子升正、销匣。"""
    bin_row: sqlite3.Row | None = None
    payload: dict[str, Any] = {}
    if gap_id is not None:
        bin_row = conn.execute(
            "SELECT * FROM shadow_bins WHERE id=? AND kind=?", (gap_id, GAP_KIND)
        ).fetchone()
        if bin_row is None:
            raise WetAlignError(f"影子扣留差额匣 #{gap_id} 不存在")
        if bin_row["promoted"]:
            raise WetAlignError(f"差额匣 #{gap_id} 已补平升正，不能重复升正")
        try:
            payload = json.loads(bin_row["payload"] or "{}")
        except json.JSONDecodeError:
            payload = {}
    else:
        # 未指定匣号：取该笔最新一个未升正差额
        ref_run, ref_rb = _resolve_pair(
            conn, run_id=run_id, run_no=run_no, batch_no=batch_no, pail_no=pail_no
        )
        key = _pair_key(ref_run, ref_rb)
        open_gap = _open_gap_for(
            conn, key,
            run_id=ref_run["id"] if ref_run is not None else None,
            batch_no=ref_rb["batch_no"] if ref_rb is not None else None,
        )
        if open_gap is None:
            raise WetAlignError("没有待补平的影子扣留差额")
        gap_id = int(open_gap["id"])
        bin_row = conn.execute("SELECT * FROM shadow_bins WHERE id=?", (gap_id,)).fetchone()
        payload = open_gap["payload"]

    run, rb = _resolve_pair(
        conn,
        run_id=run_id if run_id is not None else payload.get("run_id"),
        run_no=run_no or payload.get("run_no"),
        batch_no=batch_no or payload.get("batch_no"),
        pail_no=pail_no or payload.get("pail_no"),
    )
    pair_key = _pair_key(run, rb)

    if wet_g is not None:
        final_wet = float(wet_g)
    else:
        final_wet = float(payload["proposed"]["wet_g"])
    if reclaim_g is not None:
        final_rec = float(reclaim_g)
    else:
        final_rec = float(payload["proposed"]["reclaim_g"])

    gate = evaluate_numbers(final_wet, final_rec)
    if not gate["ok"]:
        raise WetAlignError(
            "乙补平升正被拒：" + "；".join(gate["reasons"])
            + f"；差额匣 #{gap_id} 保持扣留，正式两栏仍为旧值"
        )

    with mutex_lane.pair_lane(pair_key, actor=actor, route=route):
        with _immediate_txn(conn):
            # 车道内复核匣状态，防并发重复升正
            fresh = conn.execute(
                "SELECT promoted FROM shadow_bins WHERE id=? AND kind=?", (gap_id, GAP_KIND)
            ).fetchone()
            if fresh is None:
                raise WetAlignError(f"差额匣 #{gap_id} 不存在")
            if fresh["promoted"]:
                raise WetAlignError(f"差额匣 #{gap_id} 已被另一笔补平升正")

            now = _now()
            txn_id = _txn_id()
            conn.execute(
                "UPDATE glaze_runs SET wet_g=?, reclaim_g=?, updated_at=? WHERE id=?",
                (final_wet, final_rec, now, run["id"]),
            )
            if rb is not None:
                conn.execute(
                    "UPDATE reclaim_batches SET wet_g=?, reclaim_g=?, aligned=1, tier_g=? WHERE id=?",
                    (final_wet, final_rec, TIER_G, rb["id"]),
                )
            conn.execute(
                """INSERT INTO align_pairs
                   (run_id, wet_g, reclaim_g, aligned, written_at, mode, status,
                    gap_g, txn_id, actor, route)
                   VALUES (?,?,?,1,?, 'yi','promoted', ?,?,?,?)""",
                (run["id"], final_wet, final_rec, now,
                 float(payload.get("gap_g") or 0.0), txn_id, actor, route),
            )
            conn.execute(
                """INSERT INTO align_journal
                   (txn_id, pair_key, run_id, batch_id, run_no, batch_no, pail_no, line_code,
                    mode, route, actor, wet_g, reclaim_g, tier_g, gap_g, status,
                    shadow_bin_id, detail, created_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    txn_id, pair_key, run["id"], rb["id"] if rb is not None else None,
                    run["run_no"] if run is not None else None,
                    rb["batch_no"] if rb is not None else None,
                    rb["pail_no"] if rb is not None else None,
                    rb["line_code"] if rb is not None else None,
                    "yi", route, actor, final_wet, final_rec, TIER_G,
                    float(payload.get("gap_g") or 0.0), "promoted", gap_id,
                    json.dumps({"promoted_pair": [final_wet, final_rec]}, ensure_ascii=False),
                    now,
                ),
            )
            conn.execute(
                "UPDATE shadow_bins SET promoted=1 WHERE id=?", (gap_id,)
            )
            if rb is not None:
                conn.execute("UPDATE reclaim_batches SET hold_bin_id=NULL WHERE id=?", (rb["id"],))
            conn.execute(
                "INSERT INTO run_events(run_id, event_type, detail, created_at) VALUES (?,?,?,?)",
                (
                    run["id"], "wet_align_yi_promote",
                    f"乙差额补平原子升正 {pair_key}：匣 #{gap_id} 差额补平，"
                    f"湿重 {final_wet:g}g / 回收 {final_rec:g}g 同笔落账 txn={txn_id} actor={actor or 'unknown'}",
                    now,
                ),
            )
            _write_lane_mark(conn, pair_key, actor, route)

    status = evaluate_pair(conn, run_id=run["id"])
    return {
        "ok": True, "mode": "yi_promote", "promoted": True,
        "gap_id": gap_id, "txn_id": txn_id, "pair": status,
    }
