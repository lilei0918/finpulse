"""导出「全部」tab 当前展示的标的，便于交给其他 AI 重新分组。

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

MERGED_BUCKETS = {
    "g0": "AI 硬件与半导体", "g1": "AI 硬件与半导体", "g2": "AI 硬件与半导体",
    "g3": "AI 硬件与半导体", "g4": "AI 硬件与半导体",
    "g5": "AI 云与企业软件", "g6": "AI 云与企业软件", "g7": "AI 云与企业软件",
    "g8": "AI 云与企业软件",
    "g9": "互联网与消费", "g12": "互联网与消费",
    "g10": "金融",
    "g11": "医疗健康",
    "g13": "工业、材料与能源", "g15": "工业、材料与能源",
    "g14": "航天、国防与机器人",
    "g16": "ETF", "g17": "ETF",
}
BUCKET_ORDER = [
    "加密货币", "AI 硬件与半导体", "AI 云与企业软件", "互联网与消费",
    "金融", "医疗健康", "工业、材料与能源", "航天、国防与机器人", "ETF",
]


def load_tradfi() -> tuple[dict[str, dict[str, str]], dict[str, str]]:
    """返回 {symbol: {name, brief, group, group_id}} 和 {group_id: title}。"""
    source = (ROOT / "web/src/tradfi.ts").read_text(encoding="utf-8")
    detail: dict[str, dict[str, str]] = {}
    groups: dict[str, str] = {}
    current_id = ""
    current_title = ""
    item_re = re.compile(
        r'symbol:\s*"([^"]+)"\s*,\s*name:\s*"([^"]*)"(?:\s*,\s*brief:\s*"([^"]*)")?'
    )
    for line in source.splitlines():
        group = re.match(r'\s*id:\s*"(g\d+)"', line)
        if group:
            current_id = group.group(1)
        title = re.match(r'\s*title:\s*"([^"]+)"', line)
        if title and current_id:
            current_title = title.group(1)
            groups[current_id] = current_title
        match = item_re.search(line)
        if match:
            symbol, name, brief = match.groups()
            detail[symbol] = {
                "name": name,
                "brief": brief or "",
                "group": current_title,
                "group_id": current_id,
            }
    return detail, groups


async def load_meta() -> dict:
    async with websockets.connect(f"ws://{BACKEND}/ws", max_size=2**24) as ws:
        for _ in range(20):
            message = json.loads(await ws.recv())
            if message.get("type") == "meta":
                return message
    raise RuntimeError("未收到 meta")


def fallback_category(item: dict) -> str:
    tag = str(item.get("tag") or "")
    if tag in {"港股", "A股", "韩国", "商品", "盘前", "指数/外汇", "美股"}:
        return tag
    return "其他"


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
    detail, _groups = load_tradfi()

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
        catalog = detail.get(symbol)
        if item.get("market") == "crypto":
            section = "加密货币"
        elif catalog:
            section = MERGED_BUCKETS.get(catalog["group_id"], catalog["group"])
        else:
            section = fallback_category(item)
        rows.append({
            "当前分类": section,
            "key": key,
            "symbol": symbol,
            "名称": (catalog or {}).get("name") or str(item.get("label") or symbol),
            "备注": (catalog or {}).get("brief") or "",
            "market": str(item.get("market") or ""),
            "tag": str(item.get("tag") or ""),
            "source": str(item.get("source") or ""),
            "在自选": "是" if key in watched else "否",
            "TradFi细分板块": (catalog or {}).get("group") or "",
        })

    order = {name: i for i, name in enumerate(BUCKET_ORDER)}
    rows.sort(key=lambda r: (
        order.get(r["当前分类"], len(order)),
        r["当前分类"],
        r["symbol"],
    ))

    csv_path = out / "tboard-all-symbols.csv"
    with csv_path.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)

    md_path = out / "tboard-all-symbols.md"
    lines = [
        f"# Tboard「全部」标的分组输入",
        "",
        f"共 **{len(rows)}** 个去重后的标的。",
        "",
        "请按业务、行业和相关性把它们重新划分为不超过 12 个分组；",
        "分组名用中文，避免「商品」「美股」这类含义重复的组名；每个标的只出现一次。",
        "输出格式：`分组名 | symbol | 名称`。",
        "",
        "| 当前分类 | symbol | 名称 | 备注 | 在自选 | TradFi细分板块 |",
        "|---|---|---|---|---|---|",
    ]
    for row in rows:
        safe = lambda text: str(text).replace("|", "/").replace("\n", " ").strip()
        lines.append(
            f"| {safe(row['当前分类'])} | {safe(row['symbol'])} | {safe(row['名称'])} | "
            f"{safe(row['备注'])} | {safe(row['在自选'])} | {safe(row['TradFi细分板块'])} |"
        )
    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    print(f"已导出 {len(rows)} 个标的：")
    print(f"  {csv_path}")
    print(f"  {md_path}")


if __name__ == "__main__":
    asyncio.run(main())
