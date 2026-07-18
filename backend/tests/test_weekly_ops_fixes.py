"""2026-07-17 周检修复回归: 盘中手动生成计划静默搁浅 + 执行循环单点炸链 +
监控失联零告警 + 退市票黑名单 + expired 原因不可归因。

事故背景 (2026-07-13..07-16):
- 7/13, 7/15 盘中手动 POST /api/plan/generate 生成的 5 个 approved 计划
  (LRCX/PSA/C/TXN/WY) 落在 09:35 execute 之后, 无人执行, 次日 expired。
- 7/14 整机睡眠 + 7/15 盘中断网 3 小时, 监控停摆全程零告警。
- SATS 已退市仍在宇宙里, 每天盘前在 provider 链反复重试报错。
"""

import sqlite3

import pytest

from app import config
from app.core import db, store
from app.data import universe
from app.routers import plan as plan_router
from app.services import notify, scheduler
from app.trading import executor, monitor


@pytest.fixture()
def fresh_db(monkeypatch):
    conn = sqlite3.connect(":memory:", check_same_thread=False)
    conn.row_factory = sqlite3.Row
    monkeypatch.setattr(db, "_conn", conn)
    for ddl in db._SCHEMA.values():
        conn.execute(ddl)
    conn.commit()
    return conn


def _mk_plan(symbol, status="approved", trade_date="2026-07-15"):
    cur = db.execute(
        "INSERT INTO plans (trade_date, symbol, setup, signal_close, stop_init, status) "
        "VALUES (?, ?, 'pullback_ma', 100.0, 95.0, ?)", (trade_date, symbol, status))
    return cur.lastrowid


# ---------------------------------------------------------- execute_day 断链

class _Broker:
    configured = True

    def is_market_open(self):
        return True


def test_execute_day_one_crash_does_not_strand_rest(fresh_db, monkeypatch):
    """单计划执行异常 → 标 blocked, 后面的计划照常执行 (回归: 静默搁浅)。"""
    bad = _mk_plan("AAA")
    good = _mk_plan("BBB")

    monkeypatch.setattr(executor, "get_broker", lambda: _Broker())
    monkeypatch.setattr(executor, "spy_open_gap", lambda: None)
    from app.data import macro_calendar
    monkeypatch.setattr(macro_calendar, "entry_blocked", lambda day: None)
    monkeypatch.setattr(macro_calendar, "alert_if_exhausted", lambda day: None)

    def fake_execute_plan(plan, day):
        if plan["symbol"] == "AAA":
            raise RuntimeError("latest_price boom")
        store.set_plan_status(plan["id"], "executed")
        return {"plan_id": plan["id"], "symbol": plan["symbol"], "status": "executed"}

    monkeypatch.setattr(executor, "execute_plan", fake_execute_plan)
    out = executor.execute_day(day="2026-07-15")
    assert out["executed"] == 1
    assert store.get_plan(bad)["status"] == "blocked"
    assert "执行异常" in store.get_plan(bad)["block_reason"]
    assert store.get_plan(good)["status"] == "executed"


# ---------------------------------------------------------- 手动生成后补执行

def test_generate_backfills_execution_after_window(monkeypatch):
    monkeypatch.setattr(plan_router, "job_premarket",
                        lambda: {"day": "2026-07-15", "plan_ids": [37]})
    calls = []
    monkeypatch.setattr(plan_router.executor_mod, "execute_day",
                        lambda: calls.append(1) or {"executed": 1})
    monkeypatch.setattr(plan_router, "_past_execute_window", lambda: True)
    monkeypatch.setattr(config, "TRADE_MODE", "auto")
    out = plan_router.generate()
    assert calls and out["execute"] == {"executed": 1}


def test_generate_no_backfill_before_window_or_confirm_mode(monkeypatch):
    monkeypatch.setattr(plan_router, "job_premarket",
                        lambda: {"day": "2026-07-15", "plan_ids": [37]})
    calls = []
    monkeypatch.setattr(plan_router.executor_mod, "execute_day",
                        lambda: calls.append(1))
    # 09:35 前: 定时 execute 会接手, 不补
    monkeypatch.setattr(plan_router, "_past_execute_window", lambda: False)
    monkeypatch.setattr(config, "TRADE_MODE", "auto")
    plan_router.generate()
    assert not calls
    # confirm 模式: 计划等人批, 不自动执行
    monkeypatch.setattr(plan_router, "_past_execute_window", lambda: True)
    monkeypatch.setattr(config, "TRADE_MODE", "confirm")
    plan_router.generate()
    assert not calls
    # 非交易日 (job_premarket 返回 skipped, 无 plan_ids): 不补
    monkeypatch.setattr(config, "TRADE_MODE", "auto")
    monkeypatch.setattr(plan_router, "job_premarket", lambda: {"skipped": "非交易日"})
    plan_router.generate()
    assert not calls


# ---------------------------------------------------------- 失联跟踪与心跳

def test_track_outage_counts_and_reports_recovery(fresh_db, monkeypatch):
    alerts = []
    monkeypatch.setattr(notify, "alert", lambda body, subject="": alerts.append(subject))
    pings = []
    monkeypatch.setattr(config, "HEARTBEAT_URL", "http://hc.example/ping")

    import requests
    monkeypatch.setattr(requests, "get",
                        lambda url, timeout=10: pings.append(url))

    dead_tick = {"day": "2026-07-15", "fills_error": "x", "ladder_error": "y"}
    for _ in range(3):
        monitor._track_outage(dead_tick)
    assert (db.get_kv("monitor_outage") or {}).get("n") == 3
    assert not pings  # 失联期间不 ping (dead man's switch 语义)
    assert not alerts

    monitor._track_outage({"day": "2026-07-15", "fills": {}})  # 恢复
    assert alerts == ["swing2 监控恢复通报"]
    assert (db.get_kv("monitor_outage") or {}).get("n") in (None, 0)
    assert pings == ["http://hc.example/ping"]


def test_track_outage_short_blip_no_alert(fresh_db, monkeypatch):
    alerts = []
    monkeypatch.setattr(notify, "alert", lambda body, subject="": alerts.append(subject))
    monkeypatch.setattr(config, "HEARTBEAT_URL", "")  # 未配置 → 不 ping 也不崩
    monitor._track_outage({"day": "d", "fills_error": "x", "ladder_error": "y"})
    monitor._track_outage({"day": "d", "fills": {}})  # 只断 1 次就恢复
    assert not alerts  # 偶发抖动不值得吵人


# ---------------------------------------------------------- 黑名单

def test_blacklist_filters_scan_universe(fresh_db, monkeypatch):
    from app.data import bars
    monkeypatch.setattr(bars, "symbols_in_db", lambda: ["AAPL", "SATS", "GS"])
    monkeypatch.setattr(universe, "sp500_universe", lambda refresh_days=7.0: ["AAPL", "MSFT"])
    universe.add_to_blacklist("SATS", reason="delisted 2026-07")
    assert universe.blacklist() == {"SATS"}
    out = universe.scan_universe()
    assert "SATS" not in out
    assert {"AAPL", "GS", "MSFT"} <= set(out)


# ---------------------------------------------------------- expired 归因文案

def test_expire_distinguishes_approved_from_proposed(fresh_db, monkeypatch):
    stranded = _mk_plan("LRCX", status="approved", trade_date="2026-07-13")
    unapproved = _mk_plan("PSA", status="proposed", trade_date="2026-07-13")
    monkeypatch.setattr(scheduler, "_is_trading_day", lambda: True)
    from app.data import bars
    monkeypatch.setattr(bars, "today_str", lambda: "2026-07-15")

    scheduler.job_expire_stale_plans()

    p1, p2 = store.get_plan(stranded), store.get_plan(unapproved)
    assert p1["status"] == p2["status"] == "expired"
    assert "已批准但未被执行" in p1["block_reason"]
    assert "未获批准" in p2["block_reason"]
