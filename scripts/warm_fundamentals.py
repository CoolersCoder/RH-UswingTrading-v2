"""预热波段观察池的基本面缓存 (Yahoo 限流友好): 等限流解除 → 串行慢取 → 生成观察名单。

用法: backend/.venv/bin/python scripts/warm_fundamentals.py
首次全量约 30 分钟; 之后缓存 7 天, 盘前作业基本全命中。
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

import pandas as pd  # noqa: E402

from app.core import db  # noqa: E402
from app.data import bars, fundamentals, universe  # noqa: E402
from app.strategy import momentum  # noqa: E402


def _rate_limited() -> bool:
    """用真实取数探测: 限流时可能抛 429, 也可能静默返回空 info (401) —— 两种都算受限。"""
    f = fundamentals.get("MSFT", refresh=True)
    return bool(f.get("error"))


def main() -> None:
    db.init_db()
    while _rate_limited():
        print("yahoo 仍在限流, 2 分钟后重试", flush=True)
        time.sleep(120)
    cutoff = (pd.Timestamp.now() - pd.Timedelta(days=400)).strftime("%Y-%m-%d")
    all_bars = bars.read_all(start=cutoff)
    exclude = set(universe.THEME_ETFS) | universe.blacklist() | {"QQQ"}
    syms = sorted(momentum.liquid_volatile(all_bars, exclude))
    print(f"pool {len(syms)} symbols; fetching fundamentals...", flush=True)
    done = 0
    for i in range(0, len(syms), 50):
        part = syms[i:i + 50]
        res = fundamentals.fetch_many(part, gap=1.5)
        ok = sum(1 for f in res.values() if not f.get("error"))
        done += ok
        print(f"{i + len(part)}/{len(syms)}: ok {ok}/{len(part)}", flush=True)
    print(f"fundamentals cached: {done}/{len(syms)}; generating watchlist...", flush=True)
    from app.services import earnings_brief, news_judge

    r = news_judge.run_watchlist(all_bars=all_bars)
    print(f"watchlist: pool={r.get('pool_size')} fund_passed={r.get('fund_passed')} "
          f"items={[i['symbol'] for i in r.get('items', [])]}", flush=True)
    earnings_brief.scan([i["symbol"] for i in r.get("items", [])], set())
    print("DONE", flush=True)


if __name__ == "__main__":
    main()
