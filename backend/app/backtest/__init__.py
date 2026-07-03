"""组合级回测包 —— v2 的 go/no-go 闸门。

模块分工:
- params.py     BtParams 参数对象
- precompute.py Precomputed: 全宇宙价格/指标/信号掩码按主日历向量化预计算（只算一次）
- portfolio.py  组合状态机: 梯子退出 + 仓位/行业/敞口约束的逐日模拟
- stats.py      统计口径: 期望R/PF/maxDD/多口径绿日率 + Monte Carlo
- service.py    对外服务: 全量跑+落库、walk-forward 多窗汇总与晋级判定

口径（诚实回测, 沿 UswingTrader 约定并升级为组合级）:
- 入场: 信号日收盘确认 → 次日开盘市价（跳空 >gap% 放弃）。
- 梯子: 止损(全仓) + T1(½仓, +T1_R); T1 成交 → 余仓止损改保本 + T2(+T2_R);
  时间止损: 第 time_stop_days 个交易日收盘平余仓。
- 同日判定保守: 止损优先; 每仓每日至多一次梯子状态迁移（OHLC 无法还原盘中次序）。
- t1_frac=0 退化为单目标模式（对拍 v1 规则: 2×ATR/3R/7天）。
"""

from .params import BtParams
from .precompute import Precomputed
from .portfolio import run_portfolio
from .service import run_and_store, walk_forward

__all__ = ["BtParams", "Precomputed", "run_portfolio", "run_and_store", "walk_forward"]
