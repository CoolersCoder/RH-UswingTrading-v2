"""新闻检索 —— DuckDuckGo 主源 (免密钥), Tavily 兜底, 全部失败返回空。

DuckDuckGo 走 `ddgs` 库 (非官方抓取接口): 会被限流, 所以
  - 进程内节流: 两次请求间隔 ≥ _MIN_INTERVAL 秒
  - kv 缓存: 同一 query+时间窗 _CACHE_TTL 秒内直接复用
  - 任何异常 → 退 Tavily (有密钥时) → 退空列表。新闻失败绝不影响交易。
"""

from __future__ import annotations

import hashlib
import logging
import re as _re
import threading
import time

import requests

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


# ---- 研判输入清洗 (2026-12-06) ----
# 律所招揽集体诉讼原告的广告: 任何大跌后都会刷屏, 不是事件本身
_LAWFIRM = _re.compile(
    r"class action|shareholder alert|investor alert|investors? (who|that) (lost|bought|purchased)|"
    r"lead plaintiff|securities fraud (lawsuit|investigation)|law firm|lawsuit filed|deadline alert|"
    r"rosen law|pomerantz|hagens berman|bragar|levi\s*&\s*korsinsky|faruqi|glancy|bronstein|"
    r"robbins geller|kessler topaz|schall law|gross law|portnoy|howard g\. smith|kirby mcinerney",
    _re.I)
# 观点/凑数类: 保留但标注, 让模型降权
_OPINION = _re.compile(
    r"should you buy|is it time to|stocks? to buy|buy (now|the dip)|top \d+|better buy|"
    r"millionaire|could soar|prediction|is attracting investor attention|here is what you|"
    r"what you need to know|why .* stock (is|just|jumped|dropped|soared|fell)", _re.I)


def clean_rows(rows: list[dict]) -> tuple[list[dict], int]:
    """去掉律所广告, 给观点类加 opinion 标记。返回 (保留的行, 去掉的条数)。"""
    kept, dropped = [], 0
    for r in rows:
        text = f"{r.get('title', '')} {r.get('body', '')}"
        if _LAWFIRM.search(text):
            dropped += 1
            continue
        kept.append({**r, "opinion": bool(_OPINION.search(r.get("title", "")))})
    return kept, dropped


_BROWSER_UA = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) AppleWebKit/537.36 "
                             "(KHTML, like Gecko) Chrome/130 Safari/537.36"}
_BOILER = _re.compile(r"not a broker-dealer|links to coinbase|pays us for|sign up|newsletter|"
                      r"motley fool has (positions|a disclosure)|cookie|advertis", _re.I)


def article_text(url: str, max_chars: int = 1500) -> str:
    """抓正文 (段落拼接, 去掉广告/免责声明行), 缓存 3 天。失败返回空串。"""
    if not url:
        return ""
    key = "art-" + hashlib.sha1(url.encode()).hexdigest()[:16]
    c = db.get_kv(key)
    if c is not None:
        return c.get("text", "")
    text = ""
    try:
        from bs4 import BeautifulSoup

        r = requests.get(url, headers=_BROWSER_UA, timeout=12)
        if r.ok:
            s = BeautifulSoup(r.text, "lxml")
            ps = [p.get_text(" ", strip=True) for p in s.select("article p, .caas-body p, div.body p")]
            if not ps:
                ps = [p.get_text(" ", strip=True) for p in s.find_all("p")]
            ps = [p for p in ps if len(p) > 40 and not _BOILER.search(p)]
            text = " ".join(ps)[:max_chars]
    except Exception as exc:  # noqa: BLE001
        log.info("article fetch failed %s: %s", url[:80], exc)
    db.set_kv(key, {"text": text, "ts": time.time()})
    return text
