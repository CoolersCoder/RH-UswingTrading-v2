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
