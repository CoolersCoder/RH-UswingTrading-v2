"""梯子状态机测试 —— 用手工构造的 FakePre 精确控制价格路径。

场景覆盖: T1→T2 完整梯子 / 直接止损 / T1 后保本止损 / 时间止损 / 同日止损优先。
"""

import numpy as np
import pandas as pd

from app.backtest.params import BtParams
from app.backtest.portfolio import run_portfolio


class FakePre:
    """最小 Precomputed 替身: 单标的, 手工路径, 第 signal_i 天出信号。"""

    def __init__(self, ohlc: list[tuple], signal_i: int, atr: float = 1.0):
        n = len(ohlc)
        self.n = n
        self.calendar = pd.date_range("2024-01-01", periods=n, freq="B")
        arr = np.array(ohlc, dtype=float)
        self.open = {"TST": arr[:, 0]}
        self.high = {"TST": arr[:, 1]}
        self.low = {"TST": arr[:, 2]}
        self.close = {"TST": arr[:, 3]}
        self.atr14 = {"TST": np.full(n, atr)}
        self.rs63 = {"TST": np.zeros(n)}
        self.sectors = {"TST": "Tech"}
        self.regime_state = np.zeros(n, dtype=int)  # 全程 risk_on
        mask = np.zeros(n)
        mask[signal_i] = 1.0
        self.signals = {"pullback_ma": {"TST": (mask, np.full(n, 80.0))},
                        "breakout_volume": {}, "oversold_snapback": {}}

    def candidates_at(self, i, allowed, min_rs=None, rank_by="score", sector_top_k=None):
        out = []
        for key in allowed:
            for sym, (mask, score) in self.signals.get(key, {}).items():
                if mask[i] == 1.0:
                    out.append({"symbol": sym, "setup": key, "score": float(score[i]),
                                "rs63": 0.0, "signal_close": float(self.close[sym][i]),
                                "atr": float(self.atr14[sym][i]),
                                "sector": self.sectors.get(sym, "Unknown")})
        return out


def _params(**kw):
    base = dict(start="2024-01-01", end="2026-01-01", starting_equity=100_000,
                risk_pct=0.01, t1_r=1.0, t2_r=2.0, t1_frac=0.5, time_stop_days=5,
                stop_mult_pullback=1.5, cost_bps=0.0, gap_skip_pct=0.5,
                allowed_setups=("pullback_ma",))
    base.update(kw)
    return BtParams(**base)


# 信号日 i=210 (回测器 warmup 起点), 入场日 i=211。ATR=1, mult=1.5 → risk=1.5
# 入场开盘价 100 → stop=98.5, T1=101.5, T2=103


def _flat(n, px=100.0):
    return [(px, px + 0.1, px - 0.1, px)] * n


def test_full_ladder_t1_then_t2():
    path = _flat(211)
    path += [(100, 100.5, 99.8, 100.2)]   # i=211 入场日, 无触发
    path += [(100.2, 101.6, 100.0, 101.4)]  # i=212: high≥T1 → 半仓落袋, 止损→保本
    path += [(101.4, 103.2, 100.9, 103.0)]  # i=213: high≥T2 → 余仓落袋
    path += _flat(20, 103.0)
    r = run_portfolio(FakePre(path, 210), _params())
    assert r["trades"] == 1
    assert r["exit_reasons"] == {"target2": 1}
    assert r["expectancy_r"] > 1.0  # ½×1R + ½×2R = 1.5R
    # 两个落袋日都应计为绿日
    assert r["cash_in_day_pct"] is not None and r["cash_in_day_pct"] > 0


def test_straight_stop():
    path = _flat(211)
    path += [(100, 100.2, 99.5, 99.8)]     # i=211 入场
    path += [(99.8, 99.9, 98.0, 98.2)]     # i=212: low≤stop 98.5 → 全仓止损
    path += _flat(20, 98.2)
    r = run_portfolio(FakePre(path, 210), _params())
    assert r["exit_reasons"] == {"stop": 1}
    assert -1.1 < r["expectancy_r"] <= -0.99  # ≈ -1R


def test_t1_then_breakeven_stop():
    path = _flat(211)
    path += [(100, 101.6, 99.9, 101.4)]    # i=211 入场日即触 T1 (半仓落袋, 止损→保本 100)
    path += [(101.4, 101.5, 99.9, 100.0)]  # i=212: low≤100 → 余仓保本出
    path += _flat(20, 100.0)
    r = run_portfolio(FakePre(path, 210), _params())
    assert r["exit_reasons"] == {"t1_then_stop": 1}
    assert 0.4 < r["expectancy_r"] < 0.6  # ½×1R + ½×0 ≈ +0.5R


def test_same_day_stop_wins_tie():
    # 同日同时触及止损与 T1 → 保守按止损处理
    path = _flat(211)
    path += [(100, 100.2, 99.9, 100.0)]    # i=211 入场
    path += [(100, 102.0, 98.0, 99.0)]     # i=212: 双触 → 止损优先
    path += _flat(20, 99.0)
    r = run_portfolio(FakePre(path, 210), _params())
    assert r["exit_reasons"] == {"stop": 1}


def test_time_stop():
    path = _flat(211)
    path += [(100, 100.4, 99.7, 100.1)] * 6  # 永不触发, 第 3 个交易日收盘平
    path += _flat(20, 100.1)
    r = run_portfolio(FakePre(path, 210), _params(time_stop_days=3))
    assert r["exit_reasons"] == {"time_stop": 1}
    assert r["trades"] == 1


def test_no_ladder_mode_single_target():
    # t1_frac=0: 退化为单目标 (对拍 v1 规则用)
    path = _flat(211)
    path += [(100, 100.2, 99.9, 100.0)]
    path += [(100, 103.5, 99.9, 103.2)]    # 直达 T2=103
    path += _flat(20, 103.2)
    r = run_portfolio(FakePre(path, 210), _params(t1_frac=0.0))
    assert r["exit_reasons"] == {"target2": 1}
    assert 1.9 < r["expectancy_r"] <= 2.1  # 全仓 2R


def test_risk_off_blocks_entry():
    path = _flat(211) + _flat(25)
    pre = FakePre(path, 210)
    pre.regime_state[:] = 2  # 全程 risk_off
    r = run_portfolio(pre, _params())
    assert r["trades"] == 0


# ---- 分批建仓 (2026-12-06): 首仓 60%, 跌 1×ATR 加 40%, 止损不动 ----

def test_scale_in_add_then_stop_loses_no_more_than_full():
    path = _flat(211)
    path += [(100, 100.2, 99.5, 99.8)]     # i=211 入场 @100, 加仓价 99, stop 98.5
    path += [(99.8, 99.9, 98.0, 98.2)]     # i=212: 先触 99 加仓, 再触 98.5 止损
    path += _flat(20, 98.2)
    full = run_portfolio(FakePre(path, 210), _params())
    si = run_portfolio(FakePre(path, 210), _params(scale_in_frac=0.6, scale_in_atr=1.0))
    assert full["expectancy_r"] == -1.0 or abs(full["expectancy_r"] + 1.0) < 1e-6
    # 摊低成本后整体亏损 < 一次买满 (总风险不超预算)
    assert -1.0 < si["expectancy_r"] < 0


def test_scale_in_no_dip_keeps_partial_size():
    path = _flat(211)
    path += [(100, 100.5, 99.8, 100.2)]
    path += [(100.2, 101.6, 100.0, 101.4)]  # T1
    path += [(101.4, 103.2, 100.9, 103.0)]  # T2
    path += _flat(20, 103.0)
    si = run_portfolio(FakePre(path, 210), _params(scale_in_frac=0.6, scale_in_atr=1.0))
    # 没回落就不加: 只拿 60% 仓位赚 1.5R 计划 → 按满仓风险约 0.9R
    assert abs(si["expectancy_r"] - 0.9) < 0.02
