"""归档兜底（data.binance.vision）的解析与区间逻辑。

线上背景：币安 REST 被 418 封禁 11 小时后，缺口修复队列只会 skipped_banned，
K 线永远补不上；归档走 S3，不受权重封禁影响，是封禁期唯一的修复通道。
"""
from __future__ import annotations

from datetime import date

import pytest

from app.kline_archive import (ArchiveUnavailable, archive_url, day_slices,
                               fetch_range, parse_archive_csv, supports)


def test_parse_normalises_microsecond_and_second_timestamps():
    csv_text = ("open_time,open,high,low,close,volume\n"
                "1765440000000,1,2,0.5,1.5,10\n"        # 毫秒
                "1765440060000000,1,2,0.5,1.5,10\n"     # 微秒
                "1765440120,1,2,0.5,1.5,10\n")          # 秒
    rows = parse_archive_csv(csv_text)
    assert [r[0] for r in rows] == [1765440000000, 1765440060000, 1765440120000]
    assert rows[0][1:6] == [1.0, 2.0, 0.5, 1.5, 10.0]


def test_parse_skips_header_and_bad_rows():
    rows = parse_archive_csv("open_time,o,h,l,c,v\nnot-a-number,,,,,\n")
    assert rows == []


def test_day_slices_covers_utc_days():
    start = 1765440000000              # 2025-12-11 08:00 CST
    end = start + 86_400_000 * 2 + 1
    days = list(day_slices(start, end))
    assert len(days) == 3
    assert days[0] == date(2025, 12, 11)


def test_archive_url_scope():
    assert "futures/um" in archive_url("BTCUSDT", "1m", date(2026, 12, 9))
    assert "/spot/" in archive_url("BTCUSDT", "1m", date(2026, 12, 9), market="spot")


def test_supports_rejects_unknown_interval():
    assert supports("1m") and supports("4h") and supports("1d")
    assert not supports("7m")


@pytest.mark.asyncio
async def test_fetch_range_keeps_partial_days_and_reports_missing():
    """某天 404（未发布）时其余天仍要写入，并把原因带回来。"""
    rows_ok = [[1765440000000, 1, 2, 0.5, 1.5, 10]]

    class Zip:
        def __init__(self, payload):
            self.payload = payload

    class Resp:
        def __init__(self, status, payload=b""):
            self.status_code = status
            self.content = payload
            self._payload = payload

    class Client:
        def __init__(self):
            import io
            import zipfile
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w") as zf:
                zf.writestr("x.csv", "open_time,o,h,l,c,v\n1765440000000,1,2,0.5,1.5,10\n")
            self.zip_bytes = buf.getvalue()

        async def get(self, url, timeout=30):
            if "2025-12-12" in url:
                return Resp(404)
            return Resp(200, self.zip_bytes)

    rows, problems = await fetch_range(Client(), "BTCUSDT", "1m",
                                       1765440000000, 1765440000000 + 86_400_000 * 2)
    assert rows_ok[0][0] == rows[0][0]
    assert any("未发布" in p for p in problems)


def test_archive_source_can_overwrite_lower_rank_rows(tmp_path):
    """归档写的行必须能覆盖 ccxt/ws 的旧行。

    回归：`SOURCE_RANK` 里漏登记 "vision" 时 rank=0，upsert 守卫
    `excluded.rank > bars.rank` 永远不成立 —— 归档"写入成功"但值不变，
    一致性校验依旧报错。
    """
    from app.kline_db import SOURCE_RANK, KlineStore

    assert SOURCE_RANK["vision"] >= SOURCE_RANK["ccxt"]
    store = KlineStore(tmp_path / "k.db")
    ts = 1765440000000
    store.stage_bars("BTCUSDT", "5m", [[ts, 1, 2, 0.5, 1.5, 10.0]],
                     source="ccxt", market="futures")
    store.flush()
    store.stage_bars("BTCUSDT", "5m", [[ts, 1, 3, 0.5, 2.5, 20.0]],
                     source="vision", market="futures")
    store.flush()
    row = store._conn.execute(  # noqa: SLF001 - 验证落库值
        "SELECT c, v, source FROM bars WHERE symbol='BTCUSDT' AND interval='5m' AND ts=?",
        (ts,)).fetchone()
    assert row[0] == 2.5 and row[1] == 20.0 and row[2] == "vision"
    store.close()
