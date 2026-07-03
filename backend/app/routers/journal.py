"""交易日志: AI 简报/复盘 + 人工笔记。"""

from __future__ import annotations

import time

from fastapi import APIRouter
from pydantic import BaseModel

from ..core import db
from ..data import bars

router = APIRouter(tags=["journal"])


class JournalEntry(BaseModel):
    text: str
    symbol: str = ""
    kind: str = "human"


@router.get("/journal")
def list_journal(limit: int = 100, kind: str = "") -> dict:
    if kind:
        rows = db.query("SELECT * FROM journal_entries WHERE kind = ? ORDER BY id DESC LIMIT ?",
                        (kind, limit))
    else:
        rows = db.query("SELECT * FROM journal_entries ORDER BY id DESC LIMIT ?", (limit,))
    return {"entries": [dict(r) for r in rows]}


@router.post("/journal")
def add_journal(entry: JournalEntry) -> dict:
    cur = db.execute(
        "INSERT INTO journal_entries (day, symbol, kind, text, created_at) VALUES (?, ?, ?, ?, ?)",
        (bars.today_str(), entry.symbol.upper() or None, entry.kind, entry.text, time.time()),
    )
    return {"id": cur.lastrowid}
