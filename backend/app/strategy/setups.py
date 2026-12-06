"""波段 Setup 检测（v2 只保留两套经过验证的做多形态）。

移植自 RH-UswingTrader services/api/app/screener/setups.py，裁剪为:
- pullback_ma   回踩均线（上升趋势内的低吸）
- breakout_volume 放量突破（20 日新高 + 1.4× 均量）

每个 setup 是纯函数: (SymbolContext) -> SetupResult。
SymbolContext 由 build_context() 从 OHLCV + 基准预计算，回测与实盘共用同一套代码。
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from .. import config
from .indicators import atr, rsi, sma

_WEEK_52 = 252
_VOL_AVG = 50
_BREAKOUT_LOOKBACK = 20


@dataclass
class SymbolContext:
    symbol: str
    close: float
    prev_close: float
    ma20: float | None
    ma50: float | None
    ma200: float | None
    rsi14: float | None
    atr14: float | None
    high_52w: float
    low_52w: float
    prior_high_20: float | None  # 不含当根的前 20 日最高收盘
    avg_vol_50: float | None
    last_vol: float
    rs_rating_63d: float | None  # 相对 SPY 的 63 日超额收益
    bars: int
    ma200_slope_pct: float | None = None  # 200MA 相对 ~21 交易日前的变化% (龙头形态用)


@dataclass
class SetupResult:
    key: str
    name: str
    matched: bool
    score: float  # 0-100 强度
    reasons: list[str] = field(default_factory=list)
    levels: dict = field(default_factory=dict)


def _safe(v) -> float | None:
    if v is None:
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return None if (pd.isna(f) or np.isinf(f)) else f


def build_context(
    symbol: str, df: pd.DataFrame, benchmark_close: pd.Series | None = None
) -> SymbolContext | None:
    """从 OHLCV 预计算一个标的的 setup 上下文。数据不足返回 None。"""
    if df is None or len(df) < 60:
        return None
    close = df["close"]
    vol = df["volume"]

    ma200_series = sma(close, 200)
    ma200_slope = None
    if len(ma200_series.dropna()) > 21:
        now = _safe(ma200_series.iloc[-1])
        prev = _safe(ma200_series.iloc[-22])
        if now is not None and prev:
            ma200_slope = float((now - prev) / prev * 100.0)

    window_52 = close.tail(_WEEK_52)
    prior_high_20 = (
        _safe(close.iloc[-(_BREAKOUT_LOOKBACK + 1):-1].max())
        if len(close) > _BREAKOUT_LOOKBACK
        else None
    )

    rs_rating = None
    if benchmark_close is not None and len(benchmark_close) > 0:
        ac, ab = close.align(benchmark_close, join="inner")
        if len(ac) > 63:
            sret = ac.iloc[-1] / ac.iloc[-64] - 1.0
            bret = ab.iloc[-1] / ab.iloc[-64] - 1.0
            if not (pd.isna(sret) or pd.isna(bret)):
                rs_rating = float(sret - bret)

    return SymbolContext(
        symbol=symbol.upper(),
        close=float(close.iloc[-1]),
        prev_close=float(close.iloc[-2]),
        ma20=_safe(sma(close, 20).iloc[-1]),
        ma50=_safe(sma(close, 50).iloc[-1]),
        ma200=_safe(sma(close, 200).iloc[-1]),
        rsi14=_safe(rsi(close, 14).iloc[-1]),
        atr14=_safe(atr(df, 14).iloc[-1]),
        high_52w=float(window_52.max()),
        low_52w=float(window_52.min()),
        prior_high_20=prior_high_20,
        avg_vol_50=_safe(vol.tail(_VOL_AVG).mean()),
        last_vol=float(vol.iloc[-1]),
        rs_rating_63d=rs_rating,
        bars=len(df),
        ma200_slope_pct=ma200_slope,
    )


def _atr_stop(ctx: SymbolContext, mult: float) -> float | None:
    if ctx.atr14 is None:
        return None
    return round(ctx.close - mult * ctx.atr14, 2)


def _uptrend(ctx: SymbolContext) -> bool:
    if not config.REQUIRE_TREND:  # 2026-12-06 用户: 去掉趋势条件 (大跌就是机会)
        return ctx.ma50 is not None and ctx.ma200 is not None
    return (
        ctx.ma50 is not None
        and ctx.ma200 is not None
        and ctx.close > ctx.ma50 > ctx.ma200
    )


def setup_pullback_to_ma(ctx: SymbolContext, stop_mult: float = 1.5) -> SetupResult:
    """回踩均线：上升趋势中价格回踩 20/50MA 附近、RSI 回落但未破势，低吸机会。"""
    matched = False
    reasons: list[str] = []
    score = 0.0
    near_ma = None
    if _uptrend(ctx) and ctx.ma20 is not None:
        dist20 = abs(ctx.close / ctx.ma20 - 1) if ctx.ma20 else 1
        dist50 = abs(ctx.close / ctx.ma50 - 1) if ctx.ma50 else 1
        near = min(dist20, dist50)
        near_ma = "20MA" if dist20 <= dist50 else "50MA"
        rsi_ok = ctx.rsi14 is not None and 35 <= ctx.rsi14 <= 55
        if near <= 0.03 and rsi_ok:
            matched = True
            reasons.append(
                f"{'上升趋势中' if config.REQUIRE_TREND else ''}回踩 {near_ma}（距 {near*100:.1f}%），RSI={ctx.rsi14:.0f} 健康回落"
            )
            score = round(
                max(0, (0.03 - near) / 0.03) * 60 + (1 - abs(ctx.rsi14 - 42) / 20) * 40, 1
            )
            score = float(min(100, max(0, score)))
    if not matched:
        reasons.append("非回踩形态或趋势不成立")
    return SetupResult(
        key="pullback_ma",
        name="回踩均线",
        matched=matched,
        score=score,
        reasons=reasons,
        levels={
            "near_ma": near_ma,
            "ma20": ctx.ma20,
            "ma50": ctx.ma50,
            "stop": _atr_stop(ctx, stop_mult),
        },
    )


def setup_breakout_volume(ctx: SymbolContext, stop_mult: float = 2.0) -> SetupResult:
    """放量突破：收盘创近 20 日新高且量 > 1.4 倍 50 日均量，且处上升趋势。"""
    matched = False
    reasons: list[str] = []
    score = 0.0
    vol_ratio = None
    if ctx.prior_high_20 is not None and ctx.avg_vol_50 and ctx.avg_vol_50 > 0:
        new_high = ctx.close >= ctx.prior_high_20
        vol_ratio = ctx.last_vol / ctx.avg_vol_50
        if new_high and vol_ratio >= 1.4 and _uptrend(ctx):
            matched = True
            reasons.append(
                f"收盘 {ctx.close:.2f} 突破近 20 日高点 {ctx.prior_high_20:.2f}，"
                f"量能 {vol_ratio:.1f}× 均量"
            )
            score = float(min(100, 50 + (vol_ratio - 1.4) * 50))
        elif new_high and vol_ratio >= 1.4:
            reasons.append("放量新高但趋势结构未确认（需 价>50MA>200MA）")
        elif new_high:
            reasons.append(f"创新高但量能不足（{vol_ratio:.1f}×，需 ≥1.4×）—假突破风险")
        else:
            reasons.append("未创近 20 日新高")
    else:
        reasons.append("数据不足")
    return SetupResult(
        key="breakout_volume",
        name="放量突破",
        matched=matched,
        score=round(score, 1),
        reasons=reasons,
        levels={
            "breakout_level": ctx.prior_high_20,
            "vol_ratio": round(vol_ratio, 2) if vol_ratio else None,
            "stop": _atr_stop(ctx, stop_mult),
        },
    )


def setup_oversold_snapback(ctx: SymbolContext, stop_mult: float = 2.5) -> SetupResult:
    """超跌反弹：长期趋势(>200MA)内的深度超跌 (RSI14 ≤ 32)，均值回归买点。

    不要求 >50MA —— 深回调常刺穿 50MA, 那正是买点。止损更宽 (默认 2.5×ATR)。
    """
    matched = False
    reasons: list[str] = []
    score = 0.0
    long_trend = ctx.ma200 is not None and (ctx.close > ctx.ma200 or not config.REQUIRE_TREND)
    if long_trend and ctx.rsi14 is not None and ctx.rsi14 <= 32:
        matched = True
        score = round(min(100, max(0, (32 - ctx.rsi14) / 32 * 100)), 1)
        reasons.append(f"200 日趋势内深度超跌 RSI={ctx.rsi14:.0f}，均值回归买点")
    elif long_trend:
        reasons.append(f"RSI={ctx.rsi14:.0f} 未达超跌阈值 (≤32)")
    else:
        reasons.append("不在 200 日趋势上方，禁做均值回归")
    return SetupResult(
        key="oversold_snapback",
        name="超跌反弹",
        matched=matched,
        score=score,
        reasons=reasons,
        levels={"ma200": ctx.ma200, "rsi14": ctx.rsi14, "stop": _atr_stop(ctx, stop_mult)},
    )


# ---------------- 强势龙头形态 (移植自 RH-UswingTrader) ----------------
# 注意: 这三套只用于「影子轨道」前向观测 (docs/strategy.md#强势龙头影子检验),
# 刻意不进主 SETUPS —— 实盘交易永不触发, 避免污染 Phase 2 记分卡。


def setup_trend_template(ctx: SymbolContext, stop_mult: float = 2.0) -> SetupResult:
    """Minervini 趋势模板: 7 条强势结构满足 ≥6 视为成立, 满足越多分越高。"""
    checks: list[tuple[str, bool]] = [
        ("价>50MA", ctx.ma50 is not None and ctx.close > ctx.ma50),
        ("价>200MA", ctx.ma200 is not None and ctx.close > ctx.ma200),
        ("50MA>200MA", ctx.ma50 is not None and ctx.ma200 is not None and ctx.ma50 > ctx.ma200),
        ("200MA上行", ctx.ma200_slope_pct is not None and ctx.ma200_slope_pct > 0),
        ("距52周低>30%", ctx.low_52w > 0 and (ctx.close / ctx.low_52w - 1) > 0.30),
        ("距52周高<25%", ctx.high_52w > 0 and (1 - ctx.close / ctx.high_52w) < 0.25),
        ("RS跑赢大盘", ctx.rs_rating_63d is not None and ctx.rs_rating_63d > 0),
    ]
    passed = [n for n, ok in checks if ok]
    n = len(passed)
    matched = n >= 6
    return SetupResult(
        key="trend_template",
        name="趋势模板",
        matched=matched,
        score=round(n / len(checks) * 100, 1),
        reasons=[f"满足 {n}/{len(checks)} 条: " + "、".join(passed)],
        levels={"ma50": ctx.ma50, "ma200": ctx.ma200, "stop": _atr_stop(ctx, stop_mult)},
    )


def setup_rs_leader(ctx: SymbolContext, stop_mult: float = 2.0) -> SetupResult:
    """RS 领先: 63 日相对 SPY 超额 ≥10% 且处上升趋势 (价>50MA>200MA)。"""
    matched = False
    reasons: list[str] = []
    score = 0.0
    if ctx.rs_rating_63d is not None:
        out_pct = ctx.rs_rating_63d * 100
        if out_pct >= 10.0 and _uptrend(ctx):
            matched = True
            score = float(min(100, 50 + min(out_pct, 50)))
            reasons.append(f"近 3 月跑赢 SPY {out_pct:.1f}%, 趋势向上 — 强势龙头")
        else:
            reasons.append(f"相对 SPY 超额 {out_pct:.1f}%" + ("" if _uptrend(ctx) else ", 趋势未确认"))
    else:
        reasons.append("缺基准数据, 无法评级")
    return SetupResult(
        key="rs_leader",
        name="RS领先",
        matched=matched,
        score=round(score, 1),
        reasons=reasons,
        levels={"stop": _atr_stop(ctx, stop_mult)},
    )


def setup_near_52w_high(ctx: SymbolContext, stop_mult: float = 2.0) -> SetupResult:
    """临近 52 周新高: 距高点 ≤5% 且处上升趋势 (George-Hwang 锚定效应)。"""
    matched = False
    reasons: list[str] = []
    score = 0.0
    pct = None
    if ctx.high_52w > 0:
        pct = (1 - ctx.close / ctx.high_52w) * 100
        if pct <= 5.0 and _uptrend(ctx):
            matched = True
            score = float(min(100, (5.0 - pct) / 5.0 * 100))
            reasons.append(f"距 52 周高点仅 {pct:.1f}%, 且 价>50MA>200MA")
        else:
            reasons.append(f"距 52 周高点 {pct:.1f}%" + ("" if _uptrend(ctx) else ", 趋势未确认"))
    return SetupResult(
        key="near_52w_high",
        name="临近52周高",
        matched=matched,
        score=round(score, 1),
        reasons=reasons,
        levels={"high_52w": round(ctx.high_52w, 2), "stop": _atr_stop(ctx, stop_mult)},
    )


# setup 注册表（key -> (名称, 函数)）
SETUPS = {
    "pullback_ma": ("回踩均线", setup_pullback_to_ma),
    "breakout_volume": ("放量突破", setup_breakout_volume),
    "oversold_snapback": ("超跌反弹", setup_oversold_snapback),
}

# 强势龙头形态注册表 (仅影子轨道使用, 严禁并入 SETUPS)
LEADER_SETUPS = {
    "rs_leader": ("RS领先", setup_rs_leader),
    "trend_template": ("趋势模板", setup_trend_template),
    "near_52w_high": ("临近52周高", setup_near_52w_high),
}


def run_all_setups(ctx: SymbolContext) -> list[SetupResult]:
    return [fn(ctx) for _, fn in SETUPS.values()]
