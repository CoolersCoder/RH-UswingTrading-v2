"""风控面板: 配置快照 / kill switch / 熔断状态 / 账户健康。"""

from __future__ import annotations

from fastapi import APIRouter

from ..data import bars
from ..trading import risk as risk_mod
from ..trading.broker import BrokerError, get_broker

router = APIRouter(tags=["risk"])


@router.get("/risk")
def get_risk() -> dict:
    day = bars.today_str()
    account = None
    broker = get_broker()
    if broker.configured:
        try:
            a = broker.account()
            account = {
                "account_number": a.get("account_number"),
                "equity": a.get("equity"),
                "last_equity": a.get("last_equity"),
                "buying_power": a.get("buying_power"),
                "paper": broker.is_paper(),
            }
        except BrokerError as exc:
            account = {"error": str(exc)}
    return {
        "config": risk_mod.risk_config(),
        "breaker_today": risk_mod.breaker_state(day) or "none",
        "account": account,
    }


@router.post("/risk/halt")
def halt() -> dict:
    risk_mod.set_halted(True)
    return {"halted": True}


@router.post("/risk/resume")
def resume() -> dict:
    risk_mod.set_halted(False)
    return {"halted": False}
