"""装车/喷釉位/同笔对齐争用痕（只读列出 + 简化 race 记录 + 互斥车道）。

tileglaze-14 起，同笔对齐按 pair_key 走进程内互斥车道：
同一笔（批次+回收批）的并发改写在车道内串行，配合 SQLite 立即事务，
保证「一路改湿重、一路改回收」时两笔同笔交易都能落成且不分裂。
"""
from __future__ import annotations

import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Iterator


WET_ALIGN_LANE_PREFIX = "wet_align:"

_LANE_LOCKS: dict[str, threading.RLock] = {}
_LANE_GUARD = threading.Lock()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def record_race(
    conn: sqlite3.Connection, lock_name: str, winner: str, loser: str
) -> dict[str, Any]:
    conn.execute(
        """INSERT INTO mutex_marks(lock_name, winner, loser, created_at)
        VALUES (?,?,?,?)""",
        (lock_name, winner, loser, _now()),
    )
    conn.commit()
    return {"lock": lock_name, "winner": winner, "loser": loser, "recorded": True}


def insert_mark(
    conn: sqlite3.Connection,
    lock_name: str,
    winner: str,
    loser: str = "",
    *,
    commit: bool = False,
) -> None:
    """在当前事务内追加一条车道留痕（commit=False 时由调用方事务统一提交）。"""
    conn.execute(
        """INSERT INTO mutex_marks(lock_name, winner, loser, created_at)
        VALUES (?,?,?,?)""",
        (lock_name, winner, loser, _now()),
    )
    if commit:
        conn.commit()


@contextmanager
def pair_lane(pair_key: str, actor: str = "", route: str = "") -> Iterator[dict[str, str]]:
    """同一 pair_key 的互斥车道（可重入锁），不同笔之间互不阻塞。"""
    lane_name = f"{WET_ALIGN_LANE_PREFIX}{pair_key}"
    with _LANE_GUARD:
        lock = _LANE_LOCKS.setdefault(lane_name, threading.RLock())
    with lock:
        yield {"lane": lane_name, "pair_key": pair_key, "actor": actor, "route": route}


def recent(conn: sqlite3.Connection, limit: int = 50) -> list[dict[str, Any]]:
    cur = conn.execute(
        "SELECT * FROM mutex_marks ORDER BY id DESC LIMIT ?", (limit,)
    )
    return [dict(r) for r in cur.fetchall()]


def locks_for_car(conn: sqlite3.Connection, car_no: str) -> list[dict[str, Any]]:
    like = f"%{car_no}%"
    cur = conn.execute(
        "SELECT * FROM mutex_marks WHERE lock_name LIKE ? ORDER BY id DESC LIMIT 20",
        (like,),
    )
    return [dict(r) for r in cur.fetchall()]


def locks_for_booth(conn: sqlite3.Connection, booth: str) -> list[dict[str, Any]]:
    like = f"%{booth}%"
    cur = conn.execute(
        "SELECT * FROM mutex_marks WHERE lock_name LIKE ? ORDER BY id DESC LIMIT 20",
        (like,),
    )
    return [dict(r) for r in cur.fetchall()]
