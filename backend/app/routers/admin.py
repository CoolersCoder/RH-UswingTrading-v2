"""运维端点: 数据回补 / 手动对账 / 调度器状态 / 手动触发监控 tick。"""

from __future__ import annotations

from fastapi import APIRouter

from ..data import bars, universe
from ..services import reports, scheduler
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


@router.post("/admin/backfill-daily-pnl")
def backfill_daily_pnl(through: str | None = None) -> dict:
    """补算漏结算的日账本 (有成交但缺 daily_pnl 行的交易日)。through 默认今日。"""
    return reports.backfill_missing_daily_pnl(through)


@router.get("/admin/jobs")
def jobs() -> dict:
    return {"jobs": scheduler.jobs_status()}


@router.get("/admin/shadow-leaders")
def shadow_leaders() -> dict:
    """强势龙头影子轨道记分卡 (前向观测, 非实盘)。"""
    from ..strategy import leaders
    return leaders.scorecard()


@router.post("/admin/shadow-leaders/scan")
def shadow_leaders_scan() -> dict:
    """手动触发一次龙头影子扫描+评估 (盘前作业外的补跑口)。"""
    from ..data import bars as _bars
    from ..strategy import leaders
    cands = leaders.scan_leaders()
    logged = leaders.write_shadow_plans(cands, _bars.today_str())
    evaluated = leaders.evaluate_pending()
    return {"candidates": len(cands), "logged": logged, "evaluated": evaluated,
            "scorecard": leaders.scorecard()}


@router.get("/admin/data-health")
def data_health() -> dict:
    from ..core import db

    n = db.query_one("SELECT COUNT(*) c, COUNT(DISTINCT symbol) s, MAX(date) d FROM bars")
    return {"bars_rows": n["c"], "symbols": n["s"], "last_date": n["d"]}
