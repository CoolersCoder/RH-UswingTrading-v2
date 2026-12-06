"""回测对外服务 —— 全量跑+落库(可复现)、walk-forward 多窗汇总与晋级判定。"""

from __future__ import annotations

import json
import subprocess
import time
from typing import List

from .. import config
from ..core import db
from .params import BtParams
from .portfolio import run_portfolio
from .precompute import Precomputed


def _git_hash() -> str:
    try:
        return subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True,
            cwd=str(config.REPO_ROOT), timeout=5,
        ).stdout.strip() or "n/a"
    except Exception:  # noqa: BLE001
        return "n/a"


def build_precomputed(p: BtParams) -> Precomputed:
    from ..data import bars, universe

    all_bars = bars.read_all(start="2013-01-01")
    if p.universe == "sp500+seed":
        # 只去 ETF/指数, 保留种子池 (幸存者偏差更重, 结果须与 sp500 对照组并排看)
        ex = set(universe.THEME_ETFS) | {"QQQ"}
        all_bars = {k: v for k, v in all_bars.items() if k not in ex and not k.startswith("^")}
    else:
        all_bars = universe.filter_main(all_bars)
    return Precomputed(all_bars, universe.sectors(), p.min_price, p.min_dollar_vol, p.dist_throttle,
                       min_share_vol=getattr(p, "min_share_vol", 0),
                       require_trend=getattr(p, "require_trend", True))


def run_and_store(p: BtParams, label: str = "") -> dict:
    """全量回测一次并落库（params + git hash 入库, 同参重跑必须可复现）。"""
    pre = build_precomputed(p)
    result = run_portfolio(pre, p)
    cur = db.execute(
        "INSERT INTO backtests (created_at, label, params_json, stats_json, git_hash) VALUES (?, ?, ?, ?, ?)",
        (time.time(), label or f"{p.start}..{p.end}", json.dumps(p.to_dict()),
         json.dumps({k: v for k, v in result.items() if k != "daily"}, ensure_ascii=False), _git_hash()),
    )
    result["backtest_id"] = cur.lastrowid
    return result


def walk_forward(pre: Precomputed, p: BtParams, windows: List[tuple]) -> dict:
    """多窗口 walk-forward: 每窗独立跑, 汇总 Phase 1 晋级标准达标情况。"""
    results = []
    for (ws, we) in windows:
        wp = BtParams(**{**p.to_dict(), "start": ws, "end": we,
                         "allowed_setups": tuple(p.allowed_setups)})
        r = run_portfolio(pre, wp)
        results.append({
            "window": f"{ws}..{we}",
            "trades": r.get("trades"),
            "expectancy_r": r.get("expectancy_r"),
            "profit_factor": r.get("profit_factor"),
            "win_rate_pct": r.get("win_rate_pct"),
            "max_drawdown_pct": r.get("max_drawdown_pct"),
            "cagr_pct": r.get("cagr_pct"),
            "green_day_pct_plan": r.get("green_day_pct_plan"),
            "cash_in_day_pct": r.get("cash_in_day_pct"),
            "green_day_pct_realized_strict": r.get("green_day_pct_realized_strict"),
            "green_day_pct_equity": r.get("green_day_pct_equity"),
            "pct_days_with_exit": r.get("pct_days_with_exit"),
            "overnight_pnl_share_pct": r.get("overnight_pnl_share_pct"),
            "risk_of_ruin_pct": (r.get("monte_carlo") or {}).get("risk_of_ruin_pct"),
        })
    ok_windows = [
        r for r in results
        if (r["expectancy_r"] or -9) > 0.05
        and (r["profit_factor"] or 0) >= 1.3
        and (r["green_day_pct_plan"] or 0) >= 55
        and (r["max_drawdown_pct"] or 99) <= 10
    ]
    return {
        "windows": results,
        "windows_passing": len(ok_windows),
        "windows_total": len(results),
        "gate_passed": len(ok_windows) >= max(1, len(results) - 1),  # ≥4/5
    }
