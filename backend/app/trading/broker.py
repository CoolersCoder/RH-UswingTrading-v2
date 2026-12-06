"""Alpaca 券商客户端 —— 移植自 RH-SwingTrade vendor/alpaca_manager.py, 精简为单账户。

安全约定 (v1) + 重试策略 (按幂等性分级):
- is_paper() 精确匹配 paper 主机, 其它一律视为实盘并拒绝 (除非 ALLOW_LIVE_TRADING=true)。
- 读类 GET / 撤单平仓 DELETE: 天然幂等 → 网络抖动/429/5xx 直接指数退避重试。
- 下单 POST: 绝不盲目重试 (超时时订单可能已落地, 盲试 = 重复下单)。
  结果不明确时先按 client_order_id 查单做**幂等校验** —— 查到 = 已落地返回原单,
  查不到才重试 POST。没有 client_order_id 的 POST 不重试, 直接失败。
- 429 响应带 Retry-After 时优先按服务端要求等待。
"""

from __future__ import annotations

import logging
import time
from typing import Any, Dict, List, Optional, Union

import requests

from .. import config
from ..core.retrying import backoff_delay, retry_call

log = logging.getLogger("swing2.broker")

_DATA_BASE = "https://data.alpaca.markets"
_sleep = time.sleep  # 测试注入点


class BrokerError(RuntimeError):
    def __init__(self, status: int, message: str, retry_after: Optional[float] = None):
        super().__init__(f"Alpaca {status}: {message}")
        self.status = status
        self.message = message
        self.retry_after = retry_after  # 429 的 Retry-After 秒数 (若有)


def _is_transient(exc: Exception) -> Union[bool, float]:
    """重试判定: 网络错误(0)/限流(429)/服务端(5xx) 可重试; 4xx 语义错误不重试。
    429 带 Retry-After 时返回该秒数覆盖退避。"""
    if not isinstance(exc, BrokerError):
        return False
    if exc.status == 429:
        return exc.retry_after if exc.retry_after else True
    return exc.status == 0 or exc.status >= 500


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
        """单次请求, 无重试 (重试语义由 _req_idem / _place_idempotent 决定)。"""
        url = f"{base or self.base_url}{path}"
        try:
            resp = requests.request(method, url, headers=self._headers(),
                                    json=json_body, params=params, timeout=timeout)
        except requests.exceptions.RequestException as exc:
            raise BrokerError(0, f"request failed: {exc}") from exc
        if resp.status_code >= 400:
            ct = resp.headers.get("content-type", "")
            msg = resp.json().get("message", resp.text) if ct.startswith("application/json") else resp.text
            retry_after = None
            if resp.status_code == 429:
                try:
                    retry_after = float(resp.headers.get("retry-after", ""))
                except (TypeError, ValueError):
                    retry_after = None
            raise BrokerError(resp.status_code, msg, retry_after)
        return {} if resp.status_code == 204 else resp.json()

    def _req_idem(self, method: str, path: str, **kw) -> Any:
        """幂等请求 (GET/DELETE): 网络抖动/429/5xx 指数退避重试 (总共 4 次尝试)。"""
        return retry_call(
            lambda: self._req(method, path, **kw),
            attempts=4, base_delay=0.5, max_delay=8.0,
            should_retry=_is_transient, sleep=_sleep,
            label=f"{method} {path}",
        )

    # ---------------------------------------------------------------- account
    def account(self) -> Dict[str, Any]:
        return self._req_idem("GET", "/v2/account")

    def positions(self) -> List[Dict[str, Any]]:
        return self._req_idem("GET", "/v2/positions")

    def clock(self) -> Dict[str, Any]:
        return self._req_idem("GET", "/v2/clock")

    def is_market_open(self) -> bool:
        try:
            return bool(self.clock().get("is_open"))
        except BrokerError:
            return False  # fail-closed: 不确定时视为闭市, 不下单

    def calendar(self, start: str, end: str) -> List[Dict[str, Any]]:
        """交易日历 (含节假日/补休/早收盘)。非交易日不出现在返回列表里。"""
        return self._req_idem("GET", "/v2/calendar", params={"start": start, "end": end})

    def is_trading_day(self, day: str) -> Optional[bool]:
        """day 是否为交易日。查不到日历时返回 None, 由调用方决定兜底方向。"""
        try:
            return any(c.get("date") == day for c in self.calendar(day, day))
        except BrokerError:
            return None

    # ---------------------------------------------------------------- orders
    def orders(self, status: str = "open", limit: int = 500) -> List[Dict[str, Any]]:
        return self._req_idem("GET", "/v2/orders", params={"status": status, "limit": limit,
                                                           "direction": "desc"})

    def get_order(self, order_id: str) -> Dict[str, Any]:
        return self._req_idem("GET", f"/v2/orders/{order_id}")

    def get_order_by_client_id(self, client_order_id: str) -> Optional[Dict[str, Any]]:
        try:
            return self._req_idem("GET", "/v2/orders:by_client_order_id",
                                  params={"client_order_id": client_order_id})
        except BrokerError as exc:
            if exc.status == 404:
                return None
            raise

    def _place_idempotent(self, payload: Dict[str, Any],
                          client_order_id: Optional[str], kind: str) -> Dict[str, Any]:
        """下单 POST 的幂等校验重试 (总共 3 次尝试)。

        每次失败先归类:
        - 重复 client_order_id (400/422) → 查回原单返回, 幂等成功。
        - 结果不明确 (网络 0 / 429 / 5xx) → 先查 client_order_id:
          查到 = 订单其实已落地, 返回原单 **绝不重发**; 查不到才退避后重试 POST。
        - 其它 4xx (校验/资金/权限) → 语义错误, 立即抛出不重试。
        - 无 client_order_id 的订单遇到不明确结果 → 不敢重试, 直接抛出。
        """
        self.assert_tradable_env()
        attempts = 3
        for k in range(attempts):
            try:
                return self._req("POST", "/v2/orders", json_body=payload)
            except BrokerError as exc:
                if client_order_id and exc.status in (400, 422) and "client_order_id" in exc.message:
                    existing = self.get_order_by_client_id(client_order_id)
                    if existing:
                        log.info("%s duplicate client_order_id %s -> success", kind, client_order_id)
                        return existing
                verdict = _is_transient(exc)
                if verdict is False or not client_order_id or k == attempts - 1:
                    raise
                existing = self.get_order_by_client_id(client_order_id)
                if existing:
                    log.warning("%s %s: POST 结果不明确但订单已落地 -> 幂等返回原单",
                                kind, client_order_id)
                    return existing
                delay = float(verdict) if isinstance(verdict, (int, float)) and verdict is not True \
                    else backoff_delay(k, base_delay=1.0, max_delay=10.0)
                log.warning("%s %s attempt %d/%d failed (%s), 查单未落地, %.1fs 后重试",
                            kind, client_order_id, k + 1, attempts, exc, delay)
                _sleep(delay)
        raise BrokerError(0, "unreachable")  # pragma: no cover

    def place_order(self, *, symbol: str, qty: float, side: str, order_type: str = "market",
                    tif: str = "gtc", limit_price: Optional[float] = None,
                    stop_price: Optional[float] = None,
                    client_order_id: Optional[str] = None) -> Dict[str, Any]:
        """下单 (幂等校验重试)。止损/止盈腿一律 GTC (v1 教训: TIF=day 隔夜失效)。"""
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
        return self._place_idempotent(payload, client_order_id, "order")

    def place_oco_sell(self, *, symbol: str, qty: float, limit_price: float,
                       stop_price: float, client_order_id: Optional[str] = None) -> Dict[str, Any]:
        """OCO 卖出对: 限价止盈腿 + 止损腿, 成交一腿自动撤另一腿 (幂等校验重试)。

        梯子的股数账本靠 OCO 保证精确 (同一批股票不会被两张卖单重复占用)。
        """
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
        return self._place_idempotent(payload, client_order_id, "oco")

    def replace_stop(self, order_id: str, stop_price: float,
                     client_order_id: Optional[str] = None) -> Dict[str, Any]:
        """改单 (PATCH): 原地上移止损价 —— 不先撤后挂, 没有裸仓窗口。
        Alpaca 返回替换后的新订单 (新 id), 原单状态变为 replaced。"""
        self.assert_tradable_env()
        body: Dict[str, Any] = {"stop_price": str(round(stop_price, 2))}
        if client_order_id:
            body["client_order_id"] = client_order_id
        return self._req("PATCH", f"/v2/orders/{order_id}", json_body=body)

    def cancel_order(self, order_id: str) -> bool:
        """撤单 (幂等: 404 = 已不存在 = 成功)。"""
        try:
            self._req_idem("DELETE", f"/v2/orders/{order_id}")
            return True
        except BrokerError as exc:
            if exc.status == 404:
                return True
            log.error("cancel %s failed: %s", order_id, exc)
            return False

    def close_position(self, symbol: str) -> Dict[str, Any]:
        """市价平仓 (幂等: 重试后 404 = 仓位已没了 = 视为成功)。"""
        self.assert_tradable_env()
        try:
            return self._req_idem("DELETE", f"/v2/positions/{symbol.upper()}")
        except BrokerError as exc:
            if exc.status == 404:
                log.info("close %s: position already gone -> success", symbol)
                return {}
            raise

    # ---------------------------------------------------------------- market data
    def latest_price(self, symbol: str) -> Optional[float]:
        """最新价: trade → quote 中价 → bar close (feed 由 ALPACA_DATA_FEED 决定)。

        三条路径本身就是降级链, 单路径内只做轻量重试 (2 次), 失败快速换路。"""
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
                v = extract(retry_call(
                    lambda p=path: self._req("GET", p, params=params, base=_DATA_BASE, timeout=10),
                    attempts=2, base_delay=0.3, max_delay=1.0,
                    should_retry=_is_transient, sleep=_sleep, label=f"GET {path}",
                ))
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
