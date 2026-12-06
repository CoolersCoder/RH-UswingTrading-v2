"""高流动高波动动能观察名单 + 本地 LLM 新闻研判 (观察轨道, 不下单)。"""

from __future__ import annotations

from fastapi import APIRouter

from ..core import db
from ..services import news_judge

router = APIRouter(tags=["watchlist"])


@router.get("/watchlist")
def latest() -> dict:
    """最近一次观察名单 (含板块雷达、ETF 强弱、逐只新闻研判)。"""
    return db.get_kv("watchlist_latest") or {"items": [], "note": "尚未生成, POST /api/watchlist/run"}


@router.post("/watchlist/run")
def run(judge: bool = True) -> dict:
    """手动生成今日观察名单。judge=false 只算技术面, 不搜新闻不调 LLM。"""
    news_judge.evaluate_pending()
    return news_judge.run_watchlist(judge=judge)


@router.get("/watchlist/history")
def history(limit: int = 200) -> dict:
    rows = db.query("SELECT trade_date, rank, symbol, sector, score, event_type, materiality, "
                    "sentiment, veto, veto_reason, ret_1d, ret_3d, ret_5d, spy_ret_5d "
                    "FROM watchlist ORDER BY trade_date DESC, rank LIMIT ?", (limit,))
    return {"rows": [dict(r) for r in rows]}


@router.get("/watchlist/scorecard")
def scorecard() -> dict:
    """按事件类型/否决与否的前向 5 日超额收益 —— AI 研判有没有用的唯一依据。"""
    return news_judge.scorecard()
