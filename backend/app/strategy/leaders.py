"""强势龙头形态「影子轨道」—— 前向观测, 不下真单, 不碰交易路径。

背景: 用户假设「强势龙头突破赚得好」。五窗 walk-forward 回测显示纯龙头组合扣
3bps 成本后 ≈ 不赚钱 (docs/strategy.md#强势龙头影子检验), 但回测有幸存者偏差,
项目信条是「4 周纸面才是最终裁决」。故开一条影子轨道: 每日和主计划一起算龙头
候选, 只记录到 shadow_plans 表, 一个月后单独出记分卡, 与主策略同期对比。

设计红线: 龙头形态 (setups.LEADER_SETUPS) 刻意不进主 SETUPS, 实盘永不成交,
主 Phase 2 记分卡零污染。所有下单闸门 (risk.py) 根本不经过这里。
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass

import pandas as pd

from .. import config
from ..core import db
from ..data import bars, universe
from . import regime, screener
from .setups import LEADER_SETUPS, build_context

# 龙头形态止损: 一律 2.0×ATR (与 RH-UswingTrader 龙头形态默认一致)
_LEADER_STOP_MULT = 2.0
# 影子评估成本: 3bps/边 (回测「现实口径」, 与 theories/sector 实验一致)
_COST_RATE = 0.0003
# 裁决时钟: 龙头只在 risk_on 观测, caution/risk_off 天实验待机 —— 日历月不保证
# 有数据 (2026-07-06 上线后首两周全 caution, 观测数 0)。故裁决按「累计 risk_on
# 交易日」计数, 20 天 ≈ 一个有效观测月, 与主记分卡 trading_days 目标同尺。
_VERDICT_RISK_ON_DAYS = 20
_TRACK_START = "2026-07-06"  # 影子轨道上线日


@dataclass
class ShadowCandidate:
    symbol: str
    setup: str
    score: float
    signal_close: float
    stop_init: float
    target1: float
    target2: float
    atr: float
    sector: str
    regime: str
    reasons: list[str]


def scan_leaders(
    all_bars: dict[str, pd.DataFrame] | None = None,
    snap: regime.RegimeSnapshot | None = None,
) -> list[ShadowCandidate]:
    """跑一轮龙头形态扫描 (只在 risk_on 出手 —— 追高型形态不在 caution/risk_off 用)。

    funnel 与主 screener 同口径: 流动性门 / 财报黑名单 / 行业上限 / 行业动量 top-K /
    相关性去聚集 / top-K, 以便和实盘「若真拿龙头下单会怎样」逐日可比。
    """
    if all_bars is None:
        cutoff = (pd.Timestamp.now() - pd.Timedelta(days=420)).strftime("%Y-%m-%d")
        all_bars = bars.read_all(start=cutoff)
    all_bars = universe.filter_main(all_bars)
    spy = all_bars.get("SPY")
    if spy is None or len(spy) < 200:
        return []
    if snap is None:
        snap = regime.evaluate(spy.tail(260))
    # 龙头=追高: 只在 risk_on 观测 (与主策略 caution 禁追高突破的处理一致)
    if snap.state != "risk_on":
        return []

    from ..data import earnings

    sector_map = universe.sectors()
    bench_close = spy["close"]
    sec_ranks = screener.sector_momentum_ranks(all_bars, sector_map)
    today = bars.today_str()

    # 每套形态各自收候选 (不跨形态去重): 三套龙头各建独立前向轨道,
    # 否则 trend_template 满分会淹没 rs_leader/near_52w_high, 观测不到后两套。
    by_setup: dict[str, list[ShadowCandidate]] = {k: [] for k in LEADER_SETUPS}
    for sym, df in all_bars.items():
        if sym == "SPY" or len(df) < 210 or not screener.liquidity_ok(df):
            continue
        if earnings.in_blackout(sym, today):
            continue
        ctx = build_context(sym, df, bench_close)
        if ctx is None or ctx.atr14 is None or ctx.atr14 <= 0:
            continue
        for key, (_name, fn) in LEADER_SETUPS.items():
            res = fn(ctx, _LEADER_STOP_MULT)
            if not res.matched or not res.levels.get("stop"):
                continue
            stop = float(res.levels["stop"])
            if stop >= ctx.close:
                continue
            risk = ctx.close - stop
            by_setup[key].append(ShadowCandidate(
                symbol=sym, setup=key, score=res.score,
                signal_close=round(ctx.close, 2), stop_init=round(stop, 2),
                target1=round(ctx.close + config.TARGET1_R * risk, 2),
                target2=round(ctx.close + config.TARGET2_R * risk, 2),
                atr=round(ctx.atr14, 4),
                sector=sector_map.get(sym, "Unknown"), regime=snap.state,
                reasons=res.reasons,
            ))

    top_k = config.MAX_NEW_ENTRIES_PER_DAY
    out: list[ShadowCandidate] = []
    for key in LEADER_SETUPS:  # 每套形态独立跑一遍 funnel (行业上限/行业动量/相关性)
        sector_counts: dict[str, int] = {}
        accepted: list[str] = []
        picked = 0
        for c in sorted(by_setup[key], key=lambda c: c.score, reverse=True):
            if picked >= top_k:
                break
            if sector_counts.get(c.sector, 0) >= config.MAX_SECTOR_POSITIONS:
                continue
            if config.SECTOR_TOP_K > 0 and sec_ranks:
                if sec_ranks.get(c.sector, 1_000) > config.SECTOR_TOP_K:
                    continue
            mc = screener.max_corr_against(c.symbol, accepted, all_bars)
            if mc is not None and mc > config.MAX_PAIRWISE_CORR:
                continue
            sector_counts[c.sector] = sector_counts.get(c.sector, 0) + 1
            accepted.append(c.symbol)
            out.append(c)
            picked += 1
    return out


def write_shadow_plans(cands: list[ShadowCandidate], trade_date: str) -> int:
    """写入 shadow_plans (幂等: trade_date+symbol+setup 唯一)。返回新增条数。"""
    n = 0
    for c in cands:
        cur = db.execute(
            "INSERT OR IGNORE INTO shadow_plans (trade_date, symbol, setup, signal_close, "
            "stop_init, target1, target2, score, sector, regime, features_json, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (trade_date, c.symbol, c.setup, c.signal_close, c.stop_init, c.target1,
             c.target2, c.score, c.sector, c.regime,
             json.dumps({"reasons": c.reasons, "atr": c.atr}, ensure_ascii=False), time.time()),
        )
        n += cur.rowcount
    return n


def _simulate(df: pd.DataFrame, signal_date: str, atr: float) -> dict | None:
    """单标的前向梯子模拟, 口径同回测 portfolio: 次日开盘入场, 止损/目标按开盘+ATR
    重算, T1 半仓落袋→保本→T2, 第 N 日收盘时停。返回 None = 未来 bar 不足, 待评。

    R = 净盈亏(价) / 初始风险(2×ATR)。含 3bps/边成本 (买入 + 每条卖出腿)。
    """
    idx = df.index
    fut = idx[idx > signal_date]
    if len(fut) < 1:
        return None
    n_stop = config.TIME_STOP_DAYS
    entry_day = fut[0]
    window = fut[:n_stop]
    # 完整时停窗口 (n_stop 根) 尚未走完 → 暂不评估, 等数据到齐 (早退交易也在窗口内, 无损)
    if len(window) < n_stop:
        return None

    entry = float(df.at[entry_day, "open"])
    if entry <= 0:
        return None
    sig_close = float(df.at[signal_date, "close"]) if signal_date in idx else entry
    # 跳空过滤: 开盘偏离信号收盘 > 阈值 → 放弃 (与回测一致, 双向)
    if abs(entry / sig_close - 1) > config.ENTRY_GAP_SKIP_PCT:
        return {"outcome": "skipped_gap", "r_multiple": None,
                "exit_reason": "gap_skip", "holding_days": 0}

    risk = _LEADER_STOP_MULT * atr
    if risk <= 0:
        return None
    stop = entry - risk
    t1 = entry + config.TARGET1_R * risk
    t2 = entry + config.TARGET2_R * risk
    f = 0.5  # T1 落袋半仓 (t1_frac)

    qty = 1.0
    stage = 0
    pnl = -entry * _COST_RATE  # 买入成本
    reason = "time_stop"
    held = 0
    for d, day in enumerate(window):
        held = d + 1
        lo, hi, cl = float(df.at[day, "low"]), float(df.at[day, "high"]), float(df.at[day, "close"])

        def _sell(px: float, q: float) -> None:
            nonlocal pnl, qty
            pnl += (px - entry) * q - px * q * _COST_RATE
            qty -= q

        if stage == 0:
            if lo <= stop:
                _sell(stop, qty); reason = "stop"; break
            if hi >= t1:
                _sell(t1, qty * f); stage = 1; stop = entry  # 余仓保本
                if hi >= t2:  # 同日直冲 T2
                    _sell(t2, qty); reason = "target2"; break
        elif stage == 1:
            if lo <= stop:  # 保本止损
                _sell(stop, qty); reason = "t1_then_be"; break
            if hi >= t2:
                _sell(t2, qty); reason = "target2"; break
        if d == len(window) - 1 and qty > 0:  # 时停: 末日收盘平余仓
            _sell(cl, qty)
            reason = "time_stop" if stage == 0 else "t1_then_time"

    return {"outcome": "closed", "r_multiple": round(pnl / risk, 4),
            "exit_reason": reason, "holding_days": held}


def evaluate_pending(all_bars: dict[str, pd.DataFrame] | None = None) -> int:
    """给窗口已走完的未评估影子计划补前向结果。返回本次评估条数。"""
    pending = db.query("SELECT * FROM shadow_plans WHERE outcome IS NULL")
    if not pending:
        return 0
    if all_bars is None:
        cutoff = (pd.Timestamp.now() - pd.Timedelta(days=460)).strftime("%Y-%m-%d")
        all_bars = bars.read_all(start=cutoff)
    n = 0
    for row in pending:
        df = all_bars.get(row["symbol"])
        if df is None or len(df) < 2:
            continue
        atr = (json.loads(row["features_json"] or "{}").get("atr")) if row["features_json"] else None
        if not atr:
            continue
        res = _simulate(df, row["trade_date"], float(atr))
        if res is None:
            continue  # 未来 bar 不足, 下次再评
        db.execute(
            "UPDATE shadow_plans SET outcome=?, r_multiple=?, exit_reason=?, "
            "holding_days=?, evaluated_at=? WHERE id=?",
            (res["outcome"], res["r_multiple"], res["exit_reason"],
             res["holding_days"], time.time(), row["id"]),
        )
        n += 1
    return n


def scorecard() -> dict:
    """龙头影子记分卡: 已评估交易的期望R / PF / 胜率, 总体 + 分形态。"""
    rows = db.query(
        "SELECT * FROM shadow_plans WHERE outcome='closed' AND r_multiple IS NOT NULL")
    total_logged = (db.query_one("SELECT COUNT(*) c FROM shadow_plans") or {"c": 0})["c"]
    pending = (db.query_one(
        "SELECT COUNT(*) c FROM shadow_plans WHERE outcome IS NULL") or {"c": 0})["c"]
    skipped = (db.query_one(
        "SELECT COUNT(*) c FROM shadow_plans WHERE outcome='skipped_gap'") or {"c": 0})["c"]

    def _agg(rs: list) -> dict:
        rms = [r["r_multiple"] for r in rs]
        if not rms:
            return {"trades": 0}
        wins = [r for r in rms if r > 0]
        gross_win = sum(r for r in rms if r > 0)
        gross_loss = -sum(r for r in rms if r < 0)
        return {
            "trades": len(rms),
            "expectancy_r": round(sum(rms) / len(rms), 4),
            "win_rate_pct": round(len(wins) / len(rms) * 100, 1),
            "profit_factor": round(gross_win / gross_loss, 3) if gross_loss > 0 else None,
            "total_r": round(sum(rms), 2),
        }

    by_setup: dict[str, dict] = {}
    for key in LEADER_SETUPS:
        by_setup[key] = _agg([r for r in rows if r["setup"] == key])

    clock = db.query_one(
        "SELECT COUNT(*) total, "
        "SUM(CASE WHEN state = 'risk_on' THEN 1 ELSE 0 END) risk_on "
        "FROM regime_snapshots WHERE day >= ?", (_TRACK_START,))
    risk_on_days = int((clock["risk_on"] if clock else 0) or 0)
    return {
        "logged_total": total_logged, "evaluated": len(rows),
        "pending_eval": pending, "skipped_gap": skipped,
        "overall": _agg(rows), "by_setup": by_setup,
        "verdict_clock": {
            "observed_days": int((clock["total"] if clock else 0) or 0),
            "risk_on_days": risk_on_days,
            "target_risk_on_days": _VERDICT_RISK_ON_DAYS,
            "ready": risk_on_days >= _VERDICT_RISK_ON_DAYS,
            "note": "龙头只在 risk_on 观测, 裁决时钟按累计 risk_on 交易日走, 不按日历月。",
        },
    }
