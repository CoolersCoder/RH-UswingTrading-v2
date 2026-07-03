"""财报日历 (Finnhub) —— 波段持仓最大的裸露风险是扛财报过夜。

财报跳空是止损防不住的: GTC 止损在 -12% 缺口面前以开盘价成交, 亏 3-5R 而非 1R。
两道防线:
- 入场端: 财报前 EARNINGS_BLACKOUT_DAYS 天内的标的直接不入候选 (screener)。
- 持仓端: 明天要出财报的持仓, 今天 15:50 强制平仓 (executor.earnings_exit_sweep)。

数据: Finnhub /calendar/earnings 一次拉全市场日期范围, kv 缓存, 盘前作业刷新。
失效策略: 拉不到用缓存; 缓存超过 3 天告警一次但放行 (fail-open ——
日历 API 挂了不该让系统停摆, 但要让人知道盲飞了)。
"""

from __future__ import annotations

import logging
import time
from datetime import date, timedelta
from typing import Dict, List, Optional

import requests

from .. import config
from ..core import db
from ..core.retrying import retry_call

log = logging.getLogger("swing2.earnings")

_KV = "earnings_calendar"
_STALE_SECONDS = 3 * 86400
_STALE_ALERTED_KV = "earnings_stale_alerted"


def refresh(days_ahead: int = 14) -> dict:
    """从 Finnhub 拉 [今天, 今天+days_ahead] 的全市场财报日历 → kv。"""
    if not config.FINNHUB_API_KEY:
        return {"skip": "FINNHUB_API_KEY 未配置"}
    start = date.today().isoformat()
    end = (date.today() + timedelta(days=days_ahead)).isoformat()

    def _fetch() -> dict:
        r = requests.get(
            "https://finnhub.io/api/v1/calendar/earnings",
            params={"from": start, "to": end, "token": config.FINNHUB_API_KEY},
            timeout=30,
        )
        r.raise_for_status()
        return r.json() or {}

    try:
        body = retry_call(_fetch, attempts=3, base_delay=2.0, max_delay=15.0, label="finnhub earnings")
    except Exception as exc:  # noqa: BLE001 — fail-open, 用旧缓存
        log.error("earnings calendar refresh failed: %s", exc)
        return {"error": str(exc)}

    cal: Dict[str, List[str]] = {}
    for row in body.get("earningsCalendar") or []:
        sym = (row.get("symbol") or "").upper()
        d = row.get("date") or ""
        if sym and d:
            cal.setdefault(sym, []).append(d)
    db.set_kv(_KV, {"map": cal, "fetched_at": time.time(), "from": start, "to": end})
    db.set_kv(_STALE_ALERTED_KV, False)
    log.info("earnings calendar: %d symbols with earnings in [%s..%s]", len(cal), start, end)
    return {"symbols": len(cal), "from": start, "to": end}


def _cache() -> dict:
    return db.get_kv(_KV) or {}


def is_stale() -> bool:
    c = _cache()
    return not c or (time.time() - c.get("fetched_at", 0)) > _STALE_SECONDS


def alert_if_stale() -> None:
    """缓存过期 → 告警一次 (盲飞要让人知道, 但不阻塞交易)。"""
    if not config.FINNHUB_API_KEY:
        return
    if is_stale() and not db.get_kv(_STALE_ALERTED_KV, False):
        from ..services import notify

        notify.alert("财报日历缓存已超过 3 天未刷新 — 财报过滤在盲飞, 请检查 Finnhub。",
                     subject="swing2 财报日历失效")
        db.set_kv(_STALE_ALERTED_KV, True)


def next_earnings(symbol: str) -> Optional[str]:
    """该标的在缓存窗口内最近的财报日 (YYYY-MM-DD), 没有则 None。"""
    dates = (_cache().get("map") or {}).get(symbol.upper()) or []
    return min(dates) if dates else None


def in_blackout(symbol: str, from_day: str, days: Optional[int] = None) -> bool:
    """[from_day, from_day+days] 内有财报 → True (禁入场)。"""
    days = days if days is not None else config.EARNINGS_BLACKOUT_DAYS
    d = next_earnings(symbol)
    if not d:
        return False
    limit = (date.fromisoformat(from_day) + timedelta(days=days)).isoformat()
    return from_day <= d <= limit
