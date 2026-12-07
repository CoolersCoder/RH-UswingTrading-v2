"""新闻检索 —— 按代码: Finnhub company-news 主源 + 关键词链补充; 关键词链: Tavily / DuckDuckGo (NEWS_PROVIDER 定顺序)。全部失败返回空。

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
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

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


_QUOTE_PAGE = _re.compile(
    r"tavily\.com/knowledge|/quote/|/investing/stock/|/symbol/|/stock/[A-Z.]+-US|/finance/quote/"
    r"|/stocks/[A-Z]+/[A-Z.]+/?$|/stocks/[A-Z]+/[A-Z.]+/news/?$", _re.I)


def _tavily(query: str, days: int, max_results: int) -> list[dict]:
    if not config.TAVILY_API_KEY:
        return []
    import requests

    # "X NVDA stock" 这类查询在 Tavily 只返回行情报价页; 改写成 "X NVDA shares news" 才出真正的新闻稿
    q = _re.sub(r"\bstock\b", "shares", query, flags=_re.I)
    if "news" not in q.lower():
        q += " news"
    resp = requests.post(
        "https://api.tavily.com/search",
        json={"api_key": config.TAVILY_API_KEY, "query": q, "topic": "news",
              "days": days, "max_results": max_results + 4, "search_depth": "basic"},
        timeout=20,
    )
    resp.raise_for_status()
    rows = [{"title": r.get("title", ""), "body": (r.get("content") or "")[:400],
             "source": "", "date": r.get("published_date", ""), "url": r.get("url", "")}
            for r in resp.json().get("results", [])]
    # 去掉报价页 / Tavily 公司百科 (无信息量, 还会混进同名无关实体)
    return [r for r in rows if not _QUOTE_PAGE.search(r["url"])
            and r["title"].strip().lower() not in ("access denied", "just a moment...", "")][:max_results]


_FINNHUB_MIN_INTERVAL = 1.1  # 免费档 60 次/分钟
_fh_lock = threading.Lock()
_fh_last = 0.0


def _iso(v) -> str:
    """各源日期统一成 'YYYY-MM-DDTHH:MM' (UTC), 以便跨源排序; 解析不了返回原串。"""
    if v in (None, ""):
        return ""
    try:
        if isinstance(v, (int, float)):
            dt = datetime.fromtimestamp(v, tz=timezone.utc)
        else:
            s = str(v).strip()
            try:
                dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
            except ValueError:
                dt = parsedate_to_datetime(s)  # RFC 2822: "Sat, 05 Dec 2026 12:00:00 GMT"
        if dt.tzinfo is not None:
            dt = dt.astimezone(timezone.utc)
        return dt.strftime("%Y-%m-%dT%H:%M")
    except (ValueError, TypeError, OverflowError):
        return str(v)


_SUFFIX = _re.compile(r"[,\s]+(corporation|corp\.?|incorporated|inc\.?|holdings?|group|company|co\.?|"
                     r"ltd\.?|limited|plc|n\.v\.|s\.a\.|ag|se|class [a-c])\b.*$", _re.I)


def _mentions(text: str, symbol: str, name: str | None) -> bool:
    """Finnhub company-news 会混进大盘稿/别家公司的稿子, 只留真正提到本公司的。
    1-2 字母代码 (U/AG/HL/BE) 光匹配单词会误中, 必须是 (BE) / NYSE: BE / $BE 这类写法或公司名。"""
    sym = _re.escape(symbol.upper())
    name = _SUFFIX.sub("", name or "").strip(" ,.") or None
    if name and len(name) >= 3 and _re.search(rf"\b{_re.escape(name)}\b", text, _re.I):
        return True
    if len(symbol) <= 2:
        return bool(_re.search(rf"\({sym}\)|:\s*{sym}\b|\${sym}\b", text))
    return bool(_re.search(rf"\b{sym}\b", text))


def _finnhub(symbol: str, days: int, max_results: int, name: str | None = None) -> list[dict]:
    """按代码精准取公司新闻 (Finnhub /company-news)。"""
    global _fh_last
    if not config.FINNHUB_API_KEY:
        return []
    with _fh_lock:
        wait = _FINNHUB_MIN_INTERVAL - (time.time() - _fh_last)
        if wait > 0:
            time.sleep(wait)
        _fh_last = time.time()
    today = datetime.now(timezone.utc).date()
    resp = requests.get(
        "https://finnhub.io/api/v1/company-news",
        params={"symbol": symbol.upper(), "from": str(today - timedelta(days=max(days, 1))),
                "to": str(today), "token": config.FINNHUB_API_KEY},
        timeout=20,
    )
    resp.raise_for_status()
    rows = []
    for r in resp.json() or []:
        title, body = r.get("headline") or "", r.get("summary") or ""
        if not _mentions(f"{title} {body}", symbol, name):
            continue
        rows.append({"title": title, "body": body[:400], "source": r.get("source", ""),
                     "date": _iso(r.get("datetime")), "url": r.get("url", "")})
    rows.sort(key=lambda r: r["date"], reverse=True)
    return rows[:max_results]


def _dedupe(rows: list[dict]) -> list[dict]:
    seen, out = set(), []
    for r in rows:
        k1 = (r.get("url") or "").split("?")[0].rstrip("/").lower()
        k2 = _re.sub(r"\W+", " ", (r.get("title") or "").lower()).strip()[:80]
        if (k1 and k1 in seen) or (k2 and k2 in seen):
            continue
        seen.update(k for k in (k1, k2) if k)
        out.append(r)
    return out


def search(query: str, days: int = 2, max_results: int = 6,
           symbol: str | None = None, name: str | None = None) -> list[dict]:
    """新闻检索 → [{title, body, source, date, url}], 按日期新→旧。失败返回 []。

    给了 symbol: Finnhub 按代码精准取 (主), 不足 max_results 时用关键词链补齐 (辅), 合并去重。
    关键词链顺序由 NEWS_PROVIDER 决定 (tavily → ddg 或 ddg → tavily), 链内第一个有结果的为准。"""
    provider = config.NEWS_PROVIDER.lower()
    if provider == "off":
        return []
    key = "news-" + hashlib.sha1(f"{query}|{days}|{max_results}|{symbol}|{name}".encode()).hexdigest()[:16]
    cached = db.get_kv(key)
    if cached and time.time() - cached.get("ts", 0) < _CACHE_TTL:
        return cached["rows"]
    rows: list[dict] = []
    if symbol:
        try:
            rows = _finnhub(symbol, days, max_results, name)
        except Exception as exc:  # noqa: BLE001 — 新闻失败绝不影响交易
            log.warning("news _finnhub failed for %s: %s", symbol, exc)
    if len(rows) < max_results:
        chain = [_ddg, _tavily] if provider == "duckduckgo" else [_tavily, _ddg]
        for fn in chain:
            try:
                extra = fn(query, days, max_results)
            except Exception as exc:  # noqa: BLE001 — 新闻失败绝不影响交易
                log.warning("news %s failed for %r: %s", fn.__name__, query, exc)
                extra = []
            if extra:
                rows = _dedupe(rows + [{**r, "date": _iso(r.get("date"))} for r in extra])
                break
    rows = rows[:max_results * 2]  # 主辅合并后最多 2 倍, 防止提示词过长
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
