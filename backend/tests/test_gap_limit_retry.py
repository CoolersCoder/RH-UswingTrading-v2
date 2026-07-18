"""跳空回落限价单测试 (gap_limit_retry) —— 2026-07-16 LRCX 案例的系统化。

场景覆盖: 开关关闭跳空即放弃(现状回归) / 向上跳空回落触及限价成交 /
全天不回落不成交 / 向下跳空一律放弃。
"""

from test_backtest_ladder import FakePre

from app.backtest.params import BtParams
from app.backtest.portfolio import run_portfolio


def _params(**kw):
    base = dict(start="2024-01-01", end="2026-01-01", starting_equity=100_000,
                risk_pct=0.01, t1_r=1.0, t2_r=2.0, t1_frac=0.5, time_stop_days=5,
                stop_mult_pullback=1.5, cost_bps=0.0, gap_skip_pct=0.02,
                allowed_setups=("pullback_ma",))
    base.update(kw)
    return BtParams(**base)


def _flat(n, px=100.0):
    return [(px, px + 0.1, px - 0.1, px)] * n


# 信号日 i=210, signal_close=100, 入场日 i=211。gap_skip_pct=2% → 限价 102。
# ATR=1, mult=1.5 → risk_ps=1.5: 限价成交 entry=102, stop=100.5, T1=103.5, T2=105


def test_retry_off_gap_up_skipped():
    # 默认关闭: 开盘 +5% 跳空, 盘中回落到限价内也不买 (现状行为)
    path = _flat(211)
    path += [(105.0, 105.5, 101.0, 101.5)]
    path += _flat(20, 101.5)
    r = run_portfolio(FakePre(path, 210), _params())
    assert r["trades"] == 0


def test_retry_fills_on_pullback_then_full_ladder():
    # 开盘 +5% 被拦 → 挂限价 102, 当日 low=101 触及 → 成交 @102
    # 梯子应基于成交价: T1=103.5, T2=105
    path = _flat(211)
    path += [(105.0, 105.5, 101.0, 101.5)]   # i=211: 限价成交, 未触 stop 100.5
    path += [(101.5, 103.6, 101.2, 103.4)]   # i=212: high≥T1 → 半仓落袋
    path += [(103.4, 105.2, 103.0, 105.0)]   # i=213: high≥T2 → 余仓落袋
    path += _flat(20, 105.0)
    r = run_portfolio(FakePre(path, 210), _params(gap_limit_retry=True))
    assert r["trades"] == 1
    assert r["exit_reasons"] == {"target2": 1}
    assert r["expectancy_r"] > 1.0  # ½×1R + ½×2R = 1.5R


def test_retry_no_pullback_no_fill():
    # 开盘 +5% 跳空后全天不回落 (low=103 > 限价 102) → 未成交, 也不追
    path = _flat(211)
    path += [(105.0, 106.0, 103.0, 105.5)]
    path += _flat(20, 105.5)
    r = run_portfolio(FakePre(path, 210), _params(gap_limit_retry=True))
    assert r["trades"] == 0


def test_gap_down_still_skipped():
    # 向下跳空 -3% = 坏消息缺口, 开启 retry 也一律放弃
    path = _flat(211)
    path += [(97.0, 98.0, 96.0, 97.5)]
    path += _flat(20, 97.5)
    r = run_portfolio(FakePre(path, 210), _params(gap_limit_retry=True))
    assert r["trades"] == 0
