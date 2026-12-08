#!/usr/bin/env python3
"""兼容入口：tileglaze-14 并发双请求脚本的规范位置在仓库根目录。

题面给定脚本名 race_tg_f14_wet_reclaim.py（裸文件名）， canonical 实现位于
``/workspace/race_tg_f14_wet_reclaim.py``；本 shim 仅为 ``tools/`` 目录约定
保留同一路径，参数与退出码完全透传。
"""
from __future__ import annotations

import runpy
from pathlib import Path

ROOT_SCRIPT = Path(__file__).resolve().parents[1] / "race_tg_f14_wet_reclaim.py"

if __name__ == "__main__":
    runpy.run_path(str(ROOT_SCRIPT), run_name="__main__")
