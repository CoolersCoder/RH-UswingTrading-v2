"""影子轨道裁决时钟 —— 按累计 risk_on 交易日计数, 不按日历月。

背景: 龙头形态只在 risk_on 观测 (scan_leaders 的 regime 门), caution/risk_off
天实验待机。2026-07-06 上线后首两周 regime 全 caution, 观测数为 0 —— 若按
日历月裁决, 到期时可能无数据可判。记分卡须如实报告有效观测天数。
"""

import sqlite3

import pytest

from app.core import db
from app.strategy import leaders


@pytest.fixture()
def fresh_db(monkeypatch):
    conn = sqlite3.connect(":memory:", check_same_thread=False)
    conn.row_factory = sqlite3.Row
    monkeypatch.setattr(db, "_conn", conn)
    for ddl in db._SCHEMA.values():
        conn.execute(ddl)
    conn.commit()
    return conn


def _snap(day: str, state: str) -> None:
    db.execute(
        "INSERT INTO regime_snapshots (day, state) VALUES (?, ?)", (day, state))


def test_clock_counts_only_risk_on_days(fresh_db):
    _snap("2026-07-06", "caution")
    _snap("2026-07-07", "caution")
    _snap("2026-07-08", "risk_on")
    _snap("2026-07-09", "risk_off")
    _snap("2026-07-10", "risk_on")

    clock = leaders.scorecard()["verdict_clock"]
    assert clock["observed_days"] == 5
    assert clock["risk_on_days"] == 2
    assert clock["target_risk_on_days"] == leaders._VERDICT_RISK_ON_DAYS
    assert clock["ready"] is False


def test_clock_ignores_days_before_track_start(fresh_db):
    _snap("2026-06-30", "risk_on")  # 上线前的 risk_on 不算观测
    _snap("2026-07-06", "risk_on")

    clock = leaders.scorecard()["verdict_clock"]
    assert clock["observed_days"] == 1
    assert clock["risk_on_days"] == 1


def test_clock_ready_at_target(fresh_db):
    for i in range(leaders._VERDICT_RISK_ON_DAYS):
        _snap(f"2026-08-{i + 1:02d}", "risk_on")

    clock = leaders.scorecard()["verdict_clock"]
    assert clock["risk_on_days"] == leaders._VERDICT_RISK_ON_DAYS
    assert clock["ready"] is True


def test_clock_empty_snapshots(fresh_db):
    clock = leaders.scorecard()["verdict_clock"]
    assert clock == {
        "observed_days": 0,
        "risk_on_days": 0,
        "target_risk_on_days": leaders._VERDICT_RISK_ON_DAYS,
        "ready": False,
        "note": clock["note"],
    }
