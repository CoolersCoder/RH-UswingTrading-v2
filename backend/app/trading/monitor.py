"""盘中监控 tick (每 5 分钟) —— 台账对账 + 梯子状态迁移 + 止损自愈 + 熔断评估。

原则 (v1 教训):
- 券商是真相源: 每个 tick 从券商拉订单/持仓对账, 永不单信本地台账。
- 自愈: 保护腿缺失 (被手撤/过期/拒单) → 一个 tick 内重挂 + 告警。
- 熔断只「禁止加风险」, 绝不盲目清仓 (GTC 止损就是退出机制)。
"""

from __future__ import annotations

import logging

from .. import config
from ..core import db, store
from ..data import bars
from ..services import notify, reports
from . import executor, ladder, risk
from .broker import BrokerError, get_broker

log = logging.getLogger("swing2.monitor")

_FILLED = ("filled",)
_DONE = ("filled", "canceled", "expired", "rejected", "done_for_day")


def tick() -> dict:
    """一次完整监控循环。任何一步失败不阻塞其余步骤。"""
    broker = get_broker()
    if not broker.configured:
        return {"skip": "broker 未配置"}
    day = bars.today_str()
    out: dict = {"day": day}

    try:
        out["fills"] = _sync_fills(broker, day)
    except Exception as exc:  # noqa: BLE001
        log.exception("sync_fills failed")
        out["fills_error"] = str(exc)

    try:
        out["ladder"] = _advance_ladders(broker, day)
    except Exception as exc:  # noqa: BLE001
        log.exception("advance_ladders failed")
        out["ladder_error"] = str(exc)

    try:
        out["heal"] = _self_heal(broker)
    except Exception as exc:  # noqa: BLE001
        log.exception("self_heal failed")
        out["heal_error"] = str(exc)

    try:
        out["breaker"] = _eval_breaker(broker, day)
    except Exception as exc:  # noqa: BLE001
        log.exception("eval_breaker failed")
        out["breaker_error"] = str(exc)

    try:
        out["sentinel"] = _move_sentinel(broker, day)
    except Exception as exc:  # noqa: BLE001
        log.exception("move_sentinel failed")
        out["sentinel_error"] = str(exc)

    try:
        out["time_stop_backstop"] = _time_stop_backstop(broker, day)
    except Exception as exc:  # noqa: BLE001
        log.exception("time_stop_backstop failed")
        out["time_stop_error"] = str(exc)

    try:
        _update_marks(broker)
    except Exception:  # noqa: BLE001
        log.exception("update_marks failed")

    _track_outage(out)
    return out


def _track_outage(out: dict) -> None:
    """失联跟踪 + 外部心跳。

    2026-07-14 整机睡眠 / 07-15 盘中断网 3 小时, 两次全程零告警 —— 机器睡着
    或断网时本机发不出任何邮件, 唯一可靠的告警是外部 dead man's switch:
    每个健康 tick ping 一次 HEARTBEAT_URL (healthchecks.io 类服务), 外部
    服务超时未收到 ping 即发告警。失联期间不 ping (监控名存实亡不算活着),
    恢复后第一个健康 tick 发事后通报 (此时网络已通, SMTP 发得出去)。
    """
    dead = "fills_error" in out and "ladder_error" in out  # 券商完全不可达
    state = db.get_kv("monitor_outage") or {}
    if dead:
        db.set_kv("monitor_outage", {"n": int(state.get("n", 0)) + 1,
                                     "since": state.get("since") or out.get("day", "")})
        return
    if int(state.get("n", 0)) >= 3:
        notify.alert(
            f"监控失联已恢复: 期间连续 {state['n']} 次 tick 券商不可达 "
            f"(自 {state.get('since', '?')}); 失联窗口内梯子迁移/自愈/熔断均未运行, "
            "建议人工核对持仓与保护腿。",
            subject="swing2 监控恢复通报")
    if state:
        db.set_kv("monitor_outage", {})
    if config.HEARTBEAT_URL:
        try:
            import requests

            requests.get(config.HEARTBEAT_URL, timeout=10)
        except Exception as exc:  # noqa: BLE001 — 心跳失败绝不影响监控
            log.warning("heartbeat ping failed: %s", exc)


def _move_sentinel(broker, day: str) -> dict:
    """异动哨兵: 持仓单日波动超 SENTINEL_MOVE_ATR×ATR → AI 搜新闻解释 + 告警。

    只解释不动仓 (止损单就是保护); 每仓每日最多报一次; 每 tick 最多解释 2 个
    (LLM 调用有延迟, 不能拖垮监控循环)。"""
    from ..services import ai as ai_mod

    threshold = config.SENTINEL_MOVE_ATR
    if threshold <= 0 or not config.ai_enabled():
        return {"alerted": []}
    alerted = []
    budget = 2  # 每 tick 上限
    for pos in store.open_positions():
        if budget <= 0:
            break
        sym = pos["symbol"]
        kv_key = f"sentinel-{day}-{sym}"
        if db.get_kv(kv_key):
            continue
        px = broker.latest_price(sym)
        df_sym = bars.read_df(sym).tail(1)
        if not px or len(df_sym) == 0:
            continue
        prev_close = float(df_sym["close"].iloc[-1])
        plan = store.get_plan(pos["plan_id"]) if pos["plan_id"] else None
        atr = None
        if plan:
            import json as _json

            try:
                atr = (_json.loads(plan.get("features_json") or "{}")).get("atr14")
            except _json.JSONDecodeError:
                atr = None
        if not atr or prev_close <= 0:
            continue
        move = px - prev_close
        if abs(move) < threshold * float(atr):
            continue
        move_pct = (px / prev_close - 1) * 100
        db.set_kv(kv_key, {"move_pct": round(move_pct, 2), "ts": day})
        text = ai_mod.explain_move(sym, move_pct, px, pos.get("stop_current"))
        headline = text or f"{sym} 今日 {move_pct:+.1f}% (超 {threshold}×ATR), 未获取到解读。"
        notify.alert(headline, subject=f"swing2 持仓异动: {sym} {move_pct:+.1f}%")
        alerted.append(sym)
        budget -= 1
    return {"alerted": alerted}


def _time_stop_backstop(broker, day: str) -> dict:
    """时间止损兜底: 15:50 定时任务是单点, 若错过 (进程重启/机器休眠),
    每个 tick 在 15:45 后或对「已逾期」持仓补刀。"""
    from datetime import datetime
    from zoneinfo import ZoneInfo

    if not broker.is_market_open():
        return {"closed": []}
    now_et = datetime.now(ZoneInfo("America/New_York"))
    late_today = (now_et.hour, now_et.minute) >= (15, 45)
    closed = []
    for pos in store.open_positions():
        if executor.time_stop_exempt(pos):
            continue
        due = pos.get("time_stop_date") or "9999"
        if due < day or (due == day and late_today):
            try:
                executor.manual_close(pos["id"], reason="time_stop")
                closed.append(pos["symbol"])
                if due < day:
                    notify.alert(f"逾期时间止损补刀: {pos['symbol']} (应于 {due} 平仓)",
                                 subject="swing2 时停兜底")
            except Exception as exc:  # noqa: BLE001
                log.error("time stop backstop %s failed: %s", pos["symbol"], exc)
    return {"closed": closed}


# ---------------------------------------------------------------- fills

def _sync_fills(broker, day: str) -> dict:
    """同步券商订单状态; 入场成交 → 建台账仓 + 挂初始梯子。

    单个订单对账失败只记错误继续 —— 一个坏单不能阻塞其余订单的成交确认
    (卡住新入场单的梯子挂单 = 裸仓)。"""
    recent = broker.orders(status="all", limit=200)
    entry_fills = 0
    errors = 0
    for bo in recent:
        try:
            entry_fills += _sync_one_order(broker, bo, day)
        except Exception:  # noqa: BLE001
            errors += 1
            log.exception("sync fill %s %s failed", bo.get("symbol"), bo.get("id"))
    out = {"entry_fills": entry_fills}
    if errors:
        out["errors"] = errors
    return out


def _sync_one_order(broker, bo: dict, day: str) -> int:
    """单个券商订单对账。返回本单新建的仓数 (0/1)。"""
    oid = bo.get("id", "")
    local = store.order_by_broker_id(oid)
    if not local:
        return 0
    st = bo.get("status", "")
    store.update_order_status(oid, st, _f(bo.get("filled_avg_price")), _f(bo.get("filled_qty")))
    if st in _FILLED and float(bo.get("filled_qty") or 0) > 0:
        store.record_trade(
            position_id=local["position_id"], symbol=bo["symbol"],
            side=bo["side"], qty=float(bo["filled_qty"]),
            price=float(bo.get("filled_avg_price") or 0), role=local["role"],
            broker_order_id=oid, filled_at=(bo.get("filled_at") or "")[:19],
        )

    # 入场成交且该 plan 从未建过仓 → 建仓 + 初始梯子。判重必须按 plan 且
    # 不限状态: 已平旧仓的 entry 成交单会在券商最近订单里停留数日, 只按
    # symbol 查 open 会让每个 tick 都重试建仓 (position_key 冲突 → 崩溃)。
    if local["role"] != "entry" or st not in _FILLED or not local["plan_id"]:
        return 0
    plan = store.get_plan(local["plan_id"])
    if not plan or store.get_position_by_plan(plan["id"]) \
            or store.get_open_position_by_symbol(bo["symbol"]):
        return 0
    fill_px = float(bo.get("filled_avg_price") or 0)
    qty = float(bo.get("filled_qty") or 0)
    risk_ps = (plan["signal_close"] or fill_px) - (plan["stop_init"] or 0)
    account_number = ""
    try:
        account_number = broker.account().get("account_number", "")
    except BrokerError:
        pass
    pos_id = store.create_position(
        symbol=bo["symbol"], qty=qty, avg_entry_price=fill_px,
        plan_id=plan["id"], stop=fill_px - risk_ps,
        target1=fill_px + config.TARGET1_R * risk_ps,
        target2=fill_px + config.TARGET2_R * risk_ps,
        opened_date=day,
        time_stop_date=executor.trading_days_ahead(day, config.TIME_STOP_DAYS),
        entry_features=executor.plan_entry_features(plan),
        account_number=account_number,
    )
    pos = store.get_position(pos_id)
    ladder.place_initial_ladder(broker, pos)
    return 1


# ---------------------------------------------------------------- ladder transitions

def _advance_ladders(broker, day: str) -> dict:
    """T1 腿成交 → 保本迁移; 仓位在券商侧消失 → 平仓落账。"""
    promoted = 0
    closed = 0
    broker_positions = {p["symbol"]: p for p in broker.positions()}

    for pos in store.open_positions():
        pos_id = pos["id"]
        # T1 (ocoA 限价腿) 成交?
        oco_a = store.order_by_client_id(ladder.coid("ocoA", pos_id))
        if oco_a and int(pos["mgmt_stage"] or 0) == 0:
            try:
                live = broker.get_order(oco_a["broker_order_id"])
            except BrokerError:
                live = None
            if live and live.get("status") in _FILLED:
                ladder.promote_to_breakeven(broker, pos)
                promoted += 1
                pos = store.get_position(pos_id)

        # 券商侧已无该仓 → 全部腿结算, 平仓落账
        bp = broker_positions.get(pos["symbol"])
        broker_qty = float(bp.get("qty") or 0) if bp else 0.0
        if broker_qty <= 0:
            _finalize_position(pos, day)
            closed += 1
        else:
            store.update_position(pos_id, qty=broker_qty)
    return {"promoted": promoted, "closed": closed}


def _finalize_position(pos: dict, day: str) -> None:
    """用成交流水结算已消失的持仓: 已实现盈亏 + 结果标签。"""
    pos_id = pos["id"]
    sells = [t for t in _trades_for_position(pos_id) if t["side"] == "sell"]
    if not sells:
        # 券商侧消仓却无卖出成交 —— 券商侧丢仓 (paper 引擎不一致/账户重置等)。
        # 诚实结算: 按全额成本核销 (exit=0), 打专用标签 broker_lost 让记分卡排除,
        # 绝不伪造平价平仓掩盖 —— 真实权益冲击已由券商 equity 如实进回撤指标。
        qty = pos.get("qty_opened") or pos.get("qty") or 0
        entry = pos["avg_entry_price"] or 0
        log.error("pos %s %s: vanished without sell fills (write off $%.2f)",
                  pos_id, pos["symbol"], entry * qty)
        notify.alert(f"持仓 {pos['symbol']} 在券商侧消失但无卖出成交, 已按全额成本 "
                     f"${entry * qty:,.2f} 核销, 请人工核对券商账户",
                     subject="swing2 台账异常")
        store.close_position_row(pos_id, exit_price=0.0, realized_pnl=round(-entry * qty, 2),
                                 exit_reason="broker_lost", closed_date=day,
                                 holding_days=_holding_days(pos, day))
        return
    entry = pos["avg_entry_price"] or 0
    realized = sum((t["price"] - entry) * t["qty"] for t in sells)
    exit_px = sells[-1]["price"]
    reason = _exit_reason(pos, sells)
    store.close_position_row(pos_id, exit_price=exit_px, realized_pnl=round(realized, 2),
                             exit_reason=reason, closed_date=day,
                             holding_days=_holding_days(pos, day))
    log.info("pos %s %s closed: %s realized=$%.2f", pos_id, pos["symbol"], reason, realized)


def _exit_reason(pos: dict, sells: list[dict]) -> str:
    roles = {t["role"] for t in sells}
    stage = int(pos["mgmt_stage"] or 0)
    if pos.get("exit_reason") in ("time_stop", "manual"):
        base = pos["exit_reason"]
        return f"t1_then_{base}" if stage >= 1 and base == "time_stop" else base
    if "trail" in roles and stage >= 1:
        return "t1_then_trail"  # 移动止损出场 (赢家跑完)
    if any(r.endswith("_stop") for r in roles):
        return "t1_then_stop" if stage >= 1 else "stop"
    if "ocoB" in roles or "ocoB1" in roles:
        return "target2"
    if "ocoA" in roles and stage == 0:
        return "stop"  # A 腿限价没到就没了 → 多半是止损腿
    return "closed"


def _trades_for_position(pos_id: int) -> list[dict]:
    return [dict(r) for r in db.query(
        "SELECT * FROM trades WHERE position_id = ? ORDER BY filled_at", (pos_id,))]


def _holding_days(pos: dict, day: str) -> int:
    row = db.query_one(
        "SELECT COUNT(DISTINCT date) c FROM bars WHERE symbol = 'SPY' AND date >= ? AND date <= ?",
        (pos.get("opened_date") or day, day))
    return int(row["c"]) if row and row["c"] else 1


# ---------------------------------------------------------------- self heal / breaker / marks

def _self_heal(broker) -> dict:
    healed = []
    broker_positions = {p["symbol"]: float(p.get("qty") or 0) for p in broker.positions()}
    for pos in store.open_positions():
        qty = broker_positions.get(pos["symbol"], 0.0)
        if qty >= 1 and ladder.heal_missing_ladder(broker, pos, qty):
            healed.append(pos["symbol"])
    if healed:
        notify.alert(f"止损自愈已重挂: {', '.join(healed)}", subject="swing2 裸仓自愈")
    return {"healed": healed}


def _eval_breaker(broker, day: str) -> str:
    """日亏损熔断: 软 = 禁新入场; 硬 = 撤未成交入场单 + 告警。不清仓。"""
    account = broker.account()
    equity = float(account.get("equity") or 0)
    last = float(account.get("last_equity") or 0)
    if last <= 0:
        return ""
    change = (equity - last) / last
    current = risk.breaker_state(day)

    if change <= -config.DAILY_LOSS_HARD_PCT and current != "hard":
        risk.set_breaker(day, "hard")
        canceled = 0
        for o in broker.orders(status="open"):
            local = store.order_by_broker_id(o.get("id", ""))
            if local and local["role"] == "entry":
                broker.cancel_order(o["id"])
                store.update_order_status(o["id"], "canceled")
                canceled += 1
        notify.alert(f"硬熔断: 当日 {change*100:.1f}%, 已撤 {canceled} 张未成交入场单。"
                     f"存量 GTC 止损保持, 不盲目清仓。", subject="swing2 硬熔断")
        return "hard"
    if change <= -config.DAILY_LOSS_SOFT_PCT and not current:
        risk.set_breaker(day, "soft")
        notify.alert(f"软熔断: 当日 {change*100:.1f}%, 今日禁止新入场。", subject="swing2 软熔断")
        return "soft"
    return current


def _update_marks(broker) -> None:
    """MAE/MFE 标记 (研究用): 用最新价更新每个持仓的最不利/最有利波幅。"""
    for pos in store.open_positions():
        px = broker.latest_price(pos["symbol"])
        entry = pos["avg_entry_price"] or 0
        if not px or not entry:
            continue
        move = (px / entry - 1) * 100
        mae = min(pos.get("mae") if pos.get("mae") is not None else 0.0, move)
        mfe = max(pos.get("mfe") if pos.get("mfe") is not None else 0.0, move)
        store.update_position(pos["id"], mae=round(mae, 2), mfe=round(mfe, 2))


def eod_reconcile() -> dict:
    """16:15 ET: 最终成交同步 + 平仓结算 + daily_pnl + 持仓名日线补录。"""
    broker = get_broker()
    if not broker.configured:
        return {"skip": "broker 未配置"}
    day = bars.today_str()
    _sync_fills(broker, day)
    _advance_ladders(broker, day)
    summary = reports.write_daily_pnl(day)
    for pos in store.open_positions():
        bars.mark_membership(pos["symbol"], day, in_universe=True, held=True)
    return {"day": day, **summary}


def _f(v):
    try:
        return float(v) if v is not None else None
    except (TypeError, ValueError):
        return None
