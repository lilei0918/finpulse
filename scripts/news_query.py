#!/usr/bin/env python3
"""查询本地个股资讯库（只读）。

示例：
  uv run python scripts/news_query.py NVDA --days 30 --limit 20
  uv run python scripts/news_query.py US.NVDA --keyword 财报
  uv run python scripts/news_query.py --stats
  uv run python scripts/news_query.py NVDA --json > nvda.json
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.news.store import NewsStore  # noqa: E402
from app.news.symbols import known_tickers, normalize_symbol  # noqa: E402


def fmt_time(ts: int | None) -> str:
    if not ts:
        return "—"
    return datetime.fromtimestamp(int(ts), timezone.utc).strftime("%Y-%m-%d %H:%M")


def main() -> int:
    ap = argparse.ArgumentParser(description="查询 FinPulse 本地个股资讯库")
    ap.add_argument("symbol", nargs="?", help="股票代码，如 NVDA / US.NVDA / NVDAUSDT.PERP")
    ap.add_argument("--days", type=int, default=200, help="回溯天数（默认 200，最大 400）")
    ap.add_argument("--limit", type=int, default=30, help="返回条数（默认 30，最大 500）")
    ap.add_argument("--offset", type=int, default=0, help="分页偏移")
    ap.add_argument("--keyword", "-q", default=None, help="在标题/摘要中搜索关键词")
    ap.add_argument("--json", action="store_true", help="输出完整 JSON")
    ap.add_argument("--stats", action="store_true", help="只显示资讯库统计")
    args = ap.parse_args()

    store = NewsStore()
    try:
        if args.stats:
            cov = store.coverage()
            cov["first_published_at_human"] = fmt_time(cov["first_published_at"])
            cov["last_published_at_human"] = fmt_time(cov["last_published_at"])
            print(json.dumps(cov, ensure_ascii=False, indent=2))
            return 0

        if not args.symbol:
            ap.error("需要 symbol（或使用 --stats）")
        ticker = normalize_symbol(args.symbol)
        if not ticker:
            print(f"不支持的股票代码：{args.symbol}", file=sys.stderr)
            print("可用代码示例：" + ", ".join(sorted(known_tickers())[:20]) + " ...",
                  file=sys.stderr)
            return 2

        result = store.query(ticker, args.days, args.limit, args.offset, args.keyword)
        if args.json:
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0

        span = result.get("span_days") or 0
        active = result.get("active_days") or 0
        coverage = f"有记录 {active} 天"
        if span > active:
            coverage += f"（跨度 {span} 天）"
        print(f"{ticker} · 近 {result['days']} 天 · {result['total']} 条 · {coverage}")
        print(f"库: {store.db_path}")
        if not result["items"]:
            print("（没有匹配资讯）")
            return 0
        for i, it in enumerate(result["items"], 1):
            mark = "T" if it.get("in_title") else "s"
            print(f"\n{i:>2}. [{mark}] {fmt_time(it['published_at'])}  "
                  f"{it['source']}  {'突发' if it['tier'] == 'breaking' else '重要' if it['tier'] == 'important' else ''}")
            print(f"    {it['title']}")
            if it.get("summary"):
                print("    " + it["summary"][:220])
            if it.get("url"):
                print("    " + it["url"])
        return 0
    finally:
        store.close()


if __name__ == "__main__":
    raise SystemExit(main())
