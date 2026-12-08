#!/usr/bin/env python3
"""tileglaze-14 并发双请求脚本：一路改湿重（淋釉线服务），一路改回收（回收釉服务）。

用法：
    # 先起服务（本机 13811）：
    #   python3 -m uvicorn app:app --host 127.0.0.1 --port 13811
    # 然后：
    python3 tools/race_tg_f14_wet_reclaim.py
    python3 tools/race_tg_f14_wet_reclaim.py --base-url http://127.0.0.1:14024

口径（甲写法，同笔对齐）：两路请求都必须携带同一笔的湿重与回收克重，
由互斥车道按 pair_key 串行、在同一数据库事务里一起落库；
单改一边会被 400 拒绝。脚本结束时核对：两请求均 200、车道留痕 ≥2、
TG-2026-1204-01 / RC-TG-01 / PAIL-L1-09 三账数字一致且对齐灯绿。

退出码：0 全部断言通过；2 连不上服务；1 业务断言失败。
"""
from __future__ import annotations

import argparse
import concurrent.futures
import json
import sys
import time

import httpx

RUN_NO = "TG-2026-1204-01"
BATCH_NO = "RC-TG-01"
PAIL_NO = "PAIL-L1-09"
DEFAULT_WET = 1300.0   # 湿重修正：1280 -> 1300
DEFAULT_RECLAIM = 95.0  # 回收匣九十五档（PAIL-L1-09）


def _login(base: str, username: str, password: str) -> str:
    r = httpx.post(
        f"{base}/api/login",
        json={"username": username, "password": password},
        timeout=15,
    )
    r.raise_for_status()
    return r.json()["token"]


def _post(base: str, path: str, token: str, payload: dict) -> tuple[int, dict, float]:
    started = time.monotonic()
    r = httpx.post(
        f"{base}{path}",
        json=payload,
        headers={"X-Token": token, "Content-Type": "application/json"},
        timeout=30,
    )
    elapsed = time.monotonic() - started
    try:
        body = r.json()
    except json.JSONDecodeError:
        body = {"raw": r.text}
    return r.status_code, body, elapsed


def _find_pair(pairs: list[dict], run_no: str, batch_no: str) -> dict | None:
    for p in pairs:
        if p.get("run_no") == run_no and p.get("batch_no") == batch_no:
            return p
    for p in pairs:
        if run_no in json.dumps(p, ensure_ascii=False) or batch_no in json.dumps(p, ensure_ascii=False):
            return p
    return None


def main() -> int:
    parser = argparse.ArgumentParser(description="tileglaze-14 湿重/回收并发同笔对齐双请求")
    parser.add_argument("--base-url", default="http://127.0.0.1:13811",
                        help="MES 服务地址（默认 http://127.0.0.1:13811）")
    parser.add_argument("--wet", type=float, default=DEFAULT_WET, help="本笔湿重 g")
    parser.add_argument("--reclaim", type=float, default=DEFAULT_RECLAIM, help="本笔回收克重 g（九十五档）")
    parser.add_argument("--wet-user", default="glaze01", help="淋釉线席位")
    parser.add_argument("--wet-password", default="glaze01")
    parser.add_argument("--scale-user", default="scale01", help="司磅席")
    parser.add_argument("--scale-password", default="scale01")
    args = parser.parse_args()
    base = args.base_url.rstrip("/")

    print(f"== tileglaze-14 并发双请求 @ {base} ==")
    print(f"   目标笔：{RUN_NO} / {BATCH_NO} / {PAIL_NO}，湿重={args.wet}g 回收={args.reclaim}g")

    try:
        token_wet = _login(base, args.wet_user, args.wet_password)
        token_scale = _login(base, args.scale_user, args.scale_password)
    except (httpx.ConnectError, httpx.HTTPError) as e:
        print(f"[无法连接服务] {e}", file=sys.stderr)
        print("请先启动：python3 -m uvicorn app:app --host 127.0.0.1 --port 13811", file=sys.stderr)
        return 2

    # —— 并发双请求：一路湿重（淋釉线服务），一路回收（回收釉服务）——
    wet_payload = {
        "wet_g": args.wet, "reclaim_g": args.reclaim,
        "route": "glaze_line_wet", "actor": args.wet_user,
    }
    reclaim_payload = {
        "wet_g": args.wet, "reclaim_g": args.reclaim,
        "route": "reclaim_service", "actor": args.scale_user,
    }

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        fut_wet = pool.submit(_post, base, f"/api/mes/glaze-line/runs/1/wet-align",
                              token_wet, wet_payload)
        fut_rec = pool.submit(_post, base, f"/api/mes/reclaim/batches/{BATCH_NO}/align",
                               token_scale, reclaim_payload)
        status_w, body_w, ms_w = fut_wet.result()
        status_r, body_r, ms_r = fut_rec.result()

    print("\n-- 路 A · 淋釉线服务改湿重（同笔带回收）--")
    print(f"   HTTP {status_w} ({ms_w*1000:.0f}ms)  ok={body_w.get('ok')}  "
          f"mode={body_w.get('mode')}  txn={body_w.get('txn_id')}")
    if status_w != 200:
        print(f"   响应：{json.dumps(body_w, ensure_ascii=False)[:400]}")
    print("-- 路 B · 回收釉服务改回收（同笔带湿重）--")
    print(f"   HTTP {status_r} ({ms_r*1000:.0f}ms)  ok={body_r.get('ok')}  "
          f"mode={body_r.get('mode')}  txn={body_r.get('txn_id')}")
    if status_r != 200:
        print(f"   响应：{json.dumps(body_r, ensure_ascii=False)[:400]}")

    failures: list[str] = []
    if status_w != 200 or not body_w.get("ok"):
        failures.append(f"湿重路未落成：HTTP {status_w}")
    if status_r != 200 or not body_r.get("ok"):
        failures.append(f"回收路未落成：HTTP {status_r}")

    # —— 核对最终对齐态（服务端重算，不信存储旗）——
    try:
        pairs = httpx.get(f"{base}/api/mes/wet-align/pairs",
                          headers={"X-Token": token_scale}, timeout=15).json()["items"]
        mutex = httpx.get(f"{base}/api/mes/mutex",
                          headers={"X-Token": token_scale}, timeout=15).json()["items"]
        reclaim_items = httpx.get(f"{base}/api/mes/reclaim",
                                  headers={"X-Token": token_scale}, timeout=15).json()["items"]
    except httpx.HTTPError as e:
        print(f"[核对失败] {e}", file=sys.stderr)
        return 1

    pair = _find_pair(pairs, RUN_NO, BATCH_NO)
    rc = next((x for x in reclaim_items if x.get("batch_no") == BATCH_NO), None)
    lane_marks = [m for m in mutex if (m.get("lock_name") or "").startswith(f"wet_align:{RUN_NO}|")]

    print("\n-- 同笔对齐核对 --")
    if pair:
        print(f"   灯={pair.get('lamp')} aligned={pair.get('aligned')} "
              f"run(wet={pair.get('wet_g')}, reclaim={pair.get('reclaim_g')}) "
              f"ledger(wet={pair.get('ledger_wet_g')}, reclaim={pair.get('ledger_reclaim_g')}) "
              f"湿-收={pair.get('wet_minus_reclaim')} 档={pair.get('tier_g')}")
        if pair.get("reasons"):
            print(f"   判定理由：{'; '.join(pair['reasons'])}")
        if not pair.get("aligned") or pair.get("lamp") != "green":
            failures.append("最终对齐灯不是绿色（存在假绿或未补平）")
        if (pair.get("wet_g"), pair.get("reclaim_g")) != (args.wet, args.reclaim):
            failures.append("批次侧数字与本次同笔目标不一致")
        if (pair.get("ledger_wet_g"), pair.get("ledger_reclaim_g")) != (args.wet, args.reclaim):
            failures.append("回收批账（PAIL-L1-09）数字未与批次湿重同笔对齐")
    else:
        failures.append("未找到 TG-2026-1204-01/RC-TG-01 对齐状态")

    if rc:
        print(f"   回收页标记：{rc.get('aligned_label')}（effective={rc.get('aligned_effective')}） "
              f"桶 {rc.get('pail_no')} 栏(wet={rc.get('wet_g')}, reclaim={rc.get('reclaim_g')})")
        if rc.get("aligned_effective") is not True:
            failures.append("回收釉页对齐标记不是已对齐")

    print(f"   互斥车道留痕 {len(lane_marks)} 条："
          + ", ".join(f"{m.get('lock_name')}[{m.get('winner')}]" for m in lane_marks[:4]))
    if len(lane_marks) < 2:
        failures.append("互斥车道留痕少于 2 条，无法证明两笔都经过车道")

    # —— 闸门自检：司磅席只改一边必须被拒（甲口径）——
    neg = httpx.post(
        f"{base}/api/mes/wet-align/jia",
        json={"run_id": 1, "wet_g": args.wet},  # 故意不带 reclaim_g
        headers={"X-Token": token_scale}, timeout=15,
    )
    print(f"\n-- 闸门自检：司磅席只改湿重一边 → HTTP {neg.status_code}（期望 400）--")
    if neg.status_code != 400:
        failures.append(f"单边改写未被拒绝：HTTP {neg.status_code}")
    else:
        print(f"   已拒绝：{neg.json().get('error', '')}")

    print("\n" + ("=" * 56))
    if failures:
        print("结果：❌ 未通过")
        for f in failures:
            print(f"  - {f}")
        return 1
    print("结果：✅ 两路并发均落成，两边数字同一笔一起变，三账一致、对齐灯绿，单边被拒。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
