"""财报提醒 + AI 财报简报 (2026-12 用户决定: 关掉财报禁入/强平规则, 改为提醒 + 研判)。

对候选/持仓/观察名单中 EARNINGS_ALERT_DAYS 天内要出财报的票:
  1. 过往财报反应 —— 用本地 bars 实算 (不靠 AI): 每季跳空幅度、当日涨跌、换算成几倍 ATR / 几个 R
  2. 预期 vs 实际 —— yfinance 过往 12 季 EPS 预期/实际/超预期幅度 + 本季分析师预期区间
  3. 新闻 —— DuckDuckGo 搜财报前瞻, 本地 LLM 汇总「市场预期 / 过往兑现 / 关注点 / 风险」
简报只是信息, 不改变任何下单逻辑 (下单唯一闸门仍是 risk.py)。
"""

from __future__ import annotations

import json
import logging
import time
from datetime import date

import pandas as pd

from .. import config
from ..core import db
from ..data import bars, earnings, news
from . import ai, notify

log = logging.getLogger("swing2.earnings_brief")

# 主策略典型止损 ≈ 2×ATR (突破 2.0 / 回踩 1.5 / 超跌 2.5), 用来把跳空换算成 R
_TYPICAL_STOP_ATR = 2.0


def past_reactions(symbol: str, history: list[dict]) -> list[dict]:
    """每次过往财报的价格反应。AMC (盘后) → 反应日 = 次一交易日; BMO (盘前) → 当日。"""
    from ..strategy.indicators import atr as atr_fn

    df = bars.read_df(symbol, start="2020-01-01")
    if len(df) < 30:
        return []
    idx = df.index
    atr_s = atr_fn(df, 14)
    out = []
    for h in history:
        d = pd.Timestamp(h["date"])
        pos = idx.searchsorted(d)  # 第一个 >= d 的位置
        if h.get("timing") == "AMC":
            # 公布当日收盘为基准, 反应在下一根
            if pos >= len(idx) or idx[pos] != d:
                continue
            base_i, react_i = pos, pos + 1
        else:  # BMO / unknown 按盘前处理: 前一日收盘为基准, 反应在当日
            if pos >= len(idx) or idx[pos] != d or pos == 0:
                continue
            base_i, react_i = pos - 1, pos
        if react_i >= len(idx):
            continue
        prev_c = float(df["close"].iloc[base_i])
        o, c = float(df["open"].iloc[react_i]), float(df["close"].iloc[react_i])
        if prev_c <= 0:
            continue
        a = atr_s.iloc[base_i]  # 财报前一刻的 ATR, 不用今天的 (当下波动高低会扭曲历史换算)
        atr_pct_then = float(a) / prev_c * 100 if pd.notna(a) else None
        out.append({**h, "reaction_day": str(idx[react_i])[:10],
                    "gap_pct": round((o / prev_c - 1) * 100, 2),
                    "day_pct": round((c / prev_c - 1) * 100, 2),
                    "atr_pct_then": round(atr_pct_then, 2) if atr_pct_then else None})
    return out


def _atr_pct(symbol: str) -> float | None:
    from ..strategy.indicators import atr as atr_fn

    df = bars.read_df(symbol, start="2025-01-01")
    if len(df) < 20:
        return None
    a = atr_fn(df, 14).iloc[-1]
    c = float(df["close"].iloc[-1])
    return float(a) / c if pd.notna(a) and c > 0 else None


def stats(reacts: list[dict], atr_pct: float | None) -> dict:
    if not reacts:
        return {"n": 0}
    gaps = [abs(r["gap_pct"]) for r in reacts]
    days = [r["day_pct"] for r in reacts]
    surp = [r["surprise_pct"] for r in reacts if r.get("surprise_pct") is not None]
    avg_gap = sum(gaps) / len(gaps)
    worst = min(days)
    s = {
        "n": len(reacts),
        "beat_rate_pct": round(sum(1 for x in surp if x > 0) / len(surp) * 100) if surp else None,
        "avg_surprise_pct": round(sum(surp) / len(surp), 1) if surp else None,
        "avg_abs_gap_pct": round(avg_gap, 2),
        "max_abs_gap_pct": round(max(gaps), 2),
        "up_days": sum(1 for x in days if x > 0),
        "worst_day_pct": round(worst, 2),
        "best_day_pct": round(max(days), 2),
    }
    if atr_pct:
        s["atr_pct_now"] = round(atr_pct * 100, 2)
    # 按每次财报「当时」的 ATR 换算 (典型止损 = 2×ATR = 1R)
    in_atr = [abs(r["gap_pct"]) / r["atr_pct_then"] for r in reacts if r.get("atr_pct_then")]
    if in_atr:
        s["avg_gap_in_atr"] = round(sum(in_atr) / len(in_atr), 1)
        day_r = [r["day_pct"] / (r["atr_pct_then"] * _TYPICAL_STOP_ATR)
                 for r in reacts if r.get("atr_pct_then")]
        s["worst_day_in_r"] = round(abs(min(day_r)), 1)
        # 当日跌幅超过典型止损 (≤ -1R) 的次数: 持仓过财报会被一次性打穿止损的频率
        s["stop_blown_count"] = sum(1 for x in day_r if x <= -1)
    return s


_SYSTEM = ("你是美股财报研究员。只依据给出的数据和新闻片段写, 片段里没有的不要编造。"
           "不预测涨跌, 不给买卖建议, 不承诺收益。只输出一个 JSON 对象。")


def _ai_summary(sym: str, info: dict, st: dict, reacts: list[dict], snippets: list[str]) -> dict | None:
    hist_lines = [f"{r['date']}({r['timing']}) 预期{r.get('eps_est')} 实际{r.get('eps_act')} "
                  f"超预期{r.get('surprise_pct')}% → 跳空{r['gap_pct']:+.1f}% 当日{r['day_pct']:+.1f}%"
                  for r in reacts[-8:]]
    prompt = (
        f"标的 {sym}, 下次财报 {info.get('next_date')} ({info.get('timing')}: AMC=盘后/BMO=盘前)。\n"
        f"本季 EPS 分析师预期: 均值 {info.get('eps_avg')}, 区间 {info.get('eps_low')}~{info.get('eps_high')}; "
        f"营收预期均值 {info.get('rev_avg')}\n"
        f"过往财报统计: {json.dumps(st, ensure_ascii=False)}\n"
        f"过往逐季 (预期/实际/价格反应):\n" + "\n".join(hist_lines) + "\n"
        f"近 7 日财报前瞻新闻:\n" + ("\n".join(snippets) if snippets else "(未检索到)") + "\n\n"
        "输出 JSON 字段 (全部简体中文):\n"
        '  "expectations": 本季市场预期与讨论焦点 (≤80字)\n'
        '  "track_record": 过往兑现情况: 是否常超预期, 超预期后股价反应是否买账 (≤80字)\n'
        '  "watch_points": 本次财报 2-4 个关注点, 字符串数组\n'
        '  "news_tone": 前瞻新闻整体口径, 取值 "偏乐观" | "中性" | "偏谨慎" | "信息不足"\n'
        '  "risk_note": 用过往跳空幅度说明持仓过财报的风险有多大 (≤60字, 只陈述数据)\n'
    )
    return ai.chat_json(prompt, system=_SYSTEM, max_tokens=700) if config.ai_enabled() else None


def brief(symbol: str, today: str | None = None, force: bool = False) -> dict | None:
    """单票财报简报。不在提醒窗口内返回 None。同一票同一财报日每天最多生成一次。"""
    today = today or bars.today_str()
    sym = symbol.upper()
    info = earnings.yf_info(sym)
    nd = info.get("next_date")
    if not nd:
        return None
    days_to = (date.fromisoformat(nd[:10]) - date.fromisoformat(today)).days
    if days_to < 0 or (days_to > config.EARNINGS_ALERT_DAYS and not force):
        return None
    key = f"earnings-brief-{sym}-{nd[:10]}"
    cached = db.get_kv(key)
    if cached and cached.get("made_on") == today and not force:
        return {**cached, "days_to": days_to}
    reacts = past_reactions(sym, info.get("history") or [])
    st = stats(reacts, _atr_pct(sym))
    snippets = news.as_snippets(news.search(f"{sym} earnings preview expectations", days=7, symbol=sym,
                                            max_results=8))
    out = {"symbol": sym, "next_date": nd[:10], "timing": info.get("timing"), "days_to": days_to,
           "eps_avg": info.get("eps_avg"), "eps_low": info.get("eps_low"),
           "eps_high": info.get("eps_high"), "rev_avg": info.get("rev_avg"),
           "stats": st, "reactions": reacts[-8:], "ai": _ai_summary(sym, info, st, reacts, snippets),
           "made_on": today, "ts": time.time()}
    db.set_kv(key, out)
    return out


def scan(symbols: list[str], held: set[str] | None = None, today: str | None = None) -> list[dict]:
    """对一批标的出简报, 返回窗口内的 (按距今天数升序), 存 kv earnings_upcoming。
    持仓 2 天内出财报 → 告警 (只提醒, 不强平; 强平开关见 EARNINGS_EXIT_ENABLED)。"""
    today = today or bars.today_str()
    held = held or set()
    out = []
    for s in dict.fromkeys(x.upper() for x in symbols):
        try:
            b = brief(s, today)
        except Exception:  # noqa: BLE001 — 单票失败不影响其他
            log.exception("earnings brief %s failed", s)
            continue
        if b:
            b["held"] = s in held
            out.append(b)
    out.sort(key=lambda b: b["days_to"])
    db.set_kv("earnings_upcoming", {"day": today, "items": out, "ts": time.time()})
    for b in out:
        if b["held"] and b["days_to"] <= 2 and not db.get_kv(f"earn-alerted-{b['symbol']}-{b['next_date']}"):
            st = b.get("stats") or {}
            notify.alert(
                f"持仓 {b['symbol']} 将于 {b['next_date']} ({'盘后' if b['timing'] == 'AMC' else '盘前' if b['timing'] == 'BMO' else '时段未知'}) 公布财报。"
                f"过往 {st.get('n', 0)} 次平均跳空 ±{st.get('avg_abs_gap_pct')}%, 最差当日 {st.get('worst_day_pct')}%"
                + (f" (约 {st.get('worst_day_in_r')}R)" if st.get('worst_day_in_r') else "")
                + (f", 其中 {st.get('stop_blown_count')} 次一天就跌穿典型止损" if st.get('stop_blown_count') else "")
                + "。财报强平已关闭, 是否持有过财报请自行决定。",
                subject=f"swing2 财报提醒 {b['symbol']}")
            db.set_kv(f"earn-alerted-{b['symbol']}-{b['next_date']}", True)
    return out
