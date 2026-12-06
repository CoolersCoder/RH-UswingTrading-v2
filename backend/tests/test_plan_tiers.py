"""三级候选: 第一级 auto 模式自动批准; 第二级永远待人工批准; 批准第一级不碰第二级。"""

import sqlite3

import pytest

from app.core import db, store
from app.strategy import screener


@pytest.fixture()
def fresh_db(monkeypatch):
    conn = sqlite3.connect(":memory:", check_same_thread=False)
    conn.row_factory = sqlite3.Row
    monkeypatch.setattr(db, "_conn", conn)
    for ddl in db._SCHEMA.values():
        conn.execute(ddl)
    conn.commit()
    return conn


def _cand(sym):
    return screener.Candidate(symbol=sym, setup="pullback_ma", score=80, signal_close=100.0,
                              stop_init=95.0, target1=103.75, target2=110.0, sector="X",
                              reasons=["r"], features={"atr14": 4.0})


def test_tier2_never_auto_approved(fresh_db):
    screener.write_plans([_cand("AAA")], "2026-12-07", auto_approve=True, tier=1)
    screener.write_plans([_cand("BBB")], "2026-12-07", auto_approve=True, tier=2)
    st = {p["symbol"]: p["status"] for p in store.plans_for_day("2026-12-07")}
    assert st == {"AAA": "approved", "BBB": "proposed"}


def test_approve_all_skips_tier2(fresh_db, monkeypatch):
    from app.routers import plan as plan_router

    monkeypatch.setattr(plan_router.bars, "today_str", lambda: "2026-12-07")
    screener.write_plans([_cand("AAA")], "2026-12-07", auto_approve=False, tier=1)
    screener.write_plans([_cand("BBB")], "2026-12-07", auto_approve=False, tier=2)
    assert plan_router.approve_all() == {"approved": 1}
    st = {p["symbol"]: p["status"] for p in store.plans_for_day("2026-12-07")}
    assert st == {"AAA": "approved", "BBB": "proposed"}
