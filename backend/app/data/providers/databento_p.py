"""Databento 日线源 —— EQUS.SUMMARY 全市场合并 EOD, 量能真实 (成本 ~$0.1/周)。

移植自 RH-UswingTrader services/api/app/data/databento.py。
注意: 未复权 → 带拆股防护 (检出疑似拆股跳空的标的直接剔除, 宁缺毋滥);
分红日与复权历史有微小漂移, 周度 yfinance 全量刷新会覆盖治愈。
"""

from __future__ import annotations

import logging
import warnings
from typing import Dict, List

import pandas as pd

from ... import config
from ...core.retrying import retry_call
from .base import looks_like_split, normalize_df

log = logging.getLogger("swing2.providers.databento")
warnings.filterwarnings("ignore", message=".*reduced quality.*")

_CHUNK = 500


class DatabentoProvider:
    name = "databento"
    adjusted = False

    def __init__(self) -> None:
        import databento as db

        self._client = db.Historical(config.DATABENTO_API_KEY)
        self._dataset = config.DATABENTO_DATASET

    def _avail_end(self) -> str | None:
        """ohlcv-1d schema 自己的可用上界 (顶层 end 会偏晚导致 422)。失败返回 None。"""
        try:
            r = self._client.metadata.get_dataset_range(dataset=self._dataset)
            try:
                end_raw = r["schema"]["ohlcv-1d"]["end"]
            except (KeyError, TypeError, IndexError):
                end_raw = r["end"]
            return str(end_raw)[:10]
        except Exception:  # noqa: BLE001
            log.warning("databento metadata 失败", exc_info=True)
            return None

    def fetch_daily(self, symbols: List[str], start: str, end: str) -> Dict[str, pd.DataFrame]:
        avail = self._avail_end()
        if avail and avail < end:
            end = avail  # 请求超出 ohlcv-1d 可用范围会 422 整源返回空
        out: Dict[str, pd.DataFrame] = {}
        uniq = list(dict.fromkeys(s.upper() for s in symbols if s))
        for i in range(0, len(uniq), _CHUNK):
            chunk = uniq[i : i + _CHUNK]
            def _fetch(c=chunk):
                data = self._client.timeseries.get_range(
                    dataset=self._dataset, symbols=c, schema="ohlcv-1d",
                    start=start, end=end,
                )
                return data.to_df(map_symbols=True)  # ≥0.40 必须 map_symbols 才有 symbol 列

            try:
                # API 抖动指数退避重试; 读操作天然幂等
                df = retry_call(_fetch, attempts=3, base_delay=2.0, max_delay=20.0,
                                label=f"databento chunk {i // _CHUNK}")
            except Exception as exc:  # noqa: BLE001 — 单批最终失败不影响其它批
                log.warning("databento chunk %d failed after retries: %s", i // _CHUNK, exc)
                continue
            if df is None or df.empty or "symbol" not in df.columns:
                continue
            for sym, g in df.groupby("symbol"):
                norm = normalize_df(g)
                if norm is None:
                    continue
                if looks_like_split(norm["close"]):
                    log.warning("疑似拆股, 剔除 %s 本次数据 (未复权源的防护)", sym)
                    continue
                out[str(sym).upper()] = norm
        return out
