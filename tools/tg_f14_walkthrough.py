#!/usr/bin/env python3
"""tileglaze-14 五页清单真机走查（对已启动的 uvicorn 跑 HTTP 核对）。

覆盖题面：回收釉对齐标记先行 → 淋釉批次湿重 → 喷釉位枪重不参与 →
窑车不接收未对齐的车 → 司磅席只改一边被拒；以及乙式差额入匣/补平升正、
假绿三层收口、14 号桩接通、前端五页静态资源可达。

用法：python3 tools/tg_f14_walkthrough.py [--base-url http://127.0.0.1:13811]
退出码：0 全过；1 有失败；2 连不上服务。
"""
from __future__ import annotations

import argparse
import sys

import httpx

BATCH = "RC-TG-01"
RUN = "TG-2026-1204-01"
PAIL = "PAIL-L1-09"

CHECKS: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    CHECKS.append((name, bool(ok), detail))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", default="http://127.0.0.1:13811")
    args = ap.parse_args()
    base = args.base_url.rstrip("/")
    c = httpx.Client(base_url=base, timeout=20)

    try:
        health = c.get("/api/health")
        check("健康检查 /api/health", health.status_code == 200, str(health.status_code))
    except httpx.HTTPError as e:
        print(f"连不上服务：{e}", file=sys.stderr)
        return 2

    def login(u: str, p: str) -> dict:
        r = c.post("/api/login", json={"username": u, "password": p})
        assert r.status_code == 200, r.text
        return {"X-Token": r.json()["token"]}

    h_glaze = login("glaze01", "glaze01")
    h_scale = login("scale01", "scale01")
    h_view = login("view01", "view01")
    login_body = c.post("/api/login", json={"username": "scale01", "password": "scale01"}).json()
    check("司磅席 scale01 登录且角色=weigh", login_body["user"]["role"] == "weigh",
          login_body["user"]["display_name"])

    # —— 前端五页静态资源 ——
    for path in ["/", "/assets/app.js", "/assets/views/LoginView.js",
                 "/assets/views/MesRunsView.js", "/assets/views/CarsView.js",
                 "/assets/views/ReclaimView.js", "/assets/views/BoothsView.js",
                 "/assets/kiln-green.css"]:
        r = c.get(path)
        check(f"静态资源 {path}", r.status_code == 200, str(r.status_code))
    rv = c.get("/assets/views/ReclaimView.js").text
    check("回收釉页包含对齐灯与影子扣留操作", "lamp-dot" in rv and "yi/hold" in rv and "补平" in rv)
    mv = c.get("/assets/views/MesRunsView.js").text
    check("淋釉批次页包含对齐灯与甲式同笔表单", "lamp-dot" in mv and "wet-align/jia" in mv)
    cv = c.get("/assets/views/CarsView.js").text
    check("窑车页包含对齐标记与接收闸按钮", "/receive" in cv and "lamp-dot" in cv)
    bv = c.get("/assets/views/BoothsView.js").text
    check("喷釉位页声明枪重不参与对齐且无克重写口", "不参与 tileglaze-14" in bv and "wet-align" not in bv)

    # —— 五页 API 面：先回收釉对齐标记 ——
    rc_items = c.get("/api/mes/reclaim", headers=h_scale).json()["items"]
    rc = next(x for x in rc_items if x["batch_no"] == BATCH)
    check("回收釉页：PAIL-L1-09 对齐标记为绿且 effective",
          rc["align_lamp"] == "green" and rc["aligned_effective"] is True,
          f"lamp={rc['align_lamp']} label={rc['aligned_label']}")
    check("回收釉页：桶号/批号/九十五档/减法可勾稽",
          rc["pail_no"] == PAIL and rc["tier_g"] == 95.0
          and abs(rc["wet_minus_reclaim"] - (rc["wet_g"] - rc["reclaim_g"])) < 1e-9,
          f"wet={rc['wet_g']} rec={rc['reclaim_g']} 差={rc['wet_minus_reclaim']}")

    runs = c.get("/api/mes/runs", headers=h_glaze).json()["items"]
    run = next(x for x in runs if x["run_no"] == RUN)
    check("淋釉批次页：TG-2026-1204-01 湿重与对齐灯",
          run["align_lamp"] == "green" and run["aligned_effective"] is True
          and run["wet_g"] == rc["wet_g"] and run["reclaim_g"] == rc["reclaim_g"],
          f"wet={run['wet_g']} rec={run['reclaim_g']} lamp={run['align_lamp']}")

    booths = c.get("/api/mes/booths", headers=h_glaze).json()["items"]
    sp02 = next(b for b in booths if b["booth_code"] == "SP-02")
    check("喷釉位页：枪重只读展示且与对齐解耦", sp02.get("gun_weight_g") == 16.5,
          f"SP-02 gun_weight_g={sp02.get('gun_weight_g')}")

    cars = c.get("/api/mes/cars", headers=h_scale).json()["items"]
    k08 = next(x for x in cars if x["car_no"] == "K-08")
    check("窑车页：K-08 显示挂接批次与绿对齐",
          k08["aligned_run_no"] == RUN and k08["align_lamp"] == "green",
          f"lamp={k08['align_lamp']}")

    for path in ["/api/mes/wet-align/pairs", "/api/mes/wet-align/gaps",
                 "/api/mes/shadow", "/api/mes/mutex"]:
        r = c.get(path, headers=h_scale)
        check(f"辅助接口 {path} 200", r.status_code == 200, str(r.status_code))

    stubs = c.get("/api/mes/stubs").json()["items"]
    wa_stub = next(i for i in stubs if i["module"] == "wet_align_stub")
    check("14 号切口 wet_align_stub 已接通（非桩）",
          wa_stub["stub"] is False and wa_stub["implemented"] is True)

    # —— 权限：只读席位与未登录不能写 ——
    r = c.post("/api/mes/wet-align/jia", headers=h_view,
               json={"run_id": 1, "wet_g": 1300, "reclaim_g": 95})
    check("只读席位写同笔 → 401", r.status_code == 401, str(r.status_code))
    r = c.post("/api/mes/wet-align/jia", json={"run_id": 1, "wet_g": 1300, "reclaim_g": 95})
    check("未登录写同笔 → 401", r.status_code == 401, str(r.status_code))

    # —— 司磅席只改一边：各种单改/口算差额/错档全部 400 且数字不动 ——
    before = c.get("/api/mes/reclaim", headers=h_scale).json()["items"]
    rc_before = next(x for x in before if x["batch_no"] == BATCH)
    base_tuple = (rc_before["wet_g"], rc_before["reclaim_g"])

    r = c.post("/api/mes/runs/1/wet-g", headers=h_scale, json={"wet_g": 1301.0})
    check("司磅单改湿重边界 /runs/1/wet-g → 400", r.status_code == 400, r.json().get("error", "")[:60])
    r = c.post("/api/mes/wet-align/jia", headers=h_scale, json={"run_id": 1, "wet_g": 1301.0})
    check("甲口缺回收腿 → 400", r.status_code == 400)
    r = c.post("/api/mes/wet-align/jia", headers=h_scale,
               json={"run_no": RUN, "gap_g": 95.0, "note": "口算差额"})
    check("口算差额 gap_g 顶替同笔记账 → 400", r.status_code == 400)
    r = c.post("/api/mes/wet-align/jia", headers=h_scale,
               json={"run_id": 1, "wet_g": 1300.0, "reclaim_g": 120.0})
    check("湿重/回收对不上九十五档 → 400（整笔失败）", r.status_code == 400)

    after = c.get("/api/mes/reclaim", headers=h_scale).json()["items"]
    rc_after = next(x for x in after if x["batch_no"] == BATCH)
    check("四次拒绝后正式两侧数字保持不变",
          (rc_after["wet_g"], rc_after["reclaim_g"]) == base_tuple,
          f"before={base_tuple} after=({rc_after['wet_g']},{rc_after['reclaim_g']})")

    # —— 乙流程：只改回收 97（偏离 95 档）→ 入匣、灯红、窑车拒收 ——
    r = c.post("/api/mes/wet-align/yi/hold", headers=h_scale,
               json={"batch_no": BATCH, "side": "reclaim", "value": 97.0})
    check("乙：回收单边 97 入影子扣留匣 → 200 held",
          r.status_code == 200 and r.json().get("held") is True, r.text[:120])
    gap_id = r.json()["gap_id"]
    check("乙：扣留后对齐灯红", r.json()["pair"]["lamp"] == "red")

    rc_red = next(x for x in c.get("/api/mes/reclaim", headers=h_scale).json()["items"]
                  if x["batch_no"] == BATCH)
    check("回收釉页对未对齐显示未对齐（无假绿）",
          rc_red["aligned_effective"] is False and rc_red["aligned_label"] == "未对齐"
          and rc_red["open_gap_id"] == gap_id)
    run_red = next(x for x in c.get("/api/mes/runs", headers=h_glaze).json()["items"]
                   if x["run_no"] == RUN)
    check("淋釉批次页同步红灯", run_red["aligned_effective"] is False and run_red["align_lamp"] == "red")

    r = c.post("/api/mes/cars/K-08/receive", headers=h_scale, json={})
    check("窑车闸：红灯时 K-08 接收 → 400", r.status_code == 400, r.json().get("error", "")[:80])
    cars_red = c.get("/api/mes/cars", headers=h_scale).json()["items"]
    k08_red = next(x for x in cars_red if x["car_no"] == "K-08")
    check("窑车页 K-08 对齐标记转红", k08_red["align_lamp"] == "red")

    shadow = c.get("/api/mes/shadow", headers=h_scale).json()["items"]
    gap_bin = next((b for b in shadow if b["kind"] == "wet_align_gap" and b["id"] == gap_id), None)
    check("影子扣留服务可见差额匣且未升正", gap_bin is not None and gap_bin["promoted"] == 0)

    # 直接用匣内拟值补平（拟值回收=97 仍不对档）→ 必须仍被拒
    r = c.post("/api/mes/wet-align/yi/reconcile", headers=h_scale, json={"gap_id": gap_id})
    check("乙：未补平到九十五档的升正 → 400，匣保持扣留", r.status_code == 400)
    gap_still = next(g for g in c.get("/api/mes/wet-align/gaps", headers=h_scale).json()["items"]
                     if g["id"] == gap_id)
    check("差额匣仍 promoted=0", gap_still["promoted"] == 0)

    # 补平为完整且勾稽的同笔 pair（回到本笔目标 tuple）→ 原子升正转绿
    target_wet, target_rec = base_tuple  # 与走查开始时的绿笔一致（race 后为 1300/95）
    r = c.post("/api/mes/wet-align/yi/reconcile", headers=h_scale,
               json={"gap_id": gap_id, "wet_g": target_wet, "reclaim_g": target_rec})
    check("乙：差额补平后原子升正 → 200 绿灯",
          r.status_code == 200 and r.json()["pair"]["lamp"] == "green", r.text[:160])

    rc_green = next(x for x in c.get("/api/mes/reclaim", headers=h_scale).json()["items"]
                    if x["batch_no"] == BATCH)
    check("回收釉页恢复已对齐且数字同笔",
          rc_green["aligned_effective"] is True and rc_green["aligned_label"] == "已对齐"
          and (rc_green["wet_g"], rc_green["reclaim_g"]) == (target_wet, target_rec))
    gap_done = next(g for g in c.get("/api/mes/wet-align/gaps", headers=h_scale).json()["items"]
                    if g["id"] == gap_id)
    check("扣留匣销项 promoted=1", gap_done["promoted"] == 1)

    r = c.post("/api/mes/cars/K-08/receive", headers=h_scale, json={"actor": "walkthrough"})
    check("窑车闸：绿灯后 K-08 接收 → 200", r.status_code == 200 and r.json()["ok"] is True,
          r.text[:120])

    # —— 汇总 ——
    failed = [n for n, ok, _ in CHECKS if not ok]
    print("\n" + "=" * 60)
    print(f"走查项 {len(CHECKS)}，通过 {len(CHECKS) - len(failed)}，失败 {len(failed)}")
    if failed:
        print("失败项：")
        for n in failed:
            print("  -", n)
        return 1
    print("✅ tileglaze-14 五页清单与甲/乙/争用/闸门全部核对通过。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
