"""Alpaca IEX 日线兜底源 —— 只在前两级都拿不到时用。

adjustment=all 复权价, 与主库口径一致; 但 IEX 量只占全市场 ~2-3%,
会污染量能信号 (放量突破/派发日) → volume 一律置 NaN, 上层量能信号自动降级。
"""

from __future__ import annotations

import logging
from typing import Dict, List

import pandas as pd
import requests

from ... import config
from .base import normalize_df

log = logging.getLogger("swing2.providers.alpaca")

_DATA_BASE = "https://data.alpaca.markets"
_CHUNK = 50


class AlpacaBarsProvider:
    name = "alpaca"
    adjusted = True  # adjustment=all

    def fetch_daily(self, symbols: List[str], start: str, end: str) -> Dict[str, pd.DataFrame]:
        if not (config.APCA_API_KEY and config.APCA_API_SECRET):
            return {}
        headers = {"APCA-API-KEY-ID": config.APCA_API_KEY,
                   "APCA-API-SECRET-KEY": config.APCA_API_SECRET}
        out: Dict[str, pd.DataFrame] = {}
        uniq = list(dict.fromkeys(s.upper() for s in symbols if s))
        for i in range(0, len(uniq), _CHUNK):
            chunk = uniq[i : i + _CHUNK]
            bars_by_sym: Dict[str, list] = {}
            page_token = None
            try:
                while True:
                    params = {
                        "symbols": ",".join(chunk), "timeframe": "1Day",
                        "start": start, "end": end, "feed": config.ALPACA_DATA_FEED,
                        "adjustment": "all", "limit": 10000,
                    }
                    if page_token:
                        params["page_token"] = page_token
                    r = requests.get(f"{_DATA_BASE}/v2/stocks/bars", headers=headers,
                                     params=params, timeout=30)
                    r.raise_for_status()
                    body = r.json()
                    for sym, rows in (body.get("bars") or {}).items():
                        bars_by_sym.setdefault(sym, []).extend(rows)
                    page_token = body.get("next_page_token")
                    if not page_token:
                        break
            except Exception as exc:  # noqa: BLE001
                log.warning("alpaca bars chunk %d failed: %s", i // _CHUNK, exc)
                continue
            for sym, rows in bars_by_sym.items():
                if not rows:
                    continue
                df = pd.DataFrame(rows)
                df.index = pd.to_datetime(df["t"])
                df = df.rename(columns={"o": "open", "h": "high", "l": "low", "c": "close"})
                df["volume"] = float("nan")  # IEX 量不可信, 置空让量能信号降级
                norm = normalize_df(df[["open", "high", "low", "close", "volume"]])
                if norm is not None:
                    out[sym.upper()] = norm
        return out
