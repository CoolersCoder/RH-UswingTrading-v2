"""财报提醒 + AI 财报简报。只是信息, 不改变下单逻辑。"""

from __future__ import annotations

from fastapi import APIRouter

from ..core import db, store
from ..data import bars
from ..services import earnings_brief

router = APIRouter(tags=["earnings"])


def _current_symbols() -> tuple[list[str], set[str]]:
    held = {p["symbol"] for p in store.open_positions()}
    plans = [p["symbol"] for p in store.plans_for_day(bars.today_str())]
    wl = [i["symbol"] for i in (db.get_kv("watchlist_latest") or {}).get("items", [])]
    return [*held, *plans, *wl], held


@router.get("/earnings/upcoming")
def upcoming() -> dict:
    return db.get_kv("earnings_upcoming") or {"items": []}


@router.post("/earnings/scan")
def scan() -> dict:
    """对当前持仓 + 今日计划 + 观察名单重新出财报简报 (每票约 3-5 秒)。"""
    syms, held = _current_symbols()
    items = earnings_brief.scan(syms, held)
    return {"items": items}


@router.post("/earnings/brief/{symbol}")
def one(symbol: str) -> dict:
    """任意标的的财报简报 (不受提醒窗口限制)。"""
    return earnings_brief.brief(symbol, force=True) or {"symbol": symbol.upper(), "note": "无财报日期"}
