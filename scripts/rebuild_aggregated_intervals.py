"""把 3d/1w/1M/1y 的本地序列从 1d 重新聚合。

背景：旧版本把归档日线原样写进这些周期，导致周/月/年图显示日线。
新代码已在落库前聚合；本脚本负责修复历史脏数据。

用法：
    .venv/bin/python scripts/rebuild_aggregated_intervals.py            # 预演
    .venv/bin/python scripts/rebuild_aggregated_intervals.py --apply    # 执行

执行前请先备份：
    sqlite3 ~/.local/share/finpulse/kline.db ".backup '/path/kline.db.bak'"
或使用 --backup 参数（调用 Python sqlite3 backup API）。
"""
from __future__ import annotations

import argparse
import sqlite3
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.kline_integrity import INTERVAL_MS, expected_next  # noqa: E402
from app.paths import cache_dir  # noqa: E402
from app.sources.futures_klines import DAY_AGG_INTERVALS, aggregate_rows  # noqa: E402

DB_FILE = "kline.db"
TARGETS = ("3d", "1w", "1M", "1y")
SOURCE_RANK = 30


def backup(db_path: Path, dest: Path) -> None:
    src = sqlite3.connect(db_path)
    dst = sqlite3.connect(dest)
    with dst:
        src.backup(dst)
    dst.close()
    src.close()
    print(f"备份已写入 {dest}")


def load_daily(conn: sqlite3.Connection, market: str, symbol: str) -> list[tuple]:
    return conn.execute(
        "SELECT ts,o,h,l,c,v,quote_volume,taker_buy_base,taker_buy_quote,trades,closed "
        "FROM bars WHERE market=? AND symbol=? AND interval='1d' ORDER BY ts",
        (market, symbol),
    ).fetchall()


def rebuild(conn: sqlite3.Connection, market: str, symbol: str,
            daily: list[tuple], apply: bool) -> dict[str, int]:
    now = int(time.time() * 1000)
    rows = []
    for r in daily:
        ts = int(r[0])
        rows.append([ts, r[1], r[2], r[3], r[4], r[5], ts + 60_000 - 1,
                     r[6], r[7], r[8], r[9], None])
    # closed 与 ts 的对应关系，用于聚合后判断桶是否已收盘。
    closed_by_ts = {int(r[0]): bool(r[10]) for r in daily}
    counts: dict[str, int] = {}
    for interval in TARGETS:
        if interval not in DAY_AGG_INTERVALS:
            continue
        bars = aggregate_rows(rows, interval)
        counts[interval] = len(bars)
        if not apply or not bars:
            continue
        conn.execute(
            "DELETE FROM bars WHERE market=? AND symbol=? AND interval=?",
            (market, symbol, interval),
        )
        payload = []
        for bar in bars:
            start = int(bar[0])
            end = expected_next(start, interval)
            members = [ts for ts in closed_by_ts if start <= ts < end]
            closed = 1 if members and all(closed_by_ts[ts] for ts in members) and end <= now else 0
            payload.append((
                symbol, market, interval, start,
                bar[1], bar[2], bar[3], bar[4], bar[5],
                bar[7], bar[9], bar[10], bar[8],
                "rebuild", SOURCE_RANK, closed, now,
            ))
        conn.executemany(
            "INSERT OR REPLACE INTO bars "
            "(symbol,market,interval,ts,o,h,l,c,v,quote_volume,taker_buy_base,"
            " taker_buy_quote,trades,source,rank,closed,updated_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            payload,
        )
    return counts


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=str(cache_dir() / DB_FILE))
    ap.add_argument("--apply", action="store_true", help="真正写入；默认只预演")
    ap.add_argument("--backup", metavar="PATH", help="执行前备份到指定文件")
    args = ap.parse_args()

    db_path = Path(args.db)
    if not db_path.exists():
        raise SystemExit(f"数据库不存在: {db_path}")
    if args.backup:
        backup(db_path, Path(args.backup))
    if not args.apply:
        print("预演模式：不会写库。加 --apply 执行。")

    conn = sqlite3.connect(db_path)
    conn.execute("PRAGMA busy_timeout=5000")
    pairs = conn.execute(
        "SELECT DISTINCT market, symbol FROM bars WHERE interval='1d' ORDER BY market, symbol"
    ).fetchall()
    print(f"1d 序列 {len(pairs)} 条")

    total = {interval: 0 for interval in TARGETS}
    started = time.time()
    for market, symbol in pairs:
        daily = load_daily(conn, market, symbol)
        if not daily:
            continue
        counts = rebuild(conn, market, symbol, daily, args.apply)
        for interval, count in counts.items():
            total[interval] += count
        if args.apply:
            conn.commit()
    if args.apply:
        conn.commit()

    # 没有 1d 底座、但目标周期已有数据的序列：只告警，不擅自删除。
    orphans = conn.execute(
        "SELECT market, symbol, interval, COUNT(*) FROM bars "
        "WHERE interval IN ('3d','1w','1M','1y') "
        "AND NOT EXISTS (SELECT 1 FROM bars d WHERE d.market=bars.market "
        "AND d.symbol=bars.symbol AND d.interval='1d') "
        "GROUP BY market, symbol, interval ORDER BY COUNT(*) DESC LIMIT 20"
    ).fetchall()
    conn.close()

    print("重建目标根数：", {k: v for k, v in total.items()})
    print(f"耗时 {time.time() - started:.1f}s")
    if orphans:
        print("以下序列没有 1d 底座，未处理（建议按需回源）：")
        for row in orphans:
            print("  ", row)


if __name__ == "__main__":
    main()
