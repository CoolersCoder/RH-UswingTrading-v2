"""AI 顾问 —— 本地 LLM (OpenAI 兼容) 优先, OpenRouter 兜底。永不门控订单。

未配置任何 LLM 时全部降级为 no-op。新闻检索走 data/news.py (DuckDuckGo 主源)。
"""

from __future__ import annotations

import json
import logging
import re
import time

import requests

from .. import config
from ..core import db
from ..data import bars, news

log = logging.getLogger("swing2.ai")

_OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"


def _endpoint() -> tuple[str, dict, str, dict] | None:
    """(url, headers, model, extra_body)。本地优先。"""
    if config.LLM_BASE_URL:
        headers = {"Authorization": f"Bearer {config.LLM_API_KEY}"} if config.LLM_API_KEY else {}
        extra = ({"chat_template_kwargs": {"enable_thinking": False}}
                 if config.LLM_DISABLE_THINKING else {})
        return f"{config.LLM_BASE_URL}/chat/completions", headers, config.LLM_MODEL, extra
    if config.OPENROUTER_API_KEY:
        return (_OPENROUTER_URL, {"Authorization": f"Bearer {config.OPENROUTER_API_KEY}"},
                config.OPENROUTER_MODEL, {})
    return None


def strip_reasoning(text: str) -> str:
    """只留最终口径: 去掉 <think>…</think>; 模板只吐了闭合标签时取其后的部分。"""
    text = re.sub(r"<think>.*?</think>", "", text or "", flags=re.S)
    if "</think>" in text:
        text = text.rsplit("</think>", 1)[1]
    return text.strip()


def _chat(prompt: str, max_tokens: int = 900, system: str | None = None,
          temperature: float = 0.3, thinking: bool = False) -> str | None:
    """thinking=True: 开思考 (effort 按配置), 推理内容 (reasoning_content / <think>) 一律丢弃,
    只返回最终回答; 预算耗尽没写出最终回答时返回 None (由调用方降级)。"""
    ep = _endpoint()
    if ep is None:
        return None
    url, headers, model, extra = ep
    timeout = config.LLM_TIMEOUT
    if thinking and config.LLM_BASE_URL:
        extra = {"chat_template_kwargs": {"enable_thinking": True},
                 "reasoning_effort": config.LLM_REASONING_EFFORT}
        temperature = max(temperature, 0.6)  # Qwen 思考模式官方建议 0.6, 过低易复读循环
        timeout = config.LLM_THINK_TIMEOUT
    messages = ([{"role": "system", "content": system}] if system else []) + \
        [{"role": "user", "content": prompt}]
    try:
        resp = requests.post(
            url, headers=headers,
            json={"model": model, "max_tokens": max_tokens, "temperature": temperature,
                  "messages": messages, **extra},
            timeout=timeout,
        )
        resp.raise_for_status()
        choice = resp.json()["choices"][0]
        # 只取 content; reasoning_content (思考过程) 从不使用
        text = strip_reasoning(choice["message"].get("content") or "")
        if not text and choice.get("finish_reason") == "length":
            log.warning("llm: token 预算在思考阶段耗尽, 无最终回答 (max_tokens=%s)", max_tokens)
        return text or None
    except Exception as exc:  # noqa: BLE001 — AI 失败绝不影响交易
        log.error("llm chat failed (%s): %s", url, exc)
        return None


def chat_json(prompt: str, system: str | None = None, max_tokens: int = 700,
              thinking: bool = False) -> dict | None:
    """thinking=True 先用思考模式; 失败/无最终口径/JSON 解析不了 → 退回不思考再试一次。"""
    if thinking:
        j = _chat_json_once(prompt, system, max(max_tokens, config.LLM_JUDGE_MAX_TOKENS), True)
        if j is not None:
            j["_thinking"] = True
            return j
        log.warning("llm: 思考模式未得到有效 JSON, 退回不思考")
    return _chat_json_once(prompt, system, max_tokens, False)


def _chat_json_once(prompt: str, system: str | None, max_tokens: int, thinking: bool) -> dict | None:
    """要求模型只输出一个 JSON 对象; 容忍 ```json 围栏和前后废话。解析失败返回 None。"""
    prompt = prompt + "\n(JSON 字符串值内部不要出现英文双引号, 需要引用时用「」。)"
    text = _chat(prompt, max_tokens=max_tokens, system=system, temperature=0.1, thinking=thinking)
    if not text:
        return None
    m = re.search(r"\{.*\}", text, flags=re.S)
    if not m:
        log.warning("llm json: no object in %r", text[:200])
        return None
    raw = m.group(0)
    for candidate in (raw, _repair_inner_quotes(raw)):
        try:
            return json.loads(candidate)
        except json.JSONDecodeError:
            continue
    log.warning("llm json: parse failed %r", text[:200])
    return None


_KV_LINE = re.compile(r'^(\s*"[^"]+"\s*:\s*")(.*)("\s*,?\s*)$')


def _repair_inner_quotes(raw: str) -> str:
    """本地模型常在中文字符串值里夹英文双引号 (如 "利好兑现"), 逐行把值内部的 " 转义。
    只处理「一行一个 "key": "value"」的常见排版; 其余行原样保留。"""
    out = []
    for line in raw.splitlines():
        mm = _KV_LINE.match(line)
        if mm:
            inner = mm.group(2).replace('\\"', '"').replace('"', '\\"')
            line = mm.group(1) + inner + mm.group(3)
        out.append(line)
    return "\n".join(out)


def _tavily_news(query: str, days: int = 2, max_results: int = 5, symbol: str | None = None) -> list[str]:
    """兼容旧调用名: 现走 data/news.py (给 symbol 时 Finnhub 主 + 关键词链补)。"""
    return news.as_snippets(news.search(query, days=days, max_results=max_results, symbol=symbol))


def explain_move(symbol: str, move_pct: float, last_price: float,
                 stop: float | None) -> str | None:
    """异动哨兵: 持仓大幅波动 → 搜新闻 → 一句人话解释。杀死恐慌, 不改变任何交易行为。"""
    snippets = _tavily_news(f"{symbol} stock news today why moving", days=2, symbol=symbol)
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
                             days=7, max_results=3, symbol=sym)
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
