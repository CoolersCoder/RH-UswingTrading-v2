"""技术指标引擎 — 纯函数，作用于 pandas Series / OHLCV DataFrame。

移植自 RH-UswingTrader services/api/app/indicators/core.py（原样，仅收窄到 v2 用到的部分）。

设计原则:
- 全部为无副作用的纯函数，便于单元测试与回测复用。
- 指标口径对齐 TradingView 习惯（Wilder 平滑、Bollinger 用总体标准差 ddof=0）。
- 输出 pandas 对象，warmup 期为 NaN，由上层决定如何截断/下发。

OHLCV DataFrame 约定列名: open, high, low, close, volume（索引为时间戳，升序）。
"""

from __future__ import annotations

import pandas as pd

__all__ = [
    "sma",
    "ema",
    "rsi",
    "true_range",
    "atr",
    "relative_strength_rating",
]


def sma(series: pd.Series, length: int) -> pd.Series:
    """简单移动均线。"""
    return series.rolling(window=length, min_periods=length).mean()


def ema(series: pd.Series, length: int) -> pd.Series:
    """指数移动均线（adjust=False，对齐多数交易软件口径）。"""
    return series.ewm(span=length, adjust=False).mean()


def _wilder_rma(series: pd.Series, length: int) -> pd.Series:
    """Wilder 的递归移动平均（RMA），等价 ewm(alpha=1/length, adjust=False)。"""
    return series.ewm(alpha=1.0 / length, adjust=False).mean()


def rsi(series: pd.Series, length: int = 14) -> pd.Series:
    """相对强弱指标 RSI，采用 Wilder 平滑。范围 [0, 100]。"""
    delta = series.diff()
    gain = delta.clip(lower=0.0)
    loss = (-delta).clip(lower=0.0)

    avg_gain = _wilder_rma(gain, length)
    avg_loss = _wilder_rma(loss, length)

    rs = avg_gain / avg_loss
    out = 100.0 - (100.0 / (1.0 + rs))
    out = out.where(avg_loss != 0, 100.0)
    return out


def true_range(df: pd.DataFrame) -> pd.Series:
    """真实波幅 TR = max(H-L, |H-prevC|, |L-prevC|)。"""
    high = df["high"]
    low = df["low"]
    prev_close = df["close"].shift(1)
    ranges = pd.concat(
        [
            high - low,
            (high - prev_close).abs(),
            (low - prev_close).abs(),
        ],
        axis=1,
    )
    return ranges.max(axis=1)


def atr(df: pd.DataFrame, length: int = 14) -> pd.Series:
    """平均真实波幅 ATR，Wilder 平滑。用于止损与波动率筛选。"""
    tr = true_range(df)
    return _wilder_rma(tr, length)


def relative_strength_rating(
    close: pd.Series,
    benchmark_close: pd.Series,
    lookback: int = 63,
) -> float | None:
    """相对强度评级: (个股区间收益) - (基准区间收益)。>0 = 跑赢大盘。"""
    aligned_close, aligned_bench = close.align(benchmark_close, join="inner")
    if len(aligned_close) <= lookback:
        return None
    stock_ret = aligned_close.iloc[-1] / aligned_close.iloc[-1 - lookback] - 1.0
    bench_ret = aligned_bench.iloc[-1] / aligned_bench.iloc[-1 - lookback] - 1.0
    if pd.isna(stock_ret) or pd.isna(bench_ret):
        return None
    return float(stock_ret - bench_ret)
