"""分批止盈梯子状态机 —— 「每日落袋」的执行核心。

改造自 RH-UswingTrader autopilot/manage.py 的 mgmt_stage 思路, 落地为 Alpaca OCO 对:

  入场成交 (stage 0):
    OCO-A: ½ 仓, 止盈 T1 (+0.75R) + 止损 stop_init      —— 快落袋腿
    OCO-B: 余仓, 止盈 T2 (+2R)  + 止损 stop_init         —— 跑者腿
  T1 成交 (→ stage 1):
    撤 OCO-B, 重挂 OCO-B': 止盈 T2 不变 + 止损改保本(入场价)
  T2 / 止损 / 时间止损任一成交 → 平仓完成, 台账落结果标签。

幂等: 所有单据带确定性 client_order_id (v2-{role}-{pos_id})，重复提交返回原单。
股数账本: OCO 保证同批股票不被两张卖单重复占用 (直接挂全仓止损+半仓限价会被
Alpaca 以 insufficient qty 拒绝)。
"""

from __future__ import annotations

import logging

from ..core import store
from .broker import Broker, BrokerError

log = logging.getLogger("swing2.ladder")


def coid(role: str, pos_id: int) -> str:
    return f"v2-{role}-{pos_id}"


def place_initial_ladder(broker: Broker, pos: dict) -> None:
    """入场成交后挂 OCO-A (T1+止损) 与 OCO-B (T2+止损)。幂等可重入。"""
    pos_id = pos["id"]
    qty = int(pos["qty"])
    half = qty // 2
    runner = qty - half
    symbol = pos["symbol"]
    stop = pos["stop_current"]
    legs = []
    if half >= 1:
        legs.append(("ocoA", half, pos["target1"]))
        legs.append(("ocoB", runner, pos["target2"]))
    else:
        legs.append(("ocoB", qty, pos["target2"]))  # 仓位太小不分批, 单腿到 T2

    for role, q, tp in legs:
        cid = coid(role, pos_id)
        if store.order_by_client_id(cid):
            continue  # 已挂过
        resp = broker.place_oco_sell(symbol=symbol, qty=q, limit_price=tp,
                                     stop_price=stop, client_order_id=cid)
        _record_oco(resp, cid, pos_id, role, q, tp, stop)
        log.info("pos %s %s: placed %s qty=%s tp=%.2f stop=%.2f", pos_id, symbol, role, q, tp, stop)


def promote_to_breakeven(broker: Broker, pos: dict) -> None:
    """T1 成交 → stage 1: 撤跑者腿 OCO-B, 重挂止损=保本价的 OCO-B'。幂等可重入。
    exit_mode=trail 时改挂纯止损单 (无 T2 限价腿), 之后由 ratchet_trail 每日上移。"""
    if (pos.get("exit_mode") or "fixed") == "trail":
        _promote_to_trail(broker, pos)
        return
    pos_id = pos["id"]
    new_cid = coid("ocoB1", pos_id)
    if store.order_by_client_id(new_cid):
        store.update_position(pos_id, mgmt_stage=1, stop_current=pos["avg_entry_price"])
        return

    old = store.order_by_client_id(coid("ocoB", pos_id))
    if old and old["broker_order_id"]:
        broker.cancel_order(old["broker_order_id"])
        store.update_order_status(old["broker_order_id"], "canceled")

    runner_qty = _runner_qty(pos)
    if runner_qty < 1:
        store.update_position(pos_id, mgmt_stage=1)
        return
    breakeven = pos["avg_entry_price"]
    resp = broker.place_oco_sell(symbol=pos["symbol"], qty=runner_qty,
                                 limit_price=pos["target2"], stop_price=breakeven,
                                 client_order_id=new_cid)
    _record_oco(resp, new_cid, pos_id, "ocoB1", runner_qty, pos["target2"], breakeven)
    store.update_position(pos_id, mgmt_stage=1, stop_current=breakeven)
    log.info("pos %s %s: stage 1, runner stop -> breakeven %.2f", pos_id, pos["symbol"], breakeven)


def _promote_to_trail(broker: Broker, pos: dict) -> None:
    """trail 模式的 T1 迁移: 撤 OCO-B, 余仓挂 GTC 纯止损 @ 保本价 (role=trail)。幂等可重入。"""
    pos_id = pos["id"]
    cid = coid("trail", pos_id)
    breakeven = pos["avg_entry_price"]
    if store.order_by_client_id(cid):
        store.update_position(pos_id, mgmt_stage=1,
                              stop_current=max(pos.get("stop_current") or 0, breakeven))
        return
    old = store.order_by_client_id(coid("ocoB", pos_id))
    if old and old["broker_order_id"]:
        broker.cancel_order(old["broker_order_id"])
        store.update_order_status(old["broker_order_id"], "canceled")
    runner_qty = _runner_qty(pos)
    if runner_qty < 1:
        store.update_position(pos_id, mgmt_stage=1)
        return
    resp = broker.place_order(symbol=pos["symbol"], qty=runner_qty, side="sell", order_type="stop",
                              tif="gtc", stop_price=breakeven, client_order_id=cid)
    from ..data import bars as _bars

    store.update_position(pos_id, t1_date=_bars.today_str())
    store.record_order(client_order_id=cid, broker_order_id=resp.get("id", ""), symbol=pos["symbol"],
                       side="sell", type_="stop", tif="gtc", qty=runner_qty, role="trail",
                       position_id=pos_id, stop_price=breakeven, status=resp.get("status", "new"))
    store.update_position(pos_id, mgmt_stage=1, stop_current=breakeven)
    log.info("pos %s %s: stage 1 (trail), runner stop -> breakeven %.2f", pos_id, pos["symbol"], breakeven)


def trail_stop_level(highs, atr: float, k: float) -> float | None:
    """移动止损价 = 持仓以来最高价 - k × ATR14 (用已收盘 K 线, 次日生效, 与回测同口径)。"""
    if atr is None or atr != atr or atr <= 0 or not len(highs):
        return None
    return float(max(highs)) - k * float(atr)


def ratchet_trail(broker: Broker, pos: dict, new_stop: float) -> bool:
    """把 trail 余仓的止损上移到 new_stop (只升不降)。用 PATCH 改单, 不先撤后挂。
    返回 True 表示改了。找不到活动的 trail 止损单时不动 (由 heal_missing_ladder 补挂)。"""
    cur = float(pos.get("stop_current") or 0)
    if new_stop is None or new_stop <= cur + 0.01:
        return False
    active = [o for o in store.orders_for_position(pos["id"], active_only=True)
              if o["side"] == "sell" and (o["role"] or "").startswith(("trail", "heal"))
              and o["type"] == "stop"]
    if not active:
        log.warning("pos %s %s: 无活动 trail 止损单, 跳过上移 (等自愈补挂)", pos["id"], pos["symbol"])
        return False
    o = active[-1]
    n = sum(1 for x in store.orders_for_position(pos["id"]) if (x["role"] or "") == "trail")
    new_cid = f"{coid('trail', pos['id'])}-r{n}"
    resp = broker.replace_stop(o["broker_order_id"], new_stop, client_order_id=new_cid)
    store.update_order_status(o["broker_order_id"], "replaced")
    store.record_order(client_order_id=resp.get("client_order_id") or new_cid,
                       broker_order_id=resp.get("id", ""),
                       symbol=pos["symbol"], side="sell", type_="stop", tif="gtc", qty=o["qty"],
                       role="trail", position_id=pos["id"], stop_price=round(new_stop, 2),
                       status=resp.get("status", "new"))
    store.update_position(pos["id"], stop_current=round(new_stop, 2))
    log.info("pos %s %s: trail stop %.2f -> %.2f", pos["id"], pos["symbol"], cur, new_stop)
    return True


def covered_shares(live_rows: list[dict]) -> float:
    """券商侧活动卖单真正覆盖的股数。

    OCO 的限价腿与止损腿 (role 同前缀, 后者带 _stop 后缀) 是**同一批股数
    的一份保护**, 只能计一次 —— 逐单累加会双计, 把裸仓误判为全覆盖
    (2026-07-06 纸面首日混沌测试抓到的真实事故: 撤掉 OCO-A 后 61 股裸奔,
    自愈却认为 62+62=124 ≥ 123)。止损腿单独存活 (对腿已消失) 时照常计入。
    """
    by_role: dict[str, float] = {}
    for r in live_rows:
        role = r.get("role") or ""
        by_role[role] = by_role.get(role, 0.0) + float(r.get("remaining") or 0)
    total = 0.0
    for role, q in by_role.items():
        if role.endswith("_stop") and role[: -len("_stop")] in by_role:
            continue  # OCO 对的另一半已计入
        total += q
    return total


def heal_missing_ladder(broker: Broker, pos: dict, broker_qty: float) -> bool:
    """止损自愈: 检查在券商侧的活动卖单是否覆盖剩余股数; 缺失则重挂。

    返回 True 表示做了修复动作 (需要告警)。v1 教训: 保护腿悄悄失效 = 裸仓过夜。
    """
    pos_id = pos["id"]
    active = [o for o in store.orders_for_position(pos_id, active_only=True)
              if o["side"] == "sell"]
    live_rows = []
    for o in active:
        try:
            live = broker.get_order(o["broker_order_id"])
        except BrokerError:
            store.update_order_status(o["broker_order_id"], "unknown")
            continue
        st = live.get("status", "")
        store.update_order_status(o["broker_order_id"], st,
                                  _f(live.get("filled_avg_price")), _f(live.get("filled_qty")))
        if st in ("new", "accepted", "partially_filled", "held", "pending_new"):
            live_rows.append({"role": o["role"],
                              "remaining": float(live.get("qty") or 0) - float(live.get("filled_qty") or 0)})
    covered = covered_shares(live_rows)

    if covered >= broker_qty - 0.01 or broker_qty < 1:
        return False

    # 裸仓: 按当前阶段重挂完整梯子腿
    log.warning("pos %s %s: NAKED %.0f/%.0f covered — re-attaching ladder",
                pos_id, pos["symbol"], covered, broker_qty)
    naked_qty = int(broker_qty - covered)
    stage = int(pos["mgmt_stage"] or 0)
    stop = pos["avg_entry_price"] if stage >= 1 else pos["stop_current"]
    cid = coid(f"heal{stage}", pos_id) + f"-{int(broker_qty)}"
    if stage >= 1 and (pos.get("exit_mode") or "fixed") == "trail":
        # trail 余仓: 补挂纯止损 @ 当前移动止损价 —— 绝不把 T2 上限挂回去
        stop = max(float(pos.get("stop_current") or 0), float(pos["avg_entry_price"] or 0))
        if not store.order_by_client_id(cid):
            resp = broker.place_order(symbol=pos["symbol"], qty=naked_qty, side="sell",
                                      order_type="stop", tif="gtc", stop_price=stop,
                                      client_order_id=cid)
            store.record_order(client_order_id=cid, broker_order_id=resp.get("id", ""),
                               symbol=pos["symbol"], side="sell", type_="stop", tif="gtc",
                               qty=naked_qty, role="trail", position_id=pos_id, stop_price=stop,
                               status=resp.get("status", "new"))
        return True
    if not store.order_by_client_id(cid):
        resp = broker.place_oco_sell(symbol=pos["symbol"], qty=naked_qty,
                                     limit_price=pos["target2"], stop_price=stop,
                                     client_order_id=cid)
        _record_oco(resp, cid, pos_id, f"heal{stage}", naked_qty, pos["target2"], stop)
    return True


def _runner_qty(pos: dict) -> int:
    qty = int(pos["qty_opened"])
    return qty - qty // 2


def _record_oco(resp: dict, cid: str, pos_id: int, role: str, qty: int,
                tp: float, stop: float) -> None:
    """OCO 响应含 parent(限价止盈) + legs(止损); 两条都入台账。"""
    store.record_order(
        client_order_id=cid, broker_order_id=resp.get("id", ""), symbol=resp.get("symbol", ""),
        side="sell", type_="limit", tif="gtc", qty=qty, role=role,
        position_id=pos_id, limit_price=tp, status=resp.get("status", "new"),
    )
    for leg in resp.get("legs") or []:
        store.record_order(
            client_order_id=leg.get("client_order_id"), broker_order_id=leg.get("id", ""),
            symbol=leg.get("symbol", ""), side="sell", type_="stop", tif="gtc",
            qty=qty, role=f"{role}_stop", position_id=pos_id, stop_price=stop,
            status=leg.get("status", "held"),
        )


def _f(v) -> float | None:
    try:
        return float(v) if v is not None else None
    except (TypeError, ValueError):
        return None
