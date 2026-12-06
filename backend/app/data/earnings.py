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
    if days <= 0:  # 0 = 关闭 (项目约定); 否则 days=0 仍会挡「财报当天」
        return False
    d = next_earnings(symbol)
    if not d:
        return False
    limit = (date.fromisoformat(from_day) + timedelta(days=days)).isoformat()
    return from_day <= d <= limit


# ---- yfinance 单票财报信息 (免 key): 下次日期/时段 + 分析师预期 + 过往 12 季预期 vs 实际 ----
# 用于「财报提醒 + AI 简报」, 只对候选/持仓/观察名单这几十只调用, 不扫全宇宙。

_YF_TTL = 12 * 3600


def _timing(ts) -> str:
    """财报时段: AMC=盘后 (反应在次日), BMO=盘前 (反应在当日)。"""
    try:
        h = ts.hour + ts.minute / 60
    except AttributeError:
        return "unknown"
    return "AMC" if h >= 16 else "BMO" if h < 9.5 else "unknown"


def yf_info(symbol: str, refresh: bool = False) -> dict:
    """{next_date, timing, eps_avg/low/high, rev_avg, history:[{date,timing,eps_est,eps_act,surprise_pct}]}。
    失败返回 {"error": ...} (fail-open, 只影响提醒)。"""
    sym = symbol.upper()
    key = f"earn-yf-{sym}"
    cached = db.get_kv(key)
    if cached and not refresh and time.time() - cached.get("ts", 0) < _YF_TTL:
        return cached
    try:
        import math

        from .yf_session import ticker

        tk = ticker(sym)
        hist = []
        nxt, nxt_timing = None, "unknown"
        today = date.today().isoformat()
        try:
            df = tk.get_earnings_dates(limit=12)
        except Exception:  # noqa: BLE001
            df = None
        if df is not None and len(df):
            for ts, row in df.sort_index().iterrows():
                d = ts.strftime("%Y-%m-%d")
                def _f(v):
                    return None if v is None or (isinstance(v, float) and math.isnan(v)) else float(v)
                rec = {"date": d, "timing": _timing(ts), "eps_est": _f(row.get("EPS Estimate")),
                       "eps_act": _f(row.get("Reported EPS")), "surprise_pct": _f(row.get("Surprise(%)"))}
                if d >= today and rec["eps_act"] is None:
                    if nxt is None:
                        nxt, nxt_timing = d, rec["timing"]
                else:
                    hist.append(rec)
        cal = {}
        try:
            cal = tk.calendar or {}
        except Exception:  # noqa: BLE001
            cal = {}
        cal_dates = cal.get("Earnings Date") or []
        if nxt is None and cal_dates:
            nxt = str(cal_dates[0])
        if nxt is None and not hist and not cal:
            raise RuntimeError("yahoo 财报接口返回空数据 (多半是限流/未授权), 不缓存")
        out = {"symbol": sym, "next_date": nxt, "timing": nxt_timing,
               "eps_avg": cal.get("Earnings Average"), "eps_low": cal.get("Earnings Low"),
               "eps_high": cal.get("Earnings High"), "rev_avg": cal.get("Revenue Average"),
               "history": hist[-12:], "ts": time.time()}
        db.set_kv(key, out)
        return out
    except Exception as exc:  # noqa: BLE001
        log.warning("yfinance earnings %s failed: %s", sym, exc)
        return cached or {"symbol": sym, "error": str(exc)}
