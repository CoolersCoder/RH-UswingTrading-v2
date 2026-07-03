"""AI 教练端点: 周报手动生成 + 各类 AI 输出的最新一条。"""

from __future__ import annotations

from fastapi import APIRouter

from ..core import db
from ..services import coach

router = APIRouter(tags=["ai"])


@router.post("/ai/weekly-review")
def run_weekly_review() -> dict:
    text = coach.weekly_review()
    return {"ok": text is not None, "text": text}


@router.get("/ai/latest")
def latest_by_kind() -> dict:
    """每种 AI 输出的最新一条 (教练页顶部用)。"""
    out: dict = {}
    for kind in ("ai_weekly", "ai_radar", "ai_brief", "ai_postmortem"):
        row = db.query_one(
            "SELECT day, text, created_at FROM journal_entries WHERE kind = ? "
            "ORDER BY id DESC LIMIT 1", (kind,))
        out[kind] = dict(row) if row else None
    return out
