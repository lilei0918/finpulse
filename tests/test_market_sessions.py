"""`app/market_sessions.py` 单测：周末 / 午休 / DST / 未知市场 / 24x7。

时间基准一律用交易所本地墙钟构造，再换算成 epoch 毫秒——这样断言写的是
「ET 10:00 应该是什么时段」，而不是某个写死的 UTC 时间戳，DST 用例才有意义。
"""
from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from app.config import MARKET_SESSION_SPECS, US_23H_START_MS
from app.market_sessions import all_sessions, session_for

ET = "America/New_York"
SH = "Asia/Shanghai"
HK = "Asia/Hong_Kong"


def at(tz_name: str, year: int, month: int, day: int, hour: int, minute: int = 0) -> int:
    """本地墙钟 → epoch 毫秒。"""
    return int(datetime(year, month, day, hour, minute, tzinfo=ZoneInfo(tz_name)).timestamp() * 1000)


def local(tz_name: str, ms: int) -> datetime:
    """epoch 毫秒 → 本地墙钟。"""
    return datetime.fromtimestamp(ms / 1000.0, tz=ZoneInfo(tz_name))


def test_crypto_is_24x7_without_boundary():
    row = session_for("crypto", at("UTC", 2026, 12, 5, 3, 17))
    assert row["market"] == "crypto"
    assert row["session"] == "24x7"
    assert row["next_change_ts"] is None, "24x7 没有时段边界，必须是 null 而不是 0"
    assert row["quality"] == "derived"
    assert row["source"] == "binance"


def test_us_regular_session_next_boundary_is_close():
    now = at(ET, 2026, 12, 1, 10, 0)  # 周二 10:00 ET
    row = session_for("us", now)
    assert row["session"] == "regular"
    assert row["next_change_ts"] == at(ET, 2026, 12, 1, 16, 0)
    assert row["timezone"] == ET
    assert row["source"] == "rules:us_equity"
    assert row["coverage_start"] is not None
    assert row["detail"], "规则推算必须带说明（未含节假日日历）"


def test_us_pre_and_post_sessions():
    pre = session_for("us", at(ET, 2026, 12, 1, 5, 0))
    assert pre["session"] == "pre"
    assert pre["next_change_ts"] == at(ET, 2026, 12, 1, 9, 30)

    post = session_for("us", at(ET, 2026, 12, 1, 17, 0))
    assert post["session"] == "post"
    assert post["next_change_ts"] == at(ET, 2026, 12, 1, 20, 0)


def test_us_weekend_closed_next_boundary_is_monday_open():
    # 旧制周末用例放在 23/5 生效前，避免把规则切换当成周一开盘。
    saturday = at(ET, 2026, 11, 21, 12, 0)
    row = session_for("us", saturday)
    assert row["session"] == "closed"
    assert row["next_change_ts"] == at(ET, 2026, 11, 23, 4, 0), "周末应指向下周一 04:00 盘前开盘"
    assert local(ET, row["next_change_ts"]).weekday() == 0


def test_us_after_post_market_points_to_next_weekday_pre():
    row = session_for("us", at(ET, 2026, 11, 20, 22, 0))  # 23/5 生效前周五 22:00 ET
    assert row["session"] == "closed"
    assert row["next_change_ts"] == at(ET, 2026, 11, 23, 4, 0)


def test_us_switch_millisecond_before_and_at_effective_time():
    before = session_for("us", US_23H_START_MS - 1)
    assert before["session"] == "closed"
    assert before["next_change_ts"] == US_23H_START_MS
    at_switch = session_for("us", US_23H_START_MS)
    assert at_switch["session"] == "overnight"


def test_us_weekend_before_switch_points_to_rule_start():
    saturday = session_for("us", at(ET, 2026, 12, 5, 12, 0))
    assert saturday["session"] == "closed"
    assert saturday["next_change_ts"] == US_23H_START_MS
    friday = session_for("us", at(ET, 2026, 12, 4, 22, 0))
    assert friday["session"] == "closed"
    assert friday["next_change_ts"] == US_23H_START_MS


def test_cn_lunch_break_closed_and_reopens_at_13():
    now = at(SH, 2026, 12, 1, 11, 45)  # 周二午休
    row = session_for("cn", now)
    assert row["session"] == "closed"
    assert row["next_change_ts"] == at(SH, 2026, 12, 1, 13, 0)
    assert row["source"] == "rules:a_share"


def test_cn_auction_and_afternoon_regular():
    auction = session_for("cn", at(SH, 2026, 12, 1, 9, 20))
    assert auction["session"] == "pre"
    assert auction["next_change_ts"] == at(SH, 2026, 12, 1, 9, 30)

    afternoon = session_for("cn", at(SH, 2026, 12, 1, 14, 0))
    assert afternoon["session"] == "regular"
    assert afternoon["next_change_ts"] == at(SH, 2026, 12, 1, 15, 0)


def test_hk_lunch_break_closed_and_reopens_at_13():
    row = session_for("hk", at(HK, 2026, 12, 1, 12, 30))
    assert row["session"] == "closed"
    assert row["next_change_ts"] == at(HK, 2026, 12, 1, 13, 0)
    assert row["source"] == "rules:hk_equity"


def test_hk_closing_auction_is_post():
    row = session_for("hk", at(HK, 2026, 12, 1, 16, 5))
    assert row["session"] == "post"
    assert row["next_change_ts"] == at(HK, 2026, 12, 1, 16, 10), "收市竞价 16:10 结束"


def test_hk_after_close_points_to_next_open():
    row = session_for("hk", at(HK, 2026, 12, 1, 16, 20))
    assert row["session"] == "closed"
    assert row["next_change_ts"] == at(HK, 2026, 12, 2, 9, 0), "收盘后指向次日开市前"


def test_dst_shifts_next_boundary_by_one_hour():
    """同一 ET 墙钟时刻，夏令时切换（2026-03-08）前后 UTC 偏移相差 1 小时。"""
    before = session_for("us", at(ET, 2026, 3, 6, 10, 0))
    after = session_for("us", at(ET, 2026, 3, 10, 10, 0))
    assert before["session"] == after["session"] == "regular"
    # 两者都是「当日 16:00 ET 收盘」。
    assert before["next_change_ts"] == at(ET, 2026, 3, 6, 16, 0)
    assert after["next_change_ts"] == at(ET, 2026, 3, 10, 16, 0)
    # 关键断言：同一个 ET 墙钟时刻，换算成 UTC 后差 1 小时。
    offset_before = local(ET, before["next_change_ts"]).utcoffset()
    offset_after = local(ET, after["next_change_ts"]).utcoffset()
    assert offset_before is not None and offset_after is not None
    assert offset_after - offset_before == timedelta(hours=1), (
        f"DST 切换后 ET 偏移应从 -05:00 变为 -04:00，实际 {offset_before} → {offset_after}"
    )


def test_unknown_market_is_unknown_not_closed():
    row = session_for("jp", at("UTC", 2026, 12, 1, 10, 0))
    assert row["session"] == "unknown"
    assert row["next_change_ts"] is None
    assert row["quality"] == "unknown"
    assert row["detail"], "无法判定时必须说明原因"


def test_all_sessions_returns_one_row_per_configured_market():
    now = at(ET, 2026, 12, 1, 10, 0)
    rows = all_sessions(now)
    assert [row["market"] for row in rows] == list(MARKET_SESSION_SPECS)
    for row in rows:
        assert row["label"], f"{row['market']} 缺少中文名"
        assert row["quality"] in ("derived", "unknown")
        assert row["source"], f"{row['market']} 缺少判定依据"
        assert row["next_change_ts"] is None or row["next_change_ts"] > now


@pytest.mark.parametrize("market", ["us", "cn", "hk"])
def test_next_boundary_is_always_in_the_future(market: str):
    """任意抽样时刻：next_change_ts 必须晚于当前时刻（否则前端「距收盘」会显示负数）。"""
    tz_name = MARKET_SESSION_SPECS[market]["timezone"]
    for hour in range(0, 24, 3):
        now = at(tz_name, 2026, 12, 1, hour, 30)
        row = session_for(market, now)
        assert row["next_change_ts"] is not None
        assert row["next_change_ts"] > now
        # 边界落在 8 天以内，说明周末跳跃有上界。
        assert row["next_change_ts"] - now <= 8 * 86_400_000


def test_us_23h_sessions_start_2026_12_06():
    # 周日晚 21:00 ET 起进入 23/5；周一凌晨是 overnight。
    assert session_for("us", at(ET, 2026, 12, 6, 20, 59))["session"] == "closed"
    sunday = session_for("us", at(ET, 2026, 12, 6, 21, 0))
    assert sunday["session"] == "overnight"
    assert sunday["coverage_start"] is not None
    assert "23/5" in (sunday["detail"] or "")

    assert session_for("us", at(ET, 2026, 12, 7, 2, 0))["session"] == "overnight"
    assert session_for("us", at(ET, 2026, 12, 7, 5, 0))["session"] == "pre"
    regular = session_for("us", at(ET, 2026, 12, 7, 10, 0))
    assert regular["session"] == "regular"
    assert regular["next_change_ts"] == at(ET, 2026, 12, 7, 16, 0)
    assert session_for("us", at(ET, 2026, 12, 7, 17, 0))["session"] == "post"
    assert session_for("us", at(ET, 2026, 12, 7, 20, 30))["session"] == "closed"
    assert session_for("us", at(ET, 2026, 12, 7, 21, 30))["session"] == "overnight"


def test_us_23h_friday_close_and_weekend():
    assert session_for("us", at(ET, 2026, 12, 11, 19, 0))["session"] == "post"
    friday_close = session_for("us", at(ET, 2026, 12, 11, 21, 0))
    assert friday_close["session"] == "closed"
    assert friday_close["next_change_ts"] == at(ET, 2026, 12, 13, 21, 0)
    assert session_for("us", at(ET, 2026, 12, 12, 12, 0))["session"] == "closed"
    assert session_for("us", at(ET, 2026, 12, 13, 21, 0))["session"] == "overnight"


def test_us_23h_timezone_failure_does_not_break_other_markets(monkeypatch):
    import app.market_sessions as ms

    real_zone = ms.ZoneInfo

    def fake_zone(name):
        if name == "America/New_York":
            raise RuntimeError("no tzdata")
        return real_zone(name)

    monkeypatch.setattr(ms, "ZoneInfo", fake_zone)
    row = ms.session_for("us", US_23H_START_MS + 60_000)
    assert row["session"] == "unknown"
    assert "时区" in (row["detail"] or "")
    rows = {item["market"]: item for item in ms.all_sessions(US_23H_START_MS + 60_000)}
    assert len(rows) == len(MARKET_SESSION_SPECS)
    assert rows["us"]["session"] == "unknown"
    assert rows["crypto"]["session"] == "24x7"
    assert rows["cn"]["session"] != "unknown"
    assert rows["hk"]["session"] != "unknown"
