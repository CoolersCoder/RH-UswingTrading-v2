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
                 min_price: float, min_dollar_vol: float, dist_throttle: int = 5,
                 min_share_vol: float = 0, require_trend: bool = True):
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
        self.atr_pct: Dict[str, np.ndarray] = {}  # ATR14 / close (高波动池门槛)
        self.rs63: Dict[str, np.ndarray] = {}  # 63 日相对 SPY 超额收益
        self.onm21: Dict[str, np.ndarray] = {}  # 隔夜收益 21 日累计 (Lou-Polk 散户情绪代理)
        # 价格结构 (2026-12 检验, docs/strategy.md#价格结构检验)
        self.vp_overhead: Dict[str, np.ndarray] = {}  # 近 120 日成交量落在 [close, 1.1×close] 的占比 (上方套牢盘)
        self.avwap_gap: Dict[str, np.ndarray] = {}  # close / 锚定VWAP - 1; 锚=60 日内最近跳空放量事件日; 无锚=NaN
        self._breadth_num = np.zeros(n)
        self._breadth_den = np.zeros(n)
        # 信号: {setup_key: {symbol: (matched_mask, score_array)}}
        self.signals: Dict[str, Dict[str, tuple]] = {
            "pullback_ma": {}, "breakout_volume": {}, "oversold_snapback": {},
            # 理论实验形态 (2026-07 学术假设批量检验, 见 docs/strategy.md)
            "volume_shock2x": {}, "volume_shock3x": {},     # Gervais 2001 高量溢价
            "near_52w_high5": {}, "near_52w_high10": {},    # George-Hwang 2004 锚定
            "gap_drift5": {}, "gap_drift7": {},             # PEAD 代理 (Bernard-Thomas)
            # 强势龙头形态 (移植自 RH-UswingTrader, 同口径检验「强势龙头突破」)
            "rs_leader": {}, "trend_template": {},
            # 2026-12-06 高波动股形态修订 (预注册, 只跑一次): ATR 尺度回踩 / 去 200MA 的大跌反转
            "pullback_atr": {}, "snapback_v2": {},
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
            if not require_trend:
                uptrend = ma50.notna() & ma200.notna()
            liquid = (close_s >= min_price) & (adv20 >= min_dollar_vol)
            if min_share_vol:
                liquid &= vol_s.rolling(20).mean() >= min_share_vol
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
            long_trend = ((close_s > ma200) | (not require_trend)) & ma200.notna() & liquid & atr14.notna() & (atr14 > 0)
            os_mask = long_trend & (rsi14 <= 32)
            os_score = ((32 - rsi14) / 32 * 100).clip(0, 100)

            # ---- 理论实验信号 ----
            atr_ok = atr14.notna() & (atr14 > 0)
            high_52w = close_s.rolling(252, min_periods=60).max()
            pct_from_high = 1 - close_s / high_52w
            prev_close_s = close_s.shift(1)
            gap_open = df["open"] / prev_close_s - 1
            onm = gap_open.rolling(21).sum()  # 21 日隔夜收益累计

            # ① 高量溢价: 异常放量 (不要求新高) + 长期趋势健康
            vs2 = long_trend & (vol_ratio >= 2.0)
            vs3 = long_trend & (vol_ratio >= 3.0)
            vs_score = (vol_ratio * 10).clip(0, 100)
            # ② 52周新高锚定: 距高点越近越好 + 上升趋势
            n52_5 = valid & (pct_from_high <= 0.05)
            n52_10 = valid & (pct_from_high <= 0.10)
            n52_score = ((0.10 - pct_from_high) / 0.10 * 100).clip(0, 100)
            # ⑤ PEAD 代理: 大跳空高开 + 巨量 (≈财报/重大公告), 吃 3-5 日漂移
            gd5 = liquid & atr_ok & (gap_open >= 0.05) & (vol_ratio >= 3.0)
            gd7 = liquid & atr_ok & (gap_open >= 0.07) & (vol_ratio >= 3.0)
            gd_score = (gap_open * 1000).clip(0, 100)

            def _re(s: pd.Series) -> np.ndarray:
                return s.reindex(self.calendar).to_numpy(dtype=float)

            stock_ret63 = close_s / close_s.shift(63) - 1.0
            rs63 = stock_ret63.reindex(self.calendar) - spy_ret63

            # ---- 强势龙头形态 (RH-UswingTrader 规则的向量化) ----
            # rs63 此处按 self.calendar 对齐, 与 rs_s 一致; 用 stock 自身日历版做形态掩码。
            rs63_own = stock_ret63 - spy_ret63.reindex(close_s.index)
            # ⑥ RS 领先龙头: 63 日超额 ≥10% + 上升趋势 (valid 已含 uptrend&liquid&atr)
            rsl = valid & (rs63_own >= 0.10)
            rsl_score = (50 + rs63_own.mul(100).clip(upper=50)).clip(0, 100)
            # ⑦ Minervini 趋势模板: 7 条满足 ≥6 (用 liquid&atr 作硬门, 趋势项计入打分)
            low_52w_s = close_s.rolling(252, min_periods=60).min()
            ma200_slope_up = ma200 > ma200.shift(21)
            tt_checks = (
                (close_s > ma50).astype(int)
                + (close_s > ma200).astype(int)
                + (ma50 > ma200).astype(int)
                + ma200_slope_up.astype(int)
                + ((close_s / low_52w_s - 1) > 0.30).astype(int)
                + ((1 - close_s / high_52w) < 0.25).astype(int)
                + (rs63_own > 0).astype(int)
            )
            tt_gate = liquid & atr_ok
            tt = tt_gate & (tt_checks >= 6)
            tt_score = (tt_checks / 7 * 100).clip(0, 100)

            # ---- 2026-12-06 预注册修订 ----
            # pullback_atr: 同 pullback_ma, 但「近均线」按 1×ATR 量, 不是固定 3% (高波动股 3% 不到 1 天波幅)
            near_atr = pd.concat([(close_s - ma20).abs(), (close_s - ma50).abs()], axis=1).min(axis=1) / atr14
            pba = valid & (near_atr <= 1.0) & rsi14.between(35, 55)
            pba_score = ((1.0 - near_atr).clip(lower=0) * 60
                         + (1 - (rsi14 - 42).abs() / 20) * 40).clip(0, 100)
            # snapback_v2: 不要求 >200MA; 离 52 周高 ≥25% + 昨日 RSI ≤30 + 今日收盘 > 昨日最高 (止跌确认)
            rsi_prev = rsi14.shift(1)
            sb2 = (liquid & atr_ok & (pct_from_high >= 0.25) & (rsi_prev <= 30)
                   & (close_s > df["high"].shift(1)))
            sb2_score = ((32 - rsi_prev) / 32 * 100).clip(0, 100)
            self.signals["pullback_atr"][sym] = (_re(pba.astype(float)), _re(pba_score))
            self.signals["snapback_v2"][sym] = (_re(sb2.astype(float)), _re(sb2_score))

            self.symbols.append(sym)
            self.open[sym] = _re(df["open"])
            self.high[sym] = _re(df["high"])
            self.low[sym] = _re(df["low"])
            self.close[sym] = _re(close_s)
            self.atr14[sym] = _re(atr14)
            self.atr_pct[sym] = _re(atr14 / close_s)
            self.rs63[sym] = rs63.to_numpy(dtype=float)
            self.signals["pullback_ma"][sym] = (_re(pb.astype(float)), _re(pb_score))
            self.signals["breakout_volume"][sym] = (_re(bo.astype(float)), _re(bo_score))
            self.signals["oversold_snapback"][sym] = (_re(os_mask.astype(float)), _re(os_score))
            self.signals["volume_shock2x"][sym] = (_re(vs2.astype(float)), _re(vs_score))
            self.signals["volume_shock3x"][sym] = (_re(vs3.astype(float)), _re(vs_score))
            self.signals["near_52w_high5"][sym] = (_re(n52_5.astype(float)), _re(n52_score))
            self.signals["near_52w_high10"][sym] = (_re(n52_10.astype(float)), _re(n52_score))
            self.signals["gap_drift5"][sym] = (_re(gd5.astype(float)), _re(gd_score))
            self.signals["gap_drift7"][sym] = (_re(gd7.astype(float)), _re(gd_score))
            self.signals["rs_leader"][sym] = (_re(rsl.astype(float)), _re(rsl_score))
            self.signals["trend_template"][sym] = (_re(tt.astype(float)), _re(tt_score))
            self.onm21[sym] = _re(onm)
            self.vp_overhead[sym] = _re(pd.Series(_volume_overhead(df), index=df.index))
            self.avwap_gap[sym] = _re(_avwap_gap(df, gap_open, vol_ratio))
            # ④ 市场宽度: 站上 200 日线的标的占比
            above = _re((close_s > ma200).astype(float))
            self._breadth_num += np.nan_to_num(above, nan=0.0)
            self._breadth_den += (~np.isnan(above)).astype(float)

        # ---- V1 阈值: 截至当日所有历史突破信号的上方套牢盘占比「累计中位数」(只用过去, 无前视) ----
        import bisect

        hist_vals: list = []
        self.vp_thresh = np.full(n, np.nan)
        bo_masks = self.signals["breakout_volume"]
        for i in range(n):
            if hist_vals:
                self.vp_thresh[i] = hist_vals[len(hist_vals) // 2]
            for sym, (mask, _s) in bo_masks.items():
                if mask[i] == 1.0:
                    v = self.vp_overhead[sym][i]
                    if not np.isnan(v):
                        bisect.insort(hist_vals, v)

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

        with np.errstate(invalid="ignore", divide="ignore"):
            self.breadth = np.where(self._breadth_den > 0,
                                    self._breadth_num / self._breadth_den, np.nan)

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
                      sector_top_k: int | None = None,
                      min_atr_pct: float | None = None,
                      vp_filter: bool = False, avwap_filter: bool = False) -> List[dict]:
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
                if min_atr_pct is not None:
                    ap = self.atr_pct[sym][i]
                    if np.isnan(ap) or ap < min_atr_pct:
                        continue
                if vp_filter and key == "breakout_volume":
                    ov, th = self.vp_overhead[sym][i], self.vp_thresh[i]
                    if np.isnan(ov) or (not np.isnan(th) and ov > th):
                        continue
                if avwap_filter:
                    ag = self.avwap_gap[sym][i]
                    if not np.isnan(ag) and ag < 0:
                        continue
                if sector_top_k:
                    ranks = self.sector_rank.get(self.sectors.get(sym, "Unknown"))
                    if ranks is None or ranks[i] > sector_top_k:
                        continue
                prev = best.get(sym)
                if prev is None or score[i] > prev["score"]:
                    onm_arr = self.onm21.get(sym)
                    onm_v = None if onm_arr is None or np.isnan(onm_arr[i]) else float(onm_arr[i])
                    best[sym] = {"symbol": sym, "setup": key, "score": float(score[i]),
                                 "rs63": None if np.isnan(rs) else float(rs),
                                 "onm": onm_v,
                                 "signal_close": float(self.close[sym][i]),
                                 "atr": float(self.atr14[sym][i]),
                                 "sector": self.sectors.get(sym, "Unknown")}
        if rank_by == "rs":
            key_fn = lambda c: (c["rs63"] if c["rs63"] is not None else -9)  # noqa: E731
        elif rank_by == "onm":  # ③ Lou-Polk 隔夜动量排序
            key_fn = lambda c: (c["onm"] if c["onm"] is not None else -9)  # noqa: E731
        else:
            key_fn = lambda c: c["score"]  # noqa: E731
        return sorted(best.values(), key=key_fn, reverse=True)


def _volume_overhead(df: pd.DataFrame, window: int = 120, band: float = 0.10) -> np.ndarray:
    """日线近似的成交量分布: 每日成交量均匀摊到 [low, high], 求近 window 日里落在
    [close_t, (1+band)×close_t] 的成交量占比 = 上方 band 内的套牢盘。数据不足为 NaN。
    注意: 真 Volume Profile 需分时数据, 这里是日线近似, 窗口长时误差可接受。"""
    from numpy.lib.stride_tricks import sliding_window_view as swv

    lo = df["low"].to_numpy(dtype=float)
    hi = df["high"].to_numpy(dtype=float)
    vol = df["volume"].to_numpy(dtype=float)
    cl = df["close"].to_numpy(dtype=float)
    n = len(df)
    out = np.full(n, np.nan)
    if n < window:
        return out
    L, H, V = swv(lo, window), swv(hi, window), swv(vol, window)  # (n-w+1, w)
    c = cl[window - 1:][:, None]
    top = c * (1 + band)
    span = H - L
    overlap = np.clip(np.minimum(H, top) - np.maximum(L, c), 0, None)
    with np.errstate(invalid="ignore", divide="ignore"):
        frac = np.where(span > 0, overlap / span, ((L >= c) & (L <= top)).astype(float))
        tot = np.nansum(V, axis=1)
        res = np.where(tot > 0, np.nansum(V * frac, axis=1) / tot, np.nan)
    out[window - 1:] = res
    return out


def _avwap_gap(df: pd.DataFrame, gap_open: pd.Series, vol_ratio: pd.Series,
               max_age: int = 60) -> pd.Series:
    """锚定 VWAP: 锚 = 最近一次 |跳空| ≥5% 且量 ≥3×50 日均量 的事件日 (≈财报/重大公告),
    从锚日起累计 典型价×量 / 量。返回 close/AVWAP - 1; 锚超过 max_age 日或无锚 = NaN。"""
    event = ((gap_open.abs() >= 0.05) & (vol_ratio >= 3.0)).fillna(False).to_numpy()
    seg = np.cumsum(event)
    tp = ((df["high"] + df["low"] + df["close"]) / 3).to_numpy(dtype=float)
    vol = df["volume"].to_numpy(dtype=float)
    pv = pd.Series(tp * vol).groupby(seg).cumsum().to_numpy()
    vv = pd.Series(vol).groupby(seg).cumsum().to_numpy()
    idx = np.arange(len(df))
    last_event = pd.Series(np.where(event, idx, np.nan)).ffill().to_numpy()
    age = idx - last_event
    with np.errstate(invalid="ignore", divide="ignore"):
        avwap = pv / vv
        gap = df["close"].to_numpy(dtype=float) / avwap - 1
    gap[(seg == 0) | np.isnan(age) | (age > max_age)] = np.nan
    return pd.Series(gap, index=df.index)
