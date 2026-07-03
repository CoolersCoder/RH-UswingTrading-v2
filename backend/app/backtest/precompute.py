"""全宇宙向量化预计算 —— 参数网格/走窗只重跑轻量组合状态机, 不重算指标。

信号掩码与 app/setups.py 同一套规则的向量化版本（口径一致性由 tests 对拍保证）。
"""

from __future__ import annotations

from typing import Dict, List

import numpy as np
import pandas as pd


class Precomputed:
    """把全宇宙的价格/指标/信号掩码按 SPY 主日历对齐成 numpy 数组, 只算一次。"""

    def __init__(self, all_bars: Dict[str, pd.DataFrame], sectors: Dict[str, str],
                 min_price: float, min_dollar_vol: float, dist_throttle: int = 5):
        from ..strategy.indicators import atr as atr_fn
        from ..strategy.indicators import rsi as rsi_fn
        from ..strategy.indicators import sma as sma_fn

        spy = all_bars["SPY"]
        self.calendar = spy.index
        n = len(self.calendar)
        self.n = n
        self.sectors = sectors
        spy_on_cal = spy["close"]
        spy_ret63 = spy_on_cal / spy_on_cal.shift(63) - 1.0

        # ---- SPY / regime 数组 ----
        spy_close = spy["close"].to_numpy()
        self.spy_close = spy_close
        self.spy_ma50 = sma_fn(spy["close"], 50).to_numpy()
        self.spy_ma200 = sma_fn(spy["close"], 200).to_numpy()
        chg = spy["close"].pct_change()
        dist = ((chg <= -0.002) & (spy["volume"] > spy["volume"].shift(1))).astype(int)
        self.spy_dist25 = dist.rolling(25).sum().to_numpy()

        # ---- 每标的数组 ----
        self.symbols: List[str] = []
        self.open: Dict[str, np.ndarray] = {}
        self.high: Dict[str, np.ndarray] = {}
        self.low: Dict[str, np.ndarray] = {}
        self.close: Dict[str, np.ndarray] = {}
        self.atr14: Dict[str, np.ndarray] = {}
        self.rs63: Dict[str, np.ndarray] = {}  # 63 日相对 SPY 超额收益
        # 信号: {setup_key: {symbol: (matched_mask, score_array)}}
        self.signals: Dict[str, Dict[str, tuple]] = {
            "pullback_ma": {}, "breakout_volume": {}, "oversold_snapback": {},
        }

        for sym, df in all_bars.items():
            if sym == "SPY" or df is None or len(df) < 210:
                continue
            close_s = df["close"]
            vol_s = df["volume"]
            ma20 = sma_fn(close_s, 20)
            ma50 = sma_fn(close_s, 50)
            ma200 = sma_fn(close_s, 200)
            rsi14 = rsi_fn(close_s, 14)
            atr14 = atr_fn(df, 14)
            prior_high_20 = close_s.shift(1).rolling(20).max()
            avg_vol_50 = vol_s.rolling(50).mean()
            adv20 = (close_s * vol_s).rolling(20).mean()

            uptrend = (close_s > ma50) & (ma50 > ma200)
            liquid = (close_s >= min_price) & (adv20 >= min_dollar_vol)
            valid = atr14.notna() & (atr14 > 0) & uptrend & liquid

            # pullback_ma: 回踩 20/50MA 3% 内 + RSI [35,55]
            dist20 = (close_s / ma20 - 1).abs()
            dist50 = (close_s / ma50 - 1).abs()
            near = pd.concat([dist20, dist50], axis=1).min(axis=1)
            pb = valid & (near <= 0.03) & rsi14.between(35, 55)
            pb_score = ((0.03 - near).clip(lower=0) / 0.03 * 60
                        + (1 - (rsi14 - 42).abs() / 20) * 40).clip(0, 100)

            # breakout_volume: 突破 20 日高 + 量 ≥1.4× 50 日均量
            vol_ratio = vol_s / avg_vol_50
            bo = valid & (close_s >= prior_high_20) & (vol_ratio >= 1.4)
            bo_score = (50 + (vol_ratio - 1.4) * 50).clip(0, 100)

            # oversold_snapback: 长期趋势(>200MA)内的深度超跌 (RSI14 ≤ 32) —— 均值回归
            # 不要求 >50MA (深回调常刺穿 50MA, 那正是买点); RSI 越低分越高。
            long_trend = (close_s > ma200) & liquid & atr14.notna() & (atr14 > 0)
            os_mask = long_trend & (rsi14 <= 32)
            os_score = ((32 - rsi14) / 32 * 100).clip(0, 100)

            def _re(s: pd.Series) -> np.ndarray:
                return s.reindex(self.calendar).to_numpy(dtype=float)

            stock_ret63 = close_s / close_s.shift(63) - 1.0
            rs63 = stock_ret63.reindex(self.calendar) - spy_ret63

            self.symbols.append(sym)
            self.open[sym] = _re(df["open"])
            self.high[sym] = _re(df["high"])
            self.low[sym] = _re(df["low"])
            self.close[sym] = _re(close_s)
            self.atr14[sym] = _re(atr14)
            self.rs63[sym] = rs63.to_numpy(dtype=float)
            self.signals["pullback_ma"][sym] = (_re(pb.astype(float)), _re(pb_score))
            self.signals["breakout_volume"][sym] = (_re(bo.astype(float)), _re(bo_score))
            self.signals["oversold_snapback"][sym] = (_re(os_mask.astype(float)), _re(os_score))

        # ---- 行业动量: 每日每行业成员 rs63 中位数 → 当日行业排名 (1=最强) ----
        # 「新闻热点」的可回测孪生: 资金涌向哪个主题, 行业 RS 会先于头条显形。
        import warnings as _warnings

        members: Dict[str, list] = {}
        for sym in self.symbols:
            sec = sectors.get(sym, "Unknown")
            if sec != "Unknown":
                members.setdefault(sec, []).append(sym)
        sec_names = sorted(members)
        self.sector_rank: Dict[str, np.ndarray] = {}
        if sec_names:
            scores = np.full((len(sec_names), n), np.nan)
            with _warnings.catch_warnings():
                _warnings.simplefilter("ignore", category=RuntimeWarning)
                for si, sec in enumerate(sec_names):
                    mat = np.vstack([self.rs63[s] for s in members[sec]])
                    scores[si] = np.nanmedian(mat, axis=0)
            # 分数高 → 排名小; NaN 排最后
            order = (-np.nan_to_num(scores, nan=-9e9)).argsort(axis=0).argsort(axis=0) + 1
            for si, sec in enumerate(sec_names):
                self.sector_rank[sec] = order[si]

        # regime 状态码: 0 risk_on / 1 caution / 2 risk_off / 3 unknown
        self.regime_state = np.full(n, 3, dtype=int)
        for i in range(n):
            c, m50, m200, dd = spy_close[i], self.spy_ma50[i], self.spy_ma200[i], self.spy_dist25[i]
            if np.isnan(m200):
                continue
            if c < m200:
                self.regime_state[i] = 2
            elif (not np.isnan(dd) and dd >= dist_throttle) or c < m50:
                self.regime_state[i] = 1
            else:
                self.regime_state[i] = 0

    def candidates_at(self, i: int, allowed_setups: tuple,
                      min_rs: float | None = None, rank_by: str = "score",
                      sector_top_k: int | None = None) -> List[dict]:
        """第 i 天收盘后的候选（每标的取最高分 setup）。

        min_rs:  只要 63 日 RS ≥ min_rs 的强势股（None = 不过滤）。
        rank_by: 'score' 按 setup 强度 | 'rs' 按 63 日相对强度（v1 验证的动量排序）。
        """
        best: Dict[str, dict] = {}
        for key in allowed_setups:
            for sym, (mask, score) in self.signals[key].items():
                if mask[i] != 1.0 or np.isnan(score[i]):
                    continue
                rs = self.rs63[sym][i]
                if min_rs is not None and (np.isnan(rs) or rs < min_rs):
                    continue
                if sector_top_k:
                    ranks = self.sector_rank.get(self.sectors.get(sym, "Unknown"))
                    if ranks is None or ranks[i] > sector_top_k:
                        continue
                prev = best.get(sym)
                if prev is None or score[i] > prev["score"]:
                    best[sym] = {"symbol": sym, "setup": key, "score": float(score[i]),
                                 "rs63": None if np.isnan(rs) else float(rs),
                                 "signal_close": float(self.close[sym][i]),
                                 "atr": float(self.atr14[sym][i]),
                                 "sector": self.sectors.get(sym, "Unknown")}
        key_fn = (lambda c: (c["rs63"] if c["rs63"] is not None else -9)) if rank_by == "rs" \
            else (lambda c: c["score"])
        return sorted(best.values(), key=key_fn, reverse=True)
