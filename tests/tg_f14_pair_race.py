"""tileglaze-14 · 争用失败测：一路改湿重（淋釉线服务），一路改回收（回收釉服务）。

要求：互斥车道（mutex_lane 按 pair_key 串行）让两笔同笔交易都落成——
两个并发 HTTP 请求都成功（不得 database is locked / 500），
车道留痕不少于两条，最终 glaze_runs / reclaim_batches / align_journal
三账一致且对齐灯为绿；任何一路都不得把未对齐写成假绿。

另含：
- 进程内多线程直接压 wet_align 引擎（6 笔并发同笔记账）全部落成且不分裂；
- tools/race_tg_f14_wet_reclaim.py 脚本存在、--help 可用；
- 用线程内 uvicorn + 子进程跑真实 HTTP 双请求脚本，验证脚本端到端退出码为 0。

红阶段：后端 wet_align 与新路由尚不存在，本文件应整体跑红。
"""
from __future__ import annotations

import os
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "race_tg_f14_wet_reclaim.py"
if not SCRIPT.exists():  # 兼容早期放在 tools/ 下的位置（现为透传 shim）
    SCRIPT = ROOT / "tools" / "race_tg_f14_wet_reclaim.py"

RUN_NO = "TG-2026-1204-01"
BATCH_NO = "RC-TG-01"
WET_TARGET, REC_TARGET = 1300.0, 95.0


def _wa():
    from backend.mes import wet_align

    return wet_align


def _wait_port(port: int, timeout: float = 15.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.5):
                return
        except OSError:
            time.sleep(0.05)
    raise RuntimeError(f"uvicorn 端口 {port} 未就绪")


def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def test_race_01_two_routes_concurrent_pair_bookings_both_land(conn, client, login):
    """淋釉线湿重路与回收釉回收路并发同笔提交：互斥车道让两笔都落成、账一致、灯绿。"""
    wa = _wa()
    token_wet = login("glaze01", "glaze01")
    token_rec = login("scale01", "scale01")

    responses: dict[str, object] = {}
    barrier = threading.Barrier(2)

    def wet_route() -> None:
        barrier.wait()
        responses["wet"] = client.post(
            f"/api/mes/glaze-line/runs/1/wet-align",
            json={
                "wet_g": WET_TARGET,
                "reclaim_g": REC_TARGET,
                "route": "glaze_line_wet",
                "actor": "glaze01",
            },
            headers={"X-Token": token_wet},
        )

    def reclaim_route() -> None:
        barrier.wait()
        responses["reclaim"] = client.post(
            f"/api/mes/reclaim/batches/{BATCH_NO}/align",
            json={
                "wet_g": WET_TARGET,
                "reclaim_g": REC_TARGET,
                "route": "reclaim_service",
                "actor": "scale01",
            },
            headers={"X-Token": token_rec},
        )

    t_w = threading.Thread(target=wet_route, name="wet-route")
    t_r = threading.Thread(target=reclaim_route, name="reclaim-route")
    t_w.start()
    t_r.start()
    t_w.join(timeout=30)
    t_r.join(timeout=30)
    assert not t_w.is_alive() and not t_r.is_alive()

    r_w = responses["wet"]
    r_r = responses["reclaim"]
    assert r_w.status_code == 200, f"湿重路失败: {r_w.status_code} {r_w.text}"
    assert r_r.status_code == 200, f"回收路失败: {r_r.status_code} {r_r.text}"
    assert r_w.json()["ok"] is True and r_r.json()["ok"] is True

    # 互斥车道留痕：同一 pair_key 至少两条
    marks = client.get("/api/mes/mutex", headers={"X-Token": token_wet}).json()["items"]
    lane_marks = [
        m for m in marks
        if (m.get("lock_name") or "").startswith(f"wet_align:{RUN_NO}|")
    ]
    assert len(lane_marks) >= 2, [m.get("lock_name") for m in marks]

    # 最终三账一致 + 灯绿（不得假绿：数值与跨账一致性都过）
    st = wa.evaluate_pair(conn, run_id=1)
    assert st["found"] is True
    assert st["aligned"] is True and st["lamp"] == "green"
    assert (st["wet_g"], st["reclaim_g"]) == (WET_TARGET, REC_TARGET)
    assert (st["ledger_wet_g"], st["ledger_reclaim_g"]) == (WET_TARGET, REC_TARGET)

    committed = conn.execute(
        "SELECT COUNT(*) AS c FROM align_journal WHERE mode='jia' AND status='committed'"
    ).fetchone()["c"]
    assert committed == 2


def test_race_02_engine_burst_serialized_by_lane(conn):
    """6 路并发同笔记账（湿重取值交错）：车道串行后全部落成，无 locked/异常，三账不分裂。"""
    wa = _wa()
    errors: list[BaseException] = []

    def book(i: int, wet: float) -> None:
        try:
            wa.commit_jia_pair(
                conn, run_id=1, wet_g=wet, reclaim_g=REC_TARGET,
                actor=f"racer{i}", route="race_burst",
            )
        except BaseException as exc:  # 并发下任何异常都算争用失败
            errors.append(exc)

    threads = [
        threading.Thread(target=book, args=(i, WET_TARGET if i % 2 == 0 else 1290.0),
                         name=f"burst-{i}")
        for i in range(6)
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
        assert not t.is_alive()

    assert errors == [], [repr(e) for e in errors]

    st = wa.evaluate_pair(conn, run_id=1)
    assert st["aligned"] is True and st["lamp"] == "green"
    assert st["wet_g"] == st["ledger_wet_g"]
    assert st["reclaim_g"] == st["ledger_reclaim_g"]
    assert conn.execute(
        "SELECT COUNT(*) AS c FROM align_journal WHERE status='committed'"
    ).fetchone()["c"] == 6


def test_race_03_script_file_exists_and_help_works():
    assert SCRIPT.exists(), f"缺少并发脚本 {SCRIPT}"
    proc = subprocess.run(
        [sys.executable, str(SCRIPT), "--help"],
        capture_output=True, text=True, timeout=30, cwd=str(ROOT),
    )
    assert proc.returncode == 0, proc.stderr
    assert "base-url" in proc.stdout


def test_race_04_script_end_to_end_against_inprocess_uvicorn(conn):
    """用线程内 uvicorn 起真实 HTTP 服务，子进程运行 race 脚本，验证双请求端到端。"""
    import uvicorn

    import app as app_module

    wa = _wa()  # 确保模块可导入
    old_conn = app_module._conn
    app_module._conn = conn
    port = _free_port()
    config = uvicorn.Config(app_module.app, host="127.0.0.1", port=port, log_level="error")
    server = uvicorn.Server(config)
    server_thread = threading.Thread(target=server.run, name="tg-f14-uvicorn", daemon=True)
    server_thread.start()
    try:
        _wait_port(port)
        proc = subprocess.run(
            [sys.executable, str(SCRIPT), "--base-url", f"http://127.0.0.1:{port}"],
            capture_output=True, text=True, timeout=60, cwd=str(ROOT),
            env={**os.environ, "PYTHONPATH": str(ROOT)},
        )
        print("\n===== race script stdout =====\n" + proc.stdout)
        if proc.stderr:
            print("===== race script stderr =====\n" + proc.stderr)
        assert proc.returncode == 0, (
            f"race 脚本退出码 {proc.returncode}\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
        )

        st = wa.evaluate_pair(conn, run_id=1)
        assert st["aligned"] is True and st["lamp"] == "green"
        assert (st["wet_g"], st["reclaim_g"]) == (WET_TARGET, REC_TARGET)
    finally:
        server.should_exit = True
        server_thread.join(timeout=15)
        app_module._conn = old_conn
