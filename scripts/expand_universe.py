"""把波段观察池的数据范围扩到全美上市股: 按成交额筛 → 新标的回填 2013 起历史 → kv swing_universe。

用法: backend/.venv/bin/python scripts/expand_universe.py [min_dollar_vol=100e6] [min_price=10]
周日 weekly 作业可重跑 (幂等)。主策略不受影响 (白名单 universe.main_whitelist)。
诚实声明: 用「今天的成交额」筛名单再回填历史, 回测里同样有幸存者偏差。
"""

from __future__ import annotations

import sys
import time
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from app.core import db  # noqa: E402
from app.data import bars, universe  # noqa: E402

START = "2013-01-01"


def main() -> None:
    min_dv = float(sys.argv[1]) if len(sys.argv) > 1 else 100e6
    min_px = float(sys.argv[2]) if len(sys.argv) > 2 else 10.0
    db.init_db()
    listed = universe.listed_symbols(refresh_days=0)
    print(f"listed common stocks: {len(listed)}", flush=True)
    start = (date.today() - timedelta(days=35)).isoformat()
    end = bars.today_str()
    keep: dict[str, float] = {}
    for i in range(0, len(listed), 400):
        chunk = listed[i:i + 400]
        t0 = time.time()
        try:
            m = bars._fetch_batch(chunk, start, end)
        except Exception as exc:  # noqa: BLE001
            print(f"screen chunk {i // 400}: FAILED {exc}", flush=True)
            time.sleep(10)
            continue
        for sym, df in m.items():
            if df is None or len(df) < 10:
                continue
            tail = df.tail(20)
            adv = float((tail["close"] * tail["volume"]).mean())
            if float(df["close"].iloc[-1]) >= min_px and adv >= min_dv:
                keep[sym] = adv
        print(f"screen chunk {i // 400}: {len(m)}/{len(chunk)} fetched, keep so far {len(keep)}, "
              f"{time.time() - t0:.0f}s", flush=True)
        time.sleep(2)
    in_db = set(bars.symbols_in_db())
    new = sorted(s for s in keep if s not in in_db)
    print(f"pass: {len(keep)}; new to backfill: {len(new)}", flush=True)
    for i in range(0, len(new), 100):
        chunk = new[i:i + 100]
        try:
            m = bars._fetch_batch(chunk, START, end)
        except Exception as exc:  # noqa: BLE001
            print(f"backfill chunk {i // 100}: FAILED {exc}", flush=True)
            time.sleep(10)
            continue
        w = sum(bars.upsert_df(s, df, source="yfinance_backfill") for s, df in m.items())
        print(f"backfill chunk {i // 100}: {len(m)}/{len(chunk)} ok, {w} rows", flush=True)
        time.sleep(3)
    universe.set_swing_universe(list(keep), {"min_dollar_vol": min_dv, "min_price": min_px,
                                             "n_listed": len(listed)})
    print(f"DONE swing_universe={len(keep)}", flush=True)


if __name__ == "__main__":
    main()
