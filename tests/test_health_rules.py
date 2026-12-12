"""健康判定规则测试。

重点锁两件事：
1. **该报的必须报**：连着但长时间没数据、补数积压。
2. **不该报的绝不报**：备用源 stopped、未连接、无时间戳、安静但未超阈值 ——
   报警疲劳会让真问题被忽略。
"""
from __future__ import annotations

from app.health_rules import repair_problems, source_problems

NOW = 1_800_000_000_000


def _src(name: str, *, age_s: float | None, connected=True, detail="cryptofeed+ticker"):
    return {
        "name": name,
        "connected": connected,
        "detail": detail,
        "last_msg_ts": None if age_s is None else NOW - int(age_s * 1000),
    }


def test_fresh_source_is_silent():
    assert source_problems([_src("binance_futures", age_s=5)], now_ms=NOW) == []


def test_stale_source_is_reported_with_age():
    out = source_problems([_src("binance_futures", age_s=900)], now_ms=NOW)
    assert len(out) == 1
    assert "binance_futures" in out[0]
    assert "15 分钟" in out[0]


def test_stopped_backup_source_is_ignored():
    """OKX 备用源 detail=stopped 是正常待命，不能报。"""
    assert source_problems([_src("okx_swap", age_s=9999, detail="stopped")], now_ms=NOW) == []


def test_disconnected_source_is_not_double_reported():
    """未连接已经由 status=degraded 表达，这里不重复刷一条。"""
    assert source_problems([_src("binance_spot", age_s=9999, connected=False)], now_ms=NOW) == []


def test_source_without_timestamp_is_not_guessed():
    assert source_problems([_src("hyperliquid", age_s=None)], now_ms=NOW) == []


def test_threshold_boundary():
    assert source_problems([_src("x", age_s=180)], now_ms=NOW) == []
    assert source_problems([_src("x", age_s=181)], now_ms=NOW) != []


def test_custom_threshold():
    out = source_problems([_src("x", age_s=30)], now_ms=NOW, stale_after_s=10)
    assert len(out) == 1


def test_repair_backlog_reported():
    out = repair_problems({"pending": 6, "oldest_pending_wait_s": 2973.1})
    assert len(out) == 1
    assert "6 个任务" in out[0]
    assert "49 分钟" in out[0] or "50 分钟" in out[0]


def test_repair_queue_empty_is_silent():
    assert repair_problems({"pending": 0, "oldest_pending_wait_s": 9999}) == []
    assert repair_problems({}) == []
    assert repair_problems(None) == []


def test_repair_young_backlog_is_silent():
    assert repair_problems({"pending": 3, "oldest_pending_wait_s": 120}) == []


def test_failed_counter_alone_never_alarms():
    """failed 是只增不减的累计值，不能单独报警（否则永久假红）。"""
    assert repair_problems({"pending": 0, "failed": 999, "oldest_pending_wait_s": 0}) == []


def test_retry_storm_is_reported_as_failure_not_backlog():
    """反复失败（attempts 高）与排队积压是两种问题，文案必须区分。"""
    out = repair_problems({
        "pending": 6, "oldest_pending_wait_s": 3079,
        "retrying": 6, "max_attempts": 7, "last_error": "覆盖 1 根低可信来源行",
    })
    assert len(out) == 1
    assert "反复失败" in out[0]
    assert "7 次" in out[0]
    assert "积压" not in out[0]


def test_single_failure_attempt_is_not_alarming():
    """只失败一两次属于正常重试，不报。"""
    out = repair_problems({"pending": 2, "oldest_pending_wait_s": 100,
                           "retrying": 2, "max_attempts": 2})
    assert out == []


def test_given_up_repairs_are_reported():
    """放弃且仍缺的任务必须报出来，否则缺口静默存在。"""
    out = repair_problems({
        "pending": 0, "failed_recent": 3,
        "failed_detail": "重试 7 次未完成：仍缺 8 根",
    })
    assert len(out) == 1
    assert "已放弃 3 个" in out[0]
    assert "仍缺 8 根" in out[0]


def test_old_failures_do_not_alarm_forever():
    """历史失败保留 7 天供排查，但只报近 24 小时的。"""
    out = repair_problems({"pending": 0, "failed": 99, "failed_recent": 0})
    assert out == []
