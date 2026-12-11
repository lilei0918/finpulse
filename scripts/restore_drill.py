#!/usr/bin/env python3
"""备份恢复演练：把最新备份恢复到隔离目录，用应用自己的代码读一遍。

为什么需要它：备份"存在"不等于"能恢复"。只检查 timer 和文件大小会漏掉
- 备份件其实是半写状态（没用在线备份 API）
- 完整性 ok 但表结构缺列，应用打不开
- 恢复了但读出来是空壳

## 用法

    .venv/bin/python scripts/restore_drill.py [--keep]

默认恢复到 /tmp/fp-restore-drill，校验完自动清理（`--keep` 保留现场）。
退出码：0 = 全部通过；1 = 有项目不通过。
"""
from __future__ import annotations

import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

LIVE = Path.home() / ".local/share/finpulse"
BACKUPS = LIVE / "backups"
PREFIXES = ("kline", "market_data_v2", "derivatives", "trading")

# 每张必须存在的表：恢复后行数应与线上同量级（允许线上更新）
EXPECTED = {
    "trading.db": ("accounts", "orders", "fills", "order_events", "risk_events"),
    "kline.db": ("bars", "repair_tasks"),
}


def _count(path: Path, table: str) -> int | None:
    try:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        try:
            return conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        finally:
            conn.close()
    except sqlite3.Error:
        return None


def _integrity(path: Path) -> str:
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        return conn.execute("PRAGMA integrity_check").fetchone()[0]
    finally:
        conn.close()


def main(argv: list[str]) -> int:
    keep = "--keep" in argv
    failures: list[str] = []

    if not BACKUPS.is_dir():
        print(f"备份目录不存在：{BACKUPS}")
        return 1

    drill = Path(tempfile.mkdtemp(prefix="fp-restore-drill-"))
    restored: dict[str, Path] = {}
    print(f"演练目录：{drill}\n")

    for prefix in PREFIXES:
        hits = sorted(BACKUPS.glob(f"{prefix}-2*.db"))
        if not hits:
            failures.append(f"{prefix}: 没有备份件")
            print(f"{prefix:<16} 无备份件")
            continue
        src = hits[-1]
        dst = drill / f"{prefix}.db"
        shutil.copy2(src, dst)
        restored[prefix] = dst
        ok = _integrity(dst)
        if ok != "ok":
            failures.append(f"{prefix}: integrity={ok}")
        print(f"{prefix:<16} {src.name}  {dst.stat().st_size/1024/1024:.0f}MB  integrity={ok}")

    print("\n=== 与线上逐表比对 ===")
    for db, tables in EXPECTED.items():
        path = restored.get(db.removesuffix(".db"))
        if path is None:
            continue
        for table in tables:
            live_n = _count(LIVE / db, table)
            drill_n = _count(path, table)
            if drill_n is None:
                failures.append(f"{db}.{table}: 恢复库无法读取")
                print(f"{db}.{table:<16} 恢复库读不出")
                continue
            if live_n is None:
                print(f"{db}.{table:<16} 线上不存在，跳过")
                continue
            if drill_n > live_n:
                failures.append(f"{db}.{table}: 恢复行数多于线上（{drill_n}>{live_n}）")
            print(f"{db}.{table:<16} 线上 {live_n:>9}  恢复 {drill_n:>9}")

    print("\n=== 用应用代码真实读取 ===")
    try:
        from app.kline_db import KlineStore
        store = KlineStore(restored["kline"])
        try:
            bars = store.load_bars("BTCUSDT", "3m", market="futures")
            print(f"KlineStore 打开成功，BTCUSDT 3m {len(bars)} 根")
            if not bars:
                failures.append("kline: 能打开但读不到 BTCUSDT 3m")
        finally:
            store.close()
    except Exception as exc:  # noqa: BLE001
        failures.append(f"kline: {type(exc).__name__}: {exc}")
        print("KlineStore 读取失败:", exc)

    try:
        from app.trading.repository import TradingRepository
        repo = TradingRepository(restored["trading"])
        accounts = repo.list_accounts() if hasattr(repo, "list_accounts") else []
        print(f"TradingRepository 打开成功，账户 {len(accounts)} 个")
        if not accounts:
            failures.append("trading: 恢复库没有账户记录")
    except Exception as exc:  # noqa: BLE001
        failures.append(f"trading: {type(exc).__name__}: {exc}")
        print("TradingRepository 读取失败:", exc)

    if not keep:
        shutil.rmtree(drill, ignore_errors=True)
        print(f"\n已清理演练目录（--keep 可保留）")
    else:
        print(f"\n演练现场保留在 {drill}")

    print()
    if failures:
        print("演练未通过：")
        for item in failures:
            print("  -", item)
        return 1
    print("演练通过：备份可恢复，且应用能正常读取。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
