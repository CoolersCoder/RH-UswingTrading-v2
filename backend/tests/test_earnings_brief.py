"""财报提醒: 过往反应计算 + 统计 + 规则开关 (不联网)。"""

import pandas as pd

from app import config
from app.data import earnings
from app.services import earnings_brief


def _df():
    idx = pd.bdate_range("2026-01-01", periods=60)
    close = pd.Series(100.0, index=idx)
    df = pd.DataFrame({"open": close, "high": close * 1.01, "low": close * 0.99,
                       "close": close, "volume": 1e6}, index=idx)
    # 2026-02-02 (周一) 盘后财报 → 次日 2/3 高开 10% 收 +8%
    df.loc["2026-02-03", ["open", "high", "low", "close"]] = [110, 112, 107, 108]
    # 2026-03-02 盘前财报 → 当日低开 -6% 收 -9%
    df.loc["2026-03-02", ["open", "high", "low", "close"]] = [94, 95, 90, 91]
    return df


def test_past_reactions_amc_vs_bmo(monkeypatch):
    monkeypatch.setattr(earnings_brief.bars, "read_df", lambda *a, **k: _df())
    hist = [{"date": "2026-02-02", "timing": "AMC", "surprise_pct": 5.0},
            {"date": "2026-03-02", "timing": "BMO", "surprise_pct": -3.0}]
    r = earnings_brief.past_reactions("X", hist)
    assert [x["reaction_day"] for x in r] == ["2026-02-03", "2026-03-02"]
    assert r[0]["gap_pct"] == 10.0 and r[0]["day_pct"] == 8.0
    assert r[1]["gap_pct"] == -6.0 and r[1]["day_pct"] == -9.0
    st = earnings_brief.stats(r, None)
    assert st["n"] == 2 and st["beat_rate_pct"] == 50 and st["worst_day_pct"] == -9.0
    # ATR ≈ 2% → 典型止损 4% → -9% 当日 ≈ 2.2R, 跌穿止损 1 次
    assert st["stop_blown_count"] == 1 and st["worst_day_in_r"] >= 1


def test_blackout_zero_means_off(monkeypatch):
    monkeypatch.setattr(earnings, "next_earnings", lambda s: "2026-12-07")
    assert earnings.in_blackout("X", "2026-12-07", days=5)
    assert not earnings.in_blackout("X", "2026-12-07", days=0)  # 0=关, 连财报当天也不挡


def test_exit_sweep_disabled(monkeypatch):
    from app.trading import executor

    monkeypatch.setattr(config, "EARNINGS_EXIT_ENABLED", False)
    assert executor.earnings_exit_sweep("2026-12-07") == {"closed": 0, "disabled": True}
