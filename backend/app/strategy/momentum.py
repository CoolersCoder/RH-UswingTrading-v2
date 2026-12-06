"""波段观察池 —— 「短期上下波动大 + 基本面好/有潜力」(2026-12 按用户定义重构)。纯函数, 不联网。

用户对「动能」的定义: 天/周级别振幅大, 但公司基本面要好或潜力好 —— 在好公司身上做波动,
跌下来接、弹上去卖。不是趋势动量 (不要求正在上涨)。
  1. 能交易: 价 ≥ POOL_MIN_PRICE 且 20 日均成交额 ≥ POOL_MIN_DOLLAR_VOL
  2. 波动大: ATR14/close ≥ POOL_MIN_ATR_PCT
  3. 基本面门槛: data/fundamentals.gate (成长为主 + 质量底线), 由 services 层取数后传入
  4. 排序 (权重事先定死): 35% 波动 (ATR%) + 25% 成交量 (股) + 20% 营收增速 + 20% 近 90 天分析师净上调
  5. 行业上限: 同一细分行业 (yfinance industry, 如 Semiconductors) ≤ max_per_sector

只产出观察名单; 是否进实盘由回测 (SEC 时点财报) + 前向记分卡裁决。
"""

from __future__ import annotations

from dataclasses import asdict, dataclass

import numpy as np
import pandas as pd

from .. import config
from .indicators import atr as atr_fn
from .indicators import sma as sma_fn

# 排序权重 (事先定死, 不做网格挖参)
# 2026-12-06 加入成交额: 用户的原型是 NVDA/INTC —— 成交量巨大 + 波动大, 只看 ATR% 会偏向中小盘
# 2026-12-06 用户「去掉成交金额」: 排序里的成交额换成成交量 (股数)
_WEIGHTS = {"atr_pct": 0.35, "avgvol20_m": 0.25, "rev_growth": 0.20, "net_upgrades_90d": 0.20}


@dataclass
class WatchItem:
    symbol: str
    score: float  # 0-100, 池内横截面百分位加权
    close: float
    sector: str
    features: dict

    def to_dict(self) -> dict:
        return asdict(self)


def _ret(close: pd.Series, n: int) -> float | None:
    if len(close) <= n:
        return None
    return float(close.iloc[-1] / close.iloc[-1 - n] - 1)


def symbol_features(df: pd.DataFrame, spy_close: pd.Series) -> dict | None:
    """单标的动能/流动性/波动特征。数据不足返回 None。"""
    # 20 根就够算 ATR14/ADV20 —— 新上市热门股 (如上市 2-3 周的 ANT) 也要能进池; rs126 等不够长时为 None
    if df is None or len(df) < 20:
        return None
    close = df["close"]
    c = float(close.iloc[-1])
    if c <= 0:
        return None
    atr14 = atr_fn(df, 14).iloc[-1]
    ma20 = sma_fn(close, 20).iloc[-1]
    ma50 = sma_fn(close, 50).iloc[-1]
    adv20 = float((close.tail(20) * df["volume"].tail(20)).mean())
    vol50 = float(df["volume"].tail(50).mean())
    vol5 = float(df["volume"].tail(5).mean())
    high_252 = float(close.tail(252).max())
    spy = spy_close.reindex(close.index).ffill()
    rng5 = ((df["high"] - df["low"]) / df["close"]).tail(5).mean()
    out = {
        "close": round(c, 2),
        "range5_pct": round(float(rng5), 4) if pd.notna(rng5) else None,
        "adv20_musd": round(adv20 / 1e6, 1),
        "avgvol20_m": round(float(df["volume"].tail(20).mean()) / 1e6, 2),
        "atr_pct": round(float(atr14) / c, 4) if pd.notna(atr14) else None,
        "atr14": round(float(atr14), 3) if pd.notna(atr14) else None,
        "above_ma20": bool(pd.notna(ma20) and c > ma20),
        "above_ma50": bool(pd.notna(ma50) and c > ma50),
        "pct_from_52w_high": round(1 - c / high_252, 4) if high_252 > 0 else None,
        "vol_surge": round(vol5 / vol50, 2) if vol50 > 0 else None,
        "chg_1d": _ret(close, 1),
    }
    for n in (21, 63, 126):
        r, rs = _ret(close, n), _ret(spy.dropna(), n)
        out[f"rs{n}"] = round(r - rs, 4) if r is not None and rs is not None else None
    return out


def in_pool(f: dict, min_price: float | None = None, min_dollar_vol: float | None = None,
            min_atr_pct: float | None = None) -> bool:
    min_price = config.POOL_MIN_PRICE if min_price is None else min_price
    min_dollar_vol = config.POOL_MIN_DOLLAR_VOL if min_dollar_vol is None else min_dollar_vol
    min_atr_pct = config.POOL_MIN_ATR_PCT if min_atr_pct is None else min_atr_pct
    min_shares = config.POOL_MIN_SHARE_VOL
    return (f["close"] >= min_price and f["adv20_musd"] * 1e6 >= min_dollar_vol
            and (f["atr_pct"] or 0) >= min_atr_pct
            and (not min_shares or (f.get("avgvol20_m") or 0) * 1e6 >= min_shares))


def _pct_rank(vals: list[float | None]) -> np.ndarray:
    """横截面百分位 (0-1); None 记 0。"""
    s = pd.Series([np.nan if v is None else v for v in vals], dtype=float)
    return s.rank(pct=True).fillna(0).to_numpy()


def rank_pool(rows: dict[str, dict]) -> dict[str, float]:
    """池内综合分 (0-100): rows[sym] 需含 atr_pct / rev_growth / net_upgrades_90d。"""
    syms = list(rows)
    if not syms:
        return {}
    total = sum(w * _pct_rank([rows[s].get(k) for s in syms]) for k, w in _WEIGHTS.items())
    return {s: round(float(total[i]) * 100, 1) for i, s in enumerate(syms)}


def liquid_volatile(all_bars: dict[str, pd.DataFrame],
                    exclude: set[str] | None = None) -> dict[str, dict]:
    """第 1-2 关: 能交易 + 波动大。返回 {sym: features}。"""
    exclude = exclude or set()
    spy = all_bars.get("SPY")
    if spy is None or len(spy) < 130:
        return {}
    feats: dict[str, dict] = {}
    for sym, df in all_bars.items():
        if sym in exclude or sym == "SPY" or sym.startswith("^"):
            continue
        f = symbol_features(df, spy["close"])
        if f and in_pool(f):
            feats[sym] = f
    return feats


def build_watchlist(all_bars: dict[str, pd.DataFrame], sector_map: dict[str, str],
                    fundamentals: dict[str, dict] | None = None, n: int | None = None,
                    exclude: set[str] | None = None, max_per_sector: int = 3,
                    gate=None) -> tuple[list[WatchItem], dict]:
    """返回 (观察名单, 池统计)。fundamentals=None 时跳过基本面门槛 (仅测试/降级用)。
    gate: 基本面门槛函数 (f) -> (ok, reasons); 默认 data.fundamentals.gate。"""
    n = config.WATCHLIST_N if n is None else n
    if gate is None:
        from ..data.fundamentals import gate as gate  # noqa: PLW0127
    feats = liquid_volatile(all_bars, exclude)
    stats = {"pool_size": len(feats), "pool": sorted(feats)}
    rows: dict[str, dict] = {}
    rejected: dict[str, list[str]] = {}
    for sym, f in feats.items():
        fd = (fundamentals or {}).get(sym) if fundamentals is not None else {}
        if fundamentals is not None:
            ok, why = gate(fd)
            if not ok:
                rejected[sym] = why
                continue
        rows[sym] = {**f, "rev_growth": (fd or {}).get("rev_growth"),
                     "net_upgrades_90d": (fd or {}).get("net_upgrades_90d"), "fund": fd or {}}
    scores = rank_pool(rows)
    ranked = sorted(scores, key=lambda s: scores[s], reverse=True)
    out: list[WatchItem] = []
    per_sector: dict[str, int] = {}
    for sym in ranked:
        if len(out) >= n:
            break
        fd = rows[sym]["fund"]
        # 优先用 yfinance 行业 (全池同一套命名); S&P 的 GICS 名 "Information Technology" 与
        # yfinance 的 "Technology" 不同名, 混用会让行业上限失效 (2026-12-05 实测 6 只科技股入选)
        sec = fd.get("sector") or sector_map.get(sym) or "Unknown"
        # 上限按细分行业算 (2026-12-06 用户决定): 半导体/软件/云各自 ≤ max_per_sector,
        # 不把所有科技股算一个行业挤掉 NVDA; 没有细分行业数据时退回大行业
        cap_key = fd.get("industry") or sec
        if per_sector.get(cap_key, 0) >= max_per_sector:
            continue
        per_sector[cap_key] = per_sector.get(cap_key, 0) + 1
        feat = {k: v for k, v in rows[sym].items() if k != "fund"}
        out.append(WatchItem(symbol=sym, score=scores[sym], close=feats[sym]["close"], sector=sec,
                             features={**feat, "fundamentals": fd}))
    stats.update({"fund_passed": len(rows), "fund_rejected": len(rejected),
                  "fund_reject_reasons": rejected})
    return out, stats


def theme_strength(all_bars: dict[str, pd.DataFrame], etfs: dict[str, str]) -> list[dict]:
    """板块/主题 ETF 强弱榜 (技术面): 按 21 日相对 SPY 超额降序。"""
    spy = all_bars.get("SPY")
    if spy is None:
        return []
    rows = []
    for sym, label in etfs.items():
        f = symbol_features(all_bars.get(sym), spy["close"]) if sym in all_bars else None
        if not f:
            continue
        rows.append({"etf": sym, "theme": label, "rs21": f["rs21"], "rs63": f["rs63"],
                     "above_ma50": f["above_ma50"], "vol_surge": f["vol_surge"]})
    rows.sort(key=lambda r: (r["rs21"] if r["rs21"] is not None else -9), reverse=True)
    return rows
