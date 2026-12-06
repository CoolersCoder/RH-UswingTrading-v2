"""用户每日 stockanalysis.com 快照接入 (2026-12-06)。

来源: 用户自己的 ~/sa_daily 脚本每天生成 history/data_YYYYMMDD.csv (全市场 ~5500 只)。
用途 (只做补充, 不改规则):
  1. 分析师评级/覆盖家数/目标价空间 —— yfinance 缺这几项时补上 (Yahoo 限流常态);
  2. 给新闻研判多两个参考 (目标价空间、RS 评分);
  3. 逐日入库 = 「当时知道什么」的分析师历史 (免费源拿不到), 不受源目录 30 天清理影响。
技术指标/成交量不取 (按规则只用 bars 表自算)。读失败一律跳过, 不影响任何作业。
"""

from __future__ import annotations

import csv
import logging
import os
import re
from pathlib import Path

from .. import config
from ..core import db

log = logging.getLogger("swing2.sa")

_FILE = re.compile(r"data_(\d{4})(\d{2})(\d{2})\.csv$")
# 文字评级 → yfinance recommendationMean 口径 (1=强买 … 5=强卖)
RATING_MEAN = {"strong buy": 1.0, "buy": 2.0, "hold": 3.0, "sell": 4.0, "strong sell": 5.0}


def _f(v):
    try:
        return float(v) if v not in (None, "", "null") else None
    except ValueError:
        return None


def ingest(directory: str | None = None) -> dict:
    """把目录里新的/更新过的快照入库 (按文件 mtime 判重, 同日重跑覆盖)。返回 {files, rows}。"""
    d = Path(directory or config.SA_DAILY_DIR)
    if not d.is_dir():
        return {"files": 0, "rows": 0, "note": f"{d} 不存在"}
    done = db.get_kv("sa_ingested") or {}
    files = rows = 0
    for p in sorted(d.glob("data_*.csv")):
        m = _FILE.search(p.name)
        if not m:
            continue
        mtime = os.path.getmtime(p)
        if done.get(p.name) == mtime:
            continue
        day = f"{m.group(1)}-{m.group(2)}-{m.group(3)}"
        try:
            with open(p, newline="", encoding="utf-8") as fh:
                batch = []
                for r in csv.DictReader(fh):
                    sym = (r.get("s") or "").strip().upper()
                    if not sym:
                        continue
                    cnt = _f(r.get("analystCount"))
                    batch.append((day, sym, _f(r.get("price")), (r.get("analystRatings") or None),
                                  int(cnt) if cnt is not None else None, _f(r.get("priceTargetChange")),
                                  _f(r.get("rsRating")), _f(r.get("beta")), _f(r.get("marketCap")),
                                  _f(r.get("averageVolume")), r.get("industry") or None, mtime))
            db.executemany(
                "INSERT OR REPLACE INTO sa_snapshots (day, symbol, price, analyst_rating, analyst_count, "
                "pt_upside_pct, rs_rating, beta, market_cap, avg_volume, industry, file_mtime) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", batch)
        except Exception as exc:  # noqa: BLE001
            log.warning("sa snapshot %s 读取失败: %s", p.name, exc)
            continue
        done[p.name] = mtime
        files += 1
        rows += len(batch)
    db.set_kv("sa_ingested", done)
    if files:
        log.info("sa snapshots: %d 个文件 / %d 行入库", files, rows)
    return {"files": files, "rows": rows}


def latest(sym: str, max_age_days: int = 7) -> dict | None:
    """该股最近一份快照 (不超过 max_age_days 天)。"""
    row = db.query_one(
        "SELECT * FROM sa_snapshots WHERE symbol = ? AND day >= date('now', ?) ORDER BY day DESC LIMIT 1",
        (sym.upper(), f"-{int(max_age_days)} days"))
    return dict(row) if row else None


def enrich(fd: dict | None, sym: str) -> dict | None:
    """给基本面字典补 SA 字段: 总是附 sa_* 参考; yfinance 缺的分析师字段用 SA 填 (标来源)。
    基本面整体缺失 (error) 时不伪造营收/现金流 —— 门槛照样按缺失处理。"""
    s = latest(sym)
    if not s or fd is None:
        return fd
    out = dict(fd)
    out.update({"sa_day": s["day"], "sa_rating": s["analyst_rating"], "sa_analysts": s["analyst_count"],
                "sa_pt_upside_pct": s["pt_upside_pct"], "sa_rs_rating": s["rs_rating"]})
    if out.get("error"):
        return out
    filled = []
    if out.get("n_analysts") is None and s["analyst_count"] is not None:
        out["n_analysts"] = s["analyst_count"]; filled.append("n_analysts")
    if out.get("rec_mean") is None and (s["analyst_rating"] or "").lower() in RATING_MEAN:
        out["rec_mean"] = RATING_MEAN[s["analyst_rating"].lower()]; filled.append("rec_mean")
    if out.get("target_mean") is None and s["pt_upside_pct"] is not None and s["price"]:
        out["target_mean"] = round(s["price"] * (1 + s["pt_upside_pct"] / 100), 2); filled.append("target_mean")
    if filled:
        out["sa_filled"] = filled
    return out
