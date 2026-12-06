"""持仓/订单/成交台账的统一 CRUD 层 —— executor/ladder/monitor 共用, SQL 不散落。

台账原则 (v1 教训):
- 券商是真相源, 本地台账每个 tick 与之对账, 永不单信本地状态。
- 台账行带 account_number, 多账户混跑时不会互相打架。
"""

from __future__ import annotations

import json
import time
from typing import Any, Optional

from . import db


# ---------------------------------------------------------------- plans

def plans_for_day(day: str, status: Optional[str] = None) -> list[dict]:
    if status:
        rows = db.query("SELECT * FROM plans WHERE trade_date = ? AND status = ? ORDER BY score DESC",
                        (day, status))
    else:
        rows = db.query("SELECT * FROM plans WHERE trade_date = ? ORDER BY score DESC", (day,))
    return [dict(r) for r in rows]


def get_plan(plan_id: int) -> Optional[dict]:
    row = db.query_one("SELECT * FROM plans WHERE id = ?", (plan_id,))
    return dict(row) if row else None


def set_plan_status(plan_id: int, status: str, reason: str = "",
                    entry_price: Optional[float] = None, qty: Optional[int] = None,
                    risk_dollars: Optional[float] = None) -> None:
    db.execute(
        "UPDATE plans SET status = ?, block_reason = ?, "
        "entry_price = COALESCE(?, entry_price), qty = COALESCE(?, qty), "
        "risk_dollars = COALESCE(?, risk_dollars) WHERE id = ?",
        (status, reason or None, entry_price, qty, risk_dollars, plan_id),
    )


# ---------------------------------------------------------------- positions

def open_positions() -> list[dict]:
    return [dict(r) for r in db.query("SELECT * FROM positions WHERE status = 'open' ORDER BY id")]


def get_position(pos_id: int) -> Optional[dict]:
    row = db.query_one("SELECT * FROM positions WHERE id = ?", (pos_id,))
    return dict(row) if row else None


def get_open_position_by_symbol(symbol: str) -> Optional[dict]:
    row = db.query_one("SELECT * FROM positions WHERE symbol = ? AND status = 'open'",
                       (symbol.upper(),))
    return dict(row) if row else None


def get_position_by_plan(plan_id: int) -> Optional[dict]:
    """该 plan 建过的仓 (不限状态) —— 入场成交判重必须含已平仓, 只查 open 会
    让已平旧仓的成交单反复触发重建仓。"""
    row = db.query_one("SELECT * FROM positions WHERE plan_id = ?", (plan_id,))
    return dict(row) if row else None


def create_position(*, symbol: str, qty: float, avg_entry_price: float, plan_id: int,
                    stop: float, target1: float, target2: float, opened_date: str,
                    time_stop_date: str, entry_features: dict, account_number: str) -> int:
    key = f"v2-{symbol.upper()}-{plan_id}"
    from .. import config

    # 出场方式在开仓时定死 (切换开关不影响已开仓位): trail = T1 后移动止损, fixed = 固定 T2
    exit_mode = "trail" if config.TRAIL_ATR_AFTER_T1 > 0 else "fixed"
    trail_k = float(config.TRAIL_ATR_AFTER_T1) if exit_mode == "trail" else 0.0  # k 也随仓定死
    cur = db.execute(
        "INSERT OR IGNORE INTO positions (position_key, symbol, qty, qty_opened, avg_entry_price, "
        "status, plan_id, mgmt_stage, stop_current, target1, target2, opened_date, time_stop_date, "
        "entry_features, account_number, exit_mode, trail_k, updated_at) "
        "VALUES (?, ?, ?, ?, ?, 'open', ?, 0, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (key, symbol.upper(), qty, qty, avg_entry_price, plan_id, stop, target1, target2,
         opened_date, time_stop_date, json.dumps(entry_features, ensure_ascii=False),
         account_number, exit_mode, trail_k, time.time()),
    )
    # INSERT 被忽略 (position_key 冲突) 时 lastrowid 是连接级残留值, 可能指向
    # 别的表的行 —— 只有 rowcount==1 代表真的插入了新行, 否则按 key 回查。
    if cur.rowcount == 1:
        return cur.lastrowid
    row = db.query_one("SELECT id FROM positions WHERE position_key = ?", (key,))
    return row["id"]


def update_position(pos_id: int, **fields: Any) -> None:
    if not fields:
        return
    fields["updated_at"] = time.time()
    sets = ", ".join(f"{k} = ?" for k in fields)
    db.execute(f"UPDATE positions SET {sets} WHERE id = ?", (*fields.values(), pos_id))


def close_position_row(pos_id: int, *, exit_price: float, realized_pnl: float,
                       exit_reason: str, closed_date: str, holding_days: int) -> None:
    pos = get_position(pos_id)
    if not pos:
        return
    entry = pos["avg_entry_price"] or 0
    update_position(
        pos_id, status="closed", qty=0, exit_price=exit_price, realized_pnl=realized_pnl,
        return_pct=round((exit_price / entry - 1) * 100, 2) if entry else None,
        exit_reason=exit_reason, closed_date=closed_date, holding_days=holding_days,
    )


# ---------------------------------------------------------------- orders

def record_order(*, client_order_id: Optional[str], broker_order_id: str, symbol: str,
                 side: str, type_: str, tif: str, qty: float, role: str,
                 position_id: Optional[int] = None, plan_id: Optional[int] = None,
                 limit_price: Optional[float] = None, stop_price: Optional[float] = None,
                 status: str = "new") -> int:
    cur = db.execute(
        "INSERT INTO orders (client_order_id, broker_order_id, position_id, plan_id, symbol, side, "
        "type, tif, qty, limit_price, stop_price, status, role, created_at, updated_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
        "ON CONFLICT(client_order_id) DO UPDATE SET broker_order_id = excluded.broker_order_id, "
        "status = excluded.status, updated_at = excluded.updated_at",
        (client_order_id, broker_order_id, position_id, plan_id, symbol.upper(), side, type_, tif,
         qty, limit_price, stop_price, status, role, time.time(), time.time()),
    )
    return cur.lastrowid


def update_order_status(broker_order_id: str, status: str,
                        filled_avg_price: Optional[float] = None,
                        filled_qty: Optional[float] = None) -> None:
    db.execute(
        "UPDATE orders SET status = ?, filled_avg_price = COALESCE(?, filled_avg_price), "
        "filled_qty = COALESCE(?, filled_qty), updated_at = ? WHERE broker_order_id = ?",
        (status, filled_avg_price, filled_qty, time.time(), broker_order_id),
    )


def orders_for_position(pos_id: int, active_only: bool = False) -> list[dict]:
    sql = "SELECT * FROM orders WHERE position_id = ?"
    if active_only:
        sql += " AND status IN ('new', 'accepted', 'partially_filled', 'pending_new', 'held')"
    return [dict(r) for r in db.query(sql + " ORDER BY id", (pos_id,))]


def order_by_broker_id(broker_order_id: str) -> Optional[dict]:
    row = db.query_one("SELECT * FROM orders WHERE broker_order_id = ?", (broker_order_id,))
    return dict(row) if row else None


def order_by_client_id(client_order_id: str) -> Optional[dict]:
    row = db.query_one("SELECT * FROM orders WHERE client_order_id = ?", (client_order_id,))
    return dict(row) if row else None


# ---------------------------------------------------------------- trades (成交流水)

def record_trade(*, position_id: Optional[int], symbol: str, side: str, qty: float,
                 price: float, role: str, broker_order_id: str, filled_at: str) -> None:
    exists = db.query_one(
        "SELECT id FROM trades WHERE broker_order_id = ? AND qty = ? AND price = ?",
        (broker_order_id, qty, price),
    )
    if exists:
        return
    db.execute(
        "INSERT INTO trades (position_id, symbol, side, qty, price, role, broker_order_id, "
        "filled_at, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (position_id, symbol.upper(), side, qty, price, role, broker_order_id, filled_at, time.time()),
    )


def trades_for_day(day: str) -> list[dict]:
    return [dict(r) for r in db.query(
        "SELECT * FROM trades WHERE filled_at LIKE ? ORDER BY filled_at", (f"{day}%",))]


def entries_today(day: str) -> int:
    row = db.query_one(
        "SELECT COUNT(*) c FROM trades WHERE side = 'buy' AND role = 'entry' AND filled_at LIKE ?",
        (f"{day}%",))
    return int(row["c"]) if row else 0
