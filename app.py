"""瓷砖施釉窑台 · FastAPI（MES 查询串风格）。"""
from __future__ import annotations

import sqlite3
from pathlib import Path

from fastapi import FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from backend.bootstrap.db import bootstrap, table_counts
from backend.bootstrap import operators
from backend.mes import (
    glaze_line,
    kiln_cars,
    kiln_schedule,
    mutex_lane,
    qc_delta,
    reclaim,
    recipe_points,
    shadow_hold,
    spray_booth,
    tile_dispatch,
    wet_align,
    formatters,
)
from backend.mes.cut_hooks import visc_glaze_stub
from backend.mes.cut_hooks import delta_sign_stub
from backend.mes.cut_hooks import gun_center_stub
from backend.mes.cut_hooks import glaze_seal_stub
from backend.mes.cut_hooks import scale_empty_stub
from backend.mes.cut_hooks import pressure_heat_stub
from backend.mes.cut_hooks import car_race_stub
from backend.mes.cut_hooks import trial_tile_stub
from backend.mes.cut_hooks import dual_tile_stub
from backend.mes.cut_hooks import mis_glaze_stub
from backend.mes.cut_hooks import delta_prefill_stub
from backend.mes.cut_hooks import pail_line_stub
from backend.mes.cut_hooks import booth_race_stub
from backend.mes.cut_hooks import wet_align_stub
from backend.mes.cut_hooks import clean_next_stub

ROOT = Path(__file__).resolve().parent
FRONTEND = ROOT / "frontend"

app = FastAPI(title="瓷砖施釉窑台", version="1.0.0")
_conn: sqlite3.Connection | None = None


class RuleError(Exception):
    pass


def conn() -> sqlite3.Connection:
    global _conn
    if _conn is None:
        _conn = bootstrap()
    return _conn


@app.on_event("startup")
def _startup() -> None:
    conn()


def _token(authorization: str | None = None, x_token: str | None = None) -> str | None:
    if x_token:
        return x_token
    if authorization and authorization.lower().startswith("bearer "):
        return authorization.split(" ", 1)[1].strip()
    return None


def _user(authorization: str | None = None, x_token: str | None = None, write: bool = False):
    try:
        return operators.require(_token(authorization, x_token), write=write)
    except PermissionError as e:
        raise HTTPException(401, str(e)) from e


@app.exception_handler(RuleError)
async def _rule(_: Request, exc: RuleError):
    return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)


@app.exception_handler(wet_align.WetAlignError)
async def _wet_align_rule(_: Request, exc: wet_align.WetAlignError):
    return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)


class LoginBody(BaseModel):
    username: str
    password: str


class JiaPairBody(BaseModel):
    """甲写法同笔对齐：两侧克重必须同笔提交（缺腿由服务层 400）。"""

    run_id: int | None = None
    run_no: str | None = None
    batch_no: str | None = None
    pail_no: str | None = None
    wet_g: float | None = None
    reclaim_g: float | None = None
    actor: str | None = None
    route: str | None = None


class YiHoldBody(BaseModel):
    """乙写法：单边/对不齐改写 → 差额入影子扣留匣。"""

    run_id: int | None = None
    run_no: str | None = None
    batch_no: str | None = None
    pail_no: str | None = None
    side: str
    value: float
    actor: str | None = None
    route: str | None = None


class YiReconcileBody(BaseModel):
    """乙写法补平：可带匣号与完整 pair；不带 pair 时用扣留匣 proposed。"""

    gap_id: int | None = None
    run_id: int | None = None
    run_no: str | None = None
    batch_no: str | None = None
    pail_no: str | None = None
    wet_g: float | None = None
    reclaim_g: float | None = None
    actor: str | None = None


class WetOnlyBody(BaseModel):
    wet_g: float


class ReclaimOnlyBody(BaseModel):
    reclaim_g: float


class CarReceiveBody(BaseModel):
    run_id: int | None = None
    actor: str | None = None


@app.post("/api/login")
def api_login(body: LoginBody):
    try:
        return operators.login(conn(), body.username, body.password)
    except PermissionError as e:
        raise HTTPException(401, str(e)) from e


@app.exception_handler(PermissionError)
async def _perm(_: Request, exc: PermissionError):
    return JSONResponse({"ok": False, "error": str(exc)}, status_code=401)


@app.get("/api/health")
def health():
    return {
        "ok": True,
        "line": "tileglaze",
        "title": "瓷砖施釉窑台",
        "port": 13811,
        "ui": formatters.export_meta(),
    }


@app.get("/api/mes/runs")
def api_mes_runs(
    status: str | None = Query(default=None),
    q: str | None = Query(default=None),
    car: str | None = Query(default=None),
    authorization: str | None = Header(default=None),
    x_token: str | None = Header(default=None),
):
    _user(authorization, x_token)
    db = conn()
    items = formatters.format_run_list(glaze_line.list_runs(db, status=status, q=q, car=car))
    for item in items:
        try:
            st = wet_align.evaluate_pair(db, run_id=item["id"])
            item["align_lamp"] = st["lamp"]
            item["aligned_effective"] = st["aligned"]
            item["align_reasons"] = st["reasons"]
        except wet_align.WetAlignError:
            item["align_lamp"] = "gray"
            item["aligned_effective"] = False
            item["align_reasons"] = ["无对齐笔"]
    summary = glaze_line.status_summary(db)
    return {
        "items": items,
        "summary": summary,
        "summary_text": formatters.brief_summary(summary),
        "filters": {"status": status, "q": q, "car": car},
    }


@app.get("/api/mes/runs/{run_id}")
def api_mes_run_detail(
    run_id: int,
    authorization: str | None = Header(default=None),
    x_token: str | None = Header(default=None),
):
    _user(authorization, x_token)
    try:
        return glaze_line.get_run_detail(conn(), run_id)
    except KeyError as e:
        raise HTTPException(404, str(e)) from e


@app.get("/api/mes/cars")
def api_mes_cars(
    authorization: str | None = Header(default=None),
    x_token: str | None = Header(default=None),
):
    _user(authorization, x_token)
    db = conn()
    items = formatters.format_car_list(kiln_cars.list_cars(db))
    for car in items:
        run_row = db.execute(
            "SELECT id, run_no FROM glaze_runs WHERE car_no=? ORDER BY id DESC LIMIT 1",
            (car["car_no"],),
        ).fetchone()
        if run_row is None:
            car["align_lamp"] = "gray"
            car["aligned_effective"] = False
            car["aligned_run_no"] = None
            continue
        car["aligned_run_no"] = run_row["run_no"]
        try:
            st = wet_align.evaluate_pair(db, run_id=run_row["id"])
            car["align_lamp"] = st["lamp"]
            car["aligned_effective"] = st["aligned"]
            car["align_reasons"] = st["reasons"]
        except wet_align.WetAlignError:
            car["align_lamp"] = "gray"
            car["aligned_effective"] = False
    return {"items": items}


@app.get("/api/mes/reclaim")
def api_mes_reclaim(
    q: str | None = Query(default=None),
    authorization: str | None = Header(default=None),
    x_token: str | None = Header(default=None),
):
    _user(authorization, x_token)
    db = conn()
    items = formatters.format_reclaim_list(reclaim.list_reclaim(db, q=q))
    for item in items:
        try:
            st = wet_align.evaluate_pair(db, batch_no=item["batch_no"])
        except wet_align.WetAlignError:
            continue
        item["aligned_effective"] = st["aligned"]
        item["align_lamp"] = st["lamp"]
        item["align_reasons"] = st["reasons"]
        item["tier_g"] = st["tier_g"]
        item["wet_minus_reclaim"] = st["wet_minus_reclaim"]
        item["open_gap_id"] = st["open_gap"]["id"] if st.get("open_gap") else None
        item["gap_g"] = st["open_gap"].get("gap_g") if st.get("open_gap") else 0.0
        item["aligned_label"] = "已对齐" if st["aligned"] else "未对齐"
    return {"items": items}


@app.get("/api/mes/booths")
def api_mes_booths(
    authorization: str | None = Header(default=None),
    x_token: str | None = Header(default=None),
):
    _user(authorization, x_token)
    return {"items": spray_booth.list_booths(conn())}


@app.get("/api/mes/schedule")
def api_mes_schedule(
    car: str | None = Query(default=None),
    authorization: str | None = Header(default=None),
    x_token: str | None = Header(default=None),
):
    _user(authorization, x_token)
    zones = kiln_schedule.all_profiles()
    timeline = kiln_schedule.timeline_for_car(car or "K-00", 5) if car else []
    return {"zones": zones, "timeline": timeline, "cuts": kiln_schedule.CUTS}


@app.get("/api/mes/mutex")
def api_mes_mutex(
    authorization: str | None = Header(default=None),
    x_token: str | None = Header(default=None),
):
    _user(authorization, x_token)
    return {"items": mutex_lane.recent(conn())}


@app.get("/api/mes/recipes")
def api_mes_recipes(
    car: str = Query(...),
    authorization: str | None = Header(default=None),
    x_token: str | None = Header(default=None),
):
    _user(authorization, x_token)
    try:
        return recipe_points.describe_points(conn(), car)
    except KeyError as e:
        raise HTTPException(404, str(e)) from e


@app.get("/api/mes/dispatch")
def api_mes_dispatch(
    authorization: str | None = Header(default=None),
    x_token: str | None = Header(default=None),
):
    _user(authorization, x_token)
    return {
        "rules": tile_dispatch.scan_all(False, "draft"),
        "trial_gate": tile_dispatch.retail_tag_gate(True, True),
        "table_counts": table_counts(conn()),
    }


@app.get("/api/mes/shadow")
def api_mes_shadow(
    authorization: str | None = Header(default=None),
    x_token: str | None = Header(default=None),
):
    _user(authorization, x_token)
    return {"items": shadow_hold.list_bins(conn())}


# ---------------------------------------------------------------------------
# tileglaze-14：淋釉克重与回收釉须同笔对齐（甲同事务 / 乙影子扣留）
# ---------------------------------------------------------------------------


@app.get("/api/mes/wet-align/pairs")
def api_wet_align_pairs(
    authorization: str | None = Header(default=None),
    x_token: str | None = Header(default=None),
):
    _user(authorization, x_token)
    return {"items": wet_align.list_pair_statuses(conn())}


@app.get("/api/mes/wet-align/gaps")
def api_wet_align_gaps(
    authorization: str | None = Header(default=None),
    x_token: str | None = Header(default=None),
):
    _user(authorization, x_token)
    return {"items": shadow_hold.list_wet_align_gaps(conn())}


@app.post("/api/mes/wet-align/jia")
def api_wet_align_jia(
    body: JiaPairBody,
    authorization: str | None = Header(default=None),
    x_token: str | None = Header(default=None),
):
    user = _user(authorization, x_token, write=True)
    return wet_align.commit_jia_pair(
        conn(),
        run_id=body.run_id,
        run_no=body.run_no,
        batch_no=body.batch_no,
        pail_no=body.pail_no,
        wet_g=body.wet_g,
        reclaim_g=body.reclaim_g,
        actor=body.actor or user.get("username", ""),
        route=body.route or "wet_align_jia",
    )


@app.post("/api/mes/wet-align/yi/hold")
def api_wet_align_yi_hold(
    body: YiHoldBody,
    authorization: str | None = Header(default=None),
    x_token: str | None = Header(default=None),
):
    user = _user(authorization, x_token, write=True)
    return wet_align.hold_yi_gap(
        conn(),
        side=body.side,
        value=body.value,
        run_id=body.run_id,
        run_no=body.run_no,
        batch_no=body.batch_no,
        pail_no=body.pail_no,
        actor=body.actor or user.get("username", ""),
        route=body.route or "wet_align_yi_hold",
    )


@app.post("/api/mes/wet-align/yi/reconcile")
def api_wet_align_yi_reconcile(
    body: YiReconcileBody,
    authorization: str | None = Header(default=None),
    x_token: str | None = Header(default=None),
):
    user = _user(authorization, x_token, write=True)
    return wet_align.reconcile_yi(
        conn(),
        gap_id=body.gap_id,
        run_id=body.run_id,
        run_no=body.run_no,
        batch_no=body.batch_no,
        pail_no=body.pail_no,
        wet_g=body.wet_g,
        reclaim_g=body.reclaim_g,
        actor=body.actor or user.get("username", ""),
        route="wet_align_yi_promote",
    )


@app.post("/api/mes/runs/{run_id}/wet-g")
def api_run_wet_g_only(
    run_id: int,
    body: WetOnlyBody,
    authorization: str | None = Header(default=None),
    x_token: str | None = Header(default=None),
):
    """旧的淋釉线单改湿重边界：tileglaze-14 下一律拒绝（司磅只改一边即 400）。"""
    user = _user(authorization, x_token, write=True)
    glaze_line.reject_wet_only_change(conn(), run_id, body.wet_g, actor=user.get("username", ""))
    return {"ok": True}


@app.post("/api/mes/glaze-line/runs/{run_id}/wet-align")
def api_glaze_line_wet_align(
    run_id: int,
    body: JiaPairBody,
    authorization: str | None = Header(default=None),
    x_token: str | None = Header(default=None),
):
    """淋釉线服务的同笔对齐写口（甲）；与回收釉服务写口经同一互斥车道。"""
    user = _user(authorization, x_token, write=True)
    return glaze_line.submit_pair_align(
        conn(), run_id, body.wet_g, body.reclaim_g,
        actor=body.actor or user.get("username", ""),
        route=body.route or "glaze_line_service",
    )


@app.post("/api/mes/reclaim/batches/{batch_no}/align")
def api_reclaim_batch_align(
    batch_no: str,
    body: JiaPairBody,
    authorization: str | None = Header(default=None),
    x_token: str | None = Header(default=None),
):
    """回收釉服务的同笔对齐写口（甲）；争用时与淋釉线写口在车道内串行。"""
    user = _user(authorization, x_token, write=True)
    return reclaim.submit_pair_align(
        conn(), batch_no, body.wet_g, body.reclaim_g,
        actor=body.actor or user.get("username", ""),
        route=body.route or "reclaim_service",
    )


@app.post("/api/mes/reclaim/batches/{batch_no}/reclaim-g")
def api_reclaim_g_only(
    batch_no: str,
    body: ReclaimOnlyBody,
    authorization: str | None = Header(default=None),
    x_token: str | None = Header(default=None),
):
    """回收釉单边改写（乙）：差额进影子扣留匣，正式栏保持旧值。"""
    user = _user(authorization, x_token, write=True)
    return reclaim.record_reclaim_side(
        conn(), batch_no, body.reclaim_g, actor=user.get("username", "")
    )


@app.post("/api/mes/cars/{car_no}/receive")
def api_car_receive(
    car_no: str,
    body: CarReceiveBody | None = None,
    authorization: str | None = Header(default=None),
    x_token: str | None = Header(default=None),
):
    """窑车接收闸：车上批次对齐灯不绿 → 400，窑车不接收未对齐的车。"""
    user = _user(authorization, x_token, write=True)
    return kiln_cars.receive_car(
        conn(), car_no,
        run_id=body.run_id if body is not None else None,
        actor=(body.actor if body is not None and body.actor else user.get("username", "")),
    )


@app.get("/api/mes/stubs")
def api_mes_stubs():
    return {
        "items": [
            {'module': 'visc_glaze_stub', **visc_glaze_stub.status()},
            {'module': 'delta_sign_stub', **delta_sign_stub.status()},
            {'module': 'gun_center_stub', **gun_center_stub.status()},
            {'module': 'glaze_seal_stub', **glaze_seal_stub.status()},
            {'module': 'scale_empty_stub', **scale_empty_stub.status()},
            {'module': 'pressure_heat_stub', **pressure_heat_stub.status()},
            {'module': 'car_race_stub', **car_race_stub.status()},
            {'module': 'trial_tile_stub', **trial_tile_stub.status()},
            {'module': 'dual_tile_stub', **dual_tile_stub.status()},
            {'module': 'mis_glaze_stub', **mis_glaze_stub.status()},
            {'module': 'delta_prefill_stub', **delta_prefill_stub.status()},
            {'module': 'pail_line_stub', **pail_line_stub.status()},
            {'module': 'booth_race_stub', **booth_race_stub.status()},
            {'module': 'wet_align_stub', **wet_align_stub.status()},
            {'module': 'clean_next_stub', **clean_next_stub.status()}
        ]
    }

@app.get("/api/mes/cut_hooks/visc_glaze_stub")
def hook_visc_glaze_stub():
    return visc_glaze_stub.status()


@app.get("/api/mes/cut_hooks/delta_sign_stub")
def hook_delta_sign_stub():
    return delta_sign_stub.status()


@app.get("/api/mes/cut_hooks/gun_center_stub")
def hook_gun_center_stub():
    return gun_center_stub.status()


@app.get("/api/mes/cut_hooks/glaze_seal_stub")
def hook_glaze_seal_stub():
    return glaze_seal_stub.status()


@app.get("/api/mes/cut_hooks/scale_empty_stub")
def hook_scale_empty_stub():
    return scale_empty_stub.status()


@app.get("/api/mes/cut_hooks/pressure_heat_stub")
def hook_pressure_heat_stub():
    return pressure_heat_stub.status()


@app.get("/api/mes/cut_hooks/car_race_stub")
def hook_car_race_stub():
    return car_race_stub.status()


@app.get("/api/mes/cut_hooks/trial_tile_stub")
def hook_trial_tile_stub():
    return trial_tile_stub.status()


@app.get("/api/mes/cut_hooks/dual_tile_stub")
def hook_dual_tile_stub():
    return dual_tile_stub.status()


@app.get("/api/mes/cut_hooks/mis_glaze_stub")
def hook_mis_glaze_stub():
    return mis_glaze_stub.status()


@app.get("/api/mes/cut_hooks/delta_prefill_stub")
def hook_delta_prefill_stub():
    return delta_prefill_stub.status()


@app.get("/api/mes/cut_hooks/pail_line_stub")
def hook_pail_line_stub():
    return pail_line_stub.status()


@app.get("/api/mes/cut_hooks/booth_race_stub")
def hook_booth_race_stub():
    return booth_race_stub.status()


@app.get("/api/mes/cut_hooks/wet_align_stub")
def hook_wet_align_stub():
    return wet_align_stub.status()


@app.get("/api/mes/cut_hooks/clean_next_stub")
def hook_clean_next_stub():
    return clean_next_stub.status()


@app.get("/")
def index():
    return FileResponse(FRONTEND / "index.html")


app.mount("/assets", StaticFiles(directory=str(FRONTEND / "assets")), name="assets")
