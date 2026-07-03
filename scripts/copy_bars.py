"""一次性: 从 v1 (RH-SwingTrade) 拷贝 bars 表到 v2 数据库。幂等可重跑。

v1 库以 immutable 只读 URI 打开（独立连接, Python 的 ATTACH 不保证支持 URI），
不会干扰其在跑的 launchd 服务; 数据经内存批量写入 v2。
"""

from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from app import config  # noqa: E402
from app.core import db  # noqa: E402

V1_DB = "/Users/ray/Project/RH-SwingTrade/data/swingtrade.db"
_COLS = "symbol, date, open, high, low, close, volume, in_universe, screened_rank, held, source, updated_at"


def main() -> None:
    db.init_db()
    src = sqlite3.connect(f"file:{V1_DB}?immutable=1", uri=True)
    rows = src.execute(f"SELECT {_COLS} FROM bars").fetchall()
    src.close()

    db.executemany(
        f"INSERT OR REPLACE INTO bars ({_COLS}) VALUES ({','.join('?' * 12)})", rows
    )
    n = db.query_one("SELECT COUNT(*) c, COUNT(DISTINCT symbol) s, MIN(date) a, MAX(date) b FROM bars")
    print(f"copied={len(rows)} total_rows={n['c']} symbols={n['s']} range={n['a']}..{n['b']} -> {config.DB_PATH}")


if __name__ == "__main__":
    main()
