"""高流动高波动观察名单 + 新闻研判的纯逻辑测试 (不联网、不调 LLM)。"""

import numpy as np
import pandas as pd

from app.services import news_judge
from app.strategy import momentum


def _bars(n=300, start=100.0, drift=0.0, vol=0.03, volume=2e7, seed=0):
    rng = np.random.default_rng(seed)
    rets = drift + rng.normal(0, vol, n)
    close = start * np.cumprod(1 + rets)
    idx = pd.bdate_range("2025-01-01", periods=n)
    return pd.DataFrame({"open": close, "high": close * (1 + vol), "low": close * (1 - vol),
                         "close": close, "volume": volume}, index=idx)


def test_pool_gates_liquidity_and_volatility():
    spy = _bars(vol=0.008, seed=1)
    hot = momentum.symbol_features(_bars(drift=0.004, seed=2), spy["close"])  # ~$100 × 2e7 = $2B/日
    calm = momentum.symbol_features(_bars(vol=0.004, seed=3), spy["close"])
    thin = momentum.symbol_features(_bars(volume=1e5, seed=4), spy["close"])
    assert momentum.in_pool(hot, 10, 500e6, 0.03)
    assert not momentum.in_pool(calm, 10, 500e6, 0.03)  # 波动不够
    assert not momentum.in_pool(thin, 10, 500e6, 0.03)  # 成交额不够


def test_watchlist_ranks_by_volatility_and_gates_fundamentals():
    all_bars = {"SPY": _bars(vol=0.008, seed=1)}
    for k in range(6):  # 波动从 3.5% 到 6% 递增, 都过流动性门槛
        all_bars[f"V{k}"] = _bars(vol=0.035 + k * 0.005, seed=10 + k)
    all_bars["BAD"] = _bars(vol=0.08, seed=99)  # 波动最大, 但基本面不过关
    # 成交量 (股) 默认都是 2000 万股, 排序只比波动
    sectors = {s: f"S{i}" for i, s in enumerate(all_bars)}  # 各自不同行业, 不触发行业上限
    good = {"rev_growth": 0.2, "net_upgrades_90d": 0}
    funds = {s: dict(good) for s in all_bars}
    funds["BAD"] = {"rev_growth": -0.1, "net_upgrades_90d": 0}
    gate = lambda f: ((f.get("rev_growth") or 0) >= 0.10, [])  # noqa: E731
    items, stats = momentum.build_watchlist(all_bars, sectors, fundamentals=funds, n=10, gate=gate)
    syms = [i.symbol for i in items]
    assert "BAD" not in syms and stats["fund_rejected"] == 1
    assert syms[0] == "V5" and syms[-1] == "V0"  # 基本面同分时按波动排序
    # 下跌趋势不再被挡 (用户定义: 上下起伏, 不要求正在上涨)
    all_bars["DOWN"] = _bars(start=500.0, drift=-0.003, vol=0.05, seed=7)
    sectors["DOWN"] = "SD"
    funds["DOWN"] = dict(good)
    items, _ = momentum.build_watchlist(all_bars, sectors, fundamentals=funds, n=10, gate=gate)
    assert "DOWN" in [i.symbol for i in items]


def test_pool_share_volume_gate(monkeypatch):
    from app import config

    spy = _bars(vol=0.008, seed=1)
    f = momentum.symbol_features(_bars(volume=5e6, seed=2), spy["close"])  # 500 万股 × ~$100 = $5 亿/日
    assert momentum.in_pool(f, 10, 100e6, 0.03)
    monkeypatch.setattr(config, "POOL_MIN_SHARE_VOL", 10e6)
    assert not momentum.in_pool(f, 10, 100e6, 0.03)


def test_watchlist_sector_cap():
    all_bars = {"SPY": _bars(vol=0.008, seed=1)}
    for k in range(6):
        all_bars[f"T{k}"] = _bars(vol=0.04, seed=20 + k)
    sectors = {s: "Tech" for s in all_bars}
    items, _ = momentum.build_watchlist(all_bars, sectors, fundamentals=None, n=10, max_per_sector=3)
    assert len(items) == 3


def test_fundamentals_empty_info_not_cached(monkeypatch):
    """限流时 yfinance 返回空 info 而不抛异常 —— 不能当成真数据缓存。"""
    from app.data import fundamentals as F

    class FakeTk:
        info = {"trailingPegRatio": None}
        quarterly_income_stmt = None
        upgrades_downgrades = None

    saved = {}
    monkeypatch.setattr("app.data.yf_session.ticker", lambda s: FakeTk())
    monkeypatch.setattr(F.db, "get_kv", lambda k, d=None: None)
    monkeypatch.setattr(F.db, "set_kv", lambda k, v: saved.__setitem__(k, v))
    out = F.get("ZZZ", refresh=True)
    assert out.get("error") and not saved


def test_watchlist_cap_by_industry_not_sector():
    all_bars = {"SPY": _bars(vol=0.008, seed=1)}
    for k in range(6):
        all_bars[f"T{k}"] = _bars(vol=0.04, seed=30 + k)
    sectors = {s: "Technology" for s in all_bars}
    funds = {s: {"rev_growth": 0.2, "net_upgrades_90d": 0, "sector": "Technology",
                 "industry": "Semiconductors" if s in ("T0", "T1", "T2", "T3") else "Software"}
             for s in all_bars}
    items, _ = momentum.build_watchlist(all_bars, sectors, fundamentals=funds, n=10,
                                        max_per_sector=3, gate=lambda f: (True, []))
    inds = [funds[i.symbol]["industry"] for i in items]
    assert inds.count("Semiconductors") == 3 and inds.count("Software") == 2


def test_fundamental_gate_rules():
    from app.data import fundamentals as F

    ok = {"rev_growth": 0.2, "gross_margin": 0.6, "op_cashflow": 1e8, "dilution_yoy": 0.02}
    assert F.gate(ok)[0]
    assert not F.gate({**ok, "rev_growth": 0.05})[0]
    assert not F.gate({**ok, "op_cashflow": -1})[0]
    assert not F.gate({**ok, "dilution_yoy": 0.25})[0]
    assert F.gate({**ok, "gross_margin": None})[0]  # 银行等无毛利率: 跳过该项
    assert not F.gate({"error": "x"})[0]


def test_rule_veto_is_code_not_llm():
    assert news_judge.rule_veto({"event_type": "offering_dilution", "materiality": 1,
                                 "is_about_company": True})[0]
    assert not news_judge.rule_veto({"event_type": "analyst_downgrade", "materiality": 1,
                                     "is_about_company": True})[0]
    # LLM 自报 veto 不直接生效
    assert not news_judge.rule_veto({"event_type": "contract_product", "materiality": 2,
                                     "llm_veto": True, "is_about_company": True})[0]
    # 新闻不是在讲这家公司 → 不否决
    assert not news_judge.rule_veto({"event_type": "guidance_down", "materiality": 3,
                                     "is_about_company": False})[0]
    assert news_judge.rule_veto({"event_type": "no_material_news", "materiality": 0,
                                 "upcoming_binary_event": "财报 12/10"})[0]


def test_catalyst_requires_confirmed_positive_hard_event():
    ok = {"event_type": "contract_product", "materiality": 2, "sentiment": 1,
          "is_about_company": True, "confirmed": True, "upcoming_binary_event": None}
    assert news_judge.is_catalyst(ok)[0]
    assert not news_judge.is_catalyst({**ok, "confirmed": False})[0]          # 传闻/预期不算
    assert not news_judge.is_catalyst({**ok, "confirmed": None})[0]           # 没说清楚也不算
    assert not news_judge.is_catalyst({**ok, "event_type": "analyst_upgrade"})[0]  # 观点不是事实
    assert not news_judge.is_catalyst({**ok, "materiality": 1})[0]
    assert not news_judge.is_catalyst({**ok, "sentiment": 0})[0]
    assert not news_judge.is_catalyst({**ok, "is_about_company": "false"})[0]
    assert not news_judge.is_catalyst({**ok, "upcoming_binary_event": "FDA 12/9"})[0]  # 触发否决
    assert news_judge.is_catalyst({**ok, "event_type": "approval_policy", "materiality": "3",
                                   "sentiment": "2", "confirmed": "true"})[0]
    assert not news_judge.is_catalyst(None)[0]


def test_price_target_cut_is_not_a_downgrade_veto():
    # KLAC 2026-12-06: 大摩只下调目标价 (维持增持) 曾被当成降级剔除 —— 目标价变动不否决
    assert "price_target_change" in news_judge.EVENT_TYPES
    assert not news_judge.rule_veto({"event_type": "price_target_change", "materiality": 3,
                                     "is_about_company": True})[0]


def test_rule_veto_normalizes_local_model_blanks():
    for blank in ["无", "null", "None", "N/A", "", "暂无"]:
        assert not news_judge.rule_veto({"event_type": "no_material_news", "materiality": 0,
                                         "upcoming_binary_event": blank})[0], blank
    assert not news_judge.rule_veto({"event_type": "guidance_down", "materiality": "3",
                                     "is_about_company": "false"})[0]
    assert news_judge.rule_veto({"event_type": "guidance_down", "materiality": "2",
                                 "is_about_company": "true"})[0]


def test_chat_json_tolerates_fences(monkeypatch):
    from app.services import ai

    monkeypatch.setattr(ai, "_chat", lambda *a, **k: '好的\n```json\n{"event_type": "mna", "materiality": 2}\n```')
    assert ai.chat_json("x") == {"event_type": "mna", "materiality": 2}
    bad = '{\n  "track_record": "超预期后"利好兑现"明显",\n  "news_tone": "中性"\n}'
    monkeypatch.setattr(ai, "_chat", lambda *a, **k: bad)
    assert ai.chat_json("x") == {"track_record": '超预期后"利好兑现"明显', "news_tone": "中性"}
    monkeypatch.setattr(ai, "_chat", lambda *a, **k: "没有 JSON")
    assert ai.chat_json("x") is None
