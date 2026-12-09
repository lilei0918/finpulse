"""从 data.binance.vision 归档补齐本地 K 线缺口。

为什么需要它：币安 REST 被 418/451 限频时，缺口修复队列会一直
`skipped_banned`，K 线永远补不上；而 S3 归档不受同样的限频影响。
日线文件在 UTC 次日发布（北京时间约 08:00），所以"今天"的数据要等第二天。

用法:
    SSL_CERT_FILE=/etc/ssl/certs/ca-bundle.crt .venv/bin/python tools/backfill_from_vision.py NVDAUSDT 1m
"""
from __future__ import annotations

import csv
import io
import sys
import time
import urllib.request
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, "/home/lilei/Documents/finpulse")

from app.kline_db import KlineStore  # noqa: E402

DB = "/home/lilei/.local/share/finpulse/kline.db"
SYMBOL = sys.argv[1] if len(sys.argv) > 1 else "NVDAUSDT"
# 可选：只补指定周期与区间  python tools/backfill_from_vision.py BTCUSDT 1m "2026-12-09 21:50" "2026-12-10 06:31"
MARKET = "futures"
BASE = "https://data.binance.vision/data/futures/um/daily/klines"

# 缺口（来自 repair_tasks）
# 缺口区间；不传第二个参数时按下面这些已知缺口补
RANGES = {
    "1m": ("2026-12-08 20:13", "2026-12-10 06:04"),
    "3m": ("2026-12-08 19:15", "2026-12-10 06:03"),
    "5m": ("2026-12-03 21:30", "2026-12-10 06:05"),
}


def parse_local(text: str) -> int:
    return int(datetime.strptime(text, "%Y-%m-%d %H:%M")
               .replace(tzinfo=timezone(timedelta(hours=8))).timestamp() * 1000)


def fetch_day(interval: str, day: str) -> list[list] | None:
    url = f"{BASE}/{SYMBOL}/{interval}/{SYMBOL}-{interval}-{day}.zip"
    try:
        with urllib.request.urlopen(url, timeout=60) as resp:
            raw = resp.read()
    except Exception as exc:  # noqa: BLE001
        print(f"  {day} 下载失败: {type(exc).__name__} {exc}")
        return None
    with zipfile.ZipFile(io.BytesIO(raw)) as zf:
        name = zf.namelist()[0]
        text = zf.read(name).decode("utf-8", "replace")
    rows: list[list] = []
    for row in csv.reader(io.StringIO(text)):
        if not row or not row[0].strip().isdigit():
            continue
        ts = int(row[0])
        if ts > 10**15:          # 微秒 → 毫秒
            ts //= 1000
        rows.append([ts, *row[1:]])
    return rows


def main() -> None:
    store = KlineStore(DB)
    start_all = time.time()
    ranges = RANGES
    if len(sys.argv) >= 5:
        ranges = {sys.argv[2]: (sys.argv[3], sys.argv[4])}
    for interval, (start_text, end_text) in ranges.items():
        start_ts, end_ts = parse_local(start_text), parse_local(end_text)
        day = datetime.fromtimestamp(start_ts / 1000, timezone.utc).date()
        last_day = datetime.fromtimestamp(end_ts / 1000, timezone.utc).date()
        added = 0
        while day <= last_day:
            rows = fetch_day(interval, day.isoformat())
            if rows:
                picked = [r for r in rows if start_ts <= r[0] <= end_ts]
                if picked:
                    store.stage_bars(SYMBOL, interval, picked,
                                     source="binance-vision", market=MARKET)
                    added += store.flush()
                print(f"{interval} {day}: 命中 {len(picked)} 根")
            day += timedelta(days=1)
        print(f"== {interval}: 写入 {added} 根")
    store.flush()
    print(f"完成，用时 {time.time() - start_all:.1f}s")


if __name__ == "__main__":
    main()
