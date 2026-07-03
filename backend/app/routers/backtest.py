"""回测端点: 运行 (同步, 秒级) / 历史列表 / 详情 / walk-forward 缓存结果。"""

from __future__ import annotations

import json

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from ..core import db
from ..backtest import BtParams
from ..backtest.service import run_and_store

router = APIRouter(tags=["backtest"])


class BtRequest(BaseModel):
    start: str = "2014-01-01"
    end: str = "2026-07-01"
    risk_pct: float = 0.006
    t1_r: float = 0.75
    t2_r: float = 2.0
    t1_frac: float = 0.5
    time_stop_days: int = 5
    cost_bps: float = 3.0
    max_positions: int = 8
    max_new_per_day: int = 3
    label: str = ""


@router.post("/backtest/run")
def run(req: BtRequest) -> dict:
    p = BtParams(**{k: v for k, v in req.model_dump().items() if k != "label"})
    return run_and_store(p, label=req.label)


@router.get("/backtest")
def list_backtests(limit: int = 30) -> dict:
    rows = db.query(
        "SELECT id, created_at, label, git_hash FROM backtests ORDER BY id DESC LIMIT ?", (limit,))
    return {"backtests": [dict(r) for r in rows]}


@router.get("/backtest/walkforward")
def walkforward_cached() -> dict:
    """Phase 1 walk-forward 网格的缓存结果 (run_backtest.py 脚本写入)。"""
    return {
        "default": db.get_kv("walk_forward_default"),
        "grid": db.get_kv("walk_forward_grid"),
        "grid2": db.get_kv("walk_forward_grid2"),
        "grid3": db.get_kv("walk_forward_grid3"),
    }


@router.get("/backtest/{bt_id}")
def get_backtest(bt_id: int) -> dict:
    row = db.query_one("SELECT * FROM backtests WHERE id = ?", (bt_id,))
    if not row:
        raise HTTPException(404, "回测不存在")
    out = dict(row)
    for k in ("params_json", "stats_json"):
        try:
            out[k.replace("_json", "")] = json.loads(out.pop(k) or "{}")
        except json.JSONDecodeError:
            out[k.replace("_json", "")] = {}
    out.pop("trades_json", None)
    return out
