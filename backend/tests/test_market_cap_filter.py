"""观察池市值下限: SA 快照优先, yfinance 兜底, 查不到的剔除, 0 = 不过滤。"""

from app.data import fundamentals as fm


def _sa(monkeypatch, table):
    from app.data import sa_snapshots
    monkeypatch.setattr(sa_snapshots, "latest", lambda s: table.get(s))


def test_market_cap_prefers_sa(monkeypatch):
    _sa(monkeypatch, {"LUNR": {"market_cap": 2.43e9}})
    assert fm.market_cap("LUNR", {"market_cap": 1.86e9}) == 2.43e9
    assert fm.market_cap("X", {"market_cap": 5e9}) == 5e9
    assert fm.market_cap("Y", {}) is None


def test_below_min_cap(monkeypatch):
    _sa(monkeypatch, {})
    funds = {"BIG": {"market_cap": 50e9}, "MID": {"market_cap": 2.5e9},
             "SMALL": {"market_cap": 1.2e9}, "NOCAP": {"error": "x"}}
    out = fm.below_min_cap(list(funds), funds, 2e9)
    assert set(out) == {"SMALL", "NOCAP"}
    assert out["NOCAP"] is None


def test_below_min_cap_off(monkeypatch):
    _sa(monkeypatch, {})
    assert fm.below_min_cap(["A"], {"A": {"market_cap": 1}}, 0) == {}
