"""大盘状态门测试: 200DMA 三态 + 派发日计数。"""

import numpy as np
import pandas as pd

from app.strategy.regime import evaluate, _distribution_days


def _spy(closes, vols=None):
    closes = pd.Series(closes, dtype=float)
    n = len(closes)
    vol = pd.Series(vols, dtype=float) if vols is not None else pd.Series(np.full(n, 1e9))
    idx = pd.date_range("2024-01-01", periods=n, freq="B")
    return pd.DataFrame({"open": closes.values, "high": closes.values,
                         "low": closes.values, "close": closes.values,
                         "volume": vol.values}, index=idx)


def test_risk_on_when_above_mas():
    spy = _spy(100 * (1.001 ** np.arange(260)))
    snap = evaluate(spy, max_positions=8, dist_throttle=5)
    assert snap.state == "risk_on"
    assert snap.max_positions_allowed == 8
    assert "breakout_volume" in snap.allowed_setups


def test_risk_off_below_200dma(monkeypatch):
    from app import config

    monkeypatch.setattr(config, "REGIME_SPY200_GATE", True)
    up = 100 * (1.001 ** np.arange(210))
    crash = up[-1] * (0.985 ** np.arange(1, 51))  # 连跌到 200DMA 下方
    snap = evaluate(_spy(np.concatenate([up, crash])), max_positions=8)
    assert snap.state == "risk_off"
    assert snap.max_positions_allowed == 0
    assert snap.allowed_setups == []
    # 硬闸关闭 (用户 2026-12-06): 破 200 日线降为 caution, 只做低吸, 仓位减半
    monkeypatch.setattr(config, "REGIME_SPY200_GATE", False)
    snap = evaluate(_spy(np.concatenate([up, crash])), max_positions=8)
    assert snap.state == "caution"
    assert snap.max_positions_allowed == 4
    assert snap.allowed_setups == ["pullback_ma", "oversold_snapback"]
    # 完全关闭大盘过滤: 永远 risk_on, 含突破
    monkeypatch.setattr(config, "REGIME_FILTER_ENABLED", False)
    snap = evaluate(_spy(np.concatenate([up, crash])), max_positions=8)
    assert snap.state == "risk_on" and snap.max_positions_allowed == 8
    assert "breakout_volume" in snap.allowed_setups


def test_caution_on_distribution_days():
    # 站上均线但 25 日内 6 个放量下跌日 → caution
    n = 260
    closes = list(100 * (1.002 ** np.arange(n)))
    vols = [1e9] * n
    for k, i in enumerate(range(n - 24, n - 24 + 12, 2)):  # 6 个派发日
        closes[i] = closes[i - 1] * 0.996  # -0.4%
        vols[i] = 1.5e9  # 放量
    snap = evaluate(_spy(closes, vols), max_positions=8, dist_throttle=5)
    assert snap.dist_days_25 >= 5
    assert snap.state == "caution"
    assert snap.max_positions_allowed == 4
    assert "breakout_volume" not in snap.allowed_setups


def test_distribution_day_counting():
    closes = [100, 99.5, 99.6, 99.0, 99.1]  # 两个下跌日 (-0.5%, -0.6%)
    vols = [1e9, 1.2e9, 1.0e9, 0.8e9, 1.0e9]  # 只有第一个放量
    df = _spy(closes, vols)
    count, days = _distribution_days(df, lookback=4)
    assert count == 1


def test_unknown_when_insufficient_data():
    snap = evaluate(_spy(np.full(100, 100.0)))
    assert snap.state == "unknown"
