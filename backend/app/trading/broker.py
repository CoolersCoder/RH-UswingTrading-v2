"""Alpaca 券商客户端 —— 移植自 RH-SwingTrade vendor/alpaca_manager.py, 精简为单账户。

安全约定 (v1):
- is_paper() 精确匹配 paper 主机, 其它一律视为实盘并拒绝 (除非 ALLOW_LIVE_TRADING=true)。
- 订单 POST 永不自动重试; 重复 client_order_id 视为已成功 (幂等)。
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

import requests

from .. import config

log = logging.getLogger("swing2.broker")

_DATA_BASE = "https://data.alpaca.markets"


class BrokerError(RuntimeError):
    def __init__(self, status: int, message: str):
        super().__init__(f"Alpaca {status}: {message}")
        self.status = status
        self.message = message


class Broker:
    """单账户 Alpaca REST 薄封装。"""

    def __init__(self, api_key: str = "", api_secret: str = "", base_url: str = ""):
        self.api_key = api_key or config.APCA_API_KEY
        self.api_secret = api_secret or config.APCA_API_SECRET
        self.base_url = (base_url or config.APCA_BASE_URL).rstrip("/")

    @property
    def configured(self) -> bool:
        return bool(self.api_key and self.api_secret)

    def is_paper(self) -> bool:
        return self.base_url.endswith("paper-api.alpaca.markets")

    def assert_tradable_env(self) -> None:
        """非 paper 主机一律拒绝, 除非显式开 ALLOW_LIVE_TRADING (fail-safe)。"""
        if not self.is_paper() and not config.ALLOW_LIVE_TRADING:
            raise BrokerError(403, "non-paper base URL refused (ALLOW_LIVE_TRADING=false)")

    # ---------------------------------------------------------------- http
    def _headers(self) -> Dict[str, str]:
        return {
            "APCA-API-KEY-ID": self.api_key,
            "APCA-API-SECRET-KEY": self.api_secret,
            "Content-Type": "application/json",
            "Accept": "application/json",
        }

    def _req(self, method: str, path: str, *, json_body: Optional[dict] = None,
             params: Optional[dict] = None, base: Optional[str] = None, timeout: int = 30) -> Any:
        url = f"{base or self.base_url}{path}"
        try:
            resp = requests.request(method, url, headers=self._headers(),
                                    json=json_body, params=params, timeout=timeout)
        except requests.exceptions.RequestException as exc:
            raise BrokerError(0, f"request failed: {exc}") from exc
        if resp.status_code >= 400:
            ct = resp.headers.get("content-type", "")
            msg = resp.json().get("message", resp.text) if ct.startswith("application/json") else resp.text
            raise BrokerError(resp.status_code, msg)
        return {} if resp.status_code == 204 else resp.json()

    # ---------------------------------------------------------------- account
    def account(self) -> Dict[str, Any]:
        return self._req("GET", "/v2/account")

    def positions(self) -> List[Dict[str, Any]]:
        return self._req("GET", "/v2/positions")

    def clock(self) -> Dict[str, Any]:
        return self._req("GET", "/v2/clock")

    def is_market_open(self) -> bool:
        try:
            return bool(self.clock().get("is_open"))
        except BrokerError:
            return False  # fail-closed: 不确定时视为闭市, 不下单

    # ---------------------------------------------------------------- orders
    def orders(self, status: str = "open", limit: int = 500) -> List[Dict[str, Any]]:
        return self._req("GET", "/v2/orders", params={"status": status, "limit": limit,
                                                      "direction": "desc"})

    def get_order(self, order_id: str) -> Dict[str, Any]:
        return self._req("GET", f"/v2/orders/{order_id}")

    def get_order_by_client_id(self, client_order_id: str) -> Optional[Dict[str, Any]]:
        try:
            return self._req("GET", "/v2/orders:by_client_order_id",
                             params={"client_order_id": client_order_id})
        except BrokerError as exc:
            if exc.status == 404:
                return None
            raise

    def place_order(self, *, symbol: str, qty: float, side: str, order_type: str = "market",
                    tif: str = "gtc", limit_price: Optional[float] = None,
                    stop_price: Optional[float] = None,
                    client_order_id: Optional[str] = None) -> Dict[str, Any]:
        """下单。重复 client_order_id (422) 视为已存在 → 查回原单返回 (幂等)。

        止损/止盈腿一律 GTC (v1 教训: TIF=day 的止损隔夜静默失效)。
        """
        self.assert_tradable_env()
        payload: Dict[str, Any] = {
            "symbol": symbol.upper(),
            "qty": str(qty),
            "side": side.lower(),
            "type": order_type.lower(),
            "time_in_force": tif.lower(),
        }
        if limit_price is not None:
            payload["limit_price"] = str(round(limit_price, 2))
        if stop_price is not None:
            payload["stop_price"] = str(round(stop_price, 2))
        if client_order_id:
            payload["client_order_id"] = client_order_id
        try:
            return self._req("POST", "/v2/orders", json_body=payload)
        except BrokerError as exc:
            if client_order_id and exc.status in (400, 422) and "client_order_id" in exc.message:
                existing = self.get_order_by_client_id(client_order_id)
                if existing:
                    log.info("duplicate client_order_id %s -> treated as success", client_order_id)
                    return existing
            raise

    def place_oco_sell(self, *, symbol: str, qty: float, limit_price: float,
                       stop_price: float, client_order_id: Optional[str] = None) -> Dict[str, Any]:
        """OCO 卖出对: 限价止盈腿 + 止损腿, 成交一腿自动撤另一腿。

        梯子的股数账本靠 OCO 保证精确 (同一批股票不会被两张卖单重复占用)。
        """
        self.assert_tradable_env()
        payload: Dict[str, Any] = {
            "symbol": symbol.upper(),
            "qty": str(int(qty)),
            "side": "sell",
            "type": "limit",
            "time_in_force": "gtc",
            "order_class": "oco",
            "take_profit": {"limit_price": str(round(limit_price, 2))},
            "stop_loss": {"stop_price": str(round(stop_price, 2))},
        }
        if client_order_id:
            payload["client_order_id"] = client_order_id
        try:
            return self._req("POST", "/v2/orders", json_body=payload)
        except BrokerError as exc:
            if client_order_id and exc.status in (400, 422) and "client_order_id" in exc.message:
                existing = self.get_order_by_client_id(client_order_id)
                if existing:
                    log.info("duplicate OCO client_order_id %s -> treated as success", client_order_id)
                    return existing
            raise

    def cancel_order(self, order_id: str) -> bool:
        try:
            self._req("DELETE", f"/v2/orders/{order_id}")
            return True
        except BrokerError as exc:
            if exc.status == 404:
                return True  # 已不存在
            log.error("cancel %s failed: %s", order_id, exc)
            return False

    def close_position(self, symbol: str) -> Dict[str, Any]:
        self.assert_tradable_env()
        return self._req("DELETE", f"/v2/positions/{symbol.upper()}")

    # ---------------------------------------------------------------- market data
    def latest_price(self, symbol: str) -> Optional[float]:
        """最新价: trade → quote 中价 → bar close (feed 由 ALPACA_DATA_FEED 决定)。"""
        sym = symbol.upper()
        params = {"feed": config.ALPACA_DATA_FEED}
        for path, extract in (
            (f"/v2/stocks/{sym}/trades/latest", lambda r: (r.get("trade") or {}).get("p")),
            (f"/v2/stocks/{sym}/quotes/latest",
             lambda r: ((float(q["ap"]) + float(q["bp"])) / 2
                        if (q := r.get("quote") or {}) and q.get("ap") and q.get("bp") else None)),
            (f"/v2/stocks/{sym}/bars/latest", lambda r: (r.get("bar") or {}).get("c")),
        ):
            try:
                v = extract(self._req("GET", path, params=params, base=_DATA_BASE, timeout=10))
                if v:
                    return float(v)
            except (BrokerError, ValueError, TypeError):
                continue
        return None


_broker: Optional[Broker] = None


def get_broker() -> Broker:
    global _broker
    if _broker is None:
        _broker = Broker()
    return _broker
