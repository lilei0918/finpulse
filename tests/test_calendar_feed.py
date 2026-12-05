"""Google 日历 iCal 解析与配置校验。"""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from app import calendar_feed


ICS = """BEGIN:VCALENDAR
VERSION:2.0
BEGIN:VEVENT
UID:one@example
SUMMARY:财报会议
LOCATION:线上
DESCRIPTION:第一行\\n第二行
DTSTART:20261207T010000Z
DTEND:20261207T020000Z
END:VEVENT
BEGIN:VEVENT
UID:all-day@example
SUMMARY:假期
DTSTART;VALUE=DATE:20261208
DTEND;VALUE=DATE:20261209
END:VEVENT
BEGIN:VEVENT
UID:cancel@example
SUMMARY:取消的会议
STATUS:CANCELLED
DTSTART:20261207T030000Z
END:VEVENT
END:VCALENDAR
"""


def test_parse_events_utc_all_day_and_cancelled():
    now = datetime(2026, 12, 5, tzinfo=timezone.utc)
    events = calendar_feed.parse_events(ICS, now=now, days=30)
    assert [event["id"] for event in events] == ["one@example", "all-day@example"]
    assert events[0]["title"] == "财报会议"
    assert events[0]["location"] == "线上"
    assert "第一行\n第二行" in events[0]["description"]
    assert events[0]["start"] == int(datetime(2026, 12, 7, 1, tzinfo=timezone.utc).timestamp() * 1000)
    assert events[1]["all_day"] is True
    assert events[1]["start"] == int(datetime(2026, 12, 8, tzinfo=timezone.utc).timestamp() * 1000)


def test_parse_events_out_of_window_and_folded_lines():
    ics = ICS.replace("SUMMARY:财报会议", "SUMMARY:财报会\n 议")
    now = datetime(2026, 12, 1, tzinfo=timezone.utc)
    events = calendar_feed.parse_events(ics, now=now, days=2)
    assert events == []
    now = datetime(2026, 12, 5, tzinfo=timezone.utc)
    events = calendar_feed.parse_events(ics, now=now, days=30)
    assert events[0]["title"] == "财报会议"


def test_normalize_url_only_google_https():
    assert calendar_feed.normalize_url("webcal://calendar.google.com/x.ics") == "https://calendar.google.com/x.ics"
    assert calendar_feed.normalize_url("https://calendar.google.com/x.ics") == "https://calendar.google.com/x.ics"
    assert calendar_feed.normalize_url("") == ""
    with pytest.raises(ValueError):
        calendar_feed.normalize_url("http://calendar.google.com/x.ics")
    with pytest.raises(ValueError):
        calendar_feed.normalize_url("https://example.com/x.ics")


class _Response:
    def __init__(self, content: bytes):
        self.content = content

    def raise_for_status(self):
        return None


class _Client:
    async def get(self, *args, **kwargs):
        return _Response(ICS.encode())


@pytest.mark.asyncio
async def test_fetch_events_cache(monkeypatch):
    calendar_feed._CACHE = ("", 0.0, [])
    url = "https://calendar.google.com/x.ics"
    first = await calendar_feed.fetch_events(_Client(), url, days=30)
    assert first["available"] is True and first["cached"] is False
    second = await calendar_feed.fetch_events(_Client(), url, days=30)
    assert second["cached"] is True
    assert [event["id"] for event in second["events"]] == ["one@example", "all-day@example"]
