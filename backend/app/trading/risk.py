"""下单前风控闸门 —— 唯一的下单守门人 (移植自 RH-SwingTrade api/app/risk.py 并适配 v2)。

所有下单路径 (executor 自动入场 / ladder 挂单 / 手动平仓) 必经 enforce_pre_trade。
风险递减的订单 (平仓/减仓, is_entry=False) 只过 kill switch + 单笔上限 —— 永远可以减风险。

v2 的调整:
- HALT_TRADING 落地到 db.kv (网页可一键开关, 重启不丢), env 只作初始值。
- 日亏损双级熔断: 软 (禁新入场) / 硬 (撤单+禁一切加风险, 但不盲目清仓)。
- 去掉 v1 的 PDT 守卫细节, 保留等效检查 (资金 >$25k 是本项目前提)。
"""

from __future__ import annotations

import time
from typing import Optional

from fastapi import HTTPException

from .. import config
from ..core import db

_HALT_KV = "halt_trading"
_BREAKER_KV = "daily_breaker"  # {"day": "...", "level": "soft"|"hard"}


def is_halted() -> bool:
    v = db.get_kv(_HALT_KV)
    if v is None:
        return config.halt_default()
    return bool(v)


def set_halted(value: bool) -> None:
    db.set_kv(_HALT_KV, bool(value))


def breaker_state(day: str) -> str:
    """当日熔断级别: '' | 'soft' | 'hard' (kv 锁存, 当日有效)。"""
    v = db.get_kv(_BREAKER_KV) or {}
    return v.get("level", "") if v.get("day") == day else ""


def set_breaker(day: str, level: str) -> None:
    db.set_kv(_BREAKER_KV, {"day": day, "level": level, "ts": time.time()})


def risk_config() -> dict:
    return {
        "halted": is_halted(),
        "risk_per_trade_pct": config.RISK_PER_TRADE_PCT,
        "max_order_notional": config.MAX_ORDER_NOTIONAL,
        "max_position_pct": config.MAX_POSITION_PCT,
        "max_concurrent_positions": config.MAX_CONCURRENT_POSITIONS,
        "max_new_entries_per_day": config.MAX_NEW_ENTRIES_PER_DAY,
        "max_sector_positions": config.MAX_SECTOR_POSITIONS,
        "max_gross_exposure_pct": config.MAX_GROSS_EXPOSURE_PCT,
        "daily_loss_soft_pct": config.DAILY_LOSS_SOFT_PCT,
        "daily_loss_hard_pct": config.DAILY_LOSS_HARD_PCT,
        "trade_mode": config.TRADE_MODE,
        "paper": config.is_paper(),
    }


def enforce_pre_trade(
    *,
    side: str,
    symbol: str,
    qty: float,
    est_price: float,
    is_entry: bool = True,
    account: Optional[dict] = None,
    positions: Optional[list] = None,
    entries_today: int = 0,
    day: str = "",
) -> None:
    """违反任何守卫 → HTTPException 4xx。数值型限制为 0 = 关闭该项。"""
    symbol = (symbol or "").upper()

    # 1) 总开关 —— 一切禁止
    if is_halted():
        raise HTTPException(403, "HALT_TRADING 已开启, 拒绝所有下单。")

    notional = max(float(qty or 0), 0.0) * max(float(est_price or 0), 0.0)

    # 2) 单笔上限 (所有订单)
    cap = config.MAX_ORDER_NOTIONAL
    if cap > 0 and notional > cap:
        raise HTTPException(422, f"单笔 ≈${notional:,.0f} 超过 MAX_ORDER_NOTIONAL ${cap:,.0f}。")

    # 风险递减的订单直接放行 —— 永远可以减风险
    if not is_entry:
        return

    # ---- 以下仅对入场 (加风险) 订单 ----

    # 3) 当日熔断锁存
    if day:
        level = breaker_state(day)
        if level in ("soft", "hard"):
            raise HTTPException(423, f"当日{level}熔断已触发, 禁止新入场 (平仓不受限)。")

    # 4) 每日入场上限
    mn = config.MAX_NEW_ENTRIES_PER_DAY
    if mn > 0 and entries_today >= mn:
        raise HTTPException(429, f"已达每日新入场上限 MAX_NEW_ENTRIES_PER_DAY={mn}。")

    # 5) 最大并发仓位
    mc = config.MAX_CONCURRENT_POSITIONS
    if mc > 0 and positions is not None:
        held = {str(p.get("symbol", "")).upper() for p in positions}
        if symbol not in held and len(held) >= mc:
            raise HTTPException(422, f"已持有 {len(held)} 仓 (上限 {mc}), 无法开 {symbol}。")

    if not account:
        return  # 账户状态不可用: 余下守卫降级跳过

    equity = float(account.get("equity") or 0)
    last_equity = float(account.get("last_equity") or 0)
    buying_power = float(account.get("buying_power") or 0)

    # 6) 日亏损软熔断 (账户级双保险; 熔断锁存由 monitor 落 kv)
    dl = config.DAILY_LOSS_SOFT_PCT
    if dl > 0 and last_equity > 0:
        change = (equity - last_equity) / last_equity
        if change <= -dl:
            raise HTTPException(423, f"当日回撤 {change*100:.1f}% 已破软熔断线 "
                                     f"{dl*100:.1f}%, 禁新入场。")

    # 7) 购买力
    if buying_power > 0 and notional > buying_power:
        raise HTTPException(422, f"单笔 ≈${notional:,.0f} 超过购买力 ${buying_power:,.0f}。")

    # 8) 单仓集中度
    mp = config.MAX_POSITION_PCT
    if mp > 0 and equity > 0 and notional > 0:
        held_val = 0.0
        for p in positions or []:
            if str(p.get("symbol", "")).upper() == symbol:
                held_val = abs(float(p.get("market_value") or 0))
                break
        post = (held_val + notional) / equity
        if post > mp:
            raise HTTPException(422, f"该入场后 {symbol} ≈{post*100:.0f}% 仓位, "
                                     f"超过 MAX_POSITION_PCT {mp*100:.0f}%。")

    # 9) 总敞口
    mg = config.MAX_GROSS_EXPOSURE_PCT
    if mg > 0 and equity > 0:
        gross = sum(abs(float(p.get("market_value") or 0)) for p in positions or [])
        if (gross + notional) / equity > mg:
            raise HTTPException(422, f"总敞口将达 {(gross+notional)/equity*100:.0f}%, "
                                     f"超过 MAX_GROSS_EXPOSURE_PCT {mg*100:.0f}%。")
