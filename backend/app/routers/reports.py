"""日历/权益/记分卡 报表端点。"""

from __future__ import annotations

from fastapi import APIRouter

from ..services import reports as reports_mod

router = APIRouter(tags=["reports"])


@router.get("/pnl/daily")
def pnl_daily(start: str = "1970-01-01", end: str = "2100-01-01") -> dict:
    return {"daily": reports_mod.daily_pnl(start, end)}


@router.get("/pnl/equity-curve")
def pnl_equity() -> dict:
    return {"curve": reports_mod.equity_curve()}


@router.get("/pnl/scorecard")
def pnl_scorecard() -> dict:
    return reports_mod.scorecard()


@router.get("/status/today")
def status_today() -> dict:
    return reports_mod.today_status()
