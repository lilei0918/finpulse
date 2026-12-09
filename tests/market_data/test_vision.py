from __future__ import annotations

import datetime as dt
import io
import zipfile

import httpx
import pytest

from app.market_data.model import Bar
from app.market_data.vision import compare_local_to_vision, fetch_vision_bars, vision_url


def make_zip(rows):
    text = "open_time,open,high,low,close,volume,close_time,quote_volume,trades,taker_base,taker_quote,ignore\n"
    text += "\n".join(",".join(str(c) for c in row) for row in rows)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("BTCUSDT-5m-2026-12-06.csv", text)
    return buf.getvalue()


@pytest.mark.asyncio
async def test_fetch_vision_zip_parsing():
    content = make_zip([[1796083200000, 1, 2, 0.5, 1.5, 10, 1796083499999, 20, 3, 4, 6, 0]])
    async def handler(request):
        return httpx.Response(200, content=content)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        bars = await fetch_vision_bars(client, "BTCUSDT", "5m", dt.date(2026, 12, 6))
    assert bars and bars[0].ts == 1796083200000
    assert bars[0].source == "binance-vision"


def test_compare_reports_field_mismatch():
    vision = [Bar(ts=0, open=1, high=2, low=0.5, close=1.5, volume=10,
                  quote_volume=20)]
    local = {0: [0, 1, 2, 0.5, 1.6, 10, 1, 20, 3, 4, 6, None]}
    report = compare_local_to_vision(local, vision)
    assert report["mismatch_count"] == 1
    assert report["mismatches"][0]["field"] == "close"


def test_vision_url_shape():
    assert vision_url("BTCUSDT", "5m", dt.date(2026, 12, 6)).endswith(
        "/BTCUSDT/5m/BTCUSDT-5m-2026-12-06.zip")


def test_vision_quality_requires_full_local_coverage():
    bars = [Bar(ts=i, open=1, high=2, low=1, close=2, volume=1) for i in range(2)]
    assert compare_local_to_vision({}, bars)["quality"] == "insufficient"
    assert compare_local_to_vision({0: [0, 1, 2, 1, 2, 1]}, bars)["quality"] == "partial"
