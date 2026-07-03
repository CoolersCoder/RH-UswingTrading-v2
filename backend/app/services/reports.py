"""日报/绿日日历/权益曲线/晋级记分卡 —— 用户 KPI 的落地层。"""

from __future__ import annotations

import logging
from typing import Optional

from .. import config
from ..core import db, store
from ..trading import risk
from ..trading.broker import BrokerError, get_broker

log = logging.getLogger("swing2.reports")


def write_daily_pnl(day: str) -> dict:
    """EOD: 汇总当日已实现盈亏 → daily_pnl (green = realized > 0)。"""
    trades = store.trades_for_day(day)
    realized = 0.0
    exits = 0
    entries = 0
    for t in trades:
        if t["side"] == "sell" and t["position_id"]:
            pos = store.get_position(t["position_id"])
            entry = (pos or {}).get("avg_entry_price") or 0
            realized += (t["price"] - entry) * t["qty"]
            exits += 1
        elif t["side"] == "buy" and t["role"] == "entry":
            entries += 1

    equity = unrealized = None
    broker = get_broker()
    if broker.configured:
        try:
            account = broker.account()
            equity = float(account.get("equity") or 0)
            unrealized = sum(float(p.get("unrealized_pl") or 0) for p in broker.positions())
        except BrokerError as exc:
            log.error("eod account fetch failed: %s", exc)

    db.execute(
        "INSERT OR REPLACE INTO daily_pnl (day, realized_pnl, unrealized_eod, equity_close, "
        "green, trade_count, entries_count, exits_count, breaker_state) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (day, round(realized, 2), unrealized, equity, 1 if realized > 0 else 0,
         len(trades), entries, exits, risk.breaker_state(day) or None),
    )
    return {"realized": round(realized, 2), "entries": entries, "exits": exits,
            "equity": equity}


def daily_pnl(start: str = "1970-01-01", end: str = "2100-01-01") -> list[dict]:
    return [dict(r) for r in db.query(
        "SELECT * FROM daily_pnl WHERE day >= ? AND day <= ? ORDER BY day", (start, end))]


def equity_curve(limit: int = 400) -> list[dict]:
    rows = db.query(
        "SELECT day, equity_close FROM daily_pnl WHERE equity_close IS NOT NULL ORDER BY day")
    out = [{"date": r["day"], "equity": r["equity_close"]} for r in rows]
    step = max(1, len(out) // limit)
    return out[::step]


def scorecard() -> dict:
    """晋级记分卡: 实盘讨论前必须达标的前向纸面指标 (Phase 3 标准)。"""
    rows = daily_pnl()
    closed = [dict(r) for r in db.query(
        "SELECT * FROM positions WHERE status = 'closed' AND exit_reason != 'end' ORDER BY closed_date")]

    n_days = len(rows)
    green_days = sum(1 for r in rows if (r["realized_pnl"] or 0) > 0)
    cash_in_pct = round(green_days / n_days * 100, 1) if n_days else None

    wins = [p for p in closed if (p["realized_pnl"] or 0) > 0]
    win_rate = round(len(wins) / len(closed) * 100, 1) if closed else None
    gross_win = sum(p["realized_pnl"] or 0 for p in wins)
    gross_loss = -sum(p["realized_pnl"] or 0 for p in closed if (p["realized_pnl"] or 0) <= 0)
    pf = round(gross_win / gross_loss, 2) if gross_loss > 0 else None

    eq = [r["equity_close"] for r in rows if r["equity_close"]]
    max_dd = None
    if eq:
        peak = eq[0]
        dd = 0.0
        for v in eq:
            peak = max(peak, v)
            dd = max(dd, (peak - v) / peak)
        max_dd = round(dd * 100, 2)

    criteria = {
        "trading_days": {"value": n_days, "target": 20, "pass": n_days >= 20},
        "closed_trades": {"value": len(closed), "target": 30, "pass": len(closed) >= 30},
        "win_rate_pct": {"value": win_rate, "target": 55, "pass": (win_rate or 0) >= 55},
        "profit_factor": {"value": pf, "target": 1.3, "pass": (pf or 0) >= 1.3},
        "cash_in_day_pct": {"value": cash_in_pct, "target": 60, "pass": (cash_in_pct or 0) >= 60},
        "max_drawdown_pct": {"value": max_dd, "target": 6,
                             "pass": max_dd is not None and max_dd <= 6},
    }
    return {
        "criteria": criteria,
        "all_pass": all(c["pass"] for c in criteria.values()),
        "note": "全部达标才讨论实盘。纸面全自动阶段的唯一目的就是喂饱这张记分卡。",
        "trade_mode": config.TRADE_MODE,
    }


def positions_view() -> list[dict]:
    """持仓视图: 附带 R 进度 (前端 R 进度条直接用)。"""
    out = []
    for pos in store.open_positions():
        entry = pos["avg_entry_price"] or 0
        stop0 = None
        risk_ps = None
        plan = store.get_plan(pos["plan_id"]) if pos["plan_id"] else None
        if plan and plan["signal_close"] and plan["stop_init"]:
            risk_ps = plan["signal_close"] - plan["stop_init"]
        px: Optional[float] = None
        broker = get_broker()
        if broker.configured:
            px = broker.latest_price(pos["symbol"])
        r_now = None
        if px and entry and risk_ps:
            r_now = round((px - entry) / risk_ps, 2)
        out.append({**pos, "last_price": px, "r_now": r_now,
                    "risk_per_share": round(risk_ps, 4) if risk_ps else None,
                    "stop_init": stop0})
    return out
