"""用户 stockanalysis 每日快照接入: 入库幂等 / 补分析师字段 / 不伪造缺失的基本面。"""

import os
import sqlite3
import time

import pytest

from app.core import db
from app.data import sa_snapshots

HEADER = "s,n,price,change,volume,dollarVolume,averageVolume,relativeVolume,atr,low52,high52,low52ch,positionInRange,changeFromOpen,ma20,ma50,ma200,ma50vs200,rsi,rsRating,beta,analystRatings,analystCount,priceTargetChange,marketCap,industry,exchange,_miss,_err\n"


@pytest.fixture()
def fresh_db(monkeypatch):
    conn = sqlite3.connect(":memory:", check_same_thread=False)
    conn.row_factory = sqlite3.Row
    monkeypatch.setattr(db, "_conn", conn)
    for ddl in db._SCHEMA.values():
        conn.execute(ddl)
    conn.commit()
    return conn


def _write(tmp_path, day="20261205"):
    p = tmp_path / f"data_{day}.csv"
    p.write_text(HEADER
                 + "NVDA,NVIDIA,138.81,-7.81,1,1,381204499,0.79,11.5,124,243,11,49,-0.9,157,194,201,50under200,34.5,28,2.3,Buy,63,72.257,3e12,Semiconductors,NASDAQ,,\n"
                 + "XYZ,X Co,25,0,1,1,1e6,1,1,1,1,1,1,1,1,1,1,x,50,,,,,,1e9,Software,NYSE,,\n")
    return p


def test_ingest_idempotent(fresh_db, tmp_path):
    _write(tmp_path)
    assert sa_snapshots.ingest(str(tmp_path)) == {"files": 1, "rows": 2}
    assert sa_snapshots.ingest(str(tmp_path))["files"] == 0  # 未变化不重读
    r = db.query_one("SELECT * FROM sa_snapshots WHERE symbol='NVDA'")
    assert r["day"] == "2026-12-05" and r["analyst_count"] == 63 and r["pt_upside_pct"] == pytest.approx(72.257)


def test_enrich_fills_missing_analyst_fields(fresh_db, tmp_path, monkeypatch):
    _write(tmp_path)
    sa_snapshots.ingest(str(tmp_path))
    monkeypatch.setattr(sa_snapshots, "latest", lambda s, max_age_days=7: dict(
        db.query_one("SELECT * FROM sa_snapshots WHERE symbol=?", (s,))))
    out = sa_snapshots.enrich({"symbol": "NVDA", "rev_growth": 0.5, "n_analysts": None, "rec_mean": None,
                               "target_mean": None}, "NVDA")
    assert out["n_analysts"] == 63 and out["rec_mean"] == 2.0
    assert out["target_mean"] == pytest.approx(138.81 * 1.72257, rel=1e-3)
    assert set(out["sa_filled"]) == {"n_analysts", "rec_mean", "target_mean"}
    keep = sa_snapshots.enrich({"symbol": "NVDA", "n_analysts": 50, "rec_mean": 1.8, "target_mean": 200}, "NVDA")
    assert keep["n_analysts"] == 50 and "sa_filled" not in keep  # yfinance 有值不覆盖


def test_enrich_does_not_fake_missing_fundamentals(fresh_db, tmp_path, monkeypatch):
    _write(tmp_path)
    sa_snapshots.ingest(str(tmp_path))
    monkeypatch.setattr(sa_snapshots, "latest", lambda s, max_age_days=7: dict(
        db.query_one("SELECT * FROM sa_snapshots WHERE symbol=?", (s,))))
    out = sa_snapshots.enrich({"symbol": "NVDA", "error": "429"}, "NVDA")
    assert out["error"] and out["sa_rating"] == "Buy" and "n_analysts" not in out
    from app.data import fundamentals
    assert fundamentals.gate(out)[0] is False  # 门槛照样按缺失处理
