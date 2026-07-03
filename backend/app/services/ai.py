"""可选 AI 顾问 (OpenRouter/DeepSeek) —— 仅盘前简报与复盘, 永不门控订单。

未配置 OPENROUTER_API_KEY 时全部降级为 no-op。
"""

from __future__ import annotations

import json
import logging
import time

import requests

from .. import config
from ..core import db
from ..data import bars

log = logging.getLogger("swing2.ai")

_URL = "https://openrouter.ai/api/v1/chat/completions"


def _chat(prompt: str, max_tokens: int = 900) -> str | None:
    if not config.OPENROUTER_API_KEY:
        return None
    try:
        resp = requests.post(
            _URL,
            headers={"Authorization": f"Bearer {config.OPENROUTER_API_KEY}"},
            json={
                "model": config.OPENROUTER_MODEL,
                "max_tokens": max_tokens,
                "messages": [{"role": "user", "content": prompt}],
            },
            timeout=60,
        )
        resp.raise_for_status()
        return resp.json()["choices"][0]["message"]["content"]
    except Exception as exc:  # noqa: BLE001 — AI 失败绝不影响交易
        log.error("openrouter failed: %s", exc)
        return None


def _tavily_news(query: str, days: int = 2, max_results: int = 5) -> list[str]:
    """Tavily 新闻检索 → 摘要片段列表。无密钥/失败返回空 (哨兵降级为纯价格描述)。"""
    if not config.TAVILY_API_KEY:
        return []
    try:
        resp = requests.post(
            "https://api.tavily.com/search",
            json={"api_key": config.TAVILY_API_KEY, "query": query, "topic": "news",
                  "days": days, "max_results": max_results, "search_depth": "basic"},
            timeout=20,
        )
        resp.raise_for_status()
        return [f"[{r.get('title', '')}] {r.get('content', '')[:300]}"
                for r in resp.json().get("results", [])]
    except Exception as exc:  # noqa: BLE001
        log.error("tavily search failed: %s", exc)
        return []


def explain_move(symbol: str, move_pct: float, last_price: float,
                 stop: float | None) -> str | None:
    """异动哨兵: 持仓大幅波动 → 搜新闻 → 一句人话解释。杀死恐慌, 不改变任何交易行为。"""
    snippets = _tavily_news(f"{symbol} stock news today why moving", days=2)
    news_block = "\n".join(snippets) if snippets else "（未检索到相关新闻）"
    prompt = (
        f"持仓 {symbol} 今日变动 {move_pct:+.1f}%（现价 {last_price:.2f}"
        + (f", 止损价 {stop:.2f} 在券商挂单保护中" if stop else "") + "）。\n"
        f"以下是刚检索到的新闻片段:\n{news_block}\n\n"
        "你是波段交易助手。用简体中文一到两句话回答『为什么动』: 指出最可能的原因, "
        "并客观说明是实质性利空/利多还是市场噪音。禁止预测后市, 禁止建议买卖操作, "
        "结尾提醒一句止损单在岗即可。"
    )
    text = _chat(prompt, max_tokens=300)
    if text:
        db.execute(
            "INSERT INTO journal_entries (day, symbol, kind, text, created_at) "
            "VALUES (?, ?, 'ai_sentinel', ?, ?)",
            (bars.today_str(), symbol.upper(), text, time.time()),
        )
    return text


def event_radar(symbols: list[str]) -> str | None:
    """事件雷达: 持仓标的未来数日的已知二元事件 (FDA/诉讼/解禁/增发...)。检索汇总, 非预测。"""
    if not symbols:
        return None
    all_snips: list[str] = []
    for sym in symbols[:8]:
        snips = _tavily_news(f"{sym} stock upcoming catalyst event FDA lawsuit offering",
                             days=7, max_results=3)
        if snips:
            all_snips.append(f"--- {sym} ---\n" + "\n".join(snips))
    if not all_snips:
        return None
    prompt = (
        f"以下是持仓标的的近期新闻检索结果:\n{chr(10).join(all_snips)[:6000]}\n\n"
        "你是波段交易的事件雷达。用简体中文列出未来 3 个交易日内每个标的**已知的二元事件**"
        "(FDA 审批/诉讼判决/锁定期解禁/增发/重大发布会等), 每条一行『标的: 事件 (日期)』。"
        "没有已知事件的标的不要列。全都没有就回答『未来三日持仓无已知二元事件』。"
        "只汇总检索到的事实, 禁止推测和预测。"
    )
    text = _chat(prompt, max_tokens=500)
    if text:
        db.execute(
            "INSERT INTO journal_entries (day, kind, text, created_at) "
            "VALUES (?, 'ai_radar', ?, ?)",
            (bars.today_str(), text, time.time()),
        )
    return text


def morning_brief(regime_snap: dict, candidates: list[dict]) -> str | None:
    """盘前简报: 市场状态 + 今日候选的一段中文点评 (顾问性质)。"""
    prompt = (
        "你是波段交易助手。用简体中文写一段 200 字以内的盘前简报, 客观陈述, 不要煽情, "
        "不要给出任何收益保证。\n"
        f"市场状态: {json.dumps(regime_snap, ensure_ascii=False, default=str)}\n"
        f"今日候选: {json.dumps(candidates, ensure_ascii=False, default=str)[:2000]}"
    )
    text = _chat(prompt)
    if text:
        db.execute(
            "INSERT INTO journal_entries (day, kind, text, created_at) VALUES (?, 'ai_brief', ?, ?)",
            (bars.today_str(), text, time.time()),
        )
    return text


def post_mortem(closed_positions: list[dict]) -> str | None:
    """收盘复盘: 对当日平仓做一段客观归因 (顾问性质)。"""
    if not closed_positions:
        return None
    prompt = (
        "你是波段交易复盘助手。用简体中文对以下当日平仓交易写 150 字以内的客观复盘, "
        "聚焦执行纪律与退出原因分布, 不要预测行情。\n"
        f"{json.dumps(closed_positions, ensure_ascii=False, default=str)[:2500]}"
    )
    text = _chat(prompt)
    if text:
        db.execute(
            "INSERT INTO journal_entries (day, kind, text, created_at) VALUES (?, 'ai_postmortem', ?, ?)",
            (bars.today_str(), text, time.time()),
        )
    return text
