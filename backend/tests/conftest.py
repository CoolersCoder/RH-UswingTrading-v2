"""测试固定策略开关为代码默认值 —— 单元测试不能随用户 .env 的取舍而变。"""

import pytest


@pytest.fixture(autouse=True)
def _pin_strategy_flags(monkeypatch):
    from app import config

    monkeypatch.setattr(config, "REGIME_FILTER_ENABLED", True)
    monkeypatch.setattr(config, "REGIME_SPY200_GATE", True)
    monkeypatch.setattr(config, "POOL_MIN_SHARE_VOL", 0)
    monkeypatch.setattr(config, "MIN_SHARE_VOL", 0)
    monkeypatch.setattr(config, "MIN_ATR_PCT", 0)
    monkeypatch.setattr(config, "REQUIRE_TREND", True)
    monkeypatch.setattr(config, "TRAIL_ATR_AFTER_T1", 0)
    monkeypatch.setattr(config, "LLM_JUDGE_THINKING", False)
    monkeypatch.setattr(config, "SECTOR_TOP_K", 3)
