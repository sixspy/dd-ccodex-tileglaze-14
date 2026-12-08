"""切口 14 · 淋釉克重与回收釉须同笔对齐（tileglaze-14，已接通）。

正式实现位于 ``backend.mes.wet_align``：
- 甲写法 ``commit_jia_pair``：同一数据库事务同笔提交，不齐整笔失败；
- 乙写法 ``hold_yi_gap`` / ``reconcile_yi``：差额入影子扣留匣，补平后原子升正；
- 对齐灯 ``evaluate_pair`` 按三账实况重算，杜绝回收页假绿；
- 争用由 ``backend.mes.mutex_lane.pair_lane`` 按 pair_key 串行。
"""
from __future__ import annotations

from typing import Any

CUT = "淋釉克重与回收釉须同笔对齐"
CUT_ID = "tileglaze-14"


def status() -> dict[str, Any]:
    return {
        "stub": False,
        "implemented": True,
        "module": "wet_align_stub",
        "cut": CUT,
        "cut_id": CUT_ID,
        "service": "backend.mes.wet_align",
        "modes": ["jia_same_transaction", "yi_shadow_gap_promote"],
        "tier_g": 95.0,
    }


def attempt(payload: dict[str, Any] | None = None, conn: Any | None = None) -> dict[str, Any]:
    """空桩入口保留：按 payload.mode 委托正式主链路。

    payload:
      {"mode": "jia", run_id/batch_no/..., wet_g, reclaim_g, actor?}
      {"mode": "yi_hold", side, value, ...}
      {"mode": "yi_reconcile", gap_id?, wet_g?, reclaim_g?, ...}
    """
    from backend.mes import wet_align

    payload = payload or {}
    mode = payload.get("mode", "jia")
    if conn is None:
        from backend.bootstrap.db import bootstrap

        conn = bootstrap()

    common = {
        "run_id": payload.get("run_id"),
        "run_no": payload.get("run_no"),
        "batch_no": payload.get("batch_no"),
        "pail_no": payload.get("pail_no"),
        "actor": payload.get("actor", "stub"),
    }
    if mode == "yi_hold":
        return wet_align.hold_yi_gap(
            conn, side=payload["side"], value=payload["value"],
            route="wet_align_stub", **common,
        )
    if mode == "yi_reconcile":
        return wet_align.reconcile_yi(
            conn, gap_id=payload.get("gap_id"),
            wet_g=payload.get("wet_g"), reclaim_g=payload.get("reclaim_g"),
            route="wet_align_stub", **common,
        )
    return wet_align.commit_jia_pair(
        conn, wet_g=payload.get("wet_g"), reclaim_g=payload.get("reclaim_g"),
        route="wet_align_stub", **common,
    )


def describe() -> str:
    return (
        "tileglaze-14 已接通：淋釉克重与回收釉须同笔对齐。"
        "甲口径同事务整笔成败；乙口径差额入影子扣留匣、补平后原子升正；"
        "对齐灯由 wet_align.evaluate_pair 按库内实况重算。"
    )
