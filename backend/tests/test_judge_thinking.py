"""新闻研判升级: 思考模式只取最终口径 / 失败降级 / 律所广告过滤。"""

from app import config
from app.data import news
from app.services import ai


def test_strip_reasoning():
    assert ai.strip_reasoning('<think>推理…</think>\n{"a":1}') == '{"a":1}'
    assert ai.strip_reasoning('半截推理…</think>{"a":1}') == '{"a":1}'
    assert ai.strip_reasoning('{"a":1}') == '{"a":1}'


def test_chat_json_thinking_falls_back(monkeypatch):
    calls = []

    def fake_chat(prompt, max_tokens=900, system=None, temperature=0.3, thinking=False):
        calls.append(thinking)
        return None if thinking else '{"drop_cause": "noise"}'

    monkeypatch.setattr(ai, "_chat", fake_chat)
    j = ai.chat_json("p", thinking=True)
    assert calls == [True, False] and j == {"drop_cause": "noise"}  # 降级结果不带 _thinking 标记


def test_chat_json_thinking_marks(monkeypatch):
    monkeypatch.setattr(ai, "_chat", lambda *a, **k: '{"drop_cause": "sector"}')
    assert ai.chat_json("p", thinking=True)["_thinking"] is True


def test_clean_rows_drops_lawfirm_tags_opinion():
    rows = [{"title": "INTC SHAREHOLDER ALERT: Rosen Law Firm reminds investors", "body": ""},
            {"title": "Intel files 8-K on foundry deal", "body": "Intel said..."},
            {"title": "Should You Buy Intel Stock Now?", "body": ""}]
    kept, dropped = news.clean_rows(rows)
    assert dropped == 1 and len(kept) == 2
    assert kept[0]["opinion"] is False and kept[1]["opinion"] is True
