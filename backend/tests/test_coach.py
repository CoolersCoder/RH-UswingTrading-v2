"""周度复盘教练的纯数据逻辑测试 (滑点计算)。"""

from app.services.coach import entry_slippage_bps


def test_slippage_positive_when_fill_above_ref():
    # 参考价 100, 成交 100.05 → 买贵 5bps
    assert entry_slippage_bps({"entry_price": 100.0}, 100.05) == 5.000000000000004 or \
        abs(entry_slippage_bps({"entry_price": 100.0}, 100.05) - 5.0) < 1e-6


def test_slippage_negative_when_fill_below_ref():
    v = entry_slippage_bps({"entry_price": 100.0}, 99.9)
    assert v is not None and abs(v - (-10.0)) < 1e-6


def test_slippage_none_when_missing_data():
    assert entry_slippage_bps({"entry_price": None}, 100.0) is None
    assert entry_slippage_bps({"entry_price": 100.0}, 0.0) is None
