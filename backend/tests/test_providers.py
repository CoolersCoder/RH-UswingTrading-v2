"""降级链测试: 流转、整源崩溃隔离、拆股防护、数据规整。"""

import numpy as np
import pandas as pd

from app.data.providers.base import looks_like_split, normalize_df
from app.data.providers.chain import FallbackChain


def _df(closes):
    closes = pd.Series(closes, dtype=float)
    idx = pd.date_range("2026-06-01", periods=len(closes), freq="B")
    return pd.DataFrame({"open": closes, "high": closes, "low": closes,
                         "close": closes, "volume": 1e6}, index=idx)


class FakeProvider:
    adjusted = True

    def __init__(self, name, serves, crash=False):
        self.name = name
        self._serves = serves
        self._crash = crash
        self.asked = []

    def fetch_daily(self, symbols, start, end):
        self.asked.append(list(symbols))
        if self._crash:
            raise RuntimeError("boom")
        return {s: _df([100, 101, 102]) for s in symbols if s in self._serves}


def test_chain_flows_missing_to_next_provider():
    p1 = FakeProvider("one", {"AAPL"})
    p2 = FakeProvider("two", {"MSFT", "NVDA"})
    out, source, missing = FallbackChain([p1, p2]).fetch_daily(
        ["AAPL", "MSFT", "NVDA", "GONE"], "2026-06-01", "2026-07-01")
    assert set(out) == {"AAPL", "MSFT", "NVDA"}
    assert source == {"AAPL": "one", "MSFT": "two", "NVDA": "two"}
    assert missing == ["GONE"]
    # 第二级只被问了第一级没喂饱的
    assert p2.asked == [["MSFT", "NVDA", "GONE"]]


def test_chain_survives_provider_crash():
    p1 = FakeProvider("one", set(), crash=True)
    p2 = FakeProvider("two", {"AAPL"})
    out, source, missing = FallbackChain([p1, p2]).fetch_daily(["AAPL"], "2026-06-01", "2026-07-01")
    assert source == {"AAPL": "two"}
    assert missing == []


def test_split_detection():
    assert looks_like_split(pd.Series([100.0, 101.0, 10.2]))   # 1:10 正拆
    assert looks_like_split(pd.Series([10.0, 10.1, 40.0]))     # 反拆
    assert not looks_like_split(pd.Series([100.0, 92.0, 95.0]))  # 普通大跌不误伤


def test_normalize_df():
    df = pd.DataFrame({"Open": [1.0], "High": [1.0], "Low": [1.0], "Close": [1.0]},
                      index=pd.to_datetime(["2026-06-01"]))
    norm = normalize_df(df)
    assert norm is not None
    assert list(norm.columns) == ["open", "high", "low", "close", "volume"]
    assert np.isnan(norm["volume"].iloc[0])  # 缺 volume 列 → NaN (量能信号降级)
    assert normalize_df(pd.DataFrame()) is None
