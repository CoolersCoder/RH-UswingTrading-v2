"""大盘状态门 —— 三态入场许可（v2 的策略性总闸）。

融合两个来源:
- v1 (RH-SwingTrade) 验证过的 SPY 200DMA 硬闸: 破 200 日线不做多。
- RH-UswingTrader market/timing.py 的 O'Neil 派发日计数: 机构出货迹象则减仓。

状态:
  risk_off  — SPY < 200DMA:          禁新入场（存量梯子照常, GTC 止损保留）
  caution   — 派发日 ≥5 或 SPY<50DMA: 仓位上限减半, 只做回踩不做突破
  risk_on   — 其余:                   全额部署

派发日口径: 指数当日收跌 ≥0.2% 且量 > 前一日, 统计近 25 个交易日。
量能用 yfinance 全市场合并量（绝不用 IEX 量）。
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass

import pandas as pd

from .. import config
from ..core import db
from ..data import bars

_LOOKBACK = 25
_DIST_DROP = -0.002  # -0.2%
_FTD_GAIN = 0.014  # +1.4%


@dataclass
class RegimeSnapshot:
    day: str
    state: str  # risk_on | caution | risk_off | unknown
    spy_close: float | None
    ma50: float | None
    ma200: float | None
    dist_days_25: int
    ftd_date: str | None
    max_positions_allowed: int
    allowed_setups: list[str]
    note: str


def _distribution_days(df: pd.DataFrame, lookback: int = _LOOKBACK) -> tuple[int, list[str]]:
    recent = df.tail(lookback + 1)
    close = recent["close"]
    vol = recent["volume"]
    count = 0
    days: list[str] = []
    for i in range(1, len(recent)):
        chg = close.iloc[i] / close.iloc[i - 1] - 1
        if chg <= _DIST_DROP and vol.iloc[i] > vol.iloc[i - 1]:
            count += 1
            days.append(pd.Timestamp(recent.index[i]).date().isoformat())
    return count, days


def _recent_ftd(df: pd.DataFrame, window: int = 12) -> str | None:
    recent = df.tail(window + 1)
    close = recent["close"]
    vol = recent["volume"]
    for i in range(1, len(recent)):
        chg = close.iloc[i] / close.iloc[i - 1] - 1
        if chg >= _FTD_GAIN and vol.iloc[i] > vol.iloc[i - 1]:
            return pd.Timestamp(recent.index[i]).date().isoformat()
    return None


def evaluate(spy: pd.DataFrame, max_positions: int | None = None,
             dist_throttle: int | None = None) -> RegimeSnapshot:
    """对 SPY 日线求状态。纯函数（回测和实盘共用）。"""
    max_positions = max_positions or config.MAX_CONCURRENT_POSITIONS
    dist_throttle = dist_throttle or config.REGIME_DIST_DAY_THROTTLE
    day = pd.Timestamp(spy.index[-1]).date().isoformat() if len(spy) else "?"

    if spy is None or len(spy) < 200:
        return RegimeSnapshot(day, "unknown", None, None, None, 0, None, 0, [], "数据不足")

    close = spy["close"]
    spy_close = float(close.iloc[-1])
    ma50 = float(close.tail(50).mean())
    ma200 = float(close.tail(200).mean())
    dd, _ = _distribution_days(spy)
    ftd = _recent_ftd(spy)

    if spy_close < ma200:
        state = "risk_off"
        allowed = 0
        setups: list[str] = []
        note = "SPY 破 200 日线: 禁新入场, 存量梯子照常运行。"
    elif dd >= dist_throttle or spy_close < ma50:
        state = "caution"
        allowed = max(1, max_positions // 2)
        setups = ["pullback_ma", "oversold_snapback"]  # 去掉追高型突破
        note = f"派发日 {dd} 天或破 50 日线: 仓位上限减半({allowed}), 只做回踩/超跌。"
    else:
        state = "risk_on"
        allowed = max_positions
        setups = ["pullback_ma", "breakout_volume", "oversold_snapback"]
        note = f"SPY 站上 50/200 日线, 派发日 {dd} 天: 全额部署。"

    return RegimeSnapshot(
        day=day, state=state, spy_close=round(spy_close, 2), ma50=round(ma50, 2),
        ma200=round(ma200, 2), dist_days_25=dd, ftd_date=ftd,
        max_positions_allowed=allowed, allowed_setups=setups, note=note,
    )


def snapshot_today() -> RegimeSnapshot:
    """用库内 SPY 日线算今日状态并落表。"""
    spy = bars.read_df("SPY")
    snap = evaluate(spy.tail(260))
    db.execute(
        "INSERT OR REPLACE INTO regime_snapshots "
        "(day, spy_close, ma50, ma200, dist_days_25, ftd_date, state, max_positions_allowed, detail_json) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (snap.day, snap.spy_close, snap.ma50, snap.ma200, snap.dist_days_25,
         snap.ftd_date, snap.state, snap.max_positions_allowed, json.dumps(asdict(snap), ensure_ascii=False)),
    )
    return snap


def latest() -> dict | None:
    row = db.query_one("SELECT * FROM regime_snapshots ORDER BY day DESC LIMIT 1")
    if row is None:
        return None
    out = dict(row)
    try:
        out["detail"] = json.loads(out.pop("detail_json") or "{}")
    except json.JSONDecodeError:
        out["detail"] = {}
    return out
