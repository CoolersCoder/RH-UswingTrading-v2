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
from app.data.bars import today_str as bars_today  # noqa: E402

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

    elif mode == "spy200":
        # 2026-12-06: 关闭 SPY 200 日线硬闸 (破线 → caution) vs 现行, 同一 walk-forward 窗口
        base = BtParams()
        pre = _pre(base)
        out = {}
        for name, p in (("gate_on", base), ("gate_off", BtParams(spy200_gate=False))):
            out[name] = walk_forward(pre, p, WINDOWS)
        print(json.dumps(out, indent=2, ensure_ascii=False))
        db.set_kv("bt_spy200", out)

    elif mode == "noregime":
        # 2026-12-06: 完全不看大盘状态 vs 现行, 同一 walk-forward 窗口
        base = BtParams()
        pre = _pre(base)
        out = {name: walk_forward(pre, p, WINDOWS) for name, p in
               (("regime_on", base), ("regime_off", BtParams(regime_filter=False)))}
        print(json.dumps(out, indent=2, ensure_ascii=False))
        db.set_kv("bt_noregime", out)

    elif mode == "sharevol":
        # 2026-12-06: 主策略加 20 日均量 ≥1000 万股 (在「完全不设防」现行配置上比较)
        out = {}
        for name, p in (("all", BtParams(regime_filter=False)),
                        ("vol10m", BtParams(regime_filter=False, min_share_vol=10e6))):
            out[name] = walk_forward(_pre(p), p, WINDOWS)
        print(json.dumps(out, indent=2, ensure_ascii=False))
        db.set_kv("bt_sharevol", out)

    elif mode == "hivol":
        # 2026-12-06: 现行 (不设防 + 1000 万股) vs 再加 ATR% ≥ 3%
        out = {}
        for name, p in (("vol10m", BtParams(regime_filter=False, min_share_vol=10e6)),
                        ("vol10m_atr3", BtParams(regime_filter=False, min_share_vol=10e6, min_atr_pct=0.03))):
            out[name] = walk_forward(_pre(p), p, WINDOWS)
        print(json.dumps(out, indent=2, ensure_ascii=False))
        db.set_kv("bt_hivol", out)

    elif mode == "sectork":
        # 2026-12-06: 现行 (不设防 + 1000 万股 + ATR3%) 下行业热度 前3 / 前8 / 不过滤
        out = {}
        base = dict(regime_filter=False, min_share_vol=10e6, min_atr_pct=0.03)
        pre = _pre(BtParams(**base))
        for name, k in (("none", None), ("top3", 3), ("top8", 8)):
            out[name] = walk_forward(pre, BtParams(**base, sector_top_k=k), WINDOWS)
        print(json.dumps(out, indent=2, ensure_ascii=False))
        db.set_kv("bt_sectork", out)

    elif mode == "forms":
        # 2026-12-06 预注册 (只跑一次): 现行规则 (三形态, 与实盘一致) vs 形态修订。
        # 采用规则: 某项修订在 ≥4/5 窗口期望值 (R) 高于基线才采用, 否则保持原样。
        base = dict(regime_filter=False, min_share_vol=10e6, min_atr_pct=0.03, sector_top_k=8)
        pre = _pre(BtParams(**base))
        variants = {
            "baseline": ("pullback_ma", "breakout_volume", "oversold_snapback"),
            "A_pullback_atr": ("pullback_atr", "breakout_volume", "oversold_snapback"),
            "B_snapback_v2": ("pullback_ma", "breakout_volume", "snapback_v2"),
            "AB_both": ("pullback_atr", "breakout_volume", "snapback_v2"),
        }
        out = {k: walk_forward(pre, BtParams(**base, allowed_setups=v), WINDOWS) for k, v in variants.items()}
        print(json.dumps(out, indent=2, ensure_ascii=False))
        db.set_kv("bt_forms", out)

    elif mode == "notrend":
        # 2026-12-06: 用户决定关行业热度 + 去趋势条件。对比: 现行(前8+趋势) / 关行业热度 / 再去趋势
        base = dict(regime_filter=False, min_share_vol=10e6, min_atr_pct=0.03,
                    allowed_setups=("pullback_ma", "breakout_volume", "oversold_snapback"))
        pre_t = _pre(BtParams(**base))
        pre_n = _pre(BtParams(**base, require_trend=False))
        out = {
            "top8_trend": walk_forward(pre_t, BtParams(**base, sector_top_k=8), WINDOWS),
            "nosector_trend": walk_forward(pre_t, BtParams(**base), WINDOWS),
            "nosector_notrend": walk_forward(pre_n, BtParams(**base, require_trend=False), WINDOWS),
        }
        print(json.dumps(out, indent=2, ensure_ascii=False))
        db.set_kv("bt_notrend", out)

    elif mode == "exits":
        # 2026-12-06 预注册 (只跑一次): 出场方式。基线 = 实盘现行全部参数对齐
        # (T1 0.75R 卖半 / T2 2R / 时间止损 5 天 / 每日新开 5 / 不设防 / 1000 万股 / ATR3% / 无行业热度 / 无趋势前提)。
        # 采用规则: ≥4/5 窗口期望值 (R) 高于基线才采用。
        base = dict(regime_filter=False, min_share_vol=10e6, min_atr_pct=0.03, require_trend=False,
                    allowed_setups=("pullback_ma", "breakout_volume", "oversold_snapback"),
                    t1_r=0.75, t2_r=2.0, time_stop_days=5, max_new_per_day=5)
        pre = _pre(BtParams(**base))
        variants = {
            "E0_fixed_t2": {},
            "E1_trail2atr": {"trail_atr_after_t1": 2.0},
            "E2_trail2atr_runner_free": {"trail_atr_after_t1": 2.0, "time_stop_after_t1": False},
        }
        out = {k: walk_forward(pre, BtParams(**base, **v), WINDOWS) for k, v in variants.items()}
        print(json.dumps(out, indent=2, ensure_ascii=False))
        db.set_kv("bt_exits", out)

    elif mode == "exits_oos":
        # 样本外复核: 2026-07-01 至今 (选参时没看过的数据)
        base = dict(regime_filter=False, min_share_vol=10e6, min_atr_pct=0.03, require_trend=False,
                    allowed_setups=("pullback_ma", "breakout_volume", "oversold_snapback"),
                    t1_r=0.75, t2_r=2.0, time_stop_days=5, max_new_per_day=5)
        pre = _pre(BtParams(**base))
        oos = [("2026-07-01", "2026-12-05")]
        out = {k: walk_forward(pre, BtParams(**base, **v), oos) for k, v in {
            "E0_fixed_t2": {}, "E2_trail2atr_runner_free":
            {"trail_atr_after_t1": 2.0, "time_stop_after_t1": False}}.items()}
        print(json.dumps(out, indent=2, ensure_ascii=False))
        db.set_kv("bt_exits_oos", out)

    elif mode == "scalein":
        # 2026-12-06 预注册 (只跑一次): 分批建仓。基线 = 实盘现行 (含已上线的 E2 移动止损)。
        # 决策变体 = S1 (首仓 60%, 跌 1×ATR 加 40%, 止损不动)。S2/S3 只作敏感性参考, 不参与决策。
        # 采用规则: S1 在 ≥4/5 窗口期望值 (R, 按满仓计划风险) 高于基线, 且 ≥4/5 窗口最大回撤不高于基线。
        # 外加 2026-07-01 起样本外窗口如实报告。AI 新闻「噪音/基本面」过滤无历史数据, 无法回测。
        base = dict(regime_filter=False, min_share_vol=10e6, min_atr_pct=0.03, require_trend=False,
                    allowed_setups=("pullback_ma", "breakout_volume", "oversold_snapback"),
                    t1_r=0.75, t2_r=2.0, time_stop_days=5, max_new_per_day=5,
                    trail_atr_after_t1=2.0, time_stop_after_t1=False)
        pre = _pre(BtParams(**base))
        variants = {
            "S0_base_full": {},
            "S1_60_40_at1atr": {"scale_in_frac": 0.6, "scale_in_atr": 1.0},
            "S2_50_50_at1atr": {"scale_in_frac": 0.5, "scale_in_atr": 1.0},
            "S3_60_40_at075atr": {"scale_in_frac": 0.6, "scale_in_atr": 0.75},
        }
        out = {k: walk_forward(pre, BtParams(**base, **v), WINDOWS) for k, v in variants.items()}
        out["oos"] = {k: walk_forward(pre, BtParams(**base, **variants[k]), [("2026-07-01", "2026-12-05")])
                      for k in ("S0_base_full", "S1_60_40_at1atr")}
        print(json.dumps(out, indent=2, ensure_ascii=False))
        db.set_kv("bt_scalein", out)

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

    elif mode == "pool":
        # 2026-12 重构: 「高流动 + 高波动」池检验。假设: Phase 1 的薄优势被成本吃掉,
        # 换到 ATR% 高、价差小的大成交额股票上, 成本占 R 的比例减半, 优势可能浮出。
        # 纪律: 实验清单事先定死, 单次检验不迭代挖参。末尾单列 2026-07 之后的新数据窗。
        # 对照组: sp500 = 仅当前 S&P 500 成分; +seed = 加 HIGH_VOL_SEED (当下视角挑的热门股,
        # 幸存者偏差更重)。优势若只在 +seed 出现 → 来自事后选股, 不是池子思路本身。
        # 引擎口径: 跳空击穿止损按开盘价成交 (2026-12 修正), 故 P0 不等于文档旧数字。
        ALL3 = ("oversold_snapback", "pullback_ma", "breakout_volume")
        MOMO = ("breakout_volume", "near_52w_high5", "rs_leader")
        BASE = dict(t1_r=0.75, t2_r=2.0, time_stop_days=5, cost_bps=3.0, allowed_setups=ALL3)
        pre_base = _pre(BtParams())
        pre_pool = _pre(BtParams(min_price=10.0, min_dollar_vol=500e6))
        pre_seed = _pre(BtParams(min_price=10.0, min_dollar_vol=500e6, universe="sp500+seed"))
        experiments = [
            ("P0 基线 sp500 $50M/sector3", pre_base, {"sector_top_k": 3}),
            ("P0b 基线 旧止损口径(复现用)", pre_base, {"sector_top_k": 3, "stop_gap_fill": False}),
            ("P1 sp500 $500M/sector3", pre_pool, {"sector_top_k": 3}),
            ("P2 sp500 $500M+ATR≥3%/sector3", pre_pool, {"sector_top_k": 3, "min_atr_pct": 0.03}),
            ("P3 sp500 $500M+ATR≥3%/无行业过滤", pre_pool, {"min_atr_pct": 0.03}),
            ("P4 sp500 $500M+ATR≥4%/无行业过滤", pre_pool, {"min_atr_pct": 0.04}),
            ("P5 sp500 $500M+ATR≥3%+动能形态/RS排序", pre_pool,
             {"min_atr_pct": 0.03, "allowed_setups": MOMO, "rank_by": "rs"}),
            ("P6 =P3 @10bps 成本压力", pre_pool, {"min_atr_pct": 0.03, "cost_bps": 10.0}),
            ("S2 +seed $500M+ATR≥3%/sector3", pre_seed, {"sector_top_k": 3, "min_atr_pct": 0.03}),
            ("S3 +seed $500M+ATR≥3%/无行业过滤", pre_seed, {"min_atr_pct": 0.03}),
            ("S5 +seed 动能形态/RS排序", pre_seed,
             {"min_atr_pct": 0.03, "allowed_setups": MOMO, "rank_by": "rs"}),
        ]
        oos = [("2026-07-01", bars_today())]
        rows = []
        for name, pre, over in experiments:
            p = BtParams(**{**BASE, **over})
            wf = walk_forward(pre, p, WINDOWS)
            wo = walk_forward(pre, p, oos)["windows"][0]
            ws = wf["windows"]
            # 交易数 < 30 的窗不作数 (早年过 $500M 的票极少, 过/不过都是噪音)
            informative = [w for w in ws if (w.get("trades") or 0) >= 30]
            agg = {"exp": name, "pass": f'{wf["windows_passing"]}/{wf["windows_total"]}',
                   "informative_windows": len(informative)}
            for key in ("expectancy_r", "profit_factor", "win_rate_pct", "cagr_pct",
                        "max_drawdown_pct"):
                vals = [w.get(key) for w in informative if w.get(key) is not None]
                agg[key] = round(sum(vals) / len(vals), 3) if vals else None
            agg["per_window"] = [(w.get("trades"), w.get("expectancy_r"), w.get("profit_factor"))
                                 for w in ws]
            agg["new_2026H2"] = {k: wo.get(k) for k in ("trades", "expectancy_r",
                                                       "profit_factor", "max_drawdown_pct")}
            rows.append(agg)
            print(json.dumps(agg, ensure_ascii=False), flush=True)
        db.set_kv("walk_forward_pool", rows)

    elif mode == "structure":
        # 2026-12 价格结构检验 (方案事先定死, 只跑一次; 三个都不达标就停, 不调参继续挖):
        #   V1 成交量分布: 放量突破只在「上方 10% 套牢盘占比」< 历史累计中位数时入场
        #   V2 锚定 VWAP: 60 日内有跳空放量事件的候选, 价格在事件日起 VWAP 下方则剔除
        #   V3 移动止损: T1 后取消 2R 止盈, 改 3×ATR 移动止损
        # 判定: 期望R 在 5 窗中 ≥4 窗优于基线; 2026H2 新数据窗单列作最终检验。
        ALL3 = ("oversold_snapback", "pullback_ma", "breakout_volume")
        BASE = dict(t1_r=0.75, t2_r=2.0, time_stop_days=5, cost_bps=3.0, allowed_setups=ALL3,
                    sector_top_k=3)
        pre = _pre(BtParams())
        experiments = [
            ("B0 基线(现行)", {}),
            ("V1 成交量分布过滤", {"vp_filter": True}),
            ("V2 锚定VWAP过滤", {"avwap_filter": True}),
            ("V3 T1后3×ATR移动止损", {"trail_atr_after_t1": 3.0}),
            ("V3b 诊断: V3+时停10天 (改两个变量, 不作晋级依据)",
             {"trail_atr_after_t1": 3.0, "time_stop_days": 10}),
        ]
        oos = [("2026-07-01", bars_today())]
        rows, base_ws = [], None
        for name, over in experiments:
            p = BtParams(**{**BASE, **over})
            wf = walk_forward(pre, p, WINDOWS)
            wo = walk_forward(pre, p, oos)["windows"][0]
            ws = wf["windows"]
            if base_ws is None:
                base_ws = ws
            better = sum(1 for w, b in zip(ws, base_ws)
                         if (w.get("expectancy_r") or -9) > (b.get("expectancy_r") or -9))
            agg = {"exp": name, "beats_base_windows": f"{better}/5",
                   "gate_pass": f'{wf["windows_passing"]}/5'}
            for key in ("expectancy_r", "profit_factor", "win_rate_pct", "cagr_pct",
                        "max_drawdown_pct"):
                vals = [w.get(key) for w in ws if w.get(key) is not None]
                agg[key] = round(sum(vals) / len(vals), 3) if vals else None
            agg["per_window"] = [(w.get("trades"), w.get("expectancy_r")) for w in ws]
            agg["new_2026H2"] = {k: wo.get(k) for k in ("trades", "expectancy_r", "profit_factor",
                                                       "max_drawdown_pct")}
            rows.append(agg)
            print(json.dumps(agg, ensure_ascii=False), flush=True)
        db.set_kv("walk_forward_structure", rows)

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
