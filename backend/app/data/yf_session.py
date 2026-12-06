"""yfinance 共享会话 —— 日线/基本面/财报共用一个 session (复用 cookie + crumb 握手)。

2026-12-05 实测: Yahoo 的 429 主要出在 crumb 握手和 quoteSummary (tk.info / calendar /
earnings_dates), chart 端点 (日线) 很宽松。每个 yf.Ticker 各自建会话 = 每票重新握手, 是撞限流的
主因。`_http.new_session` 是 yfinance 私有 API, 不存在时返回 None (退回 yfinance 默认行为)。
"""

from __future__ import annotations

import threading

_lock = threading.Lock()
_session = None
_configured = False


def session():
    global _session, _configured
    with _lock:
        if not _configured:
            _configured = True
            try:
                from yfinance.config import YfConfig

                YfConfig.network.retries = 2  # socket 抖动类错误内置指数退避
            except Exception:  # noqa: BLE001
                pass
            try:
                from yfinance import _http

                _session = _http.new_session()
            except Exception:  # noqa: BLE001
                _session = None
        return _session


def ticker(symbol: str):
    import yfinance as yf

    s = session()
    return yf.Ticker(symbol, session=s) if s is not None else yf.Ticker(symbol)
