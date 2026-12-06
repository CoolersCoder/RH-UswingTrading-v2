"""宏观事件闸 + VIX 期限结构压力计 测试。"""

import numpy as np
import pandas as pd
import pytest

from app.data import macro_calendar
from app.strategy.regime import evaluate


# ---------------------------------------------------------------- macro calendar

def test_fomc_day_blocks_entry(monkeypatch):
    monkeypatch.setattr(macro_calendar.config, "MACRO_EVENT_VETO", True)
    assert macro_calendar.entry_blocked("2026-07-29") == "FOMC"
    assert macro_calendar.entry_blocked("2026-07-14") == "CPI"


def test_normal_day_not_blocked(monkeypatch):
    monkeypatch.setattr(macro_calendar.config, "MACRO_EVENT_VETO", True)
    assert macro_calendar.entry_blocked("2026-07-06") is None


def test_veto_switch_off(monkeypatch):
    monkeypatch.setattr(macro_calendar.config, "MACRO_EVENT_VETO", False)
    assert macro_calendar.entry_blocked("2026-07-29") is None


def test_calendar_covers_2027():
    from app.data import macro_calendar

    assert max(macro_calendar.EVENTS) >= "2027-12-01"
    ev27 = {d: v for d, v in macro_calendar.EVENTS.items() if d.startswith("2027")}
    assert sum(v == "CPI" for v in ev27.values()) == 12
    assert sum(v == "FOMC" for v in ev27.values()) == 8
    # 修订版: 原 12/7-8 会议挪到 11/16-17
    assert macro_calendar.entry_blocked("2027-11-17") == "FOMC"
    assert macro_calendar.entry_blocked("2027-12-08") is None


def test_calendar_covers_2026_h2():
    # 至少覆盖到 12 月 (用尽后有告警机制, 但上线半年内必须有日期)
    assert max(macro_calendar.EVENTS) >= "2026-12-01"
    assert all(v in ("FOMC", "CPI") for v in macro_calendar.EVENTS.values())


# ---------------------------------------------------------------- VIX stress

def _healthy_spy(n=260):
    closes = 100 * (1.001 ** np.arange(n))
    idx = pd.date_range("2024-01-01", periods=n, freq="B")
    return pd.DataFrame({"open": closes, "high": closes, "low": closes,
                         "close": closes, "volume": np.full(n, 1e9)}, index=idx)


def test_vix_backwardation_downgrades_risk_on():
    spy = _healthy_spy()
    calm = evaluate(spy, max_positions=8, vix_ratio=0.85)
    stressed = evaluate(spy, max_positions=8, vix_ratio=1.08)
    assert calm.state == "risk_on"
    assert stressed.state == "caution"
    assert stressed.max_positions_allowed == 4
    assert "breakout_volume" not in stressed.allowed_setups
    assert stressed.vix_ratio == 1.08


def test_vix_none_keeps_price_state():
    snap = evaluate(_healthy_spy(), max_positions=8, vix_ratio=None)
    assert snap.state == "risk_on"
    assert snap.vix_ratio is None


def test_vix_does_not_upgrade_risk_off(monkeypatch):
    from app import config

    monkeypatch.setattr(config, "REGIME_SPY200_GATE", True)
    # 压力计只降档不升档: 价格已 risk_off 时 VIX 平静也不放行
    up = 100 * (1.001 ** np.arange(210))
    crash = up[-1] * (0.985 ** np.arange(1, 51))
    closes = np.concatenate([up, crash])
    idx = pd.date_range("2024-01-01", periods=len(closes), freq="B")
    spy = pd.DataFrame({"open": closes, "high": closes, "low": closes,
                        "close": closes, "volume": np.full(len(closes), 1e9)}, index=idx)
    snap = evaluate(spy, max_positions=8, vix_ratio=0.8)
    assert snap.state == "risk_off"
