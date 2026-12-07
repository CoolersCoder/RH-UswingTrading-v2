"""新闻研判 + 观察名单编排 (2026-12 重构) —— 观察轨道, 不下单、不经 risk.py。

流程: momentum.build_watchlist → 逐只 DuckDuckGo 近 48h 新闻 → 本地 LLM 结构化事件分类
      → 规则化否决 (代码判定, 不是 LLM 说了算) → watchlist 表 → 次日起回填 1/3/5 日收益。

设计原则:
  - LLM 只做「事件分类 + 重要性」, 不预测涨跌。大盘股新闻几分钟内被定价, 盘前猜方向无优势;
    有学术支持、会持续数日的是「事件类型」效应 (财报后漂移 / 评级调整漂移 / 增发折价)。
  - 否决由代码按事件类型判定, 可审计、可统计; LLM 自报的 veto 只作参考字段。
  - 历史新闻无法无前视地回测 → 全量落库, 积累 1-2 个月后按事件类型统计前向收益,
    数据证明有效才允许从「否决」升级为「加分」。
"""

from __future__ import annotations

import json
import logging
import time

import pandas as pd

from .. import config
from ..core import db
from ..data import bars, news, universe
from ..strategy import momentum
from . import ai

log = logging.getLogger("swing2.news_judge")

EVENT_TYPES = [
    "earnings_beat", "earnings_miss", "guidance_up", "guidance_down",
    "analyst_upgrade", "analyst_downgrade", "price_target_change", "offering_dilution", "lawsuit_regulatory",
    "contract_product", "mna", "approval_policy", "insider_or_institution", "macro_sector",
    "price_action_only", "no_material_news", "other",
]
# 规则化否决: 这些事件类型且重要性 ≥ 门槛 → 剔除 (止损防不住的跳空/持续抛压)
_VETO_RULES = {
    "offering_dilution": 1, "guidance_down": 1, "earnings_miss": 2,
    "lawsuit_regulatory": 2, "analyst_downgrade": 2,
}

# 潜力通道 (2026-12-06 用户: 账面不好看, 但新闻已经确定了会改变公司的事): 基本面门槛没过的票,
# 只有出现「已确定」的正面硬催化才收录。分析师上调是观点不是事实, 不算。
CATALYST_TYPES = {"contract_product", "mna", "guidance_up", "earnings_beat", "approval_policy"}


def is_catalyst(j: dict | None) -> tuple[bool, str | None]:
    """代码判定的潜力催化 (可审计): 类型 ∈ CATALYST_TYPES、重要性 ≥2、方向为正、确实在讲这家公司、
    已官方确定 (非传闻/预期), 且不触发否决规则。"""
    if not j:
        return False, None
    try:
        mat, sen = int(j.get("materiality") or 0), int(j.get("sentiment") or 0)
    except (TypeError, ValueError):
        return False, None
    if j.get("event_type") not in CATALYST_TYPES or mat < 2 or sen <= 0:
        return False, None
    if not _truthy(j.get("is_about_company"), default=False) or not _truthy(j.get("confirmed"), default=False):
        return False, None
    if rule_veto(j)[0]:
        return False, None
    return True, f"{j.get('event_type')} (重要性 {mat})"


_SYSTEM = (
    "你是美股短线交易的新闻事件分析员。你只做事实归类, 不预测股价, 不给买卖建议。"
    "只依据给出的新闻片段, 片段里没有的事不要编造。只输出一个 JSON 对象, 不要任何其他文字。"
)


DROP_CAUSES = ("market", "sector", "noise", "fundamental", "none")

# 行业 → 板块 ETF (bars 表里有的); 半导体单独用 SMH
_SECTOR_ETF = {
    "Technology": "XLK", "Information Technology": "XLK", "Financial Services": "XLF", "Financials": "XLF",
    "Energy": "XLE", "Healthcare": "XLV", "Health Care": "XLV", "Consumer Cyclical": "XLY",
    "Consumer Discretionary": "XLY", "Industrials": "XLI", "Utilities": "XLU",
}


def _pct(v, nd: int = 1) -> str:
    return "—" if v is None else f"{v * 100:+.{nd}f}%"


def _ret(sym: str, n: int) -> float | None:
    try:
        df = bars.read_df(sym).tail(n + 1)
        if len(df) < n + 1:
            return None
        return float(df["close"].iloc[-1] / df["close"].iloc[-1 - n] - 1)
    except Exception:  # noqa: BLE001
        return None


def market_context(sym: str, f: dict) -> dict:
    """同日大盘/板块对照: 区分「跟着市场跌」还是「自己出事」。"""
    fd = f.get("fundamentals") or {}
    etf = "SMH" if "semiconductor" in (fd.get("industry") or "").lower() else \
        _SECTOR_ETF.get(fd.get("sector") or f.get("sector") or "")
    return {"stock_1d": f.get("chg_1d") if f.get("chg_1d") is not None else _ret(sym, 1),
            "stock_5d": _ret(sym, 5), "spy_1d": _ret("SPY", 1), "spy_5d": _ret("SPY", 5),
            "etf": etf, "etf_1d": _ret(etf, 1) if etf else None, "etf_5d": _ret(etf, 5) if etf else None}


def _fund_block(fd: dict) -> str:
    if not fd or fd.get("error"):
        if fd and fd.get("sa_day"):
            pt = fd.get("sa_pt_upside_pct")
            return (f"(yfinance 基本面缺失) stockanalysis 快照({fd['sa_day']}): 评级 {fd.get('sa_rating') or '—'} "
                    f"({fd.get('sa_analysts') or '—'} 家), 目标价空间 {'—' if pt is None else f'{pt:+.0f}%'}, "
                    f"RS 评分 {fd.get('sa_rs_rating') or '—'}")
        return "(基本面数据缺失)"
    def g(k, pct=True):
        v = fd.get(k)
        return "—" if v is None else (f"{v * 100:.0f}%" if pct else f"{v}")
    return (f"营收同比 {g('rev_growth')}, 盈利同比 {g('earnings_growth')}, 毛利率 {g('gross_margin')}, "
            f"自由现金流 {'正' if (fd.get('free_cashflow') or 0) > 0 else '负/缺'}, 股本稀释(年) {g('dilution_yoy')}, "
            f"分析师 {g('n_analysts', False)} 位 均值评级 {g('rec_mean', False)} (1=强买 5=卖), "
            f"目标价均值 {g('target_mean', False)}, 90 天升级 {g('upgrades_90d', False)} / 降级 {g('downgrades_90d', False)}"
            + (f"; stockanalysis 快照({fd.get('sa_day')}): 评级 {fd.get('sa_rating') or '—'} "
               f"({fd.get('sa_analysts') or '—'} 家), 目标价空间 "
               f"{'—' if fd.get('sa_pt_upside_pct') is None else f'{fd['sa_pt_upside_pct']:+.0f}%'}, "
               f"RS 评分 {fd.get('sa_rs_rating') or '—'} (1-99, 越高越强)"
               if fd.get("sa_day") else ""))


def _prompt(sym: str, f: dict, snippets: list[str], ctx: dict | None = None) -> str:
    ctx = ctx or {}
    tech = (f"现价 {f.get('close')}, 昨日涨跌 {((f.get('chg_1d') or 0) * 100):+.1f}%, "
            f"ATR% {((f.get('atr_pct') or 0) * 100):.1f}, 21日相对SPY {((f.get('rs21') or 0) * 100):+.1f}%, "
            f"距52周高 {((f.get('pct_from_52w_high') or 0) * 100):.1f}%")
    mk = ctx.get("market") or {}
    market = (f"本股 1日 {_pct(mk.get('stock_1d'))} / 5日 {_pct(mk.get('stock_5d'))}; "
              f"SPY 1日 {_pct(mk.get('spy_1d'))} / 5日 {_pct(mk.get('spy_5d'))}; "
              + (f"板块 {mk['etf']} 1日 {_pct(mk.get('etf_1d'))} / 5日 {_pct(mk.get('etf_5d'))}"
                 if mk.get("etf") else "板块 ETF 无对照"))
    block = "\n".join(snippets) if snippets else "(近 7 天未检索到新闻)"
    fil = ctx.get("filings") or []
    fil_block = "\n".join(f"- {r['date']} {r['form']} {r['desc']}" for r in fil) or "(近 10 天无重要公告)"
    full = ctx.get("fulltext") or []
    full_block = "\n\n".join(f"《{t}》{x}" for t, x in full) or "(未取到正文)"
    dropped = ctx.get("lawfirm_dropped") or 0
    return (
        f"标的: {sym}\n技术面: {tech}\n大盘/板块对照: {market}\n"
        f"基本面快照: {_fund_block(f.get('fundamentals') or {})}\n"
        f"SEC 正式公告 (近 10 天, 已确定的事实):\n{fil_block}\n"
        f"近 7 天新闻片段 (新→旧; [观点] = 评论/推广文章, 证据力弱"
        + (f"; 已剔除 {dropped} 条律所集体诉讼招揽广告" if dropped else "") + f"):\n{block}\n"
        f"重点新闻正文节选:\n{full_block}\n\n"
        "判断要点: 先用大盘/板块对照扣掉系统性部分, 再看剩余的个股走势有没有正式公告或可靠报道支撑;\n"
        "只有观点文章、律所广告、无来源传闻 = 噪音; 有正式公告/业绩/指引/监管/重大合同变化 = 基本面。\n"
        "请输出 JSON, 字段:\n"
        f'  "drop_cause": 近期走势 (尤其下跌) 的主因, 取值之一 {DROP_CAUSES} (none = 没有明显异动)\n'
        '  "cause_evidence": 支撑 drop_cause 的具体证据 (引用上面的哪条公告/新闻/对照数字, ≤80字)\n'
        f'  "event_type": 最主要的一个事件, 取值之一 {EVENT_TYPES}\n'
        '    (analyst_downgrade/upgrade 仅指评级本身变动, 如 买入→持有; 只调目标价、评级不变的填 price_target_change)\n'
        '  "materiality": 0-3 整数 (0=无实质新闻, 1=一般, 2=重要, 3=重大/改变基本面)\n'
        '  "sentiment": -2..2 整数 (对该公司基本面的方向, 不是对股价的预测)\n'
        '  "is_about_company": true/false (新闻是否真的在讲这家公司, 而非泛泛提及)\n'
        '  "confirmed": true/false (该事件是否已由公司/监管/交易对手正式公告确定; 传闻、预期、分析师观点填 false)\n'
        '  "upcoming_binary_event": 未来 5 个交易日内已知的二元事件 (财报日/FDA/判决等), 没有填 null\n'
        '  "risk_flags": 字符串数组, 如 ["增发", "被下调评级", "监管调查"], 没有就 []\n'
        '  "theme": 该股当前所属的市场主题/叙事 (如 "AI算力"、"加密货币"、"核电"), 简短中文\n'
        '  "summary_zh": 一句中文概括发生了什么 (≤60字)\n'
        '  "llm_veto": true/false (你是否认为存在止损防不住的利空跳空风险)\n'
    )


_EMPTY = {"", "无", "没有", "null", "none", "n/a", "na", "暂无", "未知", "unknown", "否", "false", "-"}


def _blank(v) -> bool:
    """本地模型常把「没有」写成 "无"/"null"/"N/A" 字符串 —— 一律当空。"""
    return v is None or v is False or (isinstance(v, str) and v.strip().lower() in _EMPTY) \
        or (isinstance(v, (list, dict)) and not v)


def _truthy(v, default: bool = True) -> bool:
    if v is None:
        return default
    if isinstance(v, str):
        return v.strip().lower() not in {"false", "否", "no", "0", ""}
    return bool(v)


def rule_veto(j: dict) -> tuple[bool, str | None]:
    """代码判定的否决 (可审计)。"""
    et = j.get("event_type")
    try:
        mat = int(j.get("materiality") or 0)
    except (TypeError, ValueError):
        mat = 0
    if not _truthy(j.get("is_about_company"), default=True):
        return False, None
    if et in _VETO_RULES and mat >= _VETO_RULES[et]:
        return True, f"{et} (重要性 {mat})"
    ube = j.get("upcoming_binary_event")
    if not _blank(ube):
        return True, f"未来 5 日二元事件: {ube}"
    return False, None


_judge_deadline: float | None = None  # run_watchlist 设置; 超时后余下标的退回不思考


def build_context(sym: str, f: dict, rows: list[dict]) -> tuple[list[dict], dict]:
    """研判输入: 清洗新闻 (去律所广告/标观点) + 前 3 条非观点正文 + SEC 公告 + 大盘板块对照。"""
    from ..data import filings

    kept, dropped = news.clean_rows(rows)
    full = []
    for r in [r for r in kept if not r.get("opinion")][:3]:
        t = news.article_text(r.get("url", ""))
        if t:
            full.append((r.get("title", ""), t))
    ctx = {"market": market_context(sym, f), "filings": filings.recent(sym, days=10),
           "fulltext": full, "lawfirm_dropped": dropped}
    return kept, ctx


def judge_symbol(sym: str, f: dict) -> dict:
    """单只: 检索 → 清洗/补充上下文 → LLM (可开思考, 推理丢弃) → 规则否决。
    LLM/新闻失败时返回 judgment=None (不否决, fail-open 只用于观察)。"""
    # 带公司名检索: 只用代码会搜歪 (HOOD→Fort Hood, AG→各种 AG 后缀公司, U→泛文)
    name = ((f.get("fundamentals") or {}).get("name") or "").split(",")[0].replace(" Inc.", "").strip()
    rows = news.search(f"{name} {sym} stock" if name else f"{sym} stock", days=7, max_results=12,
                       symbol=sym, name=name or None)
    rows, ctx = build_context(sym, f, rows)
    snippets = [("[观点] " if r.get("opinion") else "") + s for r, s in zip(rows, news.as_snippets(rows))]
    think = config.LLM_JUDGE_THINKING and (_judge_deadline is None or time.time() < _judge_deadline)
    j = ai.chat_json(_prompt(sym, f, snippets, ctx), system=_SYSTEM, thinking=think) \
        if config.ai_enabled() else None
    if j is not None and j.get("event_type") not in EVENT_TYPES:
        j["event_type"] = "other"
    if j is not None and j.get("drop_cause") not in DROP_CAUSES:
        j["drop_cause"] = None
    if j is not None:
        j["_inputs"] = {"news": len(rows), "lawfirm_dropped": ctx["lawfirm_dropped"],
                        "fulltext": len(ctx["fulltext"]), "filings": len(ctx["filings"])}
    veto, reason = rule_veto(j) if j else (False, None)
    return {"headlines": rows, "judgment": j, "veto": veto, "veto_reason": reason}


def theme_radar(items: list[dict], etf_rank: list[dict]) -> str | None:
    """新闻主题 × ETF 技术强弱 → 一段中文板块雷达 (顾问性质)。"""
    market = news.as_snippets(news.search("stock market today sectors", days=1, max_results=8), 200)
    from ..data import sentiment

    fg = db.get_kv("sentiment_cnn_latest") or {}
    mood = {"恐惧贪婪": fg.get("score"), "标签": fg.get("label"),
            "分项": {v["name"]: v.get("score") for v in (fg.get("components") or {}).values()},
            "VIX期限": sentiment.vix_term()}
    themes = [{"symbol": i["symbol"], "theme": (i.get("judgment") or {}).get("theme"),
               "event": (i.get("judgment") or {}).get("event_type")} for i in items]
    prompt = (
        "你是美股板块轮动分析员。只依据下面数据, 用简体中文输出:\n"
        "1) 当前最热的 3 个主题/板块, 每个注明: 新闻热度证据 + 对应 ETF 技术强弱 (rs21) 是否印证;\n"
        "2) 「新闻在炒但价格不跟」的主题 (疑似噪音);\n3) 正在走弱的板块。\n"
        "每条一行, 总计 ≤250 字。禁止预测涨跌, 禁止收益保证。\n"
        f"市场情绪 (CNN 恐惧贪婪 0-100, 分项): {json.dumps(mood, ensure_ascii=False)}\n"
        f"主题 ETF 强弱 (21日相对SPY): {json.dumps(etf_rank[:12], ensure_ascii=False)}\n"
        f"观察名单个股主题: {json.dumps(themes, ensure_ascii=False)}\n"
        f"市场新闻: {chr(10).join(market)[:3000]}"
    )
    return ai._chat(prompt, max_tokens=600)


def _save(day, signal_date, rank, symbol, sector, score, close, features, res) -> None:
    j = res["judgment"] or {}
    db.execute(
        "INSERT INTO watchlist (trade_date, signal_date, rank, symbol, sector, score, signal_close, "
        "features_json, headlines_json, judgment_json, event_type, materiality, sentiment, veto, "
        "veto_reason, llm_model, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT(trade_date, symbol) DO UPDATE SET rank=excluded.rank, score=excluded.score, "
        "signal_date=excluded.signal_date, signal_close=excluded.signal_close, "
        "features_json=excluded.features_json, headlines_json=excluded.headlines_json, "
        "judgment_json=excluded.judgment_json, event_type=excluded.event_type, "
        "materiality=excluded.materiality, sentiment=excluded.sentiment, veto=excluded.veto, "
        "veto_reason=excluded.veto_reason, llm_model=excluded.llm_model",
        (day, signal_date, rank, symbol, sector, score, close,
         json.dumps(features, ensure_ascii=False),
         json.dumps(res["headlines"], ensure_ascii=False),
         json.dumps(res["judgment"], ensure_ascii=False) if res["judgment"] else None,
         j.get("event_type"), j.get("materiality"), j.get("sentiment"),
         1 if res["veto"] else 0, res["veto_reason"],
         (config.LLM_MODEL + ("+think" if j.get("_thinking") else "")) if res["judgment"] else None,
         time.time()),
    )


def _catalyst_channel(day, signal_date, stats, lv, funds) -> list[dict]:
    """潜力通道: 基本面没过 (数据缺失的不算) 的高波动票里, 按 ATR% 取前 CATALYST_SCAN_N 只做新闻研判,
    有已确定的正面硬催化的收录, 最多 CATALYST_MAX 只。不下单, 与主名单分开记分。"""
    rejected = stats.get("fund_reject_reasons") or {}
    cands = [s for s in rejected if s in lv and funds.get(s) and not funds[s].get("error")]
    cands.sort(key=lambda s: lv[s].get("atr_pct") or 0, reverse=True)
    hits = []
    for sym in cands[: int(config.CATALYST_SCAN_N)]:
        fd = funds[sym]
        feat = {**lv[sym], "fundamentals": fd, "channel": "catalyst", "fund_fail": rejected[sym]}
        res = judge_symbol(sym, feat)
        ok, why = is_catalyst(res["judgment"])
        if ok:
            hits.append((sym, feat, res, why))
    hits.sort(key=lambda h: (int((h[2]["judgment"] or {}).get("materiality") or 0),
                             h[1].get("atr_pct") or 0), reverse=True)
    out = []
    for k, (sym, feat, res, why) in enumerate(hits[: int(config.CATALYST_MAX)], 1):
        sec = feat["fundamentals"].get("sector") or "Unknown"
        _save(day, signal_date, 100 + k, sym, sec, None, feat["close"], feat, res)
        out.append({"rank": k, "symbol": sym, "sector": sec, "close": feat["close"], "features": feat,
                    "judgment": res["judgment"], "catalyst": why, "fund_fail": feat["fund_fail"],
                    "headlines": [h["title"] for h in res["headlines"][:3]]})
    return out


def run_watchlist(day: str | None = None, all_bars: dict[str, pd.DataFrame] | None = None,
                  judge: bool | None = None) -> dict:
    """生成当日观察名单并落库 (幂等: 同日同标的覆盖更新)。"""
    global _judge_deadline
    day = day or bars.today_str()
    judge = config.NEWS_JUDGE_ENABLED if judge is None else judge
    _judge_deadline = time.time() + config.LLM_JUDGE_BUDGET_S
    if all_bars is None:
        cutoff = (pd.Timestamp.now() - pd.Timedelta(days=400)).strftime("%Y-%m-%d")
        all_bars = bars.read_all(start=cutoff)
    spy = all_bars.get("SPY")
    signal_date = str(spy.index[-1])[:10] if spy is not None and len(spy) else None
    from ..data import fundamentals as fund_mod

    bl = universe.blacklist()
    exclude = set(universe.THEME_ETFS) | bl | {"QQQ"}
    # 第 1-2 关 (能交易 + 波动大) 先在本地算, 只对过关的取基本面 (7 天缓存, 首次较慢)
    lv = momentum.liquid_volatile(all_bars, exclude)
    funds = fund_mod.fetch_many(sorted(lv), max_seconds=config.FUND_FETCH_BUDGET_S)
    n_err = sum(1 for f in funds.values() if not f or f.get("error"))
    if lv and n_err / len(lv) > 0.5:
        # 基本面大面积缺失 (限流/断网) → 不用空名单覆盖上一份, 保留旧的并标注
        prev = db.get_kv("watchlist_latest") or {"items": []}
        prev["stale_note"] = (f"{day} 基本面数据缺失 {n_err}/{len(lv)} (多半是 Yahoo 限流), "
                              "保留上一份名单; 缓存会在后续运行中逐步补齐")
        db.set_kv("watchlist_latest", prev)
        log.warning("watchlist %s: fundamentals missing %d/%d, kept previous list", day, n_err, len(lv))
        return prev
    # 只做中大盘: 市值 < POOL_MIN_MARKET_CAP 或查不到的, 主名单和潜力通道都排除
    small = fund_mod.below_min_cap(lv, funds, config.POOL_MIN_MARKET_CAP)
    if small:
        log.info("watchlist %s: market cap < %.1fB excluded: %s", day, config.POOL_MIN_MARKET_CAP / 1e9,
                 ", ".join(f"{s}({'?' if c is None else f'{c / 1e9:.1f}B'})" for s, c in sorted(small.items())))
    items, stats = momentum.build_watchlist(all_bars, universe.sectors(), fundamentals=funds,
                                            exclude=exclude | set(small))
    etf_rank = momentum.theme_strength(all_bars, universe.THEME_ETFS)

    out = []
    for rank, it in enumerate(items, 1):
        res = judge_symbol(it.symbol, it.features) if judge else \
            {"headlines": [], "judgment": None, "veto": False, "veto_reason": None}
        j = res["judgment"] or {}
        _save(day, signal_date, rank, it.symbol, it.sector, it.score, it.close, it.features, res)
        out.append({"rank": rank, "symbol": it.symbol, "sector": it.sector, "score": it.score,
                    "close": it.close, "features": it.features,
                    "judgment": res["judgment"], "veto": res["veto"],
                    "veto_reason": res["veto_reason"],
                    "headlines": [h["title"] for h in res["headlines"][:3]]})

    catalyst = (_catalyst_channel(day, signal_date, stats, lv, funds)
                if judge and config.ai_enabled() else [])
    radar = theme_radar(out + catalyst, etf_rank) if judge and config.ai_enabled() and out else None
    report = {"day": day, "signal_date": signal_date, "pool_size": stats.get("pool_size"),
              "fund_passed": stats.get("fund_passed"), "universe_size": len(all_bars),
              "cap_excluded": sorted(small), "min_market_cap": config.POOL_MIN_MARKET_CAP,
              "etf_rank": etf_rank, "radar": radar, "items": out, "catalyst_items": catalyst,
              "catalyst_scanned": min(len(stats.get("fund_reject_reasons") or {}), int(config.CATALYST_SCAN_N)),
              "ts": time.time()}
    db.set_kv("watchlist_latest", report)
    if radar:
        db.execute("INSERT INTO journal_entries (day, kind, text, created_at) "
                   "VALUES (?, 'ai_theme_radar', ?, ?)", (day, radar, time.time()))
    log.info("watchlist %s: pool=%s items=%d vetoed=%d", day, stats.get("pool_size"),
             len(out), sum(1 for o in out if o["veto"]))
    return report


def evaluate_pending(max_age_days: int = 30) -> int:
    """回填观察名单前向收益: 次日开盘入 → 第 1/3/5 个交易日收盘 (含 SPY 同期对照)。"""
    rows = db.query("SELECT id, symbol, signal_date FROM watchlist WHERE ret_5d IS NULL "
                    "AND signal_date IS NOT NULL")
    if not rows:
        return 0
    spy = bars.read_df("SPY")
    n_done = 0
    for r in rows:
        df = bars.read_df(r["symbol"], start=r["signal_date"])
        if len(df) < 2:
            continue
        fwd = df.iloc[1:]  # signal_date 之后
        entry = float(fwd["open"].iloc[0])
        if entry <= 0:
            continue

        def _r(k: int) -> float | None:
            return round(float(fwd["close"].iloc[k - 1]) / entry - 1, 4) if len(fwd) >= k else None

        r1, r3, r5 = _r(1), _r(3), _r(5)
        spy5 = None
        sf = spy[spy.index > pd.Timestamp(r["signal_date"])] if len(spy) else spy
        if len(sf) >= 5 and float(sf["open"].iloc[0]) > 0:
            spy5 = round(float(sf["close"].iloc[4]) / float(sf["open"].iloc[0]) - 1, 4)
        db.execute("UPDATE watchlist SET ret_1d=?, ret_3d=?, ret_5d=?, spy_ret_5d=?, evaluated_at=? "
                   "WHERE id=?", (r1, r3, r5, spy5, time.time() if r5 is not None else None, r["id"]))
        n_done += 1 if r5 is not None else 0
    return n_done


def scorecard() -> dict:
    """按事件类型 / 否决与否 统计前向 5 日超额收益 —— 「AI 研判到底有没有用」的唯一依据。"""
    rows = db.query("SELECT event_type, veto, ret_5d, spy_ret_5d, judgment_json, llm_model FROM watchlist "
                    "WHERE ret_5d IS NOT NULL")
    def agg(group):
        ex = [g["ret_5d"] - (g["spy_ret_5d"] or 0) for g in group]
        if not ex:
            return None
        return {"n": len(ex), "avg_excess_5d_pct": round(sum(ex) / len(ex) * 100, 2),
                "hit_rate_pct": round(sum(1 for e in ex if e > 0) / len(ex) * 100, 1)}
    by_event: dict[str, list] = {}
    by_cause: dict[str, list] = {}
    for r in rows:
        by_event.setdefault(r["event_type"] or "unjudged", []).append(r)
        # 下跌主因: 只统计升级后 (思考模式 + 完整输入) 的判断, 旧口径不混入
        if (r["llm_model"] or "").endswith("+think") and r["judgment_json"]:
            try:
                c = json.loads(r["judgment_json"]).get("drop_cause")
            except json.JSONDecodeError:
                c = None
            if c:
                by_cause.setdefault(c, []).append(r)
    return {
        "total_evaluated": len(rows),
        "vetoed": agg([r for r in rows if r["veto"]]),
        "passed": agg([r for r in rows if not r["veto"]]),
        "by_event_type": {k: agg(v) for k, v in sorted(by_event.items())},
        "by_drop_cause": {k: agg(v) for k, v in sorted(by_cause.items())},
        "note": "样本 < 50 时任何差异都不可信; 至少攒 1-2 个月再下结论。",
    }
