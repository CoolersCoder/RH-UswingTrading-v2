"""组合状态机 —— 梯子退出 + 仓位/行业/敞口约束的逐日模拟。

已实现盈亏按「成交当日」计入当日 realized（T1 分批落袋 = 每日进账 KPI 的来源）。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List

import numpy as np
import pandas as pd

from .params import BtParams
from .precompute import Precomputed
from .stats import compute_stats


@dataclass
class Position:
    symbol: str
    sector: str
    setup: str
    qty: int
    qty_left: int
    entry: float
    stop: float
    t1: float
    t2: float
    risk_ps: float
    risk_dollars: float
    entry_i: int
    stage: int = 0
    realized: float = 0.0
    overnight_pnl: float = 0.0  # 隔夜部分 (Lou-Polk 诊断: 利润在隔夜还是日内)
    exit_reason: str = ""
    exit_i: int = -1
    hh: float = 0.0  # V3 移动止损: T1 后的最高价
    limit_fill: bool = False  # 跳空回落限价成交 (成交发生在盘中, 当日高点在成交前不可信)
    add_qty: int = 0  # 分批建仓: 待加仓股数 (0 = 无/已加)
    add_px: float = 0.0
    added: bool = False


def run_portfolio(pre: Precomputed, p: BtParams) -> dict:
    """在预计算数据上跑一遍组合状态机。返回统计 + 逐日序列。"""
    cal = pre.calendar
    i0 = max(210, int(np.searchsorted(cal, pd.Timestamp(p.start))))
    i1 = min(pre.n - 1, int(np.searchsorted(cal, pd.Timestamp(p.end), side="right")) - 1)
    if i1 <= i0:
        return {"error": "窗口内无数据"}

    stop_mults = {"pullback_ma": p.stop_mult_pullback, "breakout_volume": p.stop_mult_breakout,
                  "pullback_atr": p.stop_mult_pullback, "snapback_v2": p.stop_mult_snapback,
                  "oversold_snapback": p.stop_mult_snapback}
    # caution 状态: 只留低吸型 (回踩/超跌), 追高型/事件型全部停; risk_off: 全部禁止
    allowed_all = tuple(p.allowed_setups)
    setups_by_state = {
        0: allowed_all,
        1: tuple(s for s in allowed_all if s in ("pullback_ma", "oversold_snapback",
                                                  "pullback_atr", "snapback_v2")),
        2: (), 3: (),
    }

    cash = p.starting_equity
    equity = p.starting_equity
    open_pos: List[Position] = []
    closed: List[Position] = []
    pending: List[dict] = []
    cost_rate = p.cost_bps / 10_000.0

    days: List[dict] = []

    for i in range(i0, i1 + 1):
        realized_today = 0.0
        exits_today = 0
        entries_today = 0

        # ---- 1) 开盘: 执行昨日选出的入场 ----
        for cand in pending:
            sym = cand["symbol"]
            o = pre.open[sym][i]
            if np.isnan(o) or o <= 0:
                continue
            # 强票热票 (RS 达标) 可用更宽的跳空阈值; 未配置则与全局一致
            gap_lim = p.gap_skip_pct
            if (p.gap_skip_strong_pct is not None
                    and cand.get("rs63") is not None
                    and cand["rs63"] >= p.gap_strong_min_rs):
                gap_lim = p.gap_skip_strong_pct
            # 跳空处理: 阈值内按开盘市价成交; 向上超阈值且开启回落限价 → 挂当日限价
            # @ signal_close*(1+阈值), 盘中回落触及 (low ≤ 限价) 按限价成交, 无前视;
            # 向下跳空 = 坏消息缺口, 一律放弃。
            e = o
            limit_fill = False
            if abs(o / cand["signal_close"] - 1) > gap_lim:
                if not p.gap_limit_retry or o < cand["signal_close"]:
                    continue
                limit_px = cand["signal_close"] * (1 + gap_lim)
                lo_day = pre.low[sym][i]
                if np.isnan(lo_day) or lo_day > limit_px:
                    continue
                e = limit_px
                limit_fill = True
            risk_ps = stop_mults.get(cand["setup"], p.stop_mult_breakout) * cand["atr"]
            if risk_ps <= 0:
                continue
            shares = int((equity * p.risk_pct) // risk_ps)
            max_by_weight = int((equity * p.max_position_pct) // e)
            gross = sum(pos.qty_left * pre.close[pos.symbol][i - 1] for pos in open_pos
                        if not np.isnan(pre.close[pos.symbol][i - 1]))
            room = equity * p.max_gross_exposure - gross
            max_by_room = int(max(room, 0) // e)
            shares = min(shares, max_by_weight, max_by_room, int(cash // e))
            if shares < 1:
                continue
            full = shares
            add_qty = 0
            if p.scale_in_frac:
                # 分批: 先买 frac, 余量挂在 entry - k×ATR (须在止损上方); R 仍按满仓计划风险算, 与基线可比
                first = max(1, int(full * p.scale_in_frac))
                add_qty = full - first
                shares = first
            notional = shares * e
            cash -= notional + notional * cost_rate
            add_px = e - p.scale_in_atr * cand["atr"]
            open_pos.append(Position(
                symbol=sym, sector=cand["sector"], setup=cand["setup"],
                qty=shares, qty_left=shares, entry=e,
                stop=e - risk_ps, t1=e + p.t1_r * risk_ps, t2=e + p.t2_r * risk_ps,
                risk_ps=risk_ps, risk_dollars=full * risk_ps, entry_i=i,
                limit_fill=limit_fill,
                add_qty=add_qty if add_px > e - risk_ps else 0, add_px=add_px,
            ))
            entries_today += 1
        pending = []

        # ---- 2) 盘中: 梯子（止损优先, 每日至多一次状态迁移）----
        still_open: List[Position] = []
        for pos in open_pos:
            # 隔夜/日内归因 (Lou-Polk 诊断): 持仓过夜部分 = 昨收 → 今开
            if i > pos.entry_i:
                o_i = pre.open[pos.symbol][i]
                c_prev = pre.close[pos.symbol][i - 1]
                if not (np.isnan(o_i) or np.isnan(c_prev)):
                    pos.overnight_pnl += pos.qty_left * (o_i - c_prev)
            lo, hi, cl = pre.low[pos.symbol][i], pre.high[pos.symbol][i], pre.close[pos.symbol][i]
            if np.isnan(lo) or np.isnan(hi):
                still_open.append(pos)  # 停牌日: 持仓不动
                continue

            def _sell(px: float, qty: int) -> float:
                nonlocal cash, realized_today
                proceeds = qty * px
                cost = proceeds * cost_rate
                cash += proceeds - cost
                pnl = (px - pos.entry) * qty - cost
                realized_today += pnl
                return pnl

            # 跳空击穿止损: 开盘已在止损下方 → 按开盘价成交 (止损单变市价单), 不是止损价。
            # 2026-12 修正: 之前一律按止损价成交, 高 ATR 池被美化最多。
            o_now = pre.open[pos.symbol][i]
            stop_gap = (p.stop_gap_fill and i > pos.entry_i and not np.isnan(o_now))

            def _stop_px() -> float:
                return min(o_now, pos.stop) if stop_gap else pos.stop

            done = False
            # 限价回落成交当日: 全日 high 大概率在成交前 (开盘跳空处), 目标腿不可信,
            # 只查止损 (low 在限价下方 = 成交后继续跌, 时序一致) —— 好事不算坏事全算
            tgt_ok = not (pos.limit_fill and pos.entry_i == i)
            # 分批建仓: 次日起, 未到 T1 前, 盘中触及加仓价 → 限价买入 (低开则按开盘价)。
            # 保守时序: 同日既触加仓又触止损, 视为先加后止损 (坏事全算)。
            if (pos.stage == 0 and pos.add_qty > 0 and not pos.added and i > pos.entry_i
                    and lo <= pos.add_px):
                px_add = min(o_now, pos.add_px) if not np.isnan(o_now) else pos.add_px
                n_add = min(pos.add_qty, int(cash // (px_add * (1 + cost_rate))))
                if n_add >= 1:
                    cash -= n_add * px_add * (1 + cost_rate)
                    pos.entry = (pos.entry * pos.qty_left + px_add * n_add) / (pos.qty_left + n_add)
                    pos.qty += n_add
                    pos.qty_left += n_add
                pos.added = True
            if pos.stage == 0:
                if lo <= pos.stop:
                    pos.realized += _sell(_stop_px(), pos.qty_left)
                    pos.qty_left = 0
                    pos.exit_reason = "stop"
                    done = True
                elif tgt_ok and p.t1_frac > 0 and hi >= pos.t1 and pos.qty_left >= 2:
                    half = int(pos.qty_left * p.t1_frac)
                    pos.realized += _sell(pos.t1, half)
                    pos.qty_left -= half
                    pos.stage = 1
                    pos.stop = pos.entry  # 保本
                    pos.hh = hi
                elif tgt_ok and p.t1_frac == 0 and hi >= pos.t2:
                    pos.realized += _sell(pos.t2, pos.qty_left)
                    pos.qty_left = 0
                    pos.exit_reason = "target2"
                    done = True
            elif pos.stage == 1:
                if lo <= pos.stop:
                    pos.realized += _sell(_stop_px(), pos.qty_left)
                    pos.qty_left = 0
                    pos.exit_reason = "t1_then_stop"
                    done = True
                elif p.trail_atr_after_t1 is None and hi >= pos.t2:
                    pos.realized += _sell(pos.t2, pos.qty_left)
                    pos.qty_left = 0
                    pos.exit_reason = "target2"
                    done = True
                elif p.trail_atr_after_t1 is not None:
                    # 收盘后上移移动止损 (用今日 high 与今日 ATR, 次日起生效, 无前视)
                    pos.hh = max(pos.hh, hi)
                    a = pre.atr14[pos.symbol][i]
                    if not np.isnan(a):
                        pos.stop = max(pos.stop, pos.hh - p.trail_atr_after_t1 * a)

            # ---- 3) 时间止损: 第 time_stop_days 个交易日收盘平余仓 ----
            if (not done and pos.qty_left > 0 and (i - pos.entry_i + 1) >= p.time_stop_days
                    and (pos.stage == 0 or getattr(p, "time_stop_after_t1", True))):
                px = cl if not np.isnan(cl) else pos.stop
                pos.realized += _sell(px, pos.qty_left)
                pos.qty_left = 0
                pos.exit_reason = "time_stop" if pos.stage == 0 else "t1_then_time"
                done = True

            if done:
                pos.exit_i = i
                closed.append(pos)
                exits_today += 1
            else:
                still_open.append(pos)
        open_pos = still_open

        # ---- 4) 收盘: 结算权益 ----
        mv = 0.0
        for pos in open_pos:
            cl = pre.close[pos.symbol][i]
            px = cl if not np.isnan(cl) else pos.entry
            mv += pos.qty_left * px
        prev_equity = equity
        equity = cash + mv

        # ---- 5) 收盘: 选明日候选（regime 门控 + 容量 + 行业上限）----
        state = int(pre.regime_state[i])
        if not getattr(p, "regime_filter", True):
            state = 0  # 用户 2026-12-06: 完全不设防
        elif state == 2 and not getattr(p, "spy200_gate", True):
            state = 1  # 用户 2026-12-06 决定: 大跌是机会, 破 200 日线按 caution 处理
        # ④ 市场宽度地板: SPY 可能被巨头撑着, 全场宽度塌了照样降档
        if (p.breadth_floor and state == 0 and hasattr(pre, "breadth")
                and not np.isnan(pre.breadth[i]) and pre.breadth[i] < p.breadth_floor):
            state = 1
        allowed = setups_by_state.get(state, ())
        max_pos_now = p.max_positions if state == 0 else (max(1, p.max_positions // 2) if state == 1 else 0)
        capacity = min(p.max_new_per_day, max_pos_now - len(open_pos))
        if allowed and capacity > 0:
            held_syms = {pos.symbol for pos in open_pos}
            sec_counts: Dict[str, int] = {}
            for pos in open_pos:
                sec_counts[pos.sector] = sec_counts.get(pos.sector, 0) + 1
            extra = {"min_atr_pct": p.min_atr_pct} if p.min_atr_pct is not None else {}
            if p.vp_filter:
                extra["vp_filter"] = True
            if p.avwap_filter:
                extra["avwap_filter"] = True
            for cand in pre.candidates_at(i, allowed, min_rs=p.min_rs, rank_by=p.rank_by,
                                          sector_top_k=p.sector_top_k, **extra):
                if len(pending) >= capacity:
                    break
                if cand["symbol"] in held_syms:
                    continue
                if sec_counts.get(cand["sector"], 0) >= p.max_sector_positions:
                    continue
                sec_counts[cand["sector"]] = sec_counts.get(cand["sector"], 0) + 1
                pending.append(cand)

        days.append({
            "date": pd.Timestamp(cal[i]).date().isoformat(),
            "equity": round(equity, 2),
            "realized": round(realized_today, 2),
            "day_change": round(equity - prev_equity, 2),
            "open_positions": len(open_pos),
            "entries": entries_today,
            "exits": exits_today,
            "regime": state,
        })

    # 期末强平（只为统计完整; 标记 end, 不计入交易统计）
    for pos in open_pos:
        cl = pre.close[pos.symbol][i1]
        px = cl if not np.isnan(cl) else pos.entry
        proceeds = pos.qty_left * px
        pos.realized += (px - pos.entry) * pos.qty_left - proceeds * cost_rate
        pos.qty_left = 0
        pos.exit_reason = "end"
        pos.exit_i = i1
        closed.append(pos)

    return compute_stats(closed, days, p)
