"""选股宇宙与行业映射 —— 移植自 RH-SwingTrade engine/app/bars_store.py 的宇宙部分。

宇宙 = 数据库现有 795 个标的（v1 已按 S&P500 + NASDAQ 大中盘质量门构建）
     + 每周从 GitHub CSV 刷新 S&P 500 成分及 GICS 行业（kv 缓存）。
"""

from __future__ import annotations

import time
from typing import Dict, List

from ..core import db

_SP500_KV = "sp500_universe"
_SP500_SECTORS_KV = "sp500_sectors"
_BLACKLIST_KV = "symbol_blacklist"
_SP500_CSV = (
    "https://raw.githubusercontent.com/datasets/s-and-p-500-companies/main/data/constituents.csv",
    "https://raw.githubusercontent.com/datasets/s-and-p-500-companies/master/data/constituents.csv",
)
_FALLBACK = ["AAPL", "MSFT", "NVDA", "AMZN", "GOOGL", "META", "AVGO", "TSLA", "JPM",
             "WMT", "UNH", "XOM", "JNJ", "PG", "HD", "KO", "CVX", "CAT", "GE", "SPY"]


def _fetch_sp500_rows() -> List[dict]:
    import csv
    import io

    import requests

    for url in _SP500_CSV:
        try:
            r = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=30)
            if r.ok:
                return list(csv.DictReader(io.StringIO(r.text)))
        except Exception:  # noqa: BLE001
            continue
    return []


def sp500_universe(refresh_days: float = 7.0) -> List[str]:
    """当前 S&P 500 成分（kv 缓存, 周刷新）。失败时退回缓存, 再退回离线小清单。"""
    cached = db.get_kv(_SP500_KV) or {}
    if cached.get("tickers") and (time.time() - cached.get("ts", 0)) < refresh_days * 86400:
        return cached["tickers"]
    rows = _fetch_sp500_rows()
    tickers = [(r.get("Symbol") or "").replace(".", "-").strip() for r in rows]
    tickers = [t for t in tickers if t]
    if tickers:
        db.set_kv(_SP500_KV, {"tickers": tickers, "ts": time.time()})
        return tickers
    return cached.get("tickers") or list(_FALLBACK)


def sectors(refresh_days: float = 30.0) -> Dict[str, str]:
    """{TICKER: GICS sector}, 月刷新缓存。不可用时返回缓存/空 map（上层跳过行业上限）。"""
    cached = db.get_kv(_SP500_SECTORS_KV) or {}
    if cached.get("map") and (time.time() - cached.get("ts", 0)) < refresh_days * 86400:
        return cached["map"]
    rows = _fetch_sp500_rows()
    m: Dict[str, str] = {}
    for r in rows:
        sym = (r.get("Symbol") or "").replace(".", "-").strip().upper()
        sec = (r.get("Sector") or r.get("GICS Sector") or "").strip()
        if sym:
            m[sym] = sec or "Unknown"
    if m:
        db.set_kv(_SP500_SECTORS_KV, {"map": m, "ts": time.time()})
        return m
    return cached.get("map") or {}


def blacklist() -> set:
    """退市/坏数据标的黑名单 (kv)。历史 bars 保留 (回测要用), 只从今后的
    扫描宇宙和数据拉取里剔除 —— 退市票每天在 provider 链里反复重试报错。"""
    return set((db.get_kv(_BLACKLIST_KV) or {}).get("symbols", []))


def add_to_blacklist(symbol: str, reason: str = "") -> None:
    cur = db.get_kv(_BLACKLIST_KV) or {}
    symbols = set(cur.get("symbols", []))
    symbols.add(symbol.upper())
    reasons = cur.get("reasons", {})
    reasons[symbol.upper()] = reason
    db.set_kv(_BLACKLIST_KV, {"symbols": sorted(symbols), "reasons": reasons,
                              "ts": time.time()})


def scan_universe() -> List[str]:
    """扫描宇宙 = 数据库现有全部标的（v1 已质量门控）∪ 当前 S&P 500, 减黑名单。"""
    from . import bars

    in_db = bars.symbols_in_db()
    sp = sp500_universe()
    bl = blacklist()
    return [s for s in dict.fromkeys([*in_db, *sp]) if s not in bl]
