import numpy as np
import pandas as pd

from app.strategy.setups import build_context, setup_breakout_volume, setup_pullback_to_ma


def _mk_df(closes, volumes=None):
    closes = pd.Series(closes, dtype=float)
    n = len(closes)
    vol = pd.Series(volumes, dtype=float) if volumes is not None else pd.Series(np.full(n, 1e6))
    idx = pd.date_range("2024-01-01", periods=n, freq="B")
    df = pd.DataFrame({
        "open": closes.values, "high": closes.values * 1.005,
        "low": closes.values * 0.995, "close": closes.values, "volume": vol.values,
    }, index=idx)
    return df


def test_pullback_triggers_on_dip_in_uptrend():
    # 220 天 +0.3%/日上升趋势, 然后 7 天 -0.4%/日温和回踩 (RSI 落入 [35,55])
    up = 100 * (1.003 ** np.arange(220))
    dip = up[-1] * (0.996 ** np.arange(1, 8))
    df = _mk_df(np.concatenate([up, dip]))
    ctx = build_context("TST", df)
    assert ctx is not None
    res = setup_pullback_to_ma(ctx)
    assert res.matched, res.reasons
    assert res.levels["stop"] is not None and res.levels["stop"] < ctx.close


def test_pullback_rejects_downtrend():
    down = 100 * (0.997 ** np.arange(260))
    ctx = build_context("TST", _mk_df(down))
    assert ctx is not None
    assert not setup_pullback_to_ma(ctx).matched


def test_breakout_triggers_on_volume_surge():
    # 平缓上升 250 天, 最后一天 +3% 放量 3x
    up = 100 * (1.002 ** np.arange(250))
    closes = np.concatenate([up, [up[-1] * 1.03]])
    vols = np.concatenate([np.full(250, 1e6), [3e6]])
    ctx = build_context("TST", _mk_df(closes, vols))
    assert ctx is not None
    res = setup_breakout_volume(ctx)
    assert res.matched, res.reasons
    assert res.levels["vol_ratio"] >= 1.4


def test_breakout_rejects_low_volume():
    up = 100 * (1.002 ** np.arange(250))
    closes = np.concatenate([up, [up[-1] * 1.03]])
    vols = np.full(251, 1e6)  # 无放量
    ctx = build_context("TST", _mk_df(closes, vols))
    assert not setup_breakout_volume(ctx).matched


def test_build_context_insufficient_data():
    assert build_context("TST", _mk_df(np.full(30, 100.0))) is None
