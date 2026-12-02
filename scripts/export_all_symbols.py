"""导出「全部」tab 当前展示的标的及其分类元数据。

用法：
    .venv/bin/python -m scripts.export_all_symbols
    .venv/bin/python -m scripts.export_all_symbols --out exports
"""
from __future__ import annotations

import argparse
import asyncio
import csv
import json
import re
from pathlib import Path

import httpx
import websockets

ROOT = Path(__file__).resolve().parents[1]
BACKEND = "127.0.0.1:8765"
CLASSIFICATION = ROOT / "web/src/classification.generated.json"


def load_tradfi() -> dict[str, dict[str, str]]:
    """返回 {symbol: {name, brief, group}}。"""
    source = (ROOT / "web/src/tradfi.ts").read_text(encoding="utf-8")
    detail: dict[str, dict[str, str]] = {}
    current_title = ""
    item_re = re.compile(
        r'symbol:\s*"([^"]+)"\s*,\s*name:\s*"([^"]*)"(?:\s*,\s*brief:\s*"([^"]*)")?'
    )
    for line in source.splitlines():
        title = re.match(r'\s*title:\s*"([^"]+)"', line)
        if title:
            current_title = title.group(1)
        match = item_re.search(line)
        if match:
            symbol, name, brief = match.groups()
            detail[symbol] = {"name": name, "brief": brief or "", "group": current_title}
    return detail


async def load_meta() -> dict:
    async with websockets.connect(f"ws://{BACKEND}/ws", max_size=2**24) as ws:
        for _ in range(20):
            message = json.loads(await ws.recv())
            if message.get("type") == "meta":
                return message
    raise RuntimeError("未收到 meta")


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default=str(ROOT / "exports"))
    args = parser.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    meta = await load_meta()
    async with httpx.AsyncClient(timeout=10) as client:
        watchlist = (await client.get(f"http://{BACKEND}/api/watchlist")).json()
    watched = set(watchlist.get("keys") or [])
    detail = load_tradfi()
    classification = json.loads(CLASSIFICATION.read_text(encoding="utf-8"))
    symbols_class = classification["symbols"]
    primary_order = [p["name"] for p in classification["primary_order"]]
    sub_order = {
        p["name"]: {sub: i for i, sub in enumerate(p["subs"])}
        for p in classification["primary_order"]
    }
    market_labels = classification["market_labels"]

    items = meta.get("items") or {}
    score = lambda key: (4 if key in watched else 0) + (
        2 if key.endswith(".PERP") else 1 if key.endswith(".WATCH") else 0
    )
    by_symbol: dict[str, str] = {}
    for key, item in items.items():
        if item.get("hidden") or item.get("source") == "futu":
            continue
        symbol = str(item.get("symbol") or "")
        current = by_symbol.get(symbol)
        if not current or score(key) > score(current):
            by_symbol[symbol] = key

    rows: list[dict[str, str]] = []
    for key in by_symbol.values():
        item = items[key]
        symbol = str(item.get("symbol") or "")
        if symbol.endswith("USDT"):
            base = symbol[:-4]
        elif symbol.isdigit() and len(symbol) == 5:
            base = symbol[1:]
        else:
            base = symbol
        catalog = detail.get(symbol)
        cls = symbols_class.get(base, {})
        rows.append({
            "一级分类": cls.get("primary_category", "其他"),
            "二级分类": cls.get("sub_category", "其他"),
            "概念标签": "、".join(cls.get("theme_tags") or []),
            "底层市场": market_labels.get(cls.get("underlying_market", ""), cls.get("underlying_market", "")),
            "上市状态": "IPO前" if cls.get("listing_status") == "pre_ipo" else "已上市",
            "资产类型": cls.get("asset_type", ""),
            "杠杆": cls.get("leverage_factor") or "",
            "反向": "是" if cls.get("is_inverse") else "",
            "核实状态": cls.get("metadata_status", ""),
            "key": key,
            "symbol": symbol,
            "名称": (catalog or {}).get("name") or str(item.get("label") or symbol),
            "备注": (catalog or {}).get("brief") or cls.get("description") or "",
            "在自选": "是" if key in watched else "否",
            "TradFi细分板块": (catalog or {}).get("group") or "",
        })

    order = {name: i for i, name in enumerate(primary_order)}
    rows.sort(key=lambda r: (
        order.get(r["一级分类"], len(order)),
        sub_order.get(r["一级分类"], {}).get(r["二级分类"], 999),
        r["symbol"],
    ))

    csv_path = out / "finpulse-all-symbols.csv"
    with csv_path.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)

    md_path = out / "finpulse-all-symbols.md"
    lines = [
        "# FinPulse「全部」标的分组输入",
        "",
        f"共 **{len(rows)}** 个去重后的标的；已按 11 个一级产业和二级赛道分类。",
        "",
        "| 一级分类 | 二级分类 | symbol | 名称 | 概念标签 | 底层市场 | 在自选 |",
        "|---|---|---|---|---|---|---|",
    ]
    for row in rows:
        safe = lambda text: str(text).replace("|", "/").replace("\n", " ").strip()
        lines.append(
            f"| {safe(row['一级分类'])} | {safe(row['二级分类'])} | {safe(row['symbol'])} | "
            f"{safe(row['名称'])} | {safe(row['概念标签'])} | {safe(row['底层市场'])} | {safe(row['在自选'])} |"
        )
    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    print(f"已导出 {len(rows)} 个标的：")
    print(f"  {csv_path}")
    print(f"  {md_path}")


if __name__ == "__main__":
    asyncio.run(main())
