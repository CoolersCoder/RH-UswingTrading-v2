"""交易日守卫: 节假日 (如 7/4 落周六 → 周五补休) 调度作业应整体跳过。

cron 的 mon-fri 拦不住补休日; 没有这层守卫, 盘前会生成废计划,
EOD 会给休市日写假绿日污染记分卡。订单安全另有 is_market_open 兜底。
"""

from app.services import scheduler
from app.trading import broker as broker_mod


class _FakeBroker:
    configured = True

    def __init__(self, verdict):
        self._verdict = verdict
        self.calls = 0

    def is_trading_day(self, day):
        self.calls += 1
        return self._verdict


def _patch(monkeypatch, verdict, cached=None):
    stored = {}
    monkeypatch.setattr(scheduler.db, "get_kv", lambda k: cached)
    monkeypatch.setattr(scheduler.db, "set_kv", lambda k, v: stored.update({k: v}))
    fake = _FakeBroker(verdict)
    monkeypatch.setattr(broker_mod, "get_broker", lambda: fake)
    return fake, stored


def test_holiday_returns_false_and_caches(monkeypatch):
    fake, stored = _patch(monkeypatch, verdict=False)
    assert scheduler._is_trading_day() is False
    assert stored["trading_day_cache"]["is_trading_day"] is False


def test_trading_day_returns_true(monkeypatch):
    _patch(monkeypatch, verdict=True)
    assert scheduler._is_trading_day() is True


def test_calendar_unavailable_fails_open_without_caching(monkeypatch):
    # 拿不到日历 → 按交易日放行 (宁可空跑, 不漏真交易日), 且不缓存未知结论
    fake, stored = _patch(monkeypatch, verdict=None)
    assert scheduler._is_trading_day() is True
    assert stored == {}


def test_cache_hit_skips_broker_call(monkeypatch):
    from app.data import bars

    cached = {"day": bars.today_str(), "is_trading_day": False}
    fake, _ = _patch(monkeypatch, verdict=True, cached=cached)
    assert scheduler._is_trading_day() is False
    assert fake.calls == 0


def test_jobs_skip_on_non_trading_day(monkeypatch):
    monkeypatch.setattr(scheduler, "_is_trading_day", lambda: False)
    for job in (scheduler.job_premarket, scheduler.job_execute,
                scheduler.job_monitor, scheduler.job_time_stop, scheduler.job_eod):
        assert job() == {"skipped": "非交易日"}
    assert scheduler.job_expire_stale_plans() is None


def test_broker_is_trading_day_parses_calendar(monkeypatch):
    b = broker_mod.Broker()
    monkeypatch.setattr(b, "calendar", lambda s, e: [{"date": "2026-07-06"}])
    assert b.is_trading_day("2026-07-06") is True
    assert b.is_trading_day("2026-07-03") is False  # 日历里没有 = 休市

    def _boom(s, e):
        raise broker_mod.BrokerError(500, "down")

    monkeypatch.setattr(b, "calendar", _boom)
    assert b.is_trading_day("2026-07-06") is None
