"""每日候选管道: 流动性门 → 形态检测 → 打分排序 → 行业上限 → top-K → plans 表。

与回测器共用 setups.build_context / regime.evaluate, 保证实盘和回测同一套规则。
"""

from __future__ import annotations

import json
import time
from dataclasses import asdict, dataclass

import pandas as pd

from .. import config
from ..core import db
from ..data import bars, universe
from . import regime
from .setups import SETUPS, build_context


@dataclass
class Candidate:
    symbol: str
    setup: str
    score: float
    signal_close: float
    stop_init: float
    target1: float
    target2: float
    sector: str
    reasons: list[str]
    features: dict


_STOP_MULTS = {
    "pullback_ma": lambda: config.STOP_ATR_MULT_PULLBACK,
    "breakout_volume": lambda: config.STOP_ATR_MULT_BREAKOUT,
    "oversold_snapback": lambda: config.STOP_ATR_MULT_SNAPBACK,
}


def liquidity_ok(df: pd.DataFrame, min_price: float | None = None,
                 min_dollar_vol: float | None = None) -> bool:
    """价格 ≥ $20 且 20 日均美元成交额 ≥ $50M（v1 验证过的门槛）。"""
    min_price = min_price if min_price is not None else config.MIN_PRICE
    min_dollar_vol = min_dollar_vol if min_dollar_vol is not None else config.MIN_DOLLAR_VOL
    if len(df) < 20:
        return False
    close = float(df["close"].iloc[-1])
    adv = float((df["close"].tail(20) * df["volume"].tail(20)).mean())
    return close >= min_price and adv >= min_dollar_vol


def scan(
    all_bars: dict[str, pd.DataFrame] | None = None,
    snap: regime.RegimeSnapshot | None = None,
    top_k: int | None = None,
    held_symbols: set[str] | None = None,
    held_sectors: dict[str, int] | None = None,
) -> list[Candidate]:
    """跑一轮全宇宙扫描, 返回按分数排序、已做行业去集中化的候选。

    held_symbols/held_sectors: 现有持仓（跳过已持有的名字, 行业上限算上存量）。
    """
    if all_bars is None:
        cutoff = (pd.Timestamp.now() - pd.Timedelta(days=420)).strftime("%Y-%m-%d")
        all_bars = bars.read_all(start=cutoff)
    spy = all_bars.get("SPY")
    if spy is None or len(spy) < 200:
        return []
    if snap is None:
        snap = regime.evaluate(spy.tail(260))
    if snap.state == "risk_off" or not snap.allowed_setups:
        return []

    sector_map = universe.sectors()
    held_symbols = held_symbols or set()
    sector_counts: dict[str, int] = dict(held_sectors or {})
    bench_close = spy["close"]

    raw: list[Candidate] = []
    for sym, df in all_bars.items():
        if sym in held_symbols or sym == "SPY":
            continue
        if len(df) < 210 or not liquidity_ok(df):
            continue
        ctx = build_context(sym, df, bench_close)
        if ctx is None or ctx.atr14 is None or ctx.atr14 <= 0:
            continue
        for key in snap.allowed_setups:
            name, fn = SETUPS[key]
            res = fn(ctx, _STOP_MULTS[key]())
            if not res.matched or not res.levels.get("stop"):
                continue
            stop = float(res.levels["stop"])
            if stop >= ctx.close:
                continue
            risk = ctx.close - stop
            raw.append(
                Candidate(
                    symbol=sym,
                    setup=key,
                    score=res.score,
                    signal_close=round(ctx.close, 2),
                    stop_init=round(stop, 2),
                    target1=round(ctx.close + config.TARGET1_R * risk, 2),
                    target2=round(ctx.close + config.TARGET2_R * risk, 2),
                    sector=sector_map.get(sym, "Unknown"),
                    reasons=res.reasons,
                    features={
                        "rsi14": ctx.rsi14,
                        "atr14": ctx.atr14,
                        "rs_63d": ctx.rs_rating_63d,
                        "ma50": ctx.ma50,
                        "ma200": ctx.ma200,
                        "vol_ratio": res.levels.get("vol_ratio"),
                        "regime": snap.state,
                    },
                )
            )

    # 每个标的只留最高分的一个 setup
    best: dict[str, Candidate] = {}
    for c in raw:
        if c.symbol not in best or c.score > best[c.symbol].score:
            best[c.symbol] = c

    # 按分数排序 + 行业上限（存量持仓也计入）
    ranked = sorted(best.values(), key=lambda c: c.score, reverse=True)
    top_k = top_k if top_k is not None else config.MAX_NEW_ENTRIES_PER_DAY
    out: list[Candidate] = []
    for c in ranked:
        if len(out) >= top_k:
            break
        if sector_counts.get(c.sector, 0) >= config.MAX_SECTOR_POSITIONS:
            continue
        sector_counts[c.sector] = sector_counts.get(c.sector, 0) + 1
        out.append(c)
    return out


def write_plans(cands: list[Candidate], trade_date: str, auto_approve: bool) -> list[int]:
    """把候选写入 plans 表（幂等: 同日同标的不重复）。返回 plan id 列表。"""
    ids: list[int] = []
    for c in cands:
        exists = db.query_one(
            "SELECT id FROM plans WHERE trade_date = ? AND symbol = ?", (trade_date, c.symbol)
        )
        if exists:
            ids.append(exists["id"])
            continue
        cur = db.execute(
            "INSERT INTO plans (trade_date, symbol, setup, signal_close, stop_init, target1, target2, "
            "score, sector, status, features_json, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                trade_date, c.symbol, c.setup, c.signal_close, c.stop_init, c.target1, c.target2,
                c.score, c.sector, "approved" if auto_approve else "proposed",
                json.dumps({"reasons": c.reasons, **c.features}, ensure_ascii=False), time.time(),
            ),
        )
        ids.append(cur.lastrowid)
    return ids
