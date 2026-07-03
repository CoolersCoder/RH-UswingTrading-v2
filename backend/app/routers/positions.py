"""持仓视图与手动平仓。"""

from __future__ import annotations

from fastapi import APIRouter

from ..core import db
from ..services import reports
from ..trading import executor as executor_mod

router = APIRouter(tags=["positions"])


@router.get("/positions")
def positions() -> dict:
    return {"open": reports.positions_view(), "summary": reports.book_summary()}


@router.get("/positions/closed")
def closed(limit: int = 100) -> dict:
    rows = db.query(
        "SELECT * FROM positions WHERE status = 'closed' ORDER BY closed_date DESC, id DESC LIMIT ?",
        (limit,))
    return {"closed": [dict(r) for r in rows]}


@router.post("/positions/{pos_id}/close")
def close(pos_id: int) -> dict:
    return executor_mod.manual_close(pos_id)
