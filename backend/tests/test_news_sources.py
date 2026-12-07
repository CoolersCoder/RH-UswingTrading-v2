"""data/news.py: Finnhub 相关性过滤 / 日期归一 / 去重 / 主辅合并 (不联网)。"""

from app.data import news


def test_mentions_ticker_and_name():
    assert news._mentions("Nvidia (NVDA) slumps on 10-Q delay", "NVDA", "NVIDIA Corporation")
    assert news._mentions("Nvidia Corporation delays filing", "NVDA", "NVIDIA Corporation")
    assert not news._mentions("Dow futures rise ahead of Fed week", "NVDA", "NVIDIA Corporation")
    # 公司名去后缀后整体匹配, 不会因为首词 Applied 误中 Applied Materials
    assert not news._mentions("Applied Materials beats estimates", "APLD", "Applied Digital Corporation")
    assert news._mentions("Applied Digital lands new lease", "APLD", "Applied Digital Corporation")


def test_mentions_short_ticker_needs_explicit_form():
    assert not news._mentions("We will BE watching the Fed", "BE", None)
    assert news._mentions("Bloom Energy (BE) jumps", "BE", None)
    assert news._mentions("shares of NYSE: BE rose", "BE", None)
    assert news._mentions("Bloom Energy wins order", "BE", "Bloom Energy Corporation")


def test_iso_normalizes_sources():
    assert news._iso(0) == "1970-01-01T00:00"
    assert news._iso("Sat, 05 Dec 2026 12:30:00 GMT") == "2026-12-05T12:30"
    assert news._iso("2026-12-05T12:30:00+00:00") == "2026-12-05T12:30"
    assert news._iso("") == ""
    assert news._iso("garbage") == "garbage"


def test_dedupe_by_url_and_title():
    rows = [{"title": "A b c", "url": "https://x.com/a?utm=1"},
            {"title": "Different", "url": "https://x.com/a"},
            {"title": "a, B c!", "url": "https://y.com/z"},
            {"title": "New", "url": "https://y.com/n"}]
    assert [r["title"] for r in news._dedupe(rows)] == ["A b c", "New"]


def test_search_finnhub_primary_then_keyword_fill(monkeypatch):
    monkeypatch.setattr(news.config, "NEWS_PROVIDER", "tavily")
    monkeypatch.setattr(news.db, "get_kv", lambda k: None)
    monkeypatch.setattr(news.db, "set_kv", lambda k, v: None)
    fh = [{"title": "F1", "body": "", "source": "fh", "date": "2026-12-06T10:00", "url": "u1"}]
    tv = [{"title": "T1", "body": "", "source": "", "date": "Sat, 05 Dec 2026 09:00:00 GMT", "url": "u2"},
          {"title": "F1", "body": "", "source": "", "date": "", "url": "u1"}]
    calls = []
    monkeypatch.setattr(news, "_finnhub", lambda s, d, m, n=None: calls.append("fh") or fh)
    monkeypatch.setattr(news, "_tavily", lambda q, d, m: calls.append("tv") or tv)
    monkeypatch.setattr(news, "_ddg", lambda q, d, m: calls.append("ddg") or [])
    rows = news.search("NVIDIA NVDA stock", days=7, max_results=3, symbol="NVDA")
    assert calls == ["fh", "tv"]
    assert [r["title"] for r in rows] == ["F1", "T1"]
    assert rows[1]["date"] == "2026-12-05T09:00"


def test_search_finnhub_enough_skips_keyword(monkeypatch):
    monkeypatch.setattr(news.config, "NEWS_PROVIDER", "tavily")
    monkeypatch.setattr(news.db, "get_kv", lambda k: None)
    monkeypatch.setattr(news.db, "set_kv", lambda k, v: None)
    fh = [{"title": f"F{i}", "body": "", "source": "", "date": f"2026-12-0{i}T00:00", "url": f"u{i}"}
          for i in range(1, 4)]
    monkeypatch.setattr(news, "_finnhub", lambda s, d, m, n=None: fh)
    monkeypatch.setattr(news, "_tavily", lambda q, d, m: (_ for _ in ()).throw(AssertionError("不该调用")))
    rows = news.search("x", days=7, max_results=3, symbol="NVDA")
    assert [r["title"] for r in rows] == ["F3", "F2", "F1"]


def test_search_finnhub_failure_falls_back(monkeypatch):
    monkeypatch.setattr(news.config, "NEWS_PROVIDER", "duckduckgo")
    monkeypatch.setattr(news.db, "get_kv", lambda k: None)
    monkeypatch.setattr(news.db, "set_kv", lambda k, v: None)

    def boom(*a, **k):
        raise RuntimeError("429")
    monkeypatch.setattr(news, "_finnhub", boom)
    monkeypatch.setattr(news, "_ddg", lambda q, d, m: [{"title": "D", "url": "d", "date": ""}])
    assert [r["title"] for r in news.search("x", symbol="NVDA")] == ["D"]
