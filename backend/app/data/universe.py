"""选股宇宙与行业映射 —— 移植自 RH-SwingTrade engine/app/bars_store.py 的宇宙部分。

宇宙 = 数据库现有 795 个标的（v1 已按 S&P500 + NASDAQ 大中盘质量门构建）
     + 每周从 GitHub CSV 刷新 S&P 500 成分及 GICS 行业（kv 缓存）。
"""

from __future__ import annotations

import logging

import time
from typing import Dict, List

from ..core import db

log = logging.getLogger("swing2.universe")

_SP500_KV = "sp500_universe"
_SP500_SECTORS_KV = "sp500_sectors"
_BLACKLIST_KV = "symbol_blacklist"
_SP500_CSV = (
    "https://raw.githubusercontent.com/datasets/s-and-p-500-companies/main/data/constituents.csv",
    "https://raw.githubusercontent.com/datasets/s-and-p-500-companies/master/data/constituents.csv",
)
_FALLBACK = ["AAPL", "MSFT", "NVDA", "AMZN", "GOOGL", "META", "AVGO", "TSLA", "JPM",
             "WMT", "UNH", "XOM", "JNJ", "PG", "HD", "KO", "CVX", "CAT", "GE", "SPY"]


def _fetch_sp500_rows() -> List[dict]:
    import csv
    import io

    import requests

    for url in _SP500_CSV:
        try:
            r = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=30)
            if r.ok:
                return list(csv.DictReader(io.StringIO(r.text)))
        except Exception:  # noqa: BLE001
            continue
    return []


def sp500_universe(refresh_days: float = 7.0) -> List[str]:
    """当前 S&P 500 成分（kv 缓存, 周刷新）。失败时退回缓存, 再退回离线小清单。"""
    cached = db.get_kv(_SP500_KV) or {}
    if cached.get("tickers") and (time.time() - cached.get("ts", 0)) < refresh_days * 86400:
        return cached["tickers"]
    rows = _fetch_sp500_rows()
    tickers = [(r.get("Symbol") or "").replace(".", "-").strip() for r in rows]
    tickers = [t for t in tickers if t]
    if tickers:
        db.set_kv(_SP500_KV, {"tickers": tickers, "ts": time.time()})
        return tickers
    return cached.get("tickers") or list(_FALLBACK)


def sectors(refresh_days: float = 30.0) -> Dict[str, str]:
    """{TICKER: GICS sector}, 月刷新缓存。不可用时返回缓存/空 map（上层跳过行业上限）。"""
    cached = db.get_kv(_SP500_SECTORS_KV) or {}
    if cached.get("map") and (time.time() - cached.get("ts", 0)) < refresh_days * 86400:
        return {**HIGH_VOL_SEED, **cached["map"]}
    rows = _fetch_sp500_rows()
    m: Dict[str, str] = {}
    for r in rows:
        sym = (r.get("Symbol") or "").replace(".", "-").strip().upper()
        sec = (r.get("Sector") or r.get("GICS Sector") or "").strip()
        if sym:
            m[sym] = sec or "Unknown"
    if m:
        db.set_kv(_SP500_SECTORS_KV, {"map": m, "ts": time.time()})
        return {**HIGH_VOL_SEED, **m}
    return {**HIGH_VOL_SEED, **(cached.get("map") or {})}


# 高流动高波动种子池 (2026-12 重构): 不在 S&P 500 里、但成交额/波动常年居前的名字
# (纳指成长/ADR/加密/中概/热门主题)。只决定「拉哪些数据」, 真正的入池由
# momentum.liquid_volatile_pool 每周按 bars 动态计算 (成交额+ATR% 门槛)。
# 诚实声明: 名单是当下视角挑的, 回测存在幸存者偏差, 远期窗口只作方向参考。
HIGH_VOL_SEED: Dict[str, str] = {
    # 半导体 / AI 硬件
    "ARM": "Information Technology", "TSM": "Information Technology", "ASML": "Information Technology",
    "MRVL": "Information Technology", "ALAB": "Information Technology", "CRDO": "Information Technology",
    "AMKR": "Information Technology", "WOLF": "Information Technology", "IONQ": "Information Technology",
    "RGTI": "Information Technology", "QBTS": "Information Technology", "NBIS": "Information Technology",
    "CRWV": "Information Technology", "VRT": "Industrials", "CLS": "Information Technology",
    # 软件 / 互联网 / 成长
    "SNOW": "Information Technology", "MDB": "Information Technology", "NET": "Information Technology",
    "SHOP": "Information Technology", "U": "Information Technology", "PATH": "Information Technology",
    "AFRM": "Financials", "SOFI": "Financials", "UPST": "Financials", "RBLX": "Communication Services",
    "RDDT": "Communication Services", "SNAP": "Communication Services", "PINS": "Communication Services",
    "SPOT": "Communication Services", "ROKU": "Communication Services", "DUOL": "Consumer Discretionary",
    "APP": "Information Technology", "CVNA": "Consumer Discretionary", "DKNG": "Consumer Discretionary",
    "CHWY": "Consumer Discretionary", "ETSY": "Consumer Discretionary",
    # 加密 / 券商
    "COIN": "Financials", "MSTR": "Information Technology", "HOOD": "Financials", "MARA": "Financials",
    "RIOT": "Financials", "CLSK": "Financials", "HUT": "Financials", "IREN": "Financials",
    "CIFR": "Financials", "GLXY": "Financials", "CRCL": "Financials",
    # 电动车 / 出行 / 航天
    "RIVN": "Consumer Discretionary", "LCID": "Consumer Discretionary", "NIO": "Consumer Discretionary",
    "XPEV": "Consumer Discretionary", "LI": "Consumer Discretionary", "JOBY": "Industrials",
    "ACHR": "Industrials", "RKLB": "Industrials", "ASTS": "Communication Services", "LUNR": "Industrials",
    # 中概 / ADR
    "BABA": "Consumer Discretionary", "PDD": "Consumer Discretionary", "JD": "Consumer Discretionary",
    "BIDU": "Communication Services", "SE": "Consumer Discretionary", "MELI": "Consumer Discretionary",
    "NU": "Financials", "GRAB": "Industrials",
    # 能源 / 核电 / 电力主题
    "OKLO": "Utilities", "SMR": "Industrials", "CCJ": "Energy", "LEU": "Energy", "BE": "Industrials",
    "FSLR": "Information Technology", "ENPH": "Information Technology", "RUN": "Industrials",
    "PLUG": "Industrials", "TLN": "Utilities",
    # 生物科技 / 医疗 (高事件风险)
    "MRNA": "Health Care", "HIMS": "Health Care", "VKTX": "Health Care", "CRSP": "Health Care",
    "TEM": "Health Care", "RXRX": "Health Care",
    # 其他高换手
    "GME": "Consumer Discretionary", "AMC": "Communication Services", "CELH": "Consumer Staples",
    "SOUN": "Information Technology", "BBAI": "Information Technology", "AI": "Information Technology",
    "OPEN": "Real Estate", "MP": "Materials",
}

# 板块/主题 ETF: 不交易, 只用于板块强弱 (技术面主题雷达, 与新闻主题互相印证)
THEME_ETFS: Dict[str, str] = {
    "SMH": "半导体", "IGV": "软件", "XBI": "生物科技", "XLE": "能源", "XLF": "金融",
    "XLU": "公用/电力", "XLI": "工业", "XLY": "可选消费", "XLV": "医疗", "XLK": "科技",
    "KRE": "地区银行", "ITA": "军工航天", "TAN": "太阳能", "URA": "铀/核电", "GDX": "金矿",
    "ARKK": "高成长", "KWEB": "中概互联", "IBIT": "比特币", "BLOK": "区块链", "QQQ": "纳指100",
    "IWM": "小盘股",
}


_LISTED_KV = "listed_symbols"
_SWING_KV = "swing_universe"


def listed_symbols(refresh_days: float = 7.0) -> List[str]:
    """全美上市普通股代码 (nasdaqtrader 官方目录: nasdaqlisted + otherlisted), 去 ETF/测试票/
    权证/优先股/单位。kv 周缓存; 拉不到退回缓存。"""
    cached = db.get_kv(_LISTED_KV) or {}
    if cached.get("symbols") and (time.time() - cached.get("ts", 0)) < refresh_days * 86400:
        return cached["symbols"]
    import requests

    out: list = []
    try:
        for url, sym_col, etf_col, test_col in (
            ("https://www.nasdaqtrader.com/dynamic/SymDir/nasdaqlisted.txt", 0, 6, 3),
            ("https://www.nasdaqtrader.com/dynamic/SymDir/otherlisted.txt", 0, 4, 6),
        ):
            r = requests.get(url, timeout=30)
            r.raise_for_status()
            for line in r.text.splitlines()[1:]:
                f = line.split("|")
                if len(f) <= max(sym_col, etf_col, test_col) or line.startswith("File Creation"):
                    continue
                sym, name = f[sym_col].strip(), f[1].lower()
                if f[etf_col] == "Y" or f[test_col] == "Y" or not sym:
                    continue
                if any(ch in sym for ch in "$.^") or len(sym) > 5:
                    continue
                if any(w in name for w in ("warrant", "preferred", " unit", "rights", "notes due",
                                           "depositary shares representing")):
                    continue
                out.append(sym.replace(".", "-"))
    except Exception:  # noqa: BLE001
        return cached.get("symbols") or []
    out = sorted(set(out))
    if out:
        db.set_kv(_LISTED_KV, {"symbols": out, "ts": time.time()})
    return out or cached.get("symbols") or []


def swing_universe() -> List[str]:
    """波段观察池的数据范围: scripts/expand_universe.py 按成交额筛出的全市场名单 (kv)。"""
    return (db.get_kv(_SWING_KV) or {}).get("symbols", [])


def set_swing_universe(symbols: List[str], meta: dict | None = None) -> None:
    db.set_kv(_SWING_KV, {"symbols": sorted(set(symbols)), "ts": time.time(), **(meta or {})})


def main_whitelist() -> set:
    """主策略/龙头影子/回测默认宇宙 = 白名单: 当前 S&P 500 (+ 种子池, 若开关打开) + SPY。
    2026-12 改白名单: 观察池扩到全市场后, 黑名单式排除会把新标的漏进主 Phase 2 纸面轨道。"""
    from .. import config

    wl = set(sp500_universe()) | {"SPY"}
    if config.MAIN_INCLUDE_HIGH_VOL_SEED:
        wl |= set(HIGH_VOL_SEED)
    return wl


def main_exclusions() -> set:
    """主策略/龙头影子/回测默认宇宙要排除的代码: 主题 ETF (只看不买)、QQQ,
    以及不在 S&P 500 里的种子池名字 (MAIN_INCLUDE_HIGH_VOL_SEED=false 时)。
    种子池在通过回测闸门前不得进入主 Phase 2 纸面轨道 (零污染原则)。"""
    from .. import config

    out = set(THEME_ETFS) | {"QQQ"}
    if not config.MAIN_INCLUDE_HIGH_VOL_SEED:
        sp = set(sp500_universe())
        out |= {s for s in HIGH_VOL_SEED if s not in sp}
    return out


def filter_main(all_bars: dict) -> dict:
    """只保留主策略白名单 (main_whitelist), 再去 ETF/指数。SPY 保留。"""
    wl = main_whitelist() - main_exclusions() | {"SPY"}
    return {k: v for k, v in all_bars.items() if k in wl}


def blacklist() -> set:
    """退市/坏数据标的黑名单 (kv)。历史 bars 保留 (回测要用), 只从今后的
    扫描宇宙和数据拉取里剔除 —— 退市票每天在 provider 链里反复重试报错。"""
    return set((db.get_kv(_BLACKLIST_KV) or {}).get("symbols", []))


def add_to_blacklist(symbol: str, reason: str = "") -> None:
    cur = db.get_kv(_BLACKLIST_KV) or {}
    symbols = set(cur.get("symbols", []))
    symbols.add(symbol.upper())
    reasons = cur.get("reasons", {})
    reasons[symbol.upper()] = reason
    db.set_kv(_BLACKLIST_KV, {"symbols": sorted(symbols), "reasons": reasons,
                              "ts": time.time()})


def most_actives(count: int = 50) -> List[str]:
    """Yahoo「成交量最大」榜 (普通股, 价 ≥ POOL_MIN_PRICE)。盘前用来补进新上市的热门股 ——
    全市场按成交额筛 (expand_universe) 是偶尔跑的, 新股 (如 2026-11 上市的 ANT) 会漏。失败返回 []。"""
    import requests

    from .. import config

    try:
        r = requests.get("https://query1.finance.yahoo.com/v1/finance/screener/predefined/saved",
                         params={"scrIds": "most_actives", "count": count},
                         headers={"User-Agent": "Mozilla/5.0"}, timeout=15)
        r.raise_for_status()
        quotes = r.json()["finance"]["result"][0]["quotes"]
    except Exception as exc:  # noqa: BLE001
        log.warning("most_actives failed: %s", exc)
        return []
    out = [q["symbol"] for q in quotes
           if q.get("quoteType") == "EQUITY" and (q.get("regularMarketPrice") or 0) >= config.POOL_MIN_PRICE
           and q.get("symbol") and "." not in q["symbol"]]
    from ..core import db

    db.set_kv("most_actives_latest", {"symbols": out, "raw_n": len(quotes)})
    return out


def scan_universe() -> List[str]:
    """扫描宇宙 = 数据库现有全部标的（v1 已质量门控）∪ 当前 S&P 500, 减黑名单。"""
    from . import bars

    in_db = bars.symbols_in_db()
    sp = sp500_universe()
    bl = blacklist()
    etfs = set(THEME_ETFS)
    return [s for s in dict.fromkeys([*in_db, *sp, *HIGH_VOL_SEED]) if s not in bl and s not in etfs]
