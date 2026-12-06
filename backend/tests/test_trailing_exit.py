"""T1 后移动止损 (exit_mode=trail, 2026-12-06 用户同意上线) —— 保护腿的不变量:
止损只升不降; 任何时刻余仓都被止损单覆盖; 不会把 T2 上限挂回去; 余仓不受时间止损。"""

import sqlite3

import pytest

from app import config
from app.core import db, store
from app.trading import executor, ladder, monitor


@pytest.fixture()
def fresh_db(monkeypatch):
    conn = sqlite3.connect(":memory:", check_same_thread=False)
    conn.row_factory = sqlite3.Row
    monkeypatch.setattr(db, "_conn", conn)
    for ddl in db._SCHEMA.values():
        conn.execute(ddl)
    conn.commit()
    return conn


class FakeBroker:
    configured = True

    def __init__(self):
        self.orders = {}
        self.n = 0
        self.calls = []

    def _new(self, **o):
        self.n += 1
        oid = f"o{self.n}"
        self.orders[oid] = {"id": oid, "status": "new", "filled_qty": "0", **o}
        return self.orders[oid]

    def place_oco_sell(self, *, symbol, qty, limit_price, stop_price, client_order_id=None):
        self.calls.append(("oco", qty, limit_price, stop_price))
        parent = self._new(symbol=symbol, qty=str(qty), type="limit", client_order_id=client_order_id)
        leg = self._new(symbol=symbol, qty=str(qty), type="stop", client_order_id=f"{client_order_id}-sl",
                        status="held")
        return {**parent, "legs": [leg]}

    def place_order(self, *, symbol, qty, side, order_type="market", tif="gtc", limit_price=None,
                    stop_price=None, client_order_id=None):
        self.calls.append(("order", order_type, qty, limit_price, stop_price))
        return self._new(symbol=symbol, qty=str(qty), type=order_type, stop_price=stop_price,
                         limit_price=limit_price, client_order_id=client_order_id)

    def cancel_order(self, oid):
        """撤 OCO 父单时券商连带撤销其止损腿 (Alpaca OCO 语义)。"""
        self.calls.append(("cancel", oid))
        self.orders[oid]["status"] = "canceled"
        cid = self.orders[oid].get("client_order_id")
        for o in self.orders.values():
            if cid and o.get("client_order_id") == f"{cid}-sl":
                o["status"] = "canceled"
        return True

    def replace_stop(self, oid, stop_price, client_order_id=None):
        self.calls.append(("replace", oid, stop_price))
        self.orders[oid]["status"] = "replaced"
        old = self.orders[oid]
        return self._new(symbol=old["symbol"], qty=old["qty"], type="stop", stop_price=stop_price,
                         client_order_id=client_order_id)

    def get_order(self, oid):
        return self.orders[oid]


def _open(mode_on=True, monkeypatch=None):
    monkeypatch.setattr(config, "TRAIL_ATR_AFTER_T1", 2.0 if mode_on else 0)
    pid = store.create_position(symbol="AAA", qty=100, avg_entry_price=100.0, plan_id=1, stop=95.0,
                                target1=103.75, target2=110.0, opened_date="2026-12-07",
                                time_stop_date="2026-12-14", entry_features={}, account_number="x")
    return store.get_position(pid)


def test_exit_mode_fixed_at_open(fresh_db, monkeypatch):
    assert _open(True, monkeypatch)["exit_mode"] == "trail"
    monkeypatch.setattr(config, "TRAIL_ATR_AFTER_T1", 0)
    pid = store.create_position(symbol="BBB", qty=10, avg_entry_price=10.0, plan_id=2, stop=9.0,
                                target1=11, target2=12, opened_date="2026-12-07",
                                time_stop_date="2026-12-14", entry_features={}, account_number="x")
    assert store.get_position(pid)["exit_mode"] == "fixed"


def test_promote_trail_places_plain_stop_no_t2(fresh_db, monkeypatch):
    b = FakeBroker()
    pos = _open(True, monkeypatch)
    ladder.place_initial_ladder(b, pos)
    ladder.promote_to_breakeven(b, store.get_position(pos["id"]))
    p = store.get_position(pos["id"])
    assert p["mgmt_stage"] == 1 and p["stop_current"] == 100.0
    last = b.calls[-1]
    assert last[0] == "order" and last[1] == "stop" and last[2] == 50 and last[3] is None and last[4] == 100.0
    assert any(c[0] == "cancel" for c in b.calls)  # 旧 OCO-B (含 T2) 已撤
    # 幂等: 再来一次不重复下单
    n = len(b.calls)
    ladder.promote_to_breakeven(b, store.get_position(pos["id"]))
    assert len(b.calls) == n


def _covered(b, pos_id):
    """按券商侧真实状态算活动卖单覆盖的股数 (与 heal_missing_ladder 同口径)。"""
    rows = []
    for o in store.orders_for_position(pos_id):
        live = b.get_order(o["broker_order_id"])
        if o["side"] == "sell" and live["status"] in ("new", "held", "accepted"):
            rows.append({"role": o["role"], "remaining": float(live["qty"])})
    return ladder.covered_shares(rows)


def _t1_fill(b, pos_id):
    """模拟 T1 成交: OCO-A 限价腿 filled, 其止损腿随之撤销 (券商 OCO 语义)。"""
    a = store.order_by_client_id(ladder.coid("ocoA", pos_id))
    b.orders[a["broker_order_id"]]["status"] = "filled"
    leg = store.order_by_client_id(f"{ladder.coid('ocoA', pos_id)}-sl")
    b.orders[leg["broker_order_id"]]["status"] = "canceled"


def test_ratchet_only_up_and_always_covered(fresh_db, monkeypatch):
    b = FakeBroker()
    pos = _open(True, monkeypatch)
    ladder.place_initial_ladder(b, pos)
    assert _covered(b, pos["id"]) == 100
    _t1_fill(b, pos["id"])
    ladder.promote_to_breakeven(b, store.get_position(pos["id"]))
    assert _covered(b, pos["id"]) == 50  # 余仓恰好由 trail 止损单覆盖
    assert ladder.ratchet_trail(b, store.get_position(pos["id"]), 104.0)
    assert store.get_position(pos["id"])["stop_current"] == 104.0
    assert _covered(b, pos["id"]) == 50  # PATCH 改单后仍全覆盖, 无裸仓窗口
    assert not ladder.ratchet_trail(b, store.get_position(pos["id"]), 102.0)  # 不降
    assert not ladder.ratchet_trail(b, store.get_position(pos["id"]), None)
    assert store.get_position(pos["id"])["stop_current"] == 104.0
    assert _covered(b, pos["id"]) == 50
    assert sum(1 for c in b.calls if c[0] == "replace") == 1
    assert sum(1 for c in b.calls if c[0] == "cancel") == 1  # 只有 T1 时撤旧 OCO-B; 上移止损不走撤单


def test_switch_off_does_not_strand_open_trail_runner(fresh_db, monkeypatch):
    import pandas as pd

    b = FakeBroker()
    pos = _open(True, monkeypatch)
    ladder.place_initial_ladder(b, pos)
    _t1_fill(b, pos["id"])
    monkeypatch.setattr("app.data.bars.today_str", lambda: "2026-12-08")
    ladder.promote_to_breakeven(b, store.get_position(pos["id"]))
    monkeypatch.setattr(config, "TRAIL_ATR_AFTER_T1", 0)  # 用户关开关 (回滚)
    idx = pd.bdate_range("2026-11-02", "2026-12-09")
    df = pd.DataFrame({"open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0, "volume": 1e7}, index=idx)
    df.loc[df.index[-1], "high"] = 115.0  # T1 之后冲高
    monkeypatch.setattr(executor.bars, "read_df", lambda s: df)
    monkeypatch.setattr(executor, "get_broker", lambda: b)
    out = executor.trail_sweep("2026-12-10")
    assert out["moved"] == ["AAA"]  # 已开的 trail 仓照常上移 (用开仓时定死的 k=2)
    assert store.get_position(pos["id"])["stop_current"] > 100.0


def test_sweep_waits_for_bar_after_t1_day(fresh_db, monkeypatch):
    import pandas as pd

    b = FakeBroker()
    pos = _open(True, monkeypatch)
    ladder.place_initial_ladder(b, pos)
    _t1_fill(b, pos["id"])
    monkeypatch.setattr("app.data.bars.today_str", lambda: "2026-12-09")
    ladder.promote_to_breakeven(b, store.get_position(pos["id"]))
    idx = pd.bdate_range("2026-11-02", "2026-12-09")  # 最后一根 = T1 当天
    df = pd.DataFrame({"open": 100.0, "high": 120.0, "low": 99.0, "close": 100.0, "volume": 1e7}, index=idx)
    monkeypatch.setattr(executor.bars, "read_df", lambda s: df)
    monkeypatch.setattr(executor, "get_broker", lambda: b)
    assert executor.trail_sweep("2026-12-10")["moved"] == []  # 回测口径: T1 次日止损仍为保本


def test_heal_trail_reattaches_stop_not_t2(fresh_db, monkeypatch):
    b = FakeBroker()
    pos = _open(True, monkeypatch)
    store.update_position(pos["id"], mgmt_stage=1, stop_current=106.0)
    healed = ladder.heal_missing_ladder(b, store.get_position(pos["id"]), broker_qty=50)
    assert healed
    kind, otype, qty, limit, stop = b.calls[-1]
    assert kind == "order" and otype == "stop" and qty == 50 and limit is None and stop == 106.0
    assert not any(c[0] == "oco" for c in b.calls)


def test_time_stop_exemption(fresh_db, monkeypatch):
    pos = _open(True, monkeypatch)
    assert not executor.time_stop_exempt(pos)  # T1 之前照常时停
    store.update_position(pos["id"], mgmt_stage=1)
    assert executor.time_stop_exempt(store.get_position(pos["id"]))
    monkeypatch.setattr(config, "TRAIL_ATR_AFTER_T1", 0)
    pid = store.create_position(symbol="CCC", qty=10, avg_entry_price=10.0, plan_id=3, stop=9.0,
                                target1=11, target2=12, opened_date="2026-12-07",
                                time_stop_date="2026-12-14", entry_features={}, account_number="x")
    store.update_position(pid, mgmt_stage=1)
    assert not executor.time_stop_exempt(store.get_position(pid))  # 固定 T2 模式不豁免


def test_trail_level_and_exit_reason():
    assert ladder.trail_stop_level([100, 112, 108], 3.0, 2.0) == 106.0
    assert ladder.trail_stop_level([100], float("nan"), 2.0) is None
    assert monitor._exit_reason({"mgmt_stage": 1, "exit_reason": None},
                                [{"role": "ocoA"}, {"role": "trail"}]) == "t1_then_trail"
