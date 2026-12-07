"""单票基本面快照 (yfinance, 免 key) —— 波段观察池的「基本面好 / 有潜力」判定。

只用于观察名单 (当前快照, 非时点数据, 不能用于回测; 回测需 SEC 财报数据集)。
kv 缓存 7 天; 失败返回 {"error"}, 上层按「数据缺失 = 不入池」处理。
"""

from __future__ import annotations

import logging
import math
import time
from datetime import datetime, timedelta, timezone

from ..core import db

log = logging.getLogger("swing2.fundamentals")

_TTL = 7 * 86400

# 基本面门槛 (2026-12 决定: 成长为主 + 质量底线; 允许暂时不盈利, 但不能靠烧钱/增发撑着)
MIN_REV_GROWTH = 0.10   # 营收同比 (最近一季 yoy)
MIN_GROSS_MARGIN = 0.30  # 毛利率 (银行/保险等无毛利率的跳过此项)
MAX_DILUTION = 0.20     # 稀释后股本一年增幅 (2026-12-06 由 10% 放宽: INTC 因战略入股稀释 17% 被误挡)
# 经营现金流 TTM 必须 > 0


def _num(v):
    try:
        f = float(v)
        return None if math.isnan(f) else f
    except (TypeError, ValueError):
        return None


def get(symbol: str, refresh: bool = False) -> dict:
    sym = symbol.upper()
    key = f"fund-{sym}"
    cached = db.get_kv(key)
    if cached and not refresh and time.time() - cached.get("ts", 0) < _TTL:
        return cached
    try:
        from .yf_session import ticker

        tk = ticker(sym)
        info = tk.info or {}
        # 被限流/未授权时 yfinance 不抛异常, 而是返回近乎空的 info (401 Unauthorized) ——
        # 这种结果绝不能缓存, 否则整池被误判「基本面缺失」7 天。
        if not info.get("marketCap") and info.get("revenueGrowth") is None and not info.get("quoteType"):
            raise RuntimeError("yahoo quoteSummary 返回空数据 (多半是限流/未授权)")
        dilution = None
        ipo_ts = info.get("firstTradeDateEpochUtc") or info.get("firstTradeDateMilliseconds", 0) / 1000 or 0
        recent_ipo = bool(ipo_ts) and time.time() - float(ipo_ts) < 400 * 86400
        try:
            if recent_ipo:  # 上市不满 ~13 个月: 上市前后股本口径不同, 「稀释」是假象 (SPCX 算出 326%)
                raise ValueError("recent ipo")
            q = tk.quarterly_income_stmt
            if q is not None and "Diluted Average Shares" in q.index:
                s = q.loc["Diluted Average Shares"].dropna()
                if len(s) >= 5 and float(s.iloc[4]) > 0:
                    dilution = float(s.iloc[0]) / float(s.iloc[4]) - 1
        except Exception:  # noqa: BLE001
            pass
        ups = downs = 0
        try:
            ud = tk.upgrades_downgrades
            if ud is not None and len(ud):
                since = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=90)
                recent = ud[ud.index >= since]
                ups = int((recent["Action"] == "up").sum())
                downs = int((recent["Action"] == "down").sum())
        except Exception:  # noqa: BLE001
            pass
        out = {
            "symbol": sym, "name": info.get("shortName") or info.get("longName"),
            "sector": info.get("sector"), "industry": info.get("industry"),
            "market_cap": _num(info.get("marketCap")),
            "rev_growth": _num(info.get("revenueGrowth")),
            "earnings_growth": _num(info.get("earningsGrowth")),
            "gross_margin": _num(info.get("grossMargins")),
            "op_cashflow": _num(info.get("operatingCashflow")),
            "free_cashflow": _num(info.get("freeCashflow")),
            "dilution_yoy": round(dilution, 4) if dilution is not None else None,
            "rec_mean": _num(info.get("recommendationMean")),
            "n_analysts": info.get("numberOfAnalystOpinions"),
            "target_mean": _num(info.get("targetMeanPrice")),
            "upgrades_90d": ups, "downgrades_90d": downs, "net_upgrades_90d": ups - downs,
            "quote_type": info.get("quoteType"), "ts": time.time(),
        }
        db.set_kv(key, out)
        return out
    except Exception as exc:  # noqa: BLE001
        log.warning("fundamentals %s failed: %s", sym, exc)
        return cached or {"symbol": sym, "error": str(exc)}


def gate(f: dict) -> tuple[bool, list[str]]:
    """基本面门槛。返回 (是否通过, 不通过原因列表)。数据缺失按不通过 (毛利率除外)。"""
    if not f or f.get("error"):
        return False, ["基本面数据缺失"]
    why = []
    rg = f.get("rev_growth")
    if rg is None or rg < MIN_REV_GROWTH:
        why.append(f"营收增速{'缺失' if rg is None else f'{rg * 100:.0f}%'}<{MIN_REV_GROWTH * 100:.0f}%")
    gm = f.get("gross_margin")
    if gm is not None and gm < MIN_GROSS_MARGIN:
        why.append(f"毛利率{gm * 100:.0f}%<{MIN_GROSS_MARGIN * 100:.0f}%")
    ocf = f.get("op_cashflow")
    if ocf is None or ocf <= 0:
        why.append("经营现金流" + ("缺失" if ocf is None else "为负"))
    dl = f.get("dilution_yoy")
    if dl is not None and dl > MAX_DILUTION:
        why.append(f"一年稀释{dl * 100:.0f}%>{MAX_DILUTION * 100:.0f}%")
    return (not why), why


def market_cap(sym: str, fd: dict | None = None) -> float | None:
    """市值 (美元): 优先用户每日 stockanalysis 快照 (7 天内, 比 yfinance 7 天缓存新), 其次 yfinance。"""
    try:
        from . import sa_snapshots

        s = sa_snapshots.latest(sym)
        if s and s.get("market_cap"):
            return float(s["market_cap"])
    except Exception:  # noqa: BLE001
        log.warning("sa market_cap lookup failed for %s", sym, exc_info=True)
    c = (fd or {}).get("market_cap")
    return float(c) if c else None


def below_min_cap(symbols, funds: dict[str, dict], min_cap: float) -> dict[str, float | None]:
    """市值低于 min_cap 或查不到的 → {代码: 市值或 None}。min_cap<=0 时不过滤。"""
    if not min_cap or min_cap <= 0:
        return {}
    out = {}
    for s in symbols:
        c = market_cap(s, funds.get(s))
        if c is None or c < min_cap:
            out[s] = c
    return out


def _fresh(sym: str) -> bool:
    c = db.get_kv(f"fund-{sym.upper()}")
    return bool(c) and not c.get("error") and time.time() - c.get("ts", 0) < _TTL


def fetch_many(symbols: list[str], gap: float = 1.5, max_seconds: float | None = None) -> dict[str, dict]:
    """逐只串行取基本面 (Yahoo 对并发很敏感, 2026-12-05 6 线程并发直接 429 全灭)。
    缓存命中不发请求; 未命中的每只间隔 gap 秒; 遇 429 退避 60s 重试一次。
    max_seconds: 时间预算 (盘前作业里用), 超时剩余的标的本轮记为缺失, 下次继续补。"""
    t0 = time.time()
    out: dict[str, dict] = {}
    for sym in symbols:
        if _fresh(sym):
            out[sym] = db.get_kv(f"fund-{sym.upper()}")
            continue
        if max_seconds is not None and time.time() - t0 > max_seconds:
            out[sym] = {"symbol": sym, "error": "本轮时间预算用尽, 下次补"}
            continue
        f = get(sym)
        if f.get("error") and any(w in str(f.get("error")) for w in ("Too Many Requests", "空数据")):
            log.warning("yahoo 429, 退避 60s")
            time.sleep(60)
            f = get(sym)
        out[sym] = f
        time.sleep(gap)
    # 用户每日 stockanalysis 快照补分析师字段 (不写回缓存, 每次按最新快照补)
    try:
        from . import sa_snapshots

        out = {s: sa_snapshots.enrich(f, s) for s, f in out.items()}
    except Exception:  # noqa: BLE001
        log.warning("sa enrich failed", exc_info=True)
    return out
