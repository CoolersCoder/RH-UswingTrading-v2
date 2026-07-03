"""运维端点: 数据回补 / 手动对账 / 调度器状态 / 手动触发监控 tick。"""

from __future__ import annotations

from fastapi import APIRouter

from ..data import bars, universe
from ..services import scheduler
from ..trading import monitor

router = APIRouter(tags=["admin"])


@router.post("/admin/backfill-bars")
def backfill(lookback_days: int = 30) -> dict:
    syms = list(dict.fromkeys([*bars.symbols_in_db(), *universe.sp500_universe(), "SPY"]))
    return bars.capture_batch(syms, lookback_days=lookback_days)


@router.post("/admin/reconcile")
def reconcile() -> dict:
    return monitor.eod_reconcile()


@router.post("/admin/tick")
def tick() -> dict:
    return monitor.tick()


@router.get("/admin/jobs")
def jobs() -> dict:
    return {"jobs": scheduler.jobs_status()}


@router.get("/admin/data-health")
def data_health() -> dict:
    from ..core import db

    n = db.query_one("SELECT COUNT(*) c, COUNT(DISTINCT symbol) s, MAX(date) d FROM bars")
    return {"bars_rows": n["c"], "symbols": n["s"], "last_date": n["d"]}
