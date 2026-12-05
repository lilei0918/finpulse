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
    assert events[1]["start_date"] == "2026-12-08"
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

    async def aiter_bytes(self):
        yield self.content


class _Stream:
    def __init__(self, response):
        self.response = response

    async def __aenter__(self):
        return self.response

    async def __aexit__(self, *args):
        return None


class _Client:
    def __init__(self, payload: bytes = ICS.encode()):
        self.payload = payload
        self.requests = 0

    def stream(self, *args, **kwargs):
        self.requests += 1
        return _Stream(_Response(self.payload))


FIXED_NOW = datetime(2026, 12, 5, tzinfo=timezone.utc)


@pytest.mark.asyncio
async def test_fetch_events_cache_is_window_specific_and_fixed_clock():
    calendar_feed._CACHE = ("", 0, 0.0, [])
    url = "https://calendar.google.com/x.ics"
    client = _Client()
    first = await calendar_feed.fetch_events(client, url, days=30, now=FIXED_NOW)
    assert first["available"] is True and first["cached"] is False
    second = await calendar_feed.fetch_events(client, url, days=30, now=FIXED_NOW)
    assert second["cached"] is True and client.requests == 1
    # 1 天与 45 天窗口不能复用同一缓存数组。
    await calendar_feed.fetch_events(client, url, days=1, now=FIXED_NOW)
    await calendar_feed.fetch_events(client, url, days=45, now=FIXED_NOW)
    assert client.requests == 3


def test_load_config_never_echoes_secret_url(tmp_path, monkeypatch):
    monkeypatch.setattr(calendar_feed, "calendar_path", lambda: tmp_path / "calendar.json")
    secret = "https://calendar.google.com/calendar/ical/private-secret/basic.ics"
    calendar_feed.save_config({"ical_url": secret})
    public = calendar_feed.load_config()
    assert public == {"configured": True}
    assert "ical_url" not in public
    assert calendar_feed.load_url() == secret


def test_parse_invalid_calendar_raises():
    with pytest.raises(ValueError, match="invalid_calendar"):
        calendar_feed.parse_events("<html>not a calendar</html>", now=FIXED_NOW)


@pytest.mark.asyncio
async def test_fetch_events_rejects_oversized_stream(monkeypatch):
    calendar_feed._CACHE = ("", 0, 0.0, [])
    monkeypatch.setattr(calendar_feed, "MAX_ICS_BYTES", 16)
    with pytest.raises(ValueError, match="calendar_too_large"):
        await calendar_feed.fetch_events(_Client(ICS.encode() * 10), "https://calendar.google.com/x.ics", now=FIXED_NOW)


def test_parse_complete_empty_calendar_is_valid():
    text = "BEGIN:VCALENDAR\nVERSION:2.0\nEND:VCALENDAR\n"
    assert calendar_feed.parse_events(text, now=FIXED_NOW) == []


def test_parse_truncated_calendar_and_event_raise():
    no_end = ICS.rsplit("END:VCALENDAR", 1)[0]
    with pytest.raises(ValueError, match="truncated_calendar"):
        calendar_feed.parse_events(no_end, now=FIXED_NOW)
    cut_mid_event = ICS.replace("END:VEVENT\n", "", 1)
    with pytest.raises(ValueError, match="truncated_calendar"):
        calendar_feed.parse_events(cut_mid_event, now=FIXED_NOW)


@pytest.mark.asyncio
async def test_truncated_fetch_does_not_write_cache():
    calendar_feed._CACHE = ("", 0, 0.0, [])
    truncated = ICS.rsplit("END:VCALENDAR", 1)[0].encode()
    with pytest.raises(ValueError, match="truncated_calendar"):
        await calendar_feed.fetch_events(_Client(truncated), "https://calendar.google.com/x.ics", now=FIXED_NOW)
    assert calendar_feed._CACHE[3] == []


def test_calendar_error_reason_is_public_and_sanitized():
    assert calendar_feed.error_reason(ValueError("truncated_calendar")) == "日历文件不完整，请重试"
    assert calendar_feed.error_reason(ValueError("invalid_calendar")) == "日历格式无效"
    assert calendar_feed.error_reason(ValueError("calendar_too_large")) == "日历文件过大"
    assert "secret" not in calendar_feed.error_reason(RuntimeError("http://secret"))
