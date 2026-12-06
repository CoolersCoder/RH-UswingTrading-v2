"""回测参数对象。默认值与 .env 的实盘默认一致（config 是实盘, 这里是研究）。"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class BtParams:
    start: str = "2014-01-01"
    end: str = "2026-07-01"
    starting_equity: float = 100_000.0
    risk_pct: float = 0.006
    max_positions: int = 8
    max_new_per_day: int = 3
    max_position_pct: float = 0.15
    max_sector_positions: int = 2
    max_gross_exposure: float = 0.80
    t1_r: float = 1.0
    t2_r: float = 2.0
    t1_frac: float = 0.5  # 0 = 不分批, 单目标 t2_r
    time_stop_days: int = 3
    stop_mult_pullback: float = 1.5
    stop_mult_breakout: float = 2.0
    stop_mult_snapback: float = 2.5  # 均值回归需要更宽止损（回调可以更深）
    gap_skip_pct: float = 0.02
    gap_skip_strong_pct: float | None = None  # 强票专用跳空阈值 (None=与全局相同, 即不给强票开后门)
    gap_strong_min_rs: float = 0.10  # 63日 RS ≥ 此值算「强票热票」, 适用上面的放宽阈值
    gap_limit_retry: bool = False  # 向上跳空超阈值不放弃, 改挂当日限价 @ signal_close*(1+阈值); 回落触及按限价成交, 向下跳空仍放弃
    cost_bps: float = 10.0
    min_price: float = 20.0
    min_dollar_vol: float = 50e6
    min_share_vol: float = 0
    require_trend: bool = True  # False = 形态去掉趋势前提  # 20 日均成交量 (股) 门槛
    dist_throttle: int = 5
    allowed_setups: tuple = ("pullback_ma", "breakout_volume")
    min_rs: float | None = None  # 只做 63 日 RS ≥ min_rs 的强势股 (None = 不过滤)
    sector_top_k: int | None = None  # 只在行业动量前 K 名的行业里选 (None = 不过滤)
    breadth_floor: float | None = None  # 宇宙站上200日线占比低于此值 → risk_on 降档 (None=关)
    regime_filter: bool = True  # False = 完全不看大盘状态, 永远 risk_on
    spy200_gate: bool = True  # False = SPY 破 200 日线不再禁入场, 降为 caution (只做低吸, 仓位减半)
    stop_gap_fill: bool = True  # 跳空击穿止损按开盘价成交 (False=旧口径按止损价, 仅用于复现历史数字)
    universe: str = "sp500"  # 'sp500' = 当前 S&P 500 成分 | 'sp500+seed' = 再加 HIGH_VOL_SEED (幸存者偏差更重)
    vp_filter: bool = False  # V1: 放量突破只在上方套牢盘 < 历史中位数时入场
    avwap_filter: bool = False  # V2: 价格在锚定 VWAP (跳空放量事件日起) 下方的候选剔除
    time_stop_after_t1: bool = True  # False = 已到 T1 的余仓不受时间止损 (让赢家跑, 只靠移动止损出场)
    scale_in_frac: float | None = None  # 分批建仓: 首仓比例 (None=一次买满); 余量在跌 scale_in_atr×ATR 时限价加仓, 止损不动, 总风险不超一次买满
    scale_in_atr: float = 1.0
    trail_atr_after_t1: float | None = None  # V3: T1 后取消 T2, 改 k×ATR 移动止损 (None=关)
    min_atr_pct: float | None = None  # 高波动池: ATR14/close ≥ 此值才入选 (None=不过滤; 2026-12 重构)
    rank_by: str = "score"  # 'score' = setup 强度 | 'rs' = 相对强度动量 (v1 验证的排序)

    def to_dict(self) -> dict:
        return {k: (list(v) if isinstance(v, tuple) else v) for k, v in self.__dict__.items()}
