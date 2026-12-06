"""V1 成交量分布 / V2 锚定 VWAP 的向量化计算 (2026-12 价格结构检验)。"""

import numpy as np
import pandas as pd

from app.backtest.precompute import _avwap_gap, _volume_overhead


def _df(closes, vols=None, spread=0.01):
    c = np.asarray(closes, dtype=float)
    idx = pd.bdate_range("2025-01-01", periods=len(c))
    v = np.full(len(c), 1e6) if vols is None else np.asarray(vols, dtype=float)
    return pd.DataFrame({"open": c, "high": c * (1 + spread), "low": c * (1 - spread),
                         "close": c, "volume": v}, index=idx)


def test_overhead_heavy_when_price_fell_from_crowded_level():
    # 前 100 天在 105 附近成交 (整根K线落在 [100,110] 内), 后 20 天跌到 100 → 套牢盘很重
    df = _df([105] * 100 + [100] * 20)
    ov = _volume_overhead(df, window=120)
    assert np.isnan(ov[118]) and ov[-1] > 0.7
    # 一路新高: 上方没有成交 → 接近 0
    df2 = _df(np.linspace(50, 120, 130))
    assert _volume_overhead(df2, window=120)[-1] < 0.05


def test_avwap_anchor_and_expiry():
    closes = [100] * 60 + [110] * 5 + [104] * 5
    vols = [1e6] * 60 + [5e6] + [1e6] * 9
    df = _df(closes, vols)
    gap_open = df["open"] / df["close"].shift(1) - 1
    vol_ratio = df["volume"] / df["volume"].rolling(50).mean()
    g = _avwap_gap(df, gap_open, vol_ratio)
    assert g.iloc[:60].isna().all()          # 事件前无锚
    assert g.iloc[60] == 0 or abs(g.iloc[60]) < 0.01
    assert g.iloc[-1] < 0                    # 跌回 104 < 事件日起的均价 → 在 AVWAP 下方
    g2 = _avwap_gap(df, gap_open, vol_ratio, max_age=3)
    assert np.isnan(g2.iloc[-1])             # 锚过期
