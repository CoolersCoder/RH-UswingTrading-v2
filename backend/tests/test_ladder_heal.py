"""OCO 覆盖计数与时停日期推算 —— 2026-07-06 纸面首日混沌测试抓出的两个 bug 的回归。

bug1: 自愈把 OCO 限价腿与止损腿分开累加 (62+62=124), 61 股裸仓被误判为全覆盖。
bug2: trading_days_ahead 对未来日期永远命中自然日兜底, 时停 5 个交易日被拉成 8 个自然日。
"""

from app.trading import executor
from app.trading.ladder import covered_shares


def test_oco_pair_counts_once():
    rows = [{"role": "ocoB", "remaining": 62}, {"role": "ocoB_stop", "remaining": 62}]
    assert covered_shares(rows) == 62


def test_two_oco_groups_sum():
    rows = [
        {"role": "ocoA", "remaining": 61}, {"role": "ocoA_stop", "remaining": 61},
        {"role": "ocoB", "remaining": 62}, {"role": "ocoB_stop", "remaining": 62},
    ]
    assert covered_shares(rows) == 123


def test_orphan_stop_leg_still_counts():
    # 限价腿消失、止损腿单独存活 → 它就是仅存的保护, 必须计入
    assert covered_shares([{"role": "ocoA_stop", "remaining": 61}]) == 61


def test_chaos_scenario_naked_detected():
    # 混沌测试实况: 撤掉 OCO-A 后只剩 B 组 → 覆盖 62 < 123 → 必须触发自愈
    rows = [{"role": "ocoB", "remaining": 62}, {"role": "ocoB_stop", "remaining": 62}]
    assert covered_shares(rows) == 62 < 123


class _CalBroker:
    configured = True

    def calendar(self, start, end):
        return [{"date": d} for d in
                ("2026-07-06", "2026-07-07", "2026-07-08", "2026-07-09",
                 "2026-07-10", "2026-07-13", "2026-07-14")]


def test_trading_days_ahead_uses_broker_calendar(monkeypatch):
    monkeypatch.setattr(executor.db, "query", lambda *a: [])
    monkeypatch.setattr(executor, "get_broker", lambda: _CalBroker())
    # 入场日算第 1 天, 第 5 个交易日 = 7/10 —— 与回测 (i-entry_i+1)>=ts 同口径
    assert executor.trading_days_ahead("2026-07-06", 5) == "2026-07-10"
    assert executor.trading_days_ahead("2026-07-06", 2) == "2026-07-07"


def test_trading_days_ahead_natural_day_fallback(monkeypatch):
    class _Dead:
        configured = False

    monkeypatch.setattr(executor.db, "query", lambda *a: [])
    monkeypatch.setattr(executor, "get_broker", lambda: _Dead())
    assert executor.trading_days_ahead("2026-07-06", 5) == "2026-07-14"
