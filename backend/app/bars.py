"""日线数据层 —— bars 表读写 + yfinance 增量捕获。

移植自 RH-SwingTrade engine/app/bars_store.py 的核心（upsert / read / batch capture），
去掉 v1 的 api 包依赖，直接用本地 db。bars 表是唯一价格真相源：
回测与实盘选股读同一张表，保证口径一致。

成交量口径警告: 任何量能类信号只能用这里的 yfinance 数据（全市场合并量），
绝不能用 Alpaca 免费 IEX feed 的量（只占全市场约 2-3%）。
"""

from __future__ import annotations

import time
from datetime import datetime, timedelta
from typing import Dict, Iterable, List, Optional

import pandas as pd

from . import db


def today_str() -> str:
    return datetime.now().astimezone().strftime("%Y-%m-%d")


def upsert_df(symbol: str, df: pd.DataFrame, source: str = "yfinance") -> int:
    """写入/刷新一个标的的日线（index=日期, 列 open/high/low/close/volume）。
    只更新价格列, 保留 membership 标签（in_universe/screened_rank/held）。"""
    now = time.time()
    rows = []
    for ts, r in df.iterrows():
        if pd.isna(r["close"]):
            continue
        rows.append(
            (
                symbol.upper(),
                pd.Timestamp(ts).strftime("%Y-%m-%d"),
                float(r["open"]),
                float(r["high"]),
                float(r["low"]),
                float(r["close"]),
                float(r["volume"] or 0.0),
                source,
                now,
            )
        )
    if rows:
        db.executemany(
            "INSERT INTO bars (symbol, date, open, high, low, close, volume, source, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(symbol, date) DO UPDATE SET "
            "  open = excluded.open, high = excluded.high, low = excluded.low, "
            "  close = excluded.close, volume = excluded.volume, "
            "  source = excluded.source, updated_at = excluded.updated_at",
            rows,
        )
    return len(rows)


def read_df(symbol: str, start: str = "2000-01-01", end: str = "2100-01-01") -> pd.DataFrame:
    """读一个标的的日线 OHLCV DataFrame（升序, index=DatetimeIndex）。"""
    rows = db.query(
        "SELECT date, open, high, low, close, volume FROM bars "
        "WHERE symbol = ? AND date >= ? AND date <= ? AND close IS NOT NULL ORDER BY date",
        (symbol.upper(), start, end),
    )
    if not rows:
        return pd.DataFrame(columns=["open", "high", "low", "close", "volume"])
    df = pd.DataFrame([dict(r) for r in rows])
    df["date"] = pd.to_datetime(df["date"])
    return df.set_index("date")


def read_all(start: str = "2000-01-01", end: str = "2100-01-01") -> Dict[str, pd.DataFrame]:
    """一次性读全库日线 -> {symbol: df}。回测用（一次 SQL, 内存分组, 比逐标的快得多）。"""
    rows = db.query(
        "SELECT symbol, date, open, high, low, close, volume FROM bars "
        "WHERE date >= ? AND date <= ? AND close IS NOT NULL ORDER BY symbol, date",
        (start, end),
    )
    if not rows:
        return {}
    df = pd.DataFrame([dict(r) for r in rows])
    df["date"] = pd.to_datetime(df["date"])
    out: Dict[str, pd.DataFrame] = {}
    for sym, g in df.groupby("symbol"):
        out[sym] = g.drop(columns=["symbol"]).set_index("date")
    return out


def symbols_in_db() -> List[str]:
    return [r["symbol"] for r in db.query("SELECT DISTINCT symbol FROM bars ORDER BY symbol")]


def last_date(symbol: Optional[str] = None) -> Optional[str]:
    if symbol:
        row = db.query_one("SELECT MAX(date) d FROM bars WHERE symbol = ?", (symbol.upper(),))
    else:
        row = db.query_one("SELECT MAX(date) d FROM bars")
    return row["d"] if row else None


def _fetch_batch(symbols: List[str], start: str, end: str) -> Dict[str, pd.DataFrame]:
    """一次 yfinance 调用拉多标的完整 OHLCV -> {SYMBOL: df}。auto_adjust=True（复权）。"""
    import yfinance as yf

    yf_syms = {s.upper(): s.upper().replace(".", "-") for s in symbols if s}
    if not yf_syms:
        return {}
    raw = yf.download(
        list(yf_syms.values()), start=start, end=end, interval="1d",
        auto_adjust=True, progress=False, group_by="column",
    )
    if raw is None or getattr(raw, "empty", True):
        return {}
    multi = getattr(raw.columns, "nlevels", 1) > 1
    out: Dict[str, pd.DataFrame] = {}
    for sym, yfs in yf_syms.items():
        try:
            if multi:
                cols = {k.lower(): raw[k][yfs] for k in ("Open", "High", "Low", "Close", "Volume")}
            else:
                cols = {k.lower(): raw[k] for k in ("Open", "High", "Low", "Close", "Volume")}
        except (KeyError, IndexError):
            continue
        sub = pd.DataFrame(cols).dropna(subset=["close"])
        if len(sub):
            out[sym] = sub
    return out


def capture_batch(
    symbols: Iterable[str], lookback_days: int = 30, end: Optional[str] = None
) -> Dict:
    """增量批量捕获: 默认只拉最近 30 天补差（13 年存量已由 copy_bars 灌入）。
    分片 100 个/批, 避免 yfinance 单请求过大被限流。"""
    end = end or today_str()
    end_excl = (datetime.strptime(end, "%Y-%m-%d").date() + timedelta(days=1)).strftime("%Y-%m-%d")
    start = (datetime.strptime(end, "%Y-%m-%d").date() - timedelta(days=lookback_days)).strftime("%Y-%m-%d")
    uniq = list(dict.fromkeys(s.upper() for s in symbols if s))
    written = 0
    captured = 0
    failed: List[str] = []
    for i in range(0, len(uniq), 100):
        chunk = uniq[i : i + 100]
        try:
            bymap = _fetch_batch(chunk, start, end_excl)
        except Exception:  # noqa: BLE001 — 单批失败不中止整轮
            failed.extend(chunk)
            continue
        for sym, df in bymap.items():
            written += upsert_df(sym, df, source="yfinance_batch")
            captured += 1
        failed.extend([s for s in chunk if s not in bymap])
    return {"symbols": len(uniq), "captured": captured, "bars_written": written,
            "failed": failed[:50], "start": start, "end": end}


def mark_membership(
    symbol: str, date: str, *, in_universe: bool = False,
    screened_rank: Optional[int] = None, held: bool = False,
) -> None:
    """打时点成员标记（保留价格列）。记录「筛过但放弃」的名字以消除幸存者偏差。"""
    db.execute(
        "INSERT INTO bars (symbol, date, in_universe, screened_rank, held, updated_at) "
        "VALUES (?, ?, ?, ?, ?, ?) "
        "ON CONFLICT(symbol, date) DO UPDATE SET "
        "  in_universe = excluded.in_universe, screened_rank = excluded.screened_rank, "
        "  held = excluded.held",
        (symbol.upper(), date, 1 if in_universe else 0, screened_rank, 1 if held else 0, time.time()),
    )
