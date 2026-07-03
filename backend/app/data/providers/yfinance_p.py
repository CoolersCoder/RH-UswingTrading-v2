"""yfinance 日线源 —— 主力源, 但限流风险真实存在 (429/封IP)。

防御措施:
- 分片 100 标的/批, 批间 sleep (礼貌节流)
- 单批失败: 指数退避重试 1 次
- 熔断: 连续 2 批彻底失败 → 本轮放弃剩余标的 (交给下一级源), 不再骚扰
"""

from __future__ import annotations

import logging
import time
from typing import Dict, List

import pandas as pd

from .base import normalize_df

log = logging.getLogger("swing2.providers.yfinance")

_CHUNK = 100
_SLEEP_BETWEEN = 1.5
_RETRY_DELAYS = (8.0, 16.0)  # 指数退避
_BREAKER_AFTER = 2  # 连续失败批数


class YFinanceProvider:
    name = "yfinance"
    adjusted = True  # auto_adjust=True 复权价

    def fetch_daily(self, symbols: List[str], start: str, end: str) -> Dict[str, pd.DataFrame]:
        import yfinance as yf

        out: Dict[str, pd.DataFrame] = {}
        uniq = list(dict.fromkeys(s.upper() for s in symbols if s))
        consecutive_fails = 0

        for i in range(0, len(uniq), _CHUNK):
            chunk = uniq[i : i + _CHUNK]
            if i > 0:
                time.sleep(_SLEEP_BETWEEN)
            raw = None
            for attempt, delay in enumerate((*_RETRY_DELAYS, None), 1):
                try:
                    raw = yf.download(
                        [s.replace(".", "-") for s in chunk], start=start, end=end,
                        interval="1d", auto_adjust=True, progress=False,
                        group_by="column", threads=False,
                    )
                    break
                except Exception as exc:  # noqa: BLE001 — 限流/网络, 指数退避
                    log.warning("yfinance chunk %d attempt %d failed: %s", i // _CHUNK, attempt, exc)
                    if delay is not None:
                        time.sleep(delay)
            if raw is None or getattr(raw, "empty", True):
                consecutive_fails += 1
                if consecutive_fails >= _BREAKER_AFTER:
                    log.error("yfinance 连续 %d 批失败, 熔断 — 剩余 %d 标的交下一级源",
                              consecutive_fails, len(uniq) - i - len(chunk))
                    break
                continue
            consecutive_fails = 0

            multi = getattr(raw.columns, "nlevels", 1) > 1
            for sym in chunk:
                yfs = sym.replace(".", "-")
                try:
                    if multi:
                        cols = {k.lower(): raw[k][yfs] for k in ("Open", "High", "Low", "Close", "Volume")}
                    else:
                        cols = {k.lower(): raw[k] for k in ("Open", "High", "Low", "Close", "Volume")}
                except (KeyError, IndexError):
                    continue
                df = normalize_df(pd.DataFrame(cols))
                if df is not None:
                    out[sym] = df
        return out
