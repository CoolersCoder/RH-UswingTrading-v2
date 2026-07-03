"""入场执行器 —— 把 approved 的 plans 变成真实订单 (09:35 ET 由 scheduler 调用)。

流程 (与回测口径一致):
  1. 跳空过滤: 最新价偏离信号收盘 > ENTRY_GAP_SKIP_PCT → skip。
  2. 仓位: compute_position (风险 % + 购买力上限)。
  3. 风控: enforce_pre_trade (唯一闸门)。
  4. 市价 DAY 单入场, client_order_id = v2-entry-{plan_id} (幂等)。
  5. 成交检测与梯子挂单由 monitor tick 负责 (职责分离)。
"""

from __future__ import annotations

import json
import logging

from fastapi import HTTPException

from .. import config
from ..core import db, store
from ..data import bars
from ..strategy import sizing
from . import risk
from .broker import BrokerError, get_broker

log = logging.getLogger("swing2.executor")


def execute_day(day: str | None = None) -> dict:
    """执行当日全部 approved 计划。返回汇总。"""
    day = day or bars.today_str()
    broker = get_broker()
    if not broker.configured:
        return {"error": "broker 未配置 (APCA_API_KEY/SECRET)", "executed": 0}
    if not broker.is_market_open():
        return {"error": "市场未开盘, 跳过", "executed": 0}

    results = []
    for plan in store.plans_for_day(day, status="approved"):
        results.append(execute_plan(plan, day))
    executed = sum(1 for r in results if r.get("status") == "executed")
    return {"day": day, "executed": executed, "results": results}


def execute_plan(plan: dict, day: str) -> dict:
    """执行单个计划。任何拒绝都写回 plans.block_reason, 不抛出。"""
    broker = get_broker()
    plan_id = plan["id"]
    symbol = plan["symbol"]

    def _skip(reason: str, status: str = "skipped") -> dict:
        store.set_plan_status(plan_id, status, reason)
        log.info("plan %s %s: %s (%s)", plan_id, symbol, status, reason)
        return {"plan_id": plan_id, "symbol": symbol, "status": status, "reason": reason}

    if store.get_open_position_by_symbol(symbol):
        return _skip("已持有该标的")

    price = broker.latest_price(symbol)
    if not price or price <= 0:
        return _skip("拿不到最新价")

    # 1) 跳空过滤
    signal_close = plan["signal_close"] or price
    gap = abs(price / signal_close - 1)
    if gap > config.ENTRY_GAP_SKIP_PCT:
        return _skip(f"跳空 {gap*100:.1f}% 超过 {config.ENTRY_GAP_SKIP_PCT*100:.0f}%")

    # 2) 仓位 (风险距离沿用信号日 ATR: risk_ps = signal_close - stop_init)
    risk_ps = signal_close - (plan["stop_init"] or 0)
    if risk_ps <= 0:
        return _skip("止损距离非法")
    stop_at_entry = price - risk_ps
    if stop_at_entry <= 0:
        return _skip("入场价过低")

    try:
        account = broker.account()
        positions = broker.positions()
    except BrokerError as exc:
        return _skip(f"券商不可达: {exc}", status="blocked")

    try:
        pp = sizing.compute_position(
            account_size=float(account.get("equity") or 0),
            entry=price, stop=stop_at_entry,
            risk_pct=config.RISK_PER_TRADE_PCT,
            buying_power=float(account.get("buying_power") or 0),
        )
    except ValueError as exc:
        return _skip(f"仓位计算失败: {exc}")
    if pp.shares < 1:
        return _skip("可开股数 < 1")

    # 3) 风控闸门
    try:
        risk.enforce_pre_trade(
            side="buy", symbol=symbol, qty=pp.shares, est_price=price,
            is_entry=True, account=account, positions=positions,
            entries_today=store.entries_today(day), day=day,
        )
    except HTTPException as exc:
        return _skip(f"风控拒绝: {exc.detail}", status="blocked")

    # 4) 市价入场 (幂等)
    cid = f"v2-entry-{plan_id}"
    try:
        resp = broker.place_order(symbol=symbol, qty=pp.shares, side="buy",
                                  order_type="market", tif="day", client_order_id=cid)
    except BrokerError as exc:
        return _skip(f"下单失败: {exc}", status="blocked")

    store.record_order(
        client_order_id=cid, broker_order_id=resp.get("id", ""), symbol=symbol,
        side="buy", type_="market", tif="day", qty=pp.shares, role="entry",
        plan_id=plan_id, status=resp.get("status", "new"),
    )
    store.set_plan_status(plan_id, "executed", entry_price=price, qty=pp.shares,
                          risk_dollars=pp.total_risk)
    log.info("plan %s %s: entry %s shares @~%.2f risk=$%.0f", plan_id, symbol,
             pp.shares, price, pp.total_risk)
    return {"plan_id": plan_id, "symbol": symbol, "status": "executed",
            "qty": pp.shares, "est_price": price}


def manual_close(pos_id: int, reason: str = "manual") -> dict:
    """手动平仓: 撤掉该仓全部活动卖单 → 市价清仓。平仓永远被允许 (风险递减)。"""
    broker = get_broker()
    pos = store.get_position(pos_id)
    if not pos or pos["status"] != "open":
        raise HTTPException(404, "持仓不存在或已平")

    risk.enforce_pre_trade(side="sell", symbol=pos["symbol"], qty=pos["qty"],
                           est_price=broker.latest_price(pos["symbol"]) or pos["avg_entry_price"],
                           is_entry=False)
    for o in store.orders_for_position(pos_id, active_only=True):
        if o["broker_order_id"]:
            broker.cancel_order(o["broker_order_id"])
            store.update_order_status(o["broker_order_id"], "canceled")
    try:
        resp = broker.close_position(pos["symbol"])
    except BrokerError as exc:
        raise HTTPException(502, f"平仓失败: {exc}") from exc
    store.record_order(
        client_order_id=None, broker_order_id=resp.get("id", ""), symbol=pos["symbol"],
        side="sell", type_="market", tif="day", qty=pos["qty"], role=reason,
        position_id=pos_id, status=resp.get("status", "new"),
    )
    store.update_position(pos_id, exit_reason=reason)
    return {"position_id": pos_id, "symbol": pos["symbol"], "status": "closing"}


def time_stop_sweep(day: str | None = None) -> dict:
    """15:50 ET: 到达时间止损日的持仓, 市价平余仓。"""
    day = day or bars.today_str()
    broker = get_broker()
    if not broker.configured or not broker.is_market_open():
        return {"closed": 0}
    closed = []
    for pos in store.open_positions():
        if (pos.get("time_stop_date") or "9999") <= day:
            try:
                manual_close(pos["id"], reason="time_stop")
                closed.append(pos["symbol"])
            except HTTPException as exc:
                log.error("time stop %s failed: %s", pos["symbol"], exc.detail)
    return {"closed": len(closed), "symbols": closed}


def trading_days_ahead(start_day: str, n: int) -> str:
    """从 start_day (含) 起第 n 个交易日的日期 —— 用 SPY 日历推算, 不足时按自然日兜底。"""
    rows = db.query(
        "SELECT DISTINCT date FROM bars WHERE symbol = 'SPY' AND date >= ? ORDER BY date LIMIT ?",
        (start_day, max(n, 1)),
    )
    if len(rows) >= n:
        return rows[n - 1]["date"]
    import datetime as _dt

    d = _dt.date.fromisoformat(start_day) + _dt.timedelta(days=n + 3)
    return d.isoformat()


def plan_entry_features(plan: dict) -> dict:
    try:
        return json.loads(plan.get("features_json") or "{}")
    except json.JSONDecodeError:
        return {}
