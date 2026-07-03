"""统计口径 —— 期望R / PF / maxDD / 多口径绿日率（用户 KPI）+ Monte Carlo。"""

from __future__ import annotations

from typing import Dict, List, Optional

import numpy as np

_MC_RUNS = 1000
_RUIN_R = 15.0


def compute_stats(closed: list, days: List[dict], p) -> dict:
    trades = [c for c in closed if c.exit_reason and c.exit_reason != "end"]
    rs = np.array([t.realized / t.risk_dollars for t in trades]) if trades else np.array([])

    eq = np.array([d["equity"] for d in days])
    peak = np.maximum.accumulate(np.concatenate([[p.starting_equity], eq]))
    dd = (peak[1:] - eq) / peak[1:]
    max_dd = float(dd.max()) if len(eq) else 0.0

    years = max(len(days) / 252.0, 1e-9)
    cagr = (eq[-1] / p.starting_equity) ** (1 / years) - 1 if len(eq) else 0.0

    # ---- 绿日率（多口径）----
    realized_arr = np.array([d["realized"] for d in days])
    change_arr = np.array([d["day_change"] for d in days])
    exit_days = np.array([d["exits"] > 0 for d in days])
    cash_in_days = realized_arr > 0
    all_days = np.ones(len(days), dtype=bool)

    def _pct(num, den) -> Optional[float]:
        d = int(den.sum())
        return round(float((num & den).sum()) / d * 100, 1) if d else None

    green = {
        # 计划口径: 已实现盈亏 ≥0 的天数占比（无平仓日计 0 → 绿）
        "green_day_pct_plan": _pct(realized_arr >= 0, all_days),
        # 落袋口径: 已实现 >0 的天数占比 —— 「每天都有进账」的直接度量
        "cash_in_day_pct": _pct(cash_in_days, all_days),
        # 严格口径: 有平仓/分批动作的日子里, 已实现 >0 的占比
        "green_day_pct_realized_strict": _pct(realized_arr > 0, exit_days | cash_in_days),
        # 权益口径: 当日总权益变动 ≥0 的占比（含浮动盈亏）
        "green_day_pct_equity": _pct(change_arr >= 0, all_days),
        "pct_days_with_exit": _pct(exit_days, all_days),
    }

    wins = rs[rs > 0]
    losses = rs[rs <= 0]
    gross_win = float(wins.sum()) if len(wins) else 0.0
    gross_loss = float(-losses.sum()) if len(losses) else 0.0

    exit_reasons: Dict[str, int] = {}
    for t in trades:
        exit_reasons[t.exit_reason] = exit_reasons.get(t.exit_reason, 0) + 1

    # Lou-Polk 诊断: 已实现利润里隔夜部分占几成 (指导入场/出场时点研究)
    tot_realized = float(sum(t.realized for t in trades))
    tot_overnight = float(sum(getattr(t, "overnight_pnl", 0.0) for t in trades))
    overnight_share = round(tot_overnight / tot_realized * 100, 1) if abs(tot_realized) > 1 else None

    return {
        "params": p.to_dict(),
        "trades": len(trades),
        "win_rate_pct": round(float((rs > 0).mean()) * 100, 1) if len(rs) else None,
        "expectancy_r": round(float(rs.mean()), 3) if len(rs) else None,
        "avg_win_r": round(float(wins.mean()), 2) if len(wins) else None,
        "avg_loss_r": round(float(losses.mean()), 2) if len(losses) else None,
        "profit_factor": round(gross_win / gross_loss, 2) if gross_loss > 0 else None,
        "total_return_pct": round((eq[-1] / p.starting_equity - 1) * 100, 1) if len(eq) else 0,
        "cagr_pct": round(cagr * 100, 2),
        "max_drawdown_pct": round(max_dd * 100, 2),
        "mar": round(cagr / max_dd, 2) if max_dd > 0 else None,
        "avg_hold_days": round(float(np.mean([t.exit_i - t.entry_i + 1 for t in trades])), 1) if trades else None,
        "exit_reasons": exit_reasons,
        "overnight_pnl_share_pct": overnight_share,
        **green,
        "monte_carlo": monte_carlo(rs),
        "days": len(days),
        "equity_curve": [
            {"date": d["date"], "equity": d["equity"]}
            for d in days[:: max(1, len(days) // 300)]
        ],
        "daily": days[-30:],  # 最近 30 天明细（前端预览用）
    }


def monte_carlo(rs: np.ndarray, runs: int = _MC_RUNS) -> dict:
    """对每仓 R 序列有放回 bootstrap, 度量路径不确定性下的回撤/破产分布。"""
    if len(rs) < 5:
        return {"enough": False}
    rng = np.random.default_rng(42)
    n = len(rs)
    max_dds = np.empty(runs)
    finals = np.empty(runs)
    for k in range(runs):
        sample = rs[rng.integers(0, n, size=n)]
        eq = np.concatenate([[0.0], np.cumsum(sample)])
        peak = np.maximum.accumulate(eq)
        max_dds[k] = float((peak - eq).max())
        finals[k] = float(eq[-1])
    return {
        "enough": True,
        "runs": runs,
        "risk_of_ruin_pct": round(float((max_dds >= _RUIN_R).mean()) * 100, 1),
        "ruin_threshold_r": _RUIN_R,
        "median_max_drawdown_r": round(float(np.median(max_dds)), 1),
        "p95_max_drawdown_r": round(float(np.percentile(max_dds, 95)), 1),
        "median_total_r": round(float(np.median(finals)), 1),
        "p5_total_r": round(float(np.percentile(finals, 5)), 1),
    }
