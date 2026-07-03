"""订单镜像 (本地台账 + 券商实时)。"""

from __future__ import annotations

from fastapi import APIRouter

from ..core import db
from ..trading.broker import BrokerError, get_broker

router = APIRouter(tags=["orders"])


@router.get("/orders")
def orders(status: str = "open", limit: int = 100) -> dict:
    local = [dict(r) for r in db.query(
        "SELECT * FROM orders ORDER BY id DESC LIMIT ?", (limit,))]
    live = []
    broker = get_broker()
    if broker.configured:
        try:
            live = broker.orders(status=status, limit=limit)
        except BrokerError as exc:
            live = [{"error": str(exc)}]
    return {"local": local, "broker": live}


@router.get("/trades")
def trades(symbol: str = "", limit: int = 200) -> dict:
    if symbol:
        rows = db.query("SELECT * FROM trades WHERE symbol = ? ORDER BY filled_at DESC LIMIT ?",
                        (symbol.upper(), limit))
    else:
        rows = db.query("SELECT * FROM trades ORDER BY filled_at DESC LIMIT ?", (limit,))
    return {"trades": [dict(r) for r in rows]}
