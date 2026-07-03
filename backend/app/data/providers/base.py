"""Provider 接口与公共工具。"""

from __future__ import annotations

from typing import Dict, List, Protocol

import pandas as pd


class DailyBarsProvider(Protocol):
    """日线数据源接口: 返回 {SYMBOL: df(open/high/low/close/volume, DatetimeIndex 升序)}。

    volume 允许为 NaN/None (兜底源量能不可信时置空, 上层量能信号自动降级不触发)。
    拿不到的标的直接不出现在结果里 (由 chain 流转到下一级), 不抛异常。
    """

    name: str
    adjusted: bool  # 是否复权价 (未复权源混入会有分红日微小漂移, 周度全量刷新会治愈)

    def fetch_daily(self, symbols: List[str], start: str, end: str) -> Dict[str, pd.DataFrame]:
        ...


# ---- 拆股防护 (未复权源用, 移植自 UswingTrader databento.py) ----

_SPLIT_UP_RATIO = 1.8    # 反向拆股: 今日 close ≥ 昨日 1.8 倍
_SPLIT_DOWN_RATIO = 0.55  # 正向拆股: 今日 close ≤ 昨日 0.55 倍


def looks_like_split(close: pd.Series) -> bool:
    """相邻收盘价比值出现拆股量级的巨变 → True (宁可无数据也不供污染序列)。"""
    if close is None or len(close) < 2:
        return False
    ratios = (close.astype("float64") / close.astype("float64").shift(1)).dropna()
    return bool(((ratios >= _SPLIT_UP_RATIO) | ((ratios > 0) & (ratios <= _SPLIT_DOWN_RATIO))).any())


def normalize_df(df: pd.DataFrame) -> pd.DataFrame | None:
    """列名统一小写、按索引升序去重、丢 close 缺失行。不合格返回 None。"""
    if df is None or len(df) == 0:
        return None
    df = df.rename(columns={c: str(c).lower() for c in df.columns})
    need = {"open", "high", "low", "close"}
    if not need.issubset(df.columns):
        return None
    if "volume" not in df.columns:
        df["volume"] = float("nan")
    df = df[~df.index.duplicated(keep="last")].sort_index()
    df = df.dropna(subset=["close"])
    return df[["open", "high", "low", "close", "volume"]] if len(df) else None
