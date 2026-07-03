import numpy as np
import pandas as pd

from app.strategy.indicators import atr, rsi, sma, relative_strength_rating


def _df(closes, highs=None, lows=None):
    closes = pd.Series(closes, dtype=float)
    return pd.DataFrame({
        "open": closes,
        "high": pd.Series(highs, dtype=float) if highs is not None else closes,
        "low": pd.Series(lows, dtype=float) if lows is not None else closes,
        "close": closes,
        "volume": pd.Series(np.ones(len(closes)) * 1e6),
    })


def test_sma_basic():
    s = pd.Series([1, 2, 3, 4, 5], dtype=float)
    out = sma(s, 3)
    assert np.isnan(out.iloc[1])
    assert out.iloc[2] == 2.0
    assert out.iloc[4] == 4.0


def test_rsi_monotonic_up_is_100():
    s = pd.Series(np.arange(1, 40, dtype=float))
    assert rsi(s, 14).iloc[-1] == 100.0


def test_rsi_monotonic_down_is_0():
    s = pd.Series(np.arange(40, 1, -1, dtype=float))
    assert rsi(s, 14).iloc[-1] < 1e-9


def test_rsi_range():
    rng = np.random.default_rng(7)
    s = pd.Series(100 + np.cumsum(rng.normal(0, 1, 200)))
    out = rsi(s, 14).dropna()
    assert ((out >= 0) & (out <= 100)).all()


def test_atr_constant_range():
    # 每日高低差恒为 2, 无跳空 -> ATR 收敛于 2
    n = 100
    closes = np.full(n, 50.0)
    df = _df(closes, highs=closes + 1, lows=closes - 1)
    assert abs(atr(df, 14).iloc[-1] - 2.0) < 0.01


def test_relative_strength_rating():
    idx = pd.date_range("2024-01-01", periods=100, freq="B")
    stock = pd.Series(np.linspace(100, 150, 100), index=idx)  # +50%
    bench = pd.Series(np.linspace(100, 110, 100), index=idx)  # +10%
    rs = relative_strength_rating(stock, bench, lookback=63)
    assert rs is not None and rs > 0
