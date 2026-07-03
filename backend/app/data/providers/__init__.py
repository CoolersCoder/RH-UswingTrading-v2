"""多源日线数据降级链 —— 移植自 RH-UswingTrader services/api/app/data/。

链序 (env DAILY_BARS_PROVIDERS, 默认 yfinance,databento,alpaca):
  1. yfinance  — 免费、复权、真实全市场量; 但有限流风险 → 重试+退避+熔断
  2. databento — EQUS.SUMMARY 全市场合并日线, 量能真实; 未复权 → 带拆股防护
  3. alpaca    — IEX 日线兜底; 量只占全市场 ~2-3% 会污染量能信号 → 只存价格, 量置 NULL

上一级没喂饱的标的自动流到下一级。任何一级整体失败不影响其余。
"""

from .chain import FallbackChain, get_chain

__all__ = ["FallbackChain", "get_chain"]
