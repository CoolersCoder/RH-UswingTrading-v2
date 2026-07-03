"""财报黑名单 + 相关性去聚集 的纯逻辑测试。"""

import numpy as np
import pandas as pd

from app.data import earnings
from app.strategy.screener import corr63, max_corr_against


# ---------------------------------------------------------------- earnings

def _with_calendar(monkeypatch, cal: dict):
    monkeypatch.setattr(earnings, "_cache",
                        lambda: {"map": cal, "fetched_at": 9e12})


def test_blackout_inside_window(monkeypatch):
    _with_calendar(monkeypatch, {"NVDA": ["2026-07-08"]})
    assert earnings.in_blackout("NVDA", "2026-07-06", days=5)
    assert earnings.in_blackout("nvda", "2026-07-08", days=5)  # 当天也算


def test_blackout_outside_window(monkeypatch):
    _with_calendar(monkeypatch, {"NVDA": ["2026-07-20"]})
    assert not earnings.in_blackout("NVDA", "2026-07-06", days=5)


def test_no_earnings_no_blackout(monkeypatch):
    _with_calendar(monkeypatch, {})
    assert not earnings.in_blackout("AAPL", "2026-07-06", days=5)


def test_next_earnings_picks_earliest(monkeypatch):
    _with_calendar(monkeypatch, {"AAPL": ["2026-07-15", "2026-07-09"]})
    assert earnings.next_earnings("AAPL") == "2026-07-09"


# ---------------------------------------------------------------- correlation

def _df(rets, seed_price=100.0):
    closes = seed_price * np.cumprod(1 + np.asarray(rets))
    idx = pd.date_range("2026-03-01", periods=len(closes), freq="B")
    return pd.DataFrame({"open": closes, "high": closes, "low": closes,
                         "close": closes, "volume": 1e6}, index=idx)


def test_corr63_identical_series_is_one():
    rng = np.random.default_rng(3)
    r = rng.normal(0, 0.02, 80)
    assert corr63(_df(r), _df(r)) > 0.99


def test_corr63_independent_series_is_low():
    rng = np.random.default_rng(3)
    a = _df(rng.normal(0, 0.02, 80))
    b = _df(rng.normal(0, 0.02, 80))
    v = corr63(a, b)
    assert v is not None and abs(v) < 0.5


def test_corr63_insufficient_data_returns_none():
    assert corr63(_df([0.01] * 10), _df([0.01] * 10)) is None


def test_max_corr_against_finds_the_clone():
    rng = np.random.default_rng(7)
    base = rng.normal(0, 0.02, 80)
    all_bars = {
        "AAA": _df(base),
        "CLONE": _df(base + rng.normal(0, 0.002, 80)),  # 高度相关
        "OTHER": _df(rng.normal(0, 0.02, 80)),
    }
    mc = max_corr_against("AAA", ["CLONE", "OTHER"], all_bars)
    assert mc is not None and mc > 0.9


def test_max_corr_against_empty_book():
    assert max_corr_against("AAA", [], {"AAA": _df([0.01] * 80)}) is None


# ---------------------------------------------------------------- sector momentum

def test_sector_momentum_ranks_orders_by_median_rs():
    from app.strategy.screener import sector_momentum_ranks

    def mk(rets):
        closes = 100 * np.cumprod(1 + np.asarray(rets))
        idx = pd.date_range("2026-03-01", periods=len(closes), freq="B")
        return pd.DataFrame({"open": closes, "high": closes, "low": closes,
                             "close": closes, "volume": 1e6}, index=idx)

    n = 70
    all_bars = {
        "SPY": mk([0.001] * n),
        "HOT1": mk([0.004] * n), "HOT2": mk([0.0045] * n),   # 强行业
        "COLD1": mk([-0.002] * n), "COLD2": mk([-0.001] * n),  # 弱行业
        "MID1": mk([0.002] * n),
    }
    sector_map = {"HOT1": "Tech", "HOT2": "Tech", "COLD1": "Energy",
                  "COLD2": "Energy", "MID1": "Health"}
    ranks = sector_momentum_ranks(all_bars, sector_map)
    assert ranks["Tech"] == 1
    assert ranks["Health"] == 2
    assert ranks["Energy"] == 3


def test_sector_momentum_empty_without_spy():
    from app.strategy.screener import sector_momentum_ranks
    assert sector_momentum_ranks({}, {}) == {}
