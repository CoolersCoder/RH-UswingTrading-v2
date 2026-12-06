"""全量历史回填: 对库内全部标的 + 当前 S&P 500, 从 2013-01-01 拉到今天。

分片 100 个/批, 批间 sleep, 幂等可重跑（upsert）。
诚实声明: 用当前上市名单回填历史存在幸存者偏差（退市股缺席）——
远期窗口结果只作方向参考, 近两年窗口更可信。
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from app.core import db  # noqa: E402
from app.data import bars, universe  # noqa: E402

START = "2013-01-01"


def main() -> None:
    db.init_db()
    syms = list(dict.fromkeys([*bars.symbols_in_db(), *universe.sp500_universe(),
                                *universe.HIGH_VOL_SEED, *universe.THEME_ETFS, "SPY", "QQQ",
                                "^VIX", "^VIX3M"]))
    print(f"backfilling {len(syms)} symbols from {START}")
    end = bars.today_str()
    total_written = 0
    failed: list[str] = []
    for i in range(0, len(syms), 100):
        chunk = syms[i : i + 100]
        t0 = time.time()
        try:
            bymap = bars._fetch_batch(chunk, START, end)
        except Exception as exc:  # noqa: BLE001
            print(f"chunk {i//100}: FETCH FAILED {exc}")
            failed.extend(chunk)
            time.sleep(10)
            continue
        written = 0
        for sym, df in bymap.items():
            written += bars.upsert_df(sym, df, source="yfinance_backfill")
        missing = [s for s in chunk if s not in bymap]
        failed.extend(missing)
        total_written += written
        print(f"chunk {i//100}: {len(bymap)}/{len(chunk)} ok, {written} rows, "
              f"{time.time()-t0:.0f}s, missing={missing[:8]}")
        time.sleep(3)
    n = db.query_one("SELECT COUNT(*) c, COUNT(DISTINCT symbol) s, MIN(date) a, MAX(date) b FROM bars")
    print(f"DONE written={total_written} total={n['c']} symbols={n['s']} range={n['a']}..{n['b']}")
    if failed:
        print(f"failed({len(failed)}): {failed[:40]}")


if __name__ == "__main__":
    main()
