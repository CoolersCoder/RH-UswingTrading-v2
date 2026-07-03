"""集中式环境配置。所有可调参数一处定义，其余模块只 import 这里。

约定（沿用 v1）: 数值型风控参数设为 0 表示关闭该项检查。
"""

from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

REPO_ROOT = Path(__file__).resolve().parents[2]
load_dotenv(REPO_ROOT / ".env")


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

# ---- 可选 AI / 通知 ----
OPENROUTER_API_KEY = _str("OPENROUTER_API_KEY")
OPENROUTER_MODEL = _str("OPENROUTER_MODEL", "deepseek/deepseek-chat")
NOTIFY_SMTP_HOST = _str("NOTIFY_SMTP_HOST")
NOTIFY_SMTP_PORT = _int("NOTIFY_SMTP_PORT", 587)
NOTIFY_SMTP_USER = _str("NOTIFY_SMTP_USER")
NOTIFY_SMTP_PASS = _str("NOTIFY_SMTP_PASS")
NOTIFY_EMAIL_FROM = _str("NOTIFY_EMAIL_FROM")
NOTIFY_EMAIL_TO = _str("NOTIFY_EMAIL_TO")


def halt_default() -> bool:
    return _flag(HALT_TRADING_ENV, False)


def is_paper() -> bool:
    """精确匹配 paper 主机 —— 其它一律视为实盘（fail-safe, v1 约定）。"""
    return APCA_BASE_URL.rstrip("/").endswith("paper-api.alpaca.markets")
