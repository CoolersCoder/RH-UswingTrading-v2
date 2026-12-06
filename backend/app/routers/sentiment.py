"""市场情绪: CNN 恐惧贪婪 (总分+7 分项+历史) + VIX 期限结构。只展示, 不进交易规则。"""

from __future__ import annotations

from fastapi import APIRouter

from ..data import sentiment

router = APIRouter(tags=["sentiment"])


@router.get("/sentiment")
def get_sentiment(days: int = 365) -> dict:
    return {"latest": sentiment.latest(), "history": sentiment.history(days),
            "vix": sentiment.vix_term()}


@router.post("/sentiment/refresh")
def refresh() -> dict:
    return sentiment.refresh()
