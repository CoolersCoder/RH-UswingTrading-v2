"""已平仓 plan 的旧成交单反复触发重建仓 —— 2026-07-13 生产事故回归。

事故链: FRT/EXR 旧仓已平 → entry 成交单仍留在券商最近 200 单里 →
_sync_fills 只按 symbol 查 open 仓判重 → 每个 tick 重试 create_position →
撞 position_key 唯一键, INSERT OR IGNORE 被忽略, 但 cur.lastrowid 返回的是
连接级残留 rowid (可能指向别的表) → get_position(残留id) = None →
place_initial_ladder TypeError, 且崩溃点之后的订单该 tick 不再同步。
"""

import sqlite3

import pytest

from app.core import db, store
from app.trading import ladder, monitor
from app.trading import executor


@pytest.fixture()
def fresh_db(monkeypatch):
    conn = sqlite3.connect(":memory:", check_same_thread=False)
    conn.row_factory = sqlite3.Row
    monkeypatch.setattr(db, "_conn", conn)
    for ddl in db._SCHEMA.values():
        conn.execute(ddl)
    conn.commit()
    return conn


def _mk_position(plan_id, symbol="FRT"):
    return store.create_position(
        symbol=symbol, qty=10, avg_entry_price=100.0, plan_id=plan_id,
        stop=95.0, target1=105.0, target2=110.0, opened_date="2026-07-06",
        time_stop_date="2026-07-10", entry_features={}, account_number="TEST")


def _mk_plan(symbol="FRT"):
    cur = db.execute(
        "INSERT INTO plans (trade_date, symbol, setup, signal_close, stop_init, status) "
        "VALUES ('2026-07-06', ?, 'pullback_ma', 100.0, 95.0, 'executed')", (symbol,))
    return cur.lastrowid


def _entry_order(broker_order_id, symbol, plan_id):
    store.record_order(
        client_order_id=f"v2-entry-{plan_id}", broker_order_id=broker_order_id,
        symbol=symbol, side="buy", type_="market", tif="day", qty=10,
        role="entry", plan_id=plan_id, status="new")
    return {"id": broker_order_id, "symbol": symbol, "side": "buy", "status": "filled",
            "filled_avg_price": 100.0, "filled_qty": 10,
            "filled_at": "2026-07-06T13:35:00Z"}


class _Broker:
    configured = True

    def __init__(self, orders):
        self._orders = orders

    def orders(self, status="all", limit=200):
        return self._orders

    def account(self):
        return {"account_number": "TEST"}


def test_create_position_key_conflict_returns_existing_id(fresh_db):
    pos_id = _mk_position(plan_id=6)
    # 污染连接级 last_insert_rowid: 往别的表成功插几行, 让残留值 != pos_id
    db.execute("INSERT INTO kv (key, value) VALUES ('a', '1')")
    db.execute("INSERT INTO kv (key, value) VALUES ('b', '2')")
    dup_id = _mk_position(plan_id=6)  # 撞 position_key, INSERT 被忽略
    assert dup_id == pos_id
    assert store.get_position(dup_id) is not None


def test_create_position_after_close_still_returns_row(fresh_db):
    pos_id = _mk_position(plan_id=6)
    store.close_position_row(pos_id, exit_price=90.0, realized_pnl=-100.0,
                             exit_reason="stop", closed_date="2026-07-07", holding_days=1)
    db.execute("INSERT INTO kv (key, value) VALUES ('a', '1')")
    again = _mk_position(plan_id=6)
    pos = store.get_position(again)
    assert pos is not None and pos["id"] == pos_id


def test_sync_fills_skips_closed_plan_position(fresh_db, monkeypatch):
    plan_id = _mk_plan("FRT")
    pos_id = _mk_position(plan_id, "FRT")
    store.close_position_row(pos_id, exit_price=90.0, realized_pnl=-100.0,
                             exit_reason="stop", closed_date="2026-07-07", holding_days=1)
    bo = _entry_order("b-frt", "FRT", plan_id)

    calls = []
    monkeypatch.setattr(ladder, "place_initial_ladder", lambda broker, pos: calls.append(pos))

    out = monitor._sync_fills(_Broker([bo]), "2026-07-13")
    assert out == {"entry_fills": 0}
    assert calls == []
    n = db.query_one("SELECT COUNT(*) c FROM positions")["c"]
    assert n == 1  # 没有为已平 plan 重建仓


def test_sync_fills_bad_order_does_not_block_rest(fresh_db, monkeypatch):
    bad_plan = _mk_plan("FRT")
    bad = _entry_order("b-bad", "FRT", bad_plan)
    good_plan = _mk_plan("GS")
    good = _entry_order("b-good", "GS", good_plan)

    real_update = store.update_order_status

    def poisoned(broker_order_id, *a, **kw):
        if broker_order_id == "b-bad":
            raise RuntimeError("boom")
        return real_update(broker_order_id, *a, **kw)

    monkeypatch.setattr(store, "update_order_status", poisoned)
    monkeypatch.setattr(executor, "trading_days_ahead", lambda day, n: "2026-07-20")
    calls = []
    monkeypatch.setattr(ladder, "place_initial_ladder", lambda broker, pos: calls.append(pos))

    out = monitor._sync_fills(_Broker([bad, good]), "2026-07-13")
    assert out == {"entry_fills": 1, "errors": 1}
    # 坏单之后的入场单照常建仓, 且 ladder 拿到的是真实仓位行 (回归: 曾拿到 None)
    assert len(calls) == 1 and calls[0] is not None and calls[0]["symbol"] == "GS"
