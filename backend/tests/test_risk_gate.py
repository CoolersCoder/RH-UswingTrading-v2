"""风控闸门逐项守卫测试。用 monkeypatch 隔离 kv (不碰真实 DB 的 halt 状态)。"""

import pytest
from fastapi import HTTPException

from app.trading import risk


@pytest.fixture()
def kv(monkeypatch):
    state: dict = {}
    monkeypatch.setattr(risk.db, "get_kv", lambda k, d=None: state.get(k, d))
    monkeypatch.setattr(risk.db, "set_kv", lambda k, v: state.__setitem__(k, v))
    return state


def _entry(**kw):
    base = dict(side="buy", symbol="AAPL", qty=10, est_price=100.0, is_entry=True)
    base.update(kw)
    risk.enforce_pre_trade(**base)


def test_halt_blocks_everything(kv):
    risk.set_halted(True)
    with pytest.raises(HTTPException) as e:
        _entry()
    assert e.value.status_code == 403
    # 平仓同样被 kill switch 拦 (总开关高于一切)
    with pytest.raises(HTTPException):
        risk.enforce_pre_trade(side="sell", symbol="AAPL", qty=10, est_price=100, is_entry=False)


def test_notional_cap(kv, monkeypatch):
    monkeypatch.setattr(risk.config, "MAX_ORDER_NOTIONAL", 5000.0)
    with pytest.raises(HTTPException) as e:
        _entry(qty=100, est_price=100.0)
    assert e.value.status_code == 422


def test_reducing_order_passes_all_entry_guards(kv, monkeypatch):
    # 即使已达仓位上限/熔断, 平仓也放行
    monkeypatch.setattr(risk.config, "MAX_CONCURRENT_POSITIONS", 1)
    risk.set_breaker("2026-07-03", "hard")
    risk.enforce_pre_trade(side="sell", symbol="AAPL", qty=10, est_price=100,
                           is_entry=False, day="2026-07-03")


def test_breaker_blocks_entries(kv):
    risk.set_breaker("2026-07-03", "soft")
    with pytest.raises(HTTPException) as e:
        _entry(day="2026-07-03")
    assert e.value.status_code == 423


def test_max_entries_per_day(kv, monkeypatch):
    monkeypatch.setattr(risk.config, "MAX_NEW_ENTRIES_PER_DAY", 3)
    with pytest.raises(HTTPException) as e:
        _entry(entries_today=3)
    assert e.value.status_code == 429


def test_max_concurrent_positions(kv, monkeypatch):
    monkeypatch.setattr(risk.config, "MAX_CONCURRENT_POSITIONS", 2)
    held = [{"symbol": "MSFT"}, {"symbol": "NVDA"}]
    with pytest.raises(HTTPException) as e:
        _entry(positions=held)
    assert e.value.status_code == 422
    # 已持有的标的不算新开仓
    _entry(symbol="MSFT", positions=held)


def test_daily_loss_soft(kv):
    account = {"equity": 95000, "last_equity": 100000, "buying_power": 200000}
    with pytest.raises(HTTPException) as e:
        _entry(account=account)
    assert e.value.status_code == 423


def test_buying_power(kv):
    account = {"equity": 100000, "last_equity": 100000, "buying_power": 500}
    with pytest.raises(HTTPException) as e:
        _entry(account=account, qty=10, est_price=100)
    assert e.value.status_code == 422


def test_concentration_cap(kv, monkeypatch):
    monkeypatch.setattr(risk.config, "MAX_POSITION_PCT", 0.15)
    account = {"equity": 100000, "last_equity": 100000, "buying_power": 200000}
    held = [{"symbol": "AAPL", "market_value": 14000}]
    with pytest.raises(HTTPException) as e:
        _entry(account=account, positions=held, qty=50, est_price=100)  # 14k+5k = 19% > 15%
    assert e.value.status_code == 422


def test_gross_exposure_cap(kv, monkeypatch):
    monkeypatch.setattr(risk.config, "MAX_GROSS_EXPOSURE_PCT", 0.80)
    account = {"equity": 100000, "last_equity": 100000, "buying_power": 200000}
    held = [{"symbol": "MSFT", "market_value": 78000}]
    with pytest.raises(HTTPException) as e:
        _entry(account=account, positions=held, qty=50, est_price=100)  # 78k+5k = 83% > 80%
    assert e.value.status_code == 422


def test_clean_entry_passes(kv):
    account = {"equity": 100000, "last_equity": 100000, "buying_power": 200000}
    _entry(account=account, positions=[], entries_today=0, day="2026-07-03")
