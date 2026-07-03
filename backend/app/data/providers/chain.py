"""降级链: 上一级没喂饱的标的自动流到下一级, 记录每级供给量。"""

from __future__ import annotations

import logging
from typing import Dict, List

import pandas as pd

from ... import config

log = logging.getLogger("swing2.providers")


class FallbackChain:
    def __init__(self, providers: list) -> None:
        self.providers = providers

    def fetch_daily(self, symbols: List[str], start: str, end: str) -> tuple[
        Dict[str, pd.DataFrame], Dict[str, str], List[str]
    ]:
        """返回 (结果, {symbol: 来源provider名}, 最终缺失清单)。"""
        remaining = list(dict.fromkeys(s.upper() for s in symbols if s))
        out: Dict[str, pd.DataFrame] = {}
        source: Dict[str, str] = {}
        for p in self.providers:
            if not remaining:
                break
            try:
                got = p.fetch_daily(remaining, start, end)
            except Exception:  # noqa: BLE001 — 整源崩溃也不影响下一级
                log.exception("provider %s 整体失败, 流转下一级", p.name)
                got = {}
            for sym, df in got.items():
                out[sym] = df
                source[sym] = p.name
            remaining = [s for s in remaining if s not in out]
            log.info("provider %s 供给 %d 个标的, 剩余 %d", p.name, len(got), len(remaining))
        return out, source, remaining


def get_chain() -> FallbackChain:
    """按 env DAILY_BARS_PROVIDERS 构建链; 未配置密钥的源自动跳过。"""
    providers = []
    for name in config.DAILY_BARS_PROVIDERS:
        if name == "yfinance":
            from .yfinance_p import YFinanceProvider

            providers.append(YFinanceProvider())
        elif name == "databento" and config.DATABENTO_API_KEY:
            try:
                from .databento_p import DatabentoProvider

                providers.append(DatabentoProvider())
            except Exception:  # noqa: BLE001 — SDK 未装/key 失效则跳过该级
                log.warning("databento provider 初始化失败, 跳过", exc_info=True)
        elif name == "alpaca":
            from .alpaca_p import AlpacaBarsProvider

            providers.append(AlpacaBarsProvider())
    if not providers:
        from .yfinance_p import YFinanceProvider

        providers = [YFinanceProvider()]
    return FallbackChain(providers)
