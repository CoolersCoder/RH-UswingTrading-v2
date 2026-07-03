import pytest

from app.strategy.sizing import compute_position


def test_basic_sizing():
    # $100k 账户, 0.6% 风险 = $600; entry 100, stop 97 -> 每股风险 $3 -> 200 股
    plan = compute_position(100_000, 100.0, 97.0, risk_pct=0.006)
    assert plan.shares == 200
    assert plan.total_risk == 600.0
    assert plan.risk_pct_of_account == 0.006


def test_stop_above_entry_raises():
    with pytest.raises(ValueError):
        compute_position(100_000, 100.0, 101.0)


def test_stop_zero_raises():
    with pytest.raises(ValueError):
        compute_position(100_000, 100.0, 0.0)


def test_buying_power_cap():
    # 止损贴太近 -> 理论股数巨大, 购买力上限必须截断
    plan = compute_position(100_000, 100.0, 99.9, risk_pct=0.01, buying_power=50_000)
    assert plan.shares == 500  # 50k // 100


def test_zero_shares_when_risk_too_small():
    plan = compute_position(1_000, 100.0, 50.0, risk_pct=0.006)
    assert plan.shares == 0
    assert plan.total_risk == 0.0
