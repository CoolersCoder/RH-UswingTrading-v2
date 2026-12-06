"""市场情绪 —— CNN 恐惧贪婪指数 (总分 + 7 分项) + 本地 VIX 期限结构。

数据源: CNN 网页背后的 JSON (production.dataviz.cnn.io), 非官方、免 key, 需浏览器请求头,
否则返回 418。接口只给约 1 年历史 → 每天落 sentiment_daily 表自己攒长历史。

定位: **只展示/参考, 不进交易规则** —— 历史太短无法回测, 与新闻研判同理。
失败策略: 拉不到返回库里最近一条 (标注 stale), 绝不影响任何作业。
"""

from __future__ import annotations

import json
import logging
import time
from datetime import datetime, timezone

from ..core import db

log = logging.getLogger("swing2.sentiment")

_URL = "https://production.dataviz.cnn.io/index/fearandgreed/graphdata"
_HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"),
    "Accept": "application/json, text/plain, */*",
    "Referer": "https://www.cnn.com/",
    "Origin": "https://www.cnn.com",
}
_CACHE_KV = "sentiment_cnn_latest"
_CACHE_TTL = 1800

# 分项: CNN key → (中文名, 一句解释)
COMPONENTS = {
    "market_momentum_sp500": ("市场动能", "标普 500 相对 125 日均线"),
    "stock_price_strength": ("股价强度", "纽交所 52 周新高 vs 新低家数"),
    "stock_price_breadth": ("市场宽度", "上涨量 vs 下跌量 (McClellan)"),
    "put_call_options": ("期权多空比", "认沽/认购比率, 高=恐惧"),
    "market_volatility_vix": ("波动率", "VIX 相对 50 日均值"),
    "junk_bond_demand": ("垃圾债需求", "高收益债与投资级利差"),
    "safe_haven_demand": ("避险需求", "股票 vs 国债近 20 日收益差"),
}


def label_zh(score: float | None) -> str:
    if score is None:
        return "未知"
    return ("极度恐惧" if score < 25 else "恐惧" if score < 45 else "中性" if score <= 55
            else "贪婪" if score <= 75 else "极度贪婪")


def _day(ms: float) -> str:
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).strftime("%Y-%m-%d")


def fetch_cnn(start: str | None = None) -> dict:
    import requests

    url = f"{_URL}/{start}" if start else _URL
    r = requests.get(url, headers=_HEADERS, timeout=20)
    r.raise_for_status()
    return r.json()


def refresh() -> dict:
    """拉 CNN → 解析 → upsert 近一年日序列到 sentiment_daily。返回最新快照。"""
    body = fetch_cnn()
    fg = body.get("fear_and_greed") or {}
    comps = {}
    for key, (name, desc) in COMPONENTS.items():
        c = body.get(key) or {}
        comps[key] = {"name": name, "desc": desc, "score": c.get("score"),
                      "rating": c.get("rating"), "label": label_zh(c.get("score"))}
    # 分项历史按日对齐, 一起落库
    comp_hist: dict[str, dict[str, float]] = {}
    for key in COMPONENTS:
        for pt in (body.get(key) or {}).get("data") or []:
            comp_hist.setdefault(_day(pt["x"]), {})[key] = pt.get("y")
    rows = []
    for pt in (body.get("fear_and_greed_historical") or {}).get("data") or []:
        d = _day(pt["x"])
        rows.append((d, pt.get("y"), pt.get("rating"),
                     json.dumps(comp_hist.get(d, {})), "cnn", time.time()))
    if rows:
        db.executemany(
            "INSERT INTO sentiment_daily (day, score, rating, components_json, source, updated_at) "
            "VALUES (?,?,?,?,?,?) ON CONFLICT(day) DO UPDATE SET score=excluded.score, "
            "rating=excluded.rating, components_json=excluded.components_json, "
            "updated_at=excluded.updated_at", rows)
    snap = {
        "score": fg.get("score"), "rating": fg.get("rating"), "label": label_zh(fg.get("score")),
        "timestamp": fg.get("timestamp"),
        "previous": {"close": fg.get("previous_close"), "week": fg.get("previous_1_week"),
                     "month": fg.get("previous_1_month"), "year": fg.get("previous_1_year")},
        "components": comps, "ts": time.time(),
    }
    db.set_kv(_CACHE_KV, snap)
    return snap


def latest(max_age: float = _CACHE_TTL) -> dict:
    """最新快照: kv 缓存新鲜就用; 否则尝试刷新; 失败退回旧缓存并标 stale。"""
    cached = db.get_kv(_CACHE_KV)
    if cached and time.time() - cached.get("ts", 0) < max_age:
        return cached
    try:
        return refresh()
    except Exception as exc:  # noqa: BLE001 — 情绪数据失败绝不影响任何作业
        log.warning("cnn fear&greed refresh failed: %s", exc)
        if cached:
            return {**cached, "stale": True}
        return {"score": None, "label": "未知", "components": {}, "error": str(exc)}


def history(days: int = 365) -> list[dict]:
    rows = db.query("SELECT day, score, rating FROM sentiment_daily ORDER BY day DESC LIMIT ?",
                    (days,))
    return [dict(r) for r in reversed(rows)]


def vix_term() -> dict | None:
    """本地库 VIX / VIX3M 期限结构 (≥1 = 倒挂 = 短期恐慌)。"""
    from . import bars

    v, v3 = bars.read_df("^VIX").tail(1), bars.read_df("^VIX3M").tail(1)
    if not len(v) or not len(v3):
        return None
    vix, vix3m = float(v["close"].iloc[-1]), float(v3["close"].iloc[-1])
    return {"vix": round(vix, 2), "vix3m": round(vix3m, 2),
            "ratio": round(vix / vix3m, 3) if vix3m else None,
            "date": str(v.index[-1])[:10]}
