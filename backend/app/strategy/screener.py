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
    min_shares = config.MIN_SHARE_VOL  # 2026-12-06 用户: 主策略也只做 20 日均量 ≥ 1000 万股
    if min_shares and float(df["volume"].tail(20).mean()) < min_shares:
        return False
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
    all_bars = universe.filter_main(all_bars)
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

    from ..data import earnings

    # 行业动量排名 (「新闻热点」的可回测孪生): 只在资金正在涌入的行业里选
    sec_ranks = sector_momentum_ranks(all_bars, universe.sectors())
    db.set_kv("sector_momentum", sec_ranks)  # 晨报解说用

    today = bars.today_str()
    raw: list[Candidate] = []
    for sym, df in all_bars.items():
        if sym in held_symbols or sym == "SPY":
            continue
        if len(df) < 210 or not liquidity_ok(df):
            continue
        # 财报黑名单: 财报前 N 天不入场 (跳空缺口是止损防不住的)
        if earnings.in_blackout(sym, today):
            continue
        ctx = build_context(sym, df, bench_close)
        if ctx is None or ctx.atr14 is None or ctx.atr14 <= 0:
            continue
        # 2026-12-06 用户: 只做高波动 (NVDA/INTC 型), 不要 KO/PFE 这类低波动防御股
        if config.MIN_ATR_PCT and ctx.atr14 / ctx.close < config.MIN_ATR_PCT:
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

    # 按分数排序 + 行业上限（存量持仓也计入）+ 相关性去聚集
    # GICS 行业防不住「同一个故事」(芯片=IT, 电力=公用, 机柜=工业, 实际全是 AI 交易),
    # 加一层 63 日收益相关性: 与任何持仓/已选候选相关系数 > 上限的直接跳过。
    ranked = sorted(best.values(), key=lambda c: c.score, reverse=True)
    top_k = top_k if top_k is not None else config.MAX_NEW_ENTRIES_PER_DAY
    accepted_syms: list[str] = list(held_symbols)
    out: list[Candidate] = []
    for c in ranked:
        if len(out) >= top_k:
            break
        if sector_counts.get(c.sector, 0) >= config.MAX_SECTOR_POSITIONS:
            continue
        mc = max_corr_against(c.symbol, accepted_syms, all_bars)
        if mc is not None and mc > config.MAX_PAIRWISE_CORR:
            continue
        if config.SECTOR_TOP_K > 0 and sec_ranks:
            rank = sec_ranks.get(c.sector)
            if rank is None or rank > config.SECTOR_TOP_K:
                continue
            c.features["sector_rank"] = rank
        sector_counts[c.sector] = sector_counts.get(c.sector, 0) + 1
        accepted_syms.append(c.symbol)
        c.features["max_corr_with_book"] = round(mc, 2) if mc is not None else None
        out.append(c)
    return out


def sector_momentum_ranks(all_bars: dict[str, pd.DataFrame],
                          sector_map: dict[str, str]) -> dict[str, int]:
    """行业动量排名: 各行业成员股 63 日相对 SPY 超额收益的中位数, 降序排名 (1=最强)。

    与回测 precompute 同一口径 (tests 对拍)。数据不足的标的自动跳过。"""
    spy = all_bars.get("SPY")
    if spy is None or len(spy) < 64:
        return {}
    spy_ret = float(spy["close"].iloc[-1] / spy["close"].iloc[-64] - 1)
    by_sector: dict[str, list[float]] = {}
    for sym, df in all_bars.items():
        sec = sector_map.get(sym)
        if not sec or sec == "Unknown" or df is None or len(df) < 64:
            continue
        rs = float(df["close"].iloc[-1] / df["close"].iloc[-64] - 1) - spy_ret
        by_sector.setdefault(sec, []).append(rs)
    import statistics

    scores = {sec: statistics.median(v) for sec, v in by_sector.items() if v}
    ranked = sorted(scores, key=lambda s: scores[s], reverse=True)
    return {sec: i + 1 for i, sec in enumerate(ranked)}


def corr63(a: pd.DataFrame, b: pd.DataFrame) -> float | None:
    """两标的近 63 日日收益的相关系数。数据不足返回 None。"""
    ra = a["close"].pct_change().tail(63)
    rb = b["close"].pct_change().tail(63)
    ra, rb = ra.align(rb, join="inner")
    if len(ra) < 40:
        return None
    v = ra.corr(rb)
    return None if pd.isna(v) else float(v)


def max_corr_against(symbol: str, others: list[str],
                     all_bars: dict[str, pd.DataFrame]) -> float | None:
    """symbol 与 others 中各标的的最大 63 日相关系数。无可比对象返回 None。"""
    df = all_bars.get(symbol)
    if df is None:
        return None
    worst: float | None = None
    for o in others:
        odf = all_bars.get(o)
        if odf is None:
            continue
        v = corr63(df, odf)
        if v is not None and (worst is None or v > worst):
            worst = v
    return worst


def write_plans(cands: list[Candidate], trade_date: str, auto_approve: bool,
                tier: int = 1) -> list[int]:
    """把候选写入 plans 表（幂等: 同日同标的不重复）。返回 plan id 列表。
    tier: 1 = 必买 (auto 模式自动批准); 2 = 可买可不买 (永远 proposed, 只能人工批准)。"""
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
                c.score, c.sector, "approved" if (auto_approve and tier == 1) else "proposed",
                json.dumps({"reasons": c.reasons, "tier": tier, **c.features}, ensure_ascii=False),
                time.time(),
            ),
        )
        ids.append(cur.lastrowid)
    return ids
