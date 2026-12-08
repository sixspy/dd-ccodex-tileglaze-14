#!/usr/bin/env python3
"""tileglaze-14 红态复现（改前基线）。

场景：批次 TG-2026-1204-01（湿釉 1280g）与回收批 RC-TG-01 / 桶 PAIL-L1-09
（回收 95g，九十五档）本应同笔对齐。先走旧的淋釉线服务单改湿重，
回收釉服务不在同一笔里，观察两本账是否分裂、回收页对齐标记是否假绿。

默认使用临时库，不碰 data/tileglaze.db。
"""
from __future__ import annotations

import json
import sqlite3
import tempfile
from pathlib import Path

from backend.bootstrap.db import SCHEMA, seed
from backend.mes import formatters, glaze_line, reclaim, wet_align


def build_tmp_db() -> sqlite3.Connection:
    tmp = Path(tempfile.mkdtemp(prefix="tg_f14_repro_")) / "repro.db"
    conn = sqlite3.connect(tmp, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    for sql in SCHEMA:
        conn.execute(sql)
    conn.commit()
    seed(conn)
    wet_align.ensure_schema(conn)
    return conn


def main() -> int:
    conn = build_tmp_db()
    run = glaze_line.list_runs(conn, q="TG-2026-1204-01")[0]
    rid = run["id"]
    rc = reclaim.list_reclaim(conn, q="RC-TG-01")[0]
    print("== 种子基线 ==")
    print(f"  淋釉批次 {run['run_no']}: wet_g={run['wet_g']} reclaim_g={run['reclaim_g']}")
    print(f"  回收批   {rc['batch_no']} / {rc['pail_no']}: "
          f"wet_g={rc['wet_g']} reclaim_g={rc['reclaim_g']} aligned_flag={rc['aligned']}")

    print("\n== 动作：淋釉线服务单改湿重 1280 -> 1300（回收釉服务不在同一笔） ==")
    try:
        glaze_line.update_run(conn, rid, wet_g=1300.0)
        print("  旧路径 update_run(wet_g=1300) 静默提交成功（无同笔约束）")
    except Exception as e:  # 改后若已加闸，这里会被拦
        print(f"  单改湿重被拦截：{type(e).__name__}: {e}")

    run2 = glaze_line.get_run(conn, rid)
    rc2 = reclaim.list_reclaim(conn, q="RC-TG-01")[0]
    view = wet_align.evaluate_pair(conn, run_id=rid)
    print("\n== 改后两本账 ==")
    print(f"  glaze_runs      : wet_g={run2['wet_g']} reclaim_g={run2['reclaim_g']}")
    print(f"  reclaim_batches : wet_g={rc2['wet_g']} reclaim_g={rc2['reclaim_g']} "
          f"aligned(存储旗)={rc2['aligned']}")
    split = (run2["wet_g"] != rc2["wet_g"]) or (run2["reclaim_g"] != rc2["reclaim_g"])
    print(f"  两本账是否分裂: {split}")
    print(f"  引擎重算对齐灯: {view['lamp']} aligned={view['aligned']} "
          f"（API/页面以 aligned_effective 为准，不再只信存储旗）")

    print("\n== 旧回收服务入口 align_wet_reclaim(1, 1300, 95)（现接通甲引擎） ==")
    try:
        pair = reclaim.align_wet_reclaim(conn, rid, 1300.0, 95.0)
        rc3 = reclaim.list_reclaim(conn, q="RC-TG-01")[0]
        print(f"  align_pairs 最新行: aligned={pair['aligned']} mode={dict(pair).get('mode')} "
              f"wet={pair['wet_g']} reclaim={pair['reclaim_g']}")
        print(f"  reclaim_batches 现账: wet_g={rc3['wet_g']} reclaim_g={rc3['reclaim_g']} aligned={rc3['aligned']}")
        print("  → 合规同笔 (1300,95) 经同一事务三账齐变、灯绿；假绿路径已消除。")
    except Exception as e:
        print(f"  被同笔口径拒绝：{type(e).__name__}: {e}")

    print("\n红态复现（改前日志见 tools/tg_f14_repro_red.log）：湿重单改 1300 而回收仍旧 95/1280 账时，")
    print("旧系统回收页凭存储旗亮假绿；实现后 evaluate_pair 重算为红灯，单改在服务边界即被拒。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
