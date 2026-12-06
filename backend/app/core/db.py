"""SQLite (WAL) 持久层 —— 线程安全的薄封装 + 加列式自动迁移。

单一数据库文件承载全部状态（bars/plans/positions/orders/trades/daily_pnl/...）。
迁移策略沿用 UswingTrader db/base.py: CREATE TABLE IF NOT EXISTS + 缺列自动 ADD COLUMN，
只加不减，向后兼容。
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from typing import Any, Iterable, Optional

from .. import config

_lock = threading.Lock()
_conn: Optional[sqlite3.Connection] = None

_SCHEMA = {
    "bars": """
        CREATE TABLE IF NOT EXISTS bars (
            symbol          TEXT    NOT NULL,
            date            TEXT    NOT NULL,
            open            REAL,
            high            REAL,
            low             REAL,
            close           REAL,
            volume          REAL,
            in_universe     INTEGER NOT NULL DEFAULT 0,
            screened_rank   INTEGER,
            held            INTEGER NOT NULL DEFAULT 0,
            source          TEXT    NOT NULL DEFAULT 'yfinance',
            updated_at      REAL    NOT NULL DEFAULT 0,
            PRIMARY KEY (symbol, date)
        )""",
    "plans": """
        CREATE TABLE IF NOT EXISTS plans (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            trade_date      TEXT    NOT NULL,
            symbol          TEXT    NOT NULL,
            setup           TEXT    NOT NULL,
            signal_close    REAL,
            entry_price     REAL,
            stop_init       REAL,
            target1         REAL,
            target2         REAL,
            qty             INTEGER,
            risk_dollars    REAL,
            score           REAL,
            sector          TEXT,
            status          TEXT    NOT NULL DEFAULT 'proposed',
            block_reason    TEXT,
            features_json   TEXT,
            created_at      REAL    NOT NULL DEFAULT 0
        )""",
    "positions": """
        CREATE TABLE IF NOT EXISTS positions (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            position_key    TEXT    UNIQUE,
            symbol          TEXT    NOT NULL,
            qty             REAL    NOT NULL DEFAULT 0,
            qty_opened      REAL    NOT NULL DEFAULT 0,
            avg_entry_price REAL,
            status          TEXT    NOT NULL DEFAULT 'open',
            plan_id         INTEGER,
            mgmt_stage      INTEGER NOT NULL DEFAULT 0,
            stop_current    REAL,
            target1         REAL,
            target2         REAL,
            opened_date     TEXT,
            time_stop_date  TEXT,
            entry_features  TEXT,
            exit_price      REAL,
            realized_pnl    REAL,
            return_pct      REAL,
            holding_days    INTEGER,
            mae             REAL,
            mfe             REAL,
            exit_reason     TEXT,
            account_number  TEXT,
            closed_date     TEXT,
            exit_mode       TEXT    NOT NULL DEFAULT 'fixed',
            trail_k         REAL    NOT NULL DEFAULT 0,
            t1_date         TEXT,
            updated_at      REAL    NOT NULL DEFAULT 0
        )""",
    "orders": """
        CREATE TABLE IF NOT EXISTS orders (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            client_order_id TEXT    UNIQUE,
            broker_order_id TEXT,
            position_id     INTEGER,
            plan_id         INTEGER,
            symbol          TEXT    NOT NULL,
            side            TEXT    NOT NULL,
            type            TEXT    NOT NULL,
            tif             TEXT    NOT NULL DEFAULT 'gtc',
            qty             REAL,
            limit_price     REAL,
            stop_price      REAL,
            status          TEXT,
            filled_avg_price REAL,
            filled_qty      REAL,
            role            TEXT,
            created_at      REAL    NOT NULL DEFAULT 0,
            updated_at      REAL    NOT NULL DEFAULT 0
        )""",
    "trades": """
        CREATE TABLE IF NOT EXISTS trades (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            position_id     INTEGER,
            symbol          TEXT    NOT NULL,
            side            TEXT    NOT NULL,
            qty             REAL,
            price           REAL,
            role            TEXT,
            broker_order_id TEXT,
            filled_at       TEXT,
            created_at      REAL    NOT NULL DEFAULT 0
        )""",
    "daily_pnl": """
        CREATE TABLE IF NOT EXISTS daily_pnl (
            day             TEXT    PRIMARY KEY,
            realized_pnl    REAL,
            unrealized_eod  REAL,
            equity_close    REAL,
            green           INTEGER,
            trade_count     INTEGER DEFAULT 0,
            entries_count   INTEGER DEFAULT 0,
            exits_count     INTEGER DEFAULT 0,
            breaker_state   TEXT,
            notes           TEXT
        )""",
    "regime_snapshots": """
        CREATE TABLE IF NOT EXISTS regime_snapshots (
            day             TEXT    PRIMARY KEY,
            spy_close       REAL,
            ma50            REAL,
            ma200           REAL,
            dist_days_25    INTEGER,
            ftd_date        TEXT,
            state           TEXT,
            max_positions_allowed INTEGER,
            detail_json     TEXT
        )""",
    "journal_entries": """
        CREATE TABLE IF NOT EXISTS journal_entries (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            day             TEXT,
            symbol          TEXT,
            position_id     INTEGER,
            kind            TEXT    NOT NULL DEFAULT 'human',
            text            TEXT,
            meta            TEXT,
            created_at      REAL    NOT NULL DEFAULT 0
        )""",
    "backtests": """
        CREATE TABLE IF NOT EXISTS backtests (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            created_at      REAL    NOT NULL DEFAULT 0,
            label           TEXT,
            params_json     TEXT,
            stats_json      TEXT,
            trades_json     TEXT,
            git_hash        TEXT
        )""",
    "shadow_plans": """
        CREATE TABLE IF NOT EXISTS shadow_plans (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            trade_date      TEXT    NOT NULL,
            symbol          TEXT    NOT NULL,
            setup           TEXT    NOT NULL,
            signal_close    REAL,
            stop_init       REAL,
            target1         REAL,
            target2         REAL,
            score           REAL,
            sector          TEXT,
            regime          TEXT,
            features_json   TEXT,
            outcome         TEXT,
            r_multiple      REAL,
            exit_reason     TEXT,
            holding_days    INTEGER,
            evaluated_at    REAL,
            created_at      REAL    NOT NULL DEFAULT 0
        )""",
    "watchlist": """
        CREATE TABLE IF NOT EXISTS watchlist (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            trade_date      TEXT    NOT NULL,
            signal_date     TEXT,
            rank            INTEGER,
            symbol          TEXT    NOT NULL,
            sector          TEXT,
            score           REAL,
            signal_close    REAL,
            features_json   TEXT,
            headlines_json  TEXT,
            judgment_json   TEXT,
            event_type      TEXT,
            materiality     INTEGER,
            sentiment       INTEGER,
            veto            INTEGER,
            veto_reason     TEXT,
            llm_model       TEXT,
            ret_1d          REAL,
            ret_3d          REAL,
            ret_5d          REAL,
            spy_ret_5d      REAL,
            evaluated_at    REAL,
            created_at      REAL    NOT NULL DEFAULT 0
        )""",
    "sentiment_daily": """
        CREATE TABLE IF NOT EXISTS sentiment_daily (
            day             TEXT    PRIMARY KEY,
            score           REAL,
            rating          TEXT,
            components_json TEXT,
            source          TEXT,
            updated_at      REAL    NOT NULL DEFAULT 0
        )""",
    "sa_snapshots": """
        CREATE TABLE IF NOT EXISTS sa_snapshots (
            day             TEXT    NOT NULL,
            symbol          TEXT    NOT NULL,
            price           REAL,
            analyst_rating  TEXT,
            analyst_count   INTEGER,
            pt_upside_pct   REAL,
            rs_rating       REAL,
            beta            REAL,
            market_cap      REAL,
            avg_volume      REAL,
            industry        TEXT,
            file_mtime      REAL,
            PRIMARY KEY (day, symbol)
        )""",
    "kv": """
        CREATE TABLE IF NOT EXISTS kv (
            key             TEXT    PRIMARY KEY,
            value           TEXT,
            updated_at      REAL    NOT NULL DEFAULT 0
        )""",
}

_INDEXES = [
    "CREATE INDEX IF NOT EXISTS idx_bars_date ON bars(date)",
    "CREATE INDEX IF NOT EXISTS idx_plans_date ON plans(trade_date)",
    "CREATE INDEX IF NOT EXISTS idx_shadow_date ON shadow_plans(trade_date)",
    "CREATE UNIQUE INDEX IF NOT EXISTS idx_shadow_uniq ON shadow_plans(trade_date, symbol, setup)",
    "CREATE UNIQUE INDEX IF NOT EXISTS idx_watchlist_uniq ON watchlist(trade_date, symbol)",
    "CREATE INDEX IF NOT EXISTS idx_positions_status ON positions(status)",
    "CREATE INDEX IF NOT EXISTS idx_orders_position ON orders(position_id)",
    "CREATE INDEX IF NOT EXISTS idx_trades_position ON trades(position_id)",
]


def connect() -> sqlite3.Connection:
    global _conn
    if _conn is None:
        with _lock:
            if _conn is None:
                conn = sqlite3.connect(config.DB_PATH, check_same_thread=False, timeout=30)
                conn.row_factory = sqlite3.Row
                conn.execute("PRAGMA journal_mode=WAL")
                conn.execute("PRAGMA synchronous=NORMAL")
                conn.execute("PRAGMA busy_timeout=30000")
                _conn = conn
    return _conn


def init_db() -> None:
    conn = connect()
    with _lock:
        for ddl in _SCHEMA.values():
            conn.execute(ddl)
        for table, ddl in _SCHEMA.items():
            _migrate_columns(conn, table, ddl)
        for idx in _INDEXES:
            conn.execute(idx)
        conn.commit()


def _migrate_columns(conn: sqlite3.Connection, table: str, ddl: str) -> None:
    """加列式迁移: DDL 中出现但实表缺失的列自动 ADD COLUMN。"""
    existing = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})")}
    for line in ddl.splitlines():
        line = line.strip().rstrip(",")
        if not line or line.upper().startswith(("CREATE", "PRIMARY", ")")):
            continue
        col = line.split()[0]
        if col not in existing:
            spec = line
            # ADD COLUMN 不支持非常量默认/主键等; 这里的 schema 全部兼容
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {spec}")


def execute(sql: str, params: Iterable[Any] = ()) -> sqlite3.Cursor:
    conn = connect()
    with _lock:
        cur = conn.execute(sql, tuple(params))
        conn.commit()
        return cur


def executemany(sql: str, rows: Iterable[Iterable[Any]]) -> None:
    conn = connect()
    with _lock:
        conn.executemany(sql, [tuple(r) for r in rows])
        conn.commit()


def query(sql: str, params: Iterable[Any] = ()) -> list[sqlite3.Row]:
    conn = connect()
    with _lock:
        return conn.execute(sql, tuple(params)).fetchall()


def query_one(sql: str, params: Iterable[Any] = ()) -> Optional[sqlite3.Row]:
    rows = query(sql, params)
    return rows[0] if rows else None


# ---- kv 便捷层 ----

def get_kv(key: str, default: Any = None) -> Any:
    row = query_one("SELECT value FROM kv WHERE key = ?", (key,))
    if row is None or row["value"] is None:
        return default
    try:
        return json.loads(row["value"])
    except (json.JSONDecodeError, TypeError):
        return default


def set_kv(key: str, value: Any) -> None:
    execute(
        "INSERT INTO kv (key, value, updated_at) VALUES (?, ?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at",
        (key, json.dumps(value, default=str), time.time()),
    )
