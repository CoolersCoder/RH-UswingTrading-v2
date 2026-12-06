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
from . import ladder, risk
from .broker import BrokerError, get_broker

log = logging.getLogger("swing2.executor")


def spy_open_gap() -> float | None:
    """SPY 当前价相对昨收的变动 (开盘环境)。拿不到数据返回 None (放行)。"""
    broker = get_broker()
    spy_now = broker.latest_price("SPY")
    spy_df = bars.read_df("SPY")
    if not spy_now or spy_df is None or len(spy_df) == 0:
        return None
    prev_close = float(spy_df["close"].iloc[-1])
    if prev_close <= 0:
        return None
    return spy_now / prev_close - 1.0


def execute_day(day: str | None = None) -> dict:
    """执行当日全部 approved 计划。返回汇总。"""
    day = day or bars.today_str()
    broker = get_broker()
    if not broker.configured:
        return {"error": "broker 未配置 (APCA_API_KEY/SECRET)", "executed": 0}
    if not broker.is_market_open():
        return {"error": "市场未开盘, 跳过", "executed": 0}

    # 宏观事件闸: FOMC 决议日 / CPI 发布日不开新仓 (全市场的财报日)。
    from ..data import macro_calendar

    macro_calendar.alert_if_exhausted(day)
    event = macro_calendar.entry_blocked(day)
    if event:
        for plan in store.plans_for_day(day, status="approved"):
            store.set_plan_status(plan["id"], "skipped", f"宏观事件闸: 今日 {event}")
        log.warning("macro event veto: %s on %s, all entries skipped", event, day)
        return {"day": day, "executed": 0, "macro_event_veto": event}

    # 开盘环境闸: 大盘状态门用的是昨日收盘, SPY 今晨大幅低开 = 环境已变,
    # 不在下坠的刀口上接飞刀 —— 当日全部入场作废 (存量梯子不受影响)。
    veto = config.OPEN_GAP_VETO_PCT
    gap = spy_open_gap()
    if veto > 0 and gap is not None and gap <= -veto:
        for plan in store.plans_for_day(day, status="approved"):
            store.set_plan_status(plan["id"], "skipped",
                                  f"开盘闸: SPY 低开 {gap*100:.1f}%")
        log.warning("open gap veto: SPY %.2f%%, all entries skipped", gap * 100)
        return {"day": day, "executed": 0, "open_gap_veto": round(gap, 4)}

    results = []
    for plan in store.plans_for_day(day, status="approved"):
        # 单计划异常绝不炸断循环 —— 一个标的取价失败让后面的计划全部
        # 静默搁浅 (次日 expired), 比单个计划失败严重得多。
        try:
            results.append(execute_plan(plan, day))
        except Exception as exc:  # noqa: BLE001
            log.exception("plan %s %s: execute crashed", plan["id"], plan["symbol"])
            store.set_plan_status(plan["id"], "blocked", f"执行异常: {exc}")
            results.append({"plan_id": plan["id"], "symbol": plan["symbol"],
                            "status": "blocked", "reason": str(exc)})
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

    # 市值上限预裁剪 —— 与回测同口径 (portfolio.run_portfolio 入场行:
    # min(风险股数, 权重上限, 敞口余量)): 止损贴近的候选降仓继续买,
    # 不留给风控闸整单拒绝。风控闸仍是最终防线, 这里只是先对齐口径。
    equity = float(account.get("equity") or 0)
    gross = sum(abs(float(p.get("market_value") or 0)) for p in positions)
    caps = [c for c in (
        equity * config.MAX_POSITION_PCT if config.MAX_POSITION_PCT > 0 else None,
        config.MAX_ORDER_NOTIONAL if config.MAX_ORDER_NOTIONAL > 0 else None,
        equity * config.MAX_GROSS_EXPOSURE_PCT - gross if config.MAX_GROSS_EXPOSURE_PCT > 0 else None,
    ) if c is not None]

    try:
        pp = sizing.compute_position(
            account_size=equity,
            entry=price, stop=stop_at_entry,
            risk_pct=config.RISK_PER_TRADE_PCT,
            buying_power=float(account.get("buying_power") or 0),
            max_position_value=min(caps) if caps else None,
        )
    except ValueError as exc:
        return _skip(f"仓位计算失败: {exc}")
    if pp.shares < 1:
        return _skip("可开股数 < 1 (风险预算或市值上限不足)")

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
    """手动平仓: 撤掉该仓全部活动卖单 → 市价清仓。平仓永远被允许 (风险递减)。

    reason='manual' 时记入干预日志 —— 四周后用数据回答「不干预会怎样」。"""
    broker = get_broker()
    pos = store.get_position(pos_id)
    if not pos or pos["status"] != "open":
        raise HTTPException(404, "持仓不存在或已平")
    if reason == "manual":
        log_intervention("manual_close", symbol=pos["symbol"], position_id=pos_id,
                         detail={"qty": pos["qty"], "stop": pos["stop_current"],
                                 "target2": pos["target2"], "stage": pos["mgmt_stage"],
                                 "price_at_action": broker.latest_price(pos["symbol"])})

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


def time_stop_exempt(pos: dict) -> bool:
    """trail 模式且已过 T1 的余仓不受时间止损 (让赢家跑, 只靠移动止损出场; 回测 E2 口径)。"""
    return (pos.get("exit_mode") or "fixed") == "trail" and int(pos.get("mgmt_stage") or 0) >= 1


def trail_sweep(day: str | None = None) -> dict:
    """盘前: trail 余仓按「持仓以来最高价 - k×ATR14」上移止损 (只升不降, PATCH 改单)。
    用已收盘 K 线 (昨日), 与回测「收盘后算、次日生效」同口径。单仓失败不影响其它。"""
    from ..strategy.indicators import atr as atr_fn

    broker = get_broker()
    if not broker.configured:
        return {"moved": 0}
    moved, errors = [], []
    for pos in store.open_positions():
        # k 用开仓时定死的值: 关掉开关只影响新仓, 已在跑的 trail 余仓照常上移 (否则止损冻结 + 豁免时停 = 搁浅)
        k = float(pos.get("trail_k") or 0) or config.TRAIL_ATR_AFTER_T1
        if not time_stop_exempt(pos) or k <= 0:
            continue
        try:
            df = bars.read_df(pos["symbol"])
            if df is None or len(df) < 20:
                continue
            # 与回测同口径: T1 当天收盘后才开始算, 次日起生效 —— 需有 T1 日之后的 K 线
            last_bar = str(df.index[-1])[:10]
            if pos.get("t1_date") and last_bar <= pos["t1_date"]:
                continue
            since = df[df.index >= (pos.get("opened_date") or "")]
            a = atr_fn(df, 14).iloc[-1]
            new = ladder.trail_stop_level(since["high"].tolist(), float(a), k)
            if ladder.ratchet_trail(broker, pos, new):
                moved.append(pos["symbol"])
        except Exception as exc:  # noqa: BLE001
            errors.append(pos["symbol"])
            log.error("trail sweep %s failed: %s", pos["symbol"], exc)
    return {"moved": moved, "errors": errors}


def time_stop_sweep(day: str | None = None) -> dict:
    """15:50 ET: 到达时间止损日的持仓, 市价平余仓。"""
    day = day or bars.today_str()
    broker = get_broker()
    if not broker.configured or not broker.is_market_open():
        return {"closed": 0}
    closed = []
    for pos in store.open_positions():
        if time_stop_exempt(pos):
            continue
        if (pos.get("time_stop_date") or "9999") <= day:
            try:
                manual_close(pos["id"], reason="time_stop")
                closed.append(pos["symbol"])
            except HTTPException as exc:
                log.error("time stop %s failed: %s", pos["symbol"], exc.detail)
    return {"closed": len(closed), "symbols": closed}


def earnings_exit_sweep(day: str | None = None) -> dict:
    """财报强平: 明天 (含今天盘后) 出财报的持仓, 今天 15:50 市价平掉。

    宁可少赚不赌财报 —— 财报跳空是止损防不住的唯一常见场景。"""
    from ..data import earnings

    if not config.EARNINGS_EXIT_ENABLED:
        return {"closed": 0, "disabled": True}
    day = day or bars.today_str()
    broker = get_broker()
    if not broker.configured or not broker.is_market_open():
        return {"closed": 0}
    next_day = trading_days_ahead(day, 2)  # 下一个交易日
    closed = []
    for pos in store.open_positions():
        d = earnings.next_earnings(pos["symbol"])
        if d and day <= d <= next_day:
            try:
                manual_close(pos["id"], reason="earnings_exit")
                closed.append(pos["symbol"])
                log.info("earnings exit: %s reports %s", pos["symbol"], d)
            except HTTPException as exc:
                log.error("earnings exit %s failed: %s", pos["symbol"], exc.detail)
    return {"closed": len(closed), "symbols": closed}


def log_intervention(action: str, *, symbol: str = "", position_id: int | None = None,
                     detail: dict | None = None) -> None:
    """干预日志: 每次人工操作落 journal (kind=intervention), 供复盘对照。"""
    import time as _time

    db.execute(
        "INSERT INTO journal_entries (day, symbol, position_id, kind, text, meta, created_at) "
        "VALUES (?, ?, ?, 'intervention', ?, ?, ?)",
        (bars.today_str(), symbol.upper() or None, position_id,
         f"人工干预: {action}" + (f" {symbol}" if symbol else ""),
         json.dumps(detail or {}, ensure_ascii=False, default=str), _time.time()),
    )


def trading_days_ahead(start_day: str, n: int) -> str:
    """从 start_day (含) 起第 n 个交易日的日期。

    历史部分用库内 SPY 日线; 未来日期 bars 里必然没有 —— 2026-07-06 发现
    入场时算时停日期永远落到自然日兜底, 5 个交易日被拉成 8 个自然日,
    与回测口径 (第 ts 个交易日平仓) 分叉 —— 未来部分改用券商官方日历。
    两者都拿不到时按自然日 +n+3 兜底。
    """
    rows = db.query(
        "SELECT DISTINCT date FROM bars WHERE symbol = 'SPY' AND date >= ? ORDER BY date LIMIT ?",
        (start_day, max(n, 1)),
    )
    if len(rows) >= n:
        return rows[n - 1]["date"]
    import datetime as _dt

    broker = get_broker()
    if broker.configured:
        end = (_dt.date.fromisoformat(start_day) + _dt.timedelta(days=n * 2 + 10)).isoformat()
        try:
            cal = [c.get("date") for c in broker.calendar(start_day, end)]
            if len(cal) >= n:
                return cal[n - 1]
        except BrokerError:
            pass

    d = _dt.date.fromisoformat(start_day) + _dt.timedelta(days=n + 3)
    return d.isoformat()


def plan_entry_features(plan: dict) -> dict:
    try:
        return json.loads(plan.get("features_json") or "{}")
    except json.JSONDecodeError:
        return {}
