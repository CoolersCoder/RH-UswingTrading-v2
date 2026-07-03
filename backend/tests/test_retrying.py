"""重试语义测试: 指数退避 / 判定函数 / 显式延迟 / 下单幂等校验。"""

import pytest

from app.core.retrying import backoff_delay, retry_call
from app.trading import broker as broker_mod
from app.trading.broker import Broker, BrokerError


# ---------------------------------------------------------------- retry_call

def test_succeeds_after_transient_failures():
    calls = {"n": 0}
    delays: list[float] = []

    def flaky():
        calls["n"] += 1
        if calls["n"] < 3:
            raise ValueError("jitter")
        return "ok"

    assert retry_call(flaky, attempts=4, sleep=delays.append) == "ok"
    assert calls["n"] == 3
    assert len(delays) == 2  # 两次失败 → 两次退避


def test_no_retry_when_should_retry_false():
    calls = {"n": 0}

    def bad():
        calls["n"] += 1
        raise ValueError("fatal")

    with pytest.raises(ValueError):
        retry_call(bad, attempts=4, should_retry=lambda e: False, sleep=lambda s: None)
    assert calls["n"] == 1  # 不可重试 → 只试一次


def test_exhausts_attempts_then_raises():
    calls = {"n": 0}

    def always_fail():
        calls["n"] += 1
        raise ValueError("down")

    with pytest.raises(ValueError):
        retry_call(always_fail, attempts=3, sleep=lambda s: None)
    assert calls["n"] == 3


def test_explicit_retry_after_overrides_backoff():
    delays: list[float] = []
    calls = {"n": 0}

    def limited():
        calls["n"] += 1
        if calls["n"] == 1:
            raise ValueError("429")
        return "ok"

    retry_call(limited, attempts=3, should_retry=lambda e: 7.5, sleep=delays.append)
    assert delays == [7.5]  # 服务端 Retry-After 优先于指数退避


def test_backoff_delay_grows_exponentially_with_cap():
    # rng=1.0 时取上界: base*2^k, 封顶 max_delay
    d = [backoff_delay(k, 0.5, 8.0, rng=lambda: 1.0) for k in range(6)]
    assert d == [0.5, 1.0, 2.0, 4.0, 8.0, 8.0]


# ---------------------------------------------------------------- 下单幂等校验

@pytest.fixture()
def fast(monkeypatch):
    monkeypatch.setattr(broker_mod, "_sleep", lambda s: None)


def _broker() -> Broker:
    return Broker(api_key="k", api_secret="s", base_url="https://paper-api.alpaca.markets")


def test_ambiguous_post_found_by_lookup_never_reposts(fast, monkeypatch):
    """网络超时但订单已落地 → 查单返回原单, POST 只发一次 (绝不重复下单)。"""
    b = _broker()
    posts = {"n": 0}

    def fake_req(method, path, **kw):
        if method == "POST":
            posts["n"] += 1
            raise BrokerError(0, "timeout")
        raise AssertionError(f"unexpected {method} {path}")

    monkeypatch.setattr(b, "_req", fake_req)
    monkeypatch.setattr(b, "get_order_by_client_id", lambda cid: {"id": "landed", "client_order_id": cid})
    out = b.place_order(symbol="AAPL", qty=10, side="buy", client_order_id="v2-entry-1")
    assert out["id"] == "landed"
    assert posts["n"] == 1


def test_ambiguous_post_not_landed_retries_then_succeeds(fast, monkeypatch):
    """5xx 且查单未落地 → 退避后重试 POST, 第二次成功。"""
    b = _broker()
    posts = {"n": 0}

    def fake_req(method, path, **kw):
        posts["n"] += 1
        if posts["n"] == 1:
            raise BrokerError(503, "upstream")
        return {"id": "new", "status": "accepted"}

    monkeypatch.setattr(b, "_req", fake_req)
    monkeypatch.setattr(b, "get_order_by_client_id", lambda cid: None)
    out = b.place_order(symbol="AAPL", qty=10, side="buy", client_order_id="v2-entry-2")
    assert out["id"] == "new"
    assert posts["n"] == 2


def test_validation_error_no_retry(fast, monkeypatch):
    """403 资金不足这类语义错误 → 立即抛出, 不重试不查单。"""
    b = _broker()
    posts = {"n": 0}

    def fake_req(method, path, **kw):
        posts["n"] += 1
        raise BrokerError(403, "insufficient buying power")

    monkeypatch.setattr(b, "_req", fake_req)
    with pytest.raises(BrokerError):
        b.place_order(symbol="AAPL", qty=10, side="buy", client_order_id="v2-entry-3")
    assert posts["n"] == 1


def test_duplicate_client_order_id_returns_existing(fast, monkeypatch):
    b = _broker()

    def fake_req(method, path, **kw):
        raise BrokerError(422, "client_order_id must be unique")

    monkeypatch.setattr(b, "_req", fake_req)
    monkeypatch.setattr(b, "get_order_by_client_id", lambda cid: {"id": "orig"})
    out = b.place_order(symbol="AAPL", qty=10, side="buy", client_order_id="v2-entry-4")
    assert out["id"] == "orig"


def test_ambiguous_without_client_id_raises(fast, monkeypatch):
    """无 client_order_id 的订单遇到不明确结果 → 不敢重试, 直接抛出。"""
    b = _broker()
    posts = {"n": 0}

    def fake_req(method, path, **kw):
        posts["n"] += 1
        raise BrokerError(0, "timeout")

    monkeypatch.setattr(b, "_req", fake_req)
    with pytest.raises(BrokerError):
        b._place_idempotent({"symbol": "AAPL"}, None, "order")
    assert posts["n"] == 1


def test_get_retries_on_transient(fast, monkeypatch):
    """读类 GET: 网络抖动自动重试后成功。"""
    b = _broker()
    calls = {"n": 0}

    def fake_req(method, path, **kw):
        calls["n"] += 1
        if calls["n"] < 3:
            raise BrokerError(0, "conn reset")
        return {"equity": "100000"}

    monkeypatch.setattr(b, "_req", fake_req)
    assert b.account()["equity"] == "100000"
    assert calls["n"] == 3


def test_close_position_404_is_success(fast, monkeypatch):
    """平仓重试后 404 = 仓位已没了 = 幂等成功。"""
    b = _broker()

    def fake_req(method, path, **kw):
        raise BrokerError(404, "position does not exist")

    monkeypatch.setattr(b, "_req", fake_req)
    assert b.close_position("AAPL") == {}
