from app.telegram import format_message, split_text


def test_telegram_format_keeps_full_content():
    original = "原文" * 2500
    item = {
        "provider": "1ms",
        "ts": 1795730000000,
        "title": "完整消息测试",
        "summary": "摘要",
        "original": original,
        "sentiment": "up",
        "importance": 3,
        "symbols": ["BTCUSDT"],
        "source": {"name": "Foresight News"},
        "url": "https://example.com/a",
        "event": {"id": 123, "sources": 3, "messages": 4, "title": "事件标题"},
    }
    text = format_message(item)
    assert original in text
    assert "原文：https://example.com/a" in text
    assert "https://1ms.news/events/123" in text
    parts = split_text(text, limit=3800)
    assert len(parts) > 1
    assert all(len(p) <= 3800 for p in parts)
    assert original in "".join(parts)
