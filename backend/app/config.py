"""集中式环境配置。所有可调参数一处定义，其余模块只 import 这里。

约定（沿用 v1）: 数值型风控参数设为 0 表示关闭该项检查。
"""

from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

REPO_ROOT = Path(__file__).resolve().parents[2]
load_dotenv(REPO_ROOT / ".env")

try:
    VERSION = (REPO_ROOT / "VERSION").read_text().strip()
except OSError:
    VERSION = "dev"


def _flag(name: str, default: bool = False) -> bool:
    raw = os.getenv(name, "").strip().lower()
    if raw == "":
        return default
    return raw in ("1", "true", "yes", "on")


def _num(name: str, default: float) -> float:
    raw = os.getenv(name, "")
    if raw is None or raw.strip() == "":
        return float(default)
    try:
        return float(raw)
    except ValueError:
        return float(default)


def _int(name: str, default: int) -> int:
    return int(_num(name, default))


def _str(name: str, default: str = "") -> str:
    return os.getenv(name, default).strip() or default


# ---- 服务 ----
APP_PORT = _int("APP_PORT", 8500)
WEB_PORT = _int("WEB_PORT", 8501)
DB_PATH = str(REPO_ROOT / _str("DB_PATH", "data/swing2.db"))
API_TOKEN = _str("SWING2_API_TOKEN", "")
CORS_ORIGINS = [o.strip() for o in _str("SWING2_CORS_ORIGINS", "http://localhost:8501").split(",") if o.strip()]

# ---- 券商 (Alpaca; 专用 paper 账户, 严禁复用 RH-SwingTrade 的账户) ----
APCA_API_KEY = _str("APCA_API_KEY")
APCA_API_SECRET = _str("APCA_API_SECRET")
APCA_BASE_URL = _str("APCA_BASE_URL", "https://paper-api.alpaca.markets")
ALLOW_LIVE_TRADING = _flag("ALLOW_LIVE_TRADING", False)
ALPACA_DATA_FEED = _str("ALPACA_DATA_FEED", "iex")

# ---- 模式 ----
REGIME_FILTER_ENABLED = _flag("REGIME_FILTER_ENABLED", True)  # false = 完全不看大盘状态, 永远全额部署含突破
REGIME_SPY200_GATE = _flag("REGIME_SPY200_GATE", True)  # SPY 破 200 日线禁新入场; false = 降为 caution
TRADE_MODE = _str("TRADE_MODE", "confirm")  # auto (纸面阶段) | confirm (半自动)

# ---- 风控 (0 = 关闭该项) ----
HALT_TRADING_ENV = "HALT_TRADING"  # 运行时可变, 经 db.kv 落地; env 仅作初始值
RISK_PER_TRADE_PCT = _num("RISK_PER_TRADE_PCT", 0.006)
MAX_CONCURRENT_POSITIONS = _int("MAX_CONCURRENT_POSITIONS", 8)
MAX_NEW_ENTRIES_PER_DAY = _int("MAX_NEW_ENTRIES_PER_DAY", 3)
MAX_POSITION_PCT = _num("MAX_POSITION_PCT", 0.15)
MAX_SECTOR_POSITIONS = _int("MAX_SECTOR_POSITIONS", 2)
MAX_GROSS_EXPOSURE_PCT = _num("MAX_GROSS_EXPOSURE_PCT", 0.80)
MAX_ORDER_NOTIONAL = _num("MAX_ORDER_NOTIONAL", 25000)
DAILY_LOSS_SOFT_PCT = _num("DAILY_LOSS_SOFT_PCT", 0.02)
DAILY_LOSS_HARD_PCT = _num("DAILY_LOSS_HARD_PCT", 0.035)

# ---- 策略 (默认值 = Phase 1 网格的最佳诚实配置: all3 / T1=0.75R / T2=2R / 5天时停) ----
STOP_ATR_MULT_PULLBACK = _num("STOP_ATR_MULT_PULLBACK", 1.5)
STOP_ATR_MULT_BREAKOUT = _num("STOP_ATR_MULT_BREAKOUT", 2.0)
STOP_ATR_MULT_SNAPBACK = _num("STOP_ATR_MULT_SNAPBACK", 2.5)
TARGET1_R = _num("TARGET1_R", 0.75)
TARGET2_R = _num("TARGET2_R", 2.0)
TIME_STOP_DAYS = _int("TIME_STOP_DAYS", 5)
ENTRY_GAP_SKIP_PCT = _num("ENTRY_GAP_SKIP_PCT", 0.02)
MIN_PRICE = _num("MIN_PRICE", 20.0)
MIN_DOLLAR_VOL = _num("MIN_DOLLAR_VOL", 50_000_000)

# ---- 大盘状态 ----
REGIME_DIST_DAY_THROTTLE = _int("REGIME_DIST_DAY_THROTTLE", 5)

# ---- 日线数据源降级链 (yfinance 有限流风险 → databento 全市场量 → alpaca 只存价格) ----
DAILY_BARS_PROVIDERS = [s.strip() for s in
                        _str("DAILY_BARS_PROVIDERS", "yfinance,databento,alpaca").split(",") if s.strip()]
DATABENTO_API_KEY = _str("DATABENTO_API_KEY")
DATABENTO_DATASET = _str("DATABENTO_DATASET", "EQUS.SUMMARY")

# ---- 财报/开盘闸/相关性 (赢面加固) ----
FINNHUB_API_KEY = _str("FINNHUB_API_KEY")
EARNINGS_BLACKOUT_DAYS = _int("EARNINGS_BLACKOUT_DAYS", 5)  # 财报前 N 天不入场 (0=关)
EARNINGS_EXIT_ENABLED = _flag("EARNINGS_EXIT_ENABLED", True)  # 财报前一天 15:50 强平持仓
EARNINGS_ALERT_DAYS = _int("EARNINGS_ALERT_DAYS", 14)  # 财报提醒窗口 (日历日): 窗口内生成 AI 财报简报
OPEN_GAP_VETO_PCT = _num("OPEN_GAP_VETO_PCT", 0.01)  # SPY 低开超此值 → 当日禁入场
MAX_PAIRWISE_CORR = _num("MAX_PAIRWISE_CORR", 0.70)  # 候选与持仓 63 日相关性上限
SECTOR_TOP_K = _int("SECTOR_TOP_K", 3)  # 只在行业动量前 K 名的行业选股 (0=关); 回测验证 +40% 期望
MACRO_EVENT_VETO = _flag("MACRO_EVENT_VETO", True)  # FOMC/CPI 事件日不开新仓
VIX_STRESS_RATIO = _num("VIX_STRESS_RATIO", 1.0)  # VIX/VIX3M ≥ 此值 = 期限倒挂压力 (0=关)

# ---- 可选 AI / 通知 ----
OPENROUTER_API_KEY = _str("OPENROUTER_API_KEY")
OPENROUTER_MODEL = _str("OPENROUTER_MODEL", "deepseek/deepseek-chat")
TAVILY_API_KEY = _str("TAVILY_API_KEY")  # 新闻检索兜底 (主源 DuckDuckGo 免密钥)
# 本地 LLM (OpenAI 兼容端点, 如 unsloth studio / llama.cpp)。配置了就优先于 OpenRouter。
LLM_BASE_URL = _str("LLM_BASE_URL").rstrip("/")
LLM_API_KEY = _str("LLM_API_KEY")
LLM_MODEL = _str("LLM_MODEL", "qwen4")
LLM_TIMEOUT = _num("LLM_TIMEOUT", 120)
LLM_DISABLE_THINKING = _flag("LLM_DISABLE_THINKING", True)  # Qwen 类思考模型: 关思考, 否则 token 全耗在推理上
# 新闻研判 (观察名单) 单独开思考: 推理过程丢弃, 只取最终 JSON 口径
# 用户每日 stockanalysis.com 快照 (data_YYYYMMDD.csv) 目录; 空 = 不接入
SA_DAILY_DIR = os.path.expanduser(os.getenv("SA_DAILY_DIR", "~/sa_daily/history"))
LLM_JUDGE_THINKING = _flag("LLM_JUDGE_THINKING", False)
LLM_REASONING_EFFORT = os.getenv("LLM_REASONING_EFFORT", "high")  # 服务端支持则生效; Qwen 模板无档位时靠 token 预算
LLM_JUDGE_MAX_TOKENS = _int("LLM_JUDGE_MAX_TOKENS", 6000)  # 思考+输出总预算
LLM_THINK_TIMEOUT = _num("LLM_THINK_TIMEOUT", 300)
LLM_JUDGE_BUDGET_S = _num("LLM_JUDGE_BUDGET_S", 2700)  # 观察名单研判总时长上限, 超出后余下标的退回不思考
NEWS_PROVIDER = _str("NEWS_PROVIDER", "duckduckgo")  # duckduckgo | tavily | off
# ---- 高流动高波动观察名单 (2026-12 重构; 观察轨道, 不下单) ----
WATCHLIST_N = _int("WATCHLIST_N", 10)
MAIN_INCLUDE_HIGH_VOL_SEED = _flag("MAIN_INCLUDE_HIGH_VOL_SEED", False)  # 种子池进主策略 (须先过回测闸门)  # 每日观察名单只数
POOL_MIN_PRICE = _num("POOL_MIN_PRICE", 10)
POOL_MIN_DOLLAR_VOL = _num("POOL_MIN_DOLLAR_VOL", 100e6)  # 20 日均成交额门槛 (2026-12 按「好公司做波动」改 $100M)
POOL_MIN_ATR_PCT = _num("POOL_MIN_ATR_PCT", 0.03)  # ATR14/close 门槛
POOL_MIN_MARKET_CAP = _num("POOL_MIN_MARKET_CAP", 0)  # 观察池市值下限 (美元); 0 = 不限. 市值查不到的一律剔除
NEWS_JUDGE_ENABLED = _flag("NEWS_JUDGE_ENABLED", True)
TRAIL_ATR_AFTER_T1 = _num("TRAIL_ATR_AFTER_T1", 0)  # >0: T1 后取消 T2, 余仓按 最高价-k×ATR 移动止损且不受时间止损; 0 = 固定 T2
TIER2_N = _int("TIER2_N", 10)  # 第二级「可买可不买」最多列几只 (超出每日新开上限的合格候选)
REQUIRE_TREND = _flag("REQUIRE_TREND", True)  # 形态的趋势前提 (回踩/突破要 价>50>200, 超跌要 >200MA); false = 去掉
MIN_ATR_PCT = _num("MIN_ATR_PCT", 0)  # 主策略 ATR14/close 下限; 0 = 不限
MIN_SHARE_VOL = _num("MIN_SHARE_VOL", 0)  # 主策略 20 日均成交量 (股) 门槛; 0 = 不限
POOL_MIN_SHARE_VOL = _num("POOL_MIN_SHARE_VOL", 0)  # 20 日均成交量 (股) 门槛; 0 = 不限
CATALYST_SCAN_N = _num("CATALYST_SCAN_N", 20)  # 潜力通道: 基本面未过的票里按波动取前 N 只做新闻研判
CATALYST_MAX = _num("CATALYST_MAX", 5)  # 潜力通道最多收录几只
FUND_FETCH_BUDGET_S = _num("FUND_FETCH_BUDGET_S", 900)  # 盘前单轮取基本面的时间预算 (秒); 缓存 7 天, 首轮之后基本全命中  # 观察名单逐只搜新闻 + 本地 LLM 研判
SENTINEL_MOVE_ATR = _num("SENTINEL_MOVE_ATR", 2.0)  # 持仓异动阈值 (×ATR); 0=关
NOTIFY_SMTP_HOST = _str("NOTIFY_SMTP_HOST")
NOTIFY_SMTP_PORT = _int("NOTIFY_SMTP_PORT", 587)
NOTIFY_SMTP_USER = _str("NOTIFY_SMTP_USER")
NOTIFY_SMTP_PASS = _str("NOTIFY_SMTP_PASS")
NOTIFY_EMAIL_FROM = _str("NOTIFY_EMAIL_FROM")
NOTIFY_EMAIL_TO = _str("NOTIFY_EMAIL_TO")
# 外部 dead man's switch (healthchecks.io 类): 每个健康监控 tick GET 一次此 URL,
# 外部服务超时未收到即告警。机器睡眠/断网时本机发不出邮件, 这是唯一可靠的失联告警。
HEARTBEAT_URL = _str("HEARTBEAT_URL")


def ai_enabled() -> bool:
    """有任一 LLM 后端可用 (本地优先, OpenRouter 兜底)。"""
    return bool(LLM_BASE_URL or OPENROUTER_API_KEY)


def halt_default() -> bool:
    return _flag(HALT_TRADING_ENV, False)


def is_paper() -> bool:
    """精确匹配 paper 主机 —— 其它一律视为实盘（fail-safe, v1 约定）。"""
    return APCA_BASE_URL.rstrip("/").endswith("paper-api.alpaca.markets")


def assert_production_safe() -> list[str]:
    """启动时的配置安全校验。致命组合直接抛异常拒绝启动, 可疑组合返回告警列表。

    (模式借鉴 UswingTrader config.assert_production_safe)
    """
    warnings: list[str] = []
    if not is_paper():
        if not ALLOW_LIVE_TRADING:
            raise RuntimeError(
                "APCA_BASE_URL 指向非 paper 主机但 ALLOW_LIVE_TRADING=false — 配置矛盾, 拒绝启动。"
            )
        if not API_TOKEN:
            raise RuntimeError("实盘模式必须设置 SWING2_API_TOKEN — 拒绝无鉴权实盘。")
        if TRADE_MODE == "auto":
            warnings.append("实盘 + TRADE_MODE=auto: 全自动实盘, 确认这是你要的。")
    if "*" in CORS_ORIGINS:
        warnings.append("CORS 允许 * — 任何网页都能调本 API。")
    if RISK_PER_TRADE_PCT > 0.02:
        warnings.append(f"单笔风险 {RISK_PER_TRADE_PCT*100:.1f}% > 2% — 远超设计值, 确认不是手滑。")
    if DAILY_LOSS_HARD_PCT and DAILY_LOSS_SOFT_PCT and DAILY_LOSS_HARD_PCT <= DAILY_LOSS_SOFT_PCT:
        warnings.append("硬熔断阈值 ≤ 软熔断阈值 — 层级颠倒。")
    return warnings
