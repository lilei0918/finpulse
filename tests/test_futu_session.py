from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

from app.sources.futu_quotes import session_for

US = ZoneInfo("America/New_York")


def _ms(y, m, d, hh, mm):
    return int(datetime(y, m, d, hh, mm, tzinfo=US).timestamp() * 1000)


def test_us_sessions_follow_wall_clock():
    # 2026-11-25 is a Wednesday
    assert session_for("US.NVDA", _ms(2026, 11, 25, 8, 0), {}) == "pre"
    assert session_for("US.NVDA", _ms(2026, 11, 25, 10, 0), {}) == "regular"
    assert session_for("US.NVDA", _ms(2026, 11, 25, 17, 0), {}) == "post"
    assert session_for("US.NVDA", _ms(2026, 11, 25, 22, 0), {}) == "overnight"
    # Saturday
    assert session_for("US.NVDA", _ms(2026, 11, 28, 10, 0), {}) == "closed"
