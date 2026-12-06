"""新闻检索 —— DuckDuckGo 主源 (免密钥), Tavily 兜底, 全部失败返回空。

DuckDuckGo 走 `ddgs` 库 (非官方抓取接口): 会被限流, 所以
  - 进程内节流: 两次请求间隔 ≥ _MIN_INTERVAL 秒
  - kv 缓存: 同一 query+时间窗 _CACHE_TTL 秒内直接复用
  - 任何异常 → 退 Tavily (有密钥时) → 退空列表。新闻失败绝不影响交易。
"""

from __future__ import annotations

import hashlib
import logging
import threading
import time

from .. import config
from ..core import db

log = logging.getLogger("swing2.news")

_MIN_INTERVAL = 1.5
_CACHE_TTL = 3 * 3600
_lock = threading.Lock()
_last_call = 0.0


def _timelimit(days: int) -> str:
    return "d" if days <= 1 else "w" if days <= 7 else "m"


def _throttle() -> None:
    global _last_call
    with _lock:
        wait = _MIN_INTERVAL - (time.time() - _last_call)
        if wait > 0:
            time.sleep(wait)
        _last_call = time.time()


def _ddg(query: str, days: int, max_results: int) -> list[dict]:
    from ddgs import DDGS

    _throttle()
    rows = DDGS().news(query, timelimit=_timelimit(days), max_results=max_results) or []
    return [{"title": r.get("title", ""), "body": (r.get("body") or "")[:400],
             "source": r.get("source", ""), "date": r.get("date", ""), "url": r.get("url", "")}
            for r in rows]


def _tavily(query: str, days: int, max_results: int) -> list[dict]:
    if not config.TAVILY_API_KEY:
        return []
    import requests

    resp = requests.post(
        "https://api.tavily.com/search",
        json={"api_key": config.TAVILY_API_KEY, "query": query, "topic": "news",
              "days": days, "max_results": max_results, "search_depth": "basic"},
        timeout=20,
    )
    resp.raise_for_status()
    return [{"title": r.get("title", ""), "body": (r.get("content") or "")[:400],
             "source": "", "date": r.get("published_date", ""), "url": r.get("url", "")}
            for r in resp.json().get("results", [])]


def search(query: str, days: int = 2, max_results: int = 6) -> list[dict]:
    """新闻检索 → [{title, body, source, date, url}], 按日期新→旧。失败返回 []。"""
    provider = config.NEWS_PROVIDER.lower()
    if provider == "off":
        return []
    key = "news-" + hashlib.sha1(f"{query}|{days}|{max_results}".encode()).hexdigest()[:16]
    cached = db.get_kv(key)
    if cached and time.time() - cached.get("ts", 0) < _CACHE_TTL:
        return cached["rows"]
    chain = [_ddg, _tavily] if provider == "duckduckgo" else [_tavily, _ddg]
    rows: list[dict] = []
    for fn in chain:
        try:
            rows = fn(query, days, max_results)
        except Exception as exc:  # noqa: BLE001 — 新闻失败绝不影响交易
            log.warning("news %s failed for %r: %s", fn.__name__, query, exc)
            rows = []
        if rows:
            break
    rows.sort(key=lambda r: r.get("date") or "", reverse=True)
    if rows:
        db.set_kv(key, {"rows": rows, "ts": time.time()})
    return rows


def as_snippets(rows: list[dict], body_chars: int = 300) -> list[str]:
    """给 LLM 的紧凑片段: [日期][来源] 标题 — 摘要。"""
    return [f"[{(r.get('date') or '')[:16]}][{r.get('source', '')}] {r.get('title', '')} — "
            f"{(r.get('body') or '')[:body_chars]}" for r in rows]
