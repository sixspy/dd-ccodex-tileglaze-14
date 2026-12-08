# tileglaze 切口与空桩对照

路径：`backend/mes/cut_hooks/`

| # | 模块 | 切口 |
| --- | --- | --- |
| 01 | `visc_glaze_stub` | 釉浆粘度未达禁开淋釉 |
| 02 | `delta_sign_stub` | 色差样未回禁盖窑后合格 |
| 03 | `gun_center_stub` | 喷枪未对中禁记湿釉克重 |
| 04 | `glaze_seal_stub` | 窑车结批后禁改釉方点 |
| 05 | `scale_empty_stub` | 克重秤空读禁用估算顶替 |
| 06 | `pressure_heat_stub` | 窑压反馈断禁开升温段 |
| 07 | `car_race_stub` | 同窑车双路抢装车 |
| 08 | `trial_tile_stub` | 试样砖被调度标成可售批次 |
| 09 | `dual_tile_stub` | 出窑缺粘度加色差双戳 |
| 10 | `mis_glaze_stub` | 错釉须整车退回或影子扣留择一 |
| 11 | `delta_prefill_stub` | 合格未盖前色差栏禁预填 |
| 12 | `pail_line_stub` | 釉桶号跨线错挂致错源 |
| 13 | `booth_race_stub` | 双请求抢喷釉位 |
| 14 | `wet_align_stub` | 淋釉克重与回收釉须同笔对齐 |
| 15 | `clean_next_stub` | 窑车未清扫禁装下一车 |

API：`GET /api/mes/stubs`、`GET /api/mes/cut_hooks/<模块名>`

生成器：`ops/scripts/_gen_tileglaze_mes.py`（母仓从零骨架；禁止邻仓拷贝目录）。

## tileglaze-14 落地状态（本任务）

第 14 切口「淋釉克重与回收釉须同笔对齐」已由空桩接通，主链路在 `backend/mes/wet_align.py`：

- **甲写法** `commit_jia_pair`（`POST /api/mes/wet-align/jia`、`/api/mes/glaze-line/runs/{id}/wet-align`、`/api/mes/reclaim/batches/{batch_no}/align`）：湿重+回收同事务同笔落账，缺腿/对不上 PAIL-L1-09 九十五档（95g）整笔失败、正式两侧不增。
- **乙写法** `hold_yi_gap` / `reconcile_yi`（`POST /api/mes/wet-align/yi/hold`、`/yi/reconcile`）：差额只入 `shadow_bins(kind='wet_align_gap')`，正式栏升正前保持旧值、灯灭；补平勾稽通过后事务内原子升正销匣。
- 对齐灯 `evaluate_pair` 按 `glaze_runs` / `reclaim_batches` / 扣留匣实况重算，回收页、批次页、窑车闸与明细联检统一引用，杜绝单点假绿；争用经 `mutex_lane.pair_lane` 按 `TG-2026-1204-01|RC-TG-01` 串行。
- 司磅席 `scale01/scale01`（role=weigh）；窑车接收闸 `POST /api/mes/cars/{car_no}/receive`；喷釉位枪重 `gun_weight_g` 只读、不参与对齐。
- 测试：`tests/tg_f14_align_jia.py`（8）、`tests/tg_f14_gap_yi.py`（8）、`tests/tg_f14_pair_race.py`（4，含根目录 `race_tg_f14_wet_reclaim.py` 端到端）、`tests/tg_f14_pages_gate.py`（8）；红态日志 `tools/tg_f14_red.log`，绿态 `tools/tg_f14_green.log`，真机走查 `tools/tg_f14_walkthrough.log`。
