"""Phase 1 闸门: walk-forward + 参数网格 + v1 规则对拍。

用法:
  python scripts/run_backtest.py quick      # 单窗快跑 (2022-2026) 冒烟
  python scripts/run_backtest.py v1check    # 用 v1 规则集对拍引擎 (2×ATR/3R/7天, 不分批)
  python scripts/run_backtest.py gate       # 五窗 walk-forward, 默认参数
  python scripts/run_backtest.py grid       # 参数网格 × 五窗, 输出汇总表
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from app.core import db  # noqa: E402
from app.backtest import BtParams, Precomputed, run_portfolio, walk_forward  # noqa: E402
from app.backtest.service import build_precomputed  # noqa: E402

WINDOWS = [
    ("2014-01-01", "2016-06-30"),
    ("2016-07-01", "2018-12-31"),
    ("2019-01-01", "2021-06-30"),
    ("2021-07-01", "2023-12-31"),
    ("2024-01-01", "2026-07-01"),
]


def _pre(p: BtParams) -> Precomputed:
    t0 = time.time()
    pre = build_precomputed(p)
    print(f"precomputed {len(pre.symbols)} symbols x {pre.n} days in {time.time()-t0:.1f}s")
    return pre


def main() -> None:
    mode = sys.argv[1] if len(sys.argv) > 1 else "quick"
    db.init_db()

    if mode == "quick":
        p = BtParams(start="2022-01-01", end="2026-07-01")
        pre = _pre(p)
        t0 = time.time()
        r = run_portfolio(pre, p)
        r.pop("equity_curve", None)
        r.pop("daily", None)
        print(f"sim in {time.time()-t0:.1f}s")
        print(json.dumps(r, indent=2, ensure_ascii=False))

    elif mode == "v1check":
        # v1 规则集: 2×ATR 止损 / 3R 单目标 / 7 天时停 / 不分批 —— 对拍引擎可信度
        p = BtParams(t1_frac=0.0, t2_r=3.0, time_stop_days=7,
                     stop_mult_pullback=2.0, stop_mult_breakout=2.0)
        pre = _pre(p)
        wf = walk_forward(pre, p, WINDOWS)
        print(json.dumps(wf, indent=2, ensure_ascii=False))

    elif mode == "gate":
        p = BtParams()
        pre = _pre(p)
        wf = walk_forward(pre, p, WINDOWS)
        print(json.dumps(wf, indent=2, ensure_ascii=False))
        db.set_kv("walk_forward_default", wf)

    elif mode == "theories":
        # 五大学术理论并行检验 (2026-07-03)。纪律: 基线=实盘现行配置,
        # 每实验只改一个变量, 各带剂量档位, 单次检验不迭代挖参。
        p0 = BtParams()
        pre = _pre(p0)
        ALL3 = ("oversold_snapback", "pullback_ma", "breakout_volume")
        BASE = dict(t1_r=0.75, t2_r=2.0, time_stop_days=5, cost_bps=3.0,
                    allowed_setups=ALL3, sector_top_k=3)
        experiments = [
            ("E0 基线(实盘现行)", {}),
            ("E1a 高量溢价+2x (Gervais01)", {"allowed_setups": ALL3 + ("volume_shock2x",)}),
            ("E1b 高量溢价+3x", {"allowed_setups": ALL3 + ("volume_shock3x",)}),
            ("E2a 52周高5% (GeorgeHwang04)", {"allowed_setups": ALL3 + ("near_52w_high5",)}),
            ("E2b 52周高10%", {"allowed_setups": ALL3 + ("near_52w_high10",)}),
            ("E3 隔夜动量排序 (LouPolk19)", {"rank_by": "onm"}),
            ("E4a 宽度地板40%", {"breadth_floor": 0.40}),
            ("E4b 宽度地板45%", {"breadth_floor": 0.45}),
            ("E4c 宽度地板50%", {"breadth_floor": 0.50}),
            ("E5a PEAD跳空5% (BernardThomas89)", {"allowed_setups": ALL3 + ("gap_drift5",)}),
            ("E5b PEAD跳空7%", {"allowed_setups": ALL3 + ("gap_drift7",)}),
        ]
        rows = []
        for name, over in experiments:
            p = BtParams(**{**BASE, **over})
            wf = walk_forward(pre, p, WINDOWS)
            agg = {"exp": name}
            ws = wf["windows"]
            for key in ("expectancy_r", "profit_factor", "win_rate_pct", "cagr_pct",
                        "max_drawdown_pct", "cash_in_day_pct", "overnight_pnl_share_pct",
                        "trades"):
                vals = [w.get(key) for w in ws if w.get(key) is not None]
                agg[key] = round(sum(vals) / len(vals), 3) if vals else None
            rows.append(agg)
            print(json.dumps(agg, ensure_ascii=False))
        db.set_kv("walk_forward_theories", rows)

    elif mode == "leaders":
        # 「强势龙头突破」同口径检验 (移植 RH-UswingTrader 的 rs_leader/trend_template/近52周高)
        # 基线 = 实盘现行 (all3/T1=0.75/T2=2/ts=5), 成本 3bps 现实口径, sector top3
        p0 = BtParams()
        pre = _pre(p0)
        ALL3 = ("oversold_snapback", "pullback_ma", "breakout_volume")
        BASE = dict(t1_r=0.75, t2_r=2.0, time_stop_days=5, cost_bps=3.0, sector_top_k=3)
        experiments = [
            ("L0 基线(实盘现行 all3)", {"allowed_setups": ALL3}),
            ("L1 +RS领先龙头", {"allowed_setups": ALL3 + ("rs_leader",)}),
            ("L2 +Minervini趋势模板", {"allowed_setups": ALL3 + ("trend_template",)}),
            ("L3 +近52周高5% (E2排队中)", {"allowed_setups": ALL3 + ("near_52w_high5",)}),
            ("L4 all3+全部龙头叠加",
             {"allowed_setups": ALL3 + ("rs_leader", "trend_template", "near_52w_high5")}),
            ("L5 纯龙头突破(无低吸/超跌)",
             {"allowed_setups": ("breakout_volume", "rs_leader", "trend_template", "near_52w_high5")}),
            ("L6 纯龙头+RS排序", {"allowed_setups": (
                "breakout_volume", "rs_leader", "trend_template", "near_52w_high5"),
                "rank_by": "rs"}),
        ]
        rows = []
        for name, over in experiments:
            p = BtParams(**{**BASE, **over})
            wf = walk_forward(pre, p, WINDOWS)
            agg = {"exp": name, "pass": f'{wf["windows_passing"]}/{wf["windows_total"]}',
                   "gate": wf["gate_passed"]}
            ws = wf["windows"]
            for key in ("expectancy_r", "profit_factor", "win_rate_pct", "cagr_pct",
                        "max_drawdown_pct", "cash_in_day_pct", "trades"):
                vals = [w.get(key) for w in ws if w.get(key) is not None]
                agg[key] = round(sum(vals) / len(vals), 3) if vals else None
            rows.append(agg)
            print(json.dumps(agg, ensure_ascii=False))
        db.set_kv("walk_forward_leaders", rows)

    elif mode == "gapx":
        # 跳空处理实验 (2026-07-16 LRCX 案例: 开盘+3%被拦, 盘中回落到+0.2%, 系统无二次机会)。
        # 三个假设: G1 回落限价单 (不追高, 等回落) / G2 强票宽阈值 (追高, deef401) / G3 组合。
        # 基线 = 实盘现行。回落限价建模保守: 按限价成交, 成交当日目标腿不计 (高点在成交前)。
        p0 = BtParams()
        pre = _pre(p0)
        ALL3 = ("oversold_snapback", "pullback_ma", "breakout_volume")
        BASE = dict(t1_r=0.75, t2_r=2.0, time_stop_days=5, cost_bps=3.0,
                    allowed_setups=ALL3, sector_top_k=3)
        experiments = [
            ("G0 基线(实盘现行)", {}),
            ("G1 回落限价单", {"gap_limit_retry": True}),
            ("G2a 强票阈值3%", {"gap_skip_strong_pct": 0.03}),
            ("G2b 强票阈值4%", {"gap_skip_strong_pct": 0.04}),
            ("G3a 强票3%+回落限价", {"gap_skip_strong_pct": 0.03, "gap_limit_retry": True}),
            ("G3b 强票4%+回落限价", {"gap_skip_strong_pct": 0.04, "gap_limit_retry": True}),
        ]
        rows = []
        for name, over in experiments:
            p = BtParams(**{**BASE, **over})
            wf = walk_forward(pre, p, WINDOWS)
            agg = {"exp": name, "pass": f'{wf["windows_passing"]}/{wf["windows_total"]}',
                   "gate": wf["gate_passed"]}
            ws = wf["windows"]
            for key in ("expectancy_r", "profit_factor", "win_rate_pct", "cagr_pct",
                        "max_drawdown_pct", "cash_in_day_pct", "trades"):
                vals = [w.get(key) for w in ws if w.get(key) is not None]
                agg[key] = round(sum(vals) / len(vals), 3) if vals else None
            rows.append(agg)
            print(json.dumps(agg, ensure_ascii=False))
        db.set_kv("walk_forward_gapx", rows)

    elif mode == "sector":
        # 用户假设检验: 「热点/行业趋势缩小选股范围」的可回测版本 = 行业动量 top-K 过滤
        # 基线 = 现行配置 (all3/T1=0.75/T2=2/ts=5), 成本 3bps (现实口径)
        p0 = BtParams()
        pre = _pre(p0)
        rows = []
        for k in (None, 3, 4, 5):
            p = BtParams(t1_r=0.75, t2_r=2.0, time_stop_days=5, cost_bps=3.0,
                         allowed_setups=("oversold_snapback", "pullback_ma", "breakout_volume"),
                         sector_top_k=k)
            wf = walk_forward(pre, p, WINDOWS)
            agg = {"sector_top_k": k or "off",
                   "pass": f'{wf["windows_passing"]}/{wf["windows_total"]}'}
            ws = wf["windows"]
            for key in ("expectancy_r", "profit_factor", "win_rate_pct", "cagr_pct",
                        "max_drawdown_pct", "cash_in_day_pct", "trades"):
                vals = [w.get(key) for w in ws if w.get(key) is not None]
                agg[key] = round(sum(vals) / len(vals), 3) if vals else None
            rows.append(agg)
            print(json.dumps(agg, ensure_ascii=False))
        db.set_kv("walk_forward_sector", rows)

    elif mode == "grid2":
        # 第二轮: RS 动量过滤/排序 × 更长时停 × 更远 T2 (第一轮 18 组全灭的教训: 持仓太短没有边际)
        p0 = BtParams()
        pre = _pre(p0)
        rows = []
        for rank_by in ("score", "rs"):
            for min_rs in (None, 0.0, 0.05):
                for t2 in (2.0, 3.0):
                    for ts in (3, 5, 7):
                        p = BtParams(t1_r=1.0, t2_r=t2, time_stop_days=ts,
                                     min_rs=min_rs, rank_by=rank_by)
                        wf = walk_forward(pre, p, WINDOWS)
                        agg = {
                            "rank": rank_by, "min_rs": min_rs, "t2": t2, "time_stop": ts,
                            "pass": f'{wf["windows_passing"]}/{wf["windows_total"]}',
                            "gate": wf["gate_passed"],
                        }
                        ws = wf["windows"]
                        for k in ("expectancy_r", "profit_factor", "cash_in_day_pct",
                                  "green_day_pct_plan", "max_drawdown_pct", "cagr_pct", "trades"):
                            vals = [w.get(k) for w in ws if w.get(k) is not None]
                            agg[k] = round(sum(vals) / len(vals), 3) if vals else None
                        rows.append(agg)
                        print(json.dumps(agg, ensure_ascii=False))
        db.set_kv("walk_forward_grid2", rows)
        print("\n=== 最佳 5 组 (按期望R) ===")
        for r in sorted(rows, key=lambda r: r["expectancy_r"] or -9, reverse=True)[:5]:
            print(json.dumps(r, ensure_ascii=False))

    elif mode == "grid3":
        # 第三轮: 超跌反弹均值回归 (1-3 天落袋周期最匹配的形态家族)
        p0 = BtParams()
        pre = _pre(p0)
        rows = []
        combos = [
            ("os_only", ("oversold_snapback",)),
            ("os_pb", ("oversold_snapback", "pullback_ma")),
            ("all3", ("oversold_snapback", "pullback_ma", "breakout_volume")),
        ]
        for name, setups in combos:
            for t1 in (0.75, 1.0):
                for t2 in (1.5, 2.0):
                    for ts in (3, 5):
                        p = BtParams(t1_r=t1, t2_r=t2, time_stop_days=ts,
                                     allowed_setups=setups)
                        wf = walk_forward(pre, p, WINDOWS)
                        agg = {
                            "setups": name, "t1": t1, "t2": t2, "time_stop": ts,
                            "pass": f'{wf["windows_passing"]}/{wf["windows_total"]}',
                            "gate": wf["gate_passed"],
                        }
                        ws = wf["windows"]
                        for k in ("expectancy_r", "profit_factor", "win_rate_pct",
                                  "cash_in_day_pct", "green_day_pct_plan",
                                  "max_drawdown_pct", "cagr_pct", "trades"):
                            vals = [w.get(k) for w in ws if w.get(k) is not None]
                            agg[k] = round(sum(vals) / len(vals), 3) if vals else None
                        rows.append(agg)
                        print(json.dumps(agg, ensure_ascii=False))
        db.set_kv("walk_forward_grid3", rows)
        print("\n=== 最佳 5 组 (按期望R) ===")
        for r in sorted(rows, key=lambda r: r["expectancy_r"] or -9, reverse=True)[:5]:
            print(json.dumps(r, ensure_ascii=False))

    elif mode == "grid":
        p0 = BtParams()
        pre = _pre(p0)
        rows = []
        for t1 in (0.8, 1.0):
            for t2 in (1.5, 2.0, 2.5):
                for ts in (2, 3, 4):
                    p = BtParams(t1_r=t1, t2_r=t2, time_stop_days=ts)
                    wf = walk_forward(pre, p, WINDOWS)
                    agg = {
                        "t1": t1, "t2": t2, "time_stop": ts,
                        "pass": f'{wf["windows_passing"]}/{wf["windows_total"]}',
                        "gate": wf["gate_passed"],
                    }
                    ws = wf["windows"]
                    for k in ("expectancy_r", "profit_factor", "green_day_pct_plan",
                              "green_day_pct_realized_strict", "max_drawdown_pct", "trades"):
                        vals = [w[k] for w in ws if w[k] is not None]
                        agg[k] = round(sum(vals) / len(vals), 3) if vals else None
                    rows.append(agg)
                    print(json.dumps(agg, ensure_ascii=False))
        db.set_kv("walk_forward_grid", rows)
        print("\n=== 达标配置 (gate=True) ===")
        for r in rows:
            if r["gate"]:
                print(json.dumps(r, ensure_ascii=False))

    else:
        print(__doc__)


if __name__ == "__main__":
    main()
