"""把自选里的美股/港股/A股合约对应的正股加入自选与分组映射。

- 只为能映射到 Yahoo/腾讯正股代码的合约生成正股条目；
- 正股来源复用 global_stock（美股/港股）与 cn_stock（A股）；
- 正股写入 config/sources.yaml、config/watchlist.yaml 和用户 watchlist.json；
- 生成 web/src/underlying-map.generated.json，前端 groups 迁移用它把正股放进
  合约所在的自定义分组。

用法：
    .venv/bin/python scripts/link_underlying_stocks.py            # 预演
    .venv/bin/python scripts/link_underlying_stocks.py --apply    # 写入

会先备份 watchlist.json 与两个 yaml。
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import watchlist  # noqa: E402
from app.config import load_config  # noqa: E402
from app.premium import yahoo_for  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
SOURCES = ROOT / "config" / "sources.yaml"
WATCH_YAML = ROOT / "config" / "watchlist.yaml"
MAP_JSON = ROOT / "web" / "src" / "underlying-map.generated.json"

# 没有可交易正股/私有公司，避免生成假代码。
PRIVATE = {
    "OPENAIUSDT", "ANTHROPICUSDT", "MINIMAXUSDT", "ZHIPUUSDT", "MOONSHOTUSDT",
    "UNITREEUSDT", "BOTUSDT", "SPCXUSDT", "SPCXUSD1", "CXMTUSDT",
}
CN_FALLBACK = {"ZHONGJIUSDT": "300308.SZ"}


def stock_for(symbol: str) -> tuple[str, str, str] | None:
    """返回 (stock_key, quote_symbol, market)；不支持返回 None。"""
    symbol = symbol.upper()
    if symbol in PRIVATE:
        return None
    mapping = yahoo_for(symbol)
    if not mapping:
        return None
    yahoo, currency = mapping
    if symbol in CN_FALLBACK:
        yahoo, currency = CN_FALLBACK[symbol], "CNY"
    if currency == "USD":
        base = yahoo.split(".")[0]
        if not re.fullmatch(r"[A-Z0-9-]{1,10}", base):
            return None
        return f"{base}.US", base, "us"
    if currency == "HKD" and yahoo.endswith(".HK"):
        code = re.sub(r"\D", "", yahoo.split(".")[0]).zfill(4)
        return f"{code}.HK", code.zfill(5), "hk"
    if currency == "CNY" and yahoo.endswith((".SH", ".SZ")):
        code = re.sub(r"\D", "", yahoo.split(".")[0])
        return yahoo, code, "cn"
    return None


def watchlist_contracts(cfg) -> dict[str, object]:
    data = watchlist.load()
    keys = set(data.get("refs") or [])
    for row in data.get("binance") or []:
        ticker = str(row.get("ticker") or "").upper().strip()
        for suffix in ("WATCH", "PERP"):
            keys.add(f"{ticker}USDT.{suffix}")
    return {key: cfg.items[key] for key in keys if key in cfg.items}


def yaml_has_key(text: str, key: str) -> bool:
    return re.search(rf"^\\s+{re.escape(key)}:\\s*$", text, re.MULTILINE) is not None


def apply_sources(items: list[dict]) -> None:
    import yaml
    text = SOURCES.read_text(encoding="utf-8")
    marker = "# ---- 自选合约对应的正股（scripts/link_underlying_stocks.py 生成）----"
    if marker in text:
        text = text.split(marker)[0].rstrip() + "\n"
    # 已由 static sources.yaml 定义的键不要重复写进生成段。
    existing: set[str] = set()
    try:
        raw = yaml.safe_load(text) or {}
        for section in raw.values():
            if isinstance(section, dict):
                existing.update(str(k) for k in section)
    except Exception:  # noqa: BLE001
        pass
    pending = sorted(
        (item for item in items if item["key"] not in existing),
        key=lambda item: item["key"],
    )
    if not pending:
        SOURCES.write_text(text, encoding="utf-8")
        return
    lines = [marker, "underlying_stocks:"]
    for item in pending:
        lines += [
            f"  {item['key']}:",
            f"    source: {item['source']}",
            f'    symbol: "{item["symbol"]}"',
            f"    tag: {item['tag']}",
        ]
    SOURCES.write_text(text.rstrip() + "\n\n" + "\n".join(lines) + "\n", encoding="utf-8")


def apply_watch_yaml(items: list[dict]) -> None:
    text = WATCH_YAML.read_text(encoding="utf-8")
    us_block = []
    cn_block = []
    for item in items:
        if yaml_has_key(text, item["key"]):
            continue
        entry = [f"      - key: {item['key']}", f"        label: {item['label']}",
                 f"        market: {item['market']}"]
        if item["market"] in ("us", "hk"):
            us_block += entry
        else:
            cn_block += [line[2:] for line in entry]
    if us_block:
        marker = "# ---- A股现货 ----"
        if marker not in text:
            raise SystemExit("watchlist.yaml 缺少 A股现货 标记")
        text = text.replace(marker, "\n".join(us_block) + "\n\n" + marker, 1)
    if cn_block:
        text = text.rstrip() + "\n" + "\n".join(cn_block) + "\n"
    WATCH_YAML.write_text(text, encoding="utf-8")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    args = ap.parse_args()

    cfg = load_config()
    contracts = watchlist_contracts(cfg)
    mapping: dict[str, str] = {}
    stocks: dict[str, dict] = {}
    new_stocks: dict[str, dict] = {}
    for key, item in contracts.items():
        if item.source != "binance_tradifi":
            continue
        found = stock_for(item.symbol)
        if not found:
            continue
        stock_key, symbol, market = found
        mapping[key] = stock_key
        source = "cn_stock" if market == "cn" else "global_stock"
        spec = {
            "key": stock_key, "symbol": symbol, "market": market,
            "source": source, "tag": {"us": "美股", "hk": "港股", "cn": "A股"}[market],
            "label": f"{item.label}·正股",
        }
        stocks.setdefault(stock_key, spec)
        if stock_key in cfg.items:
            continue
        new_stocks[stock_key] = spec

    print(f"自选合约 {len(contracts)} 个，可映射正股 {len(mapping)} 个，需新增 {len(new_stocks)} 个")
    for stock in sorted(new_stocks.values(), key=lambda x: x["key"]):
        print(f"  + {stock['key']:<12} {stock['market']:<2} {stock['label']}  <- {stock['symbol']}")
    if not args.apply:
        print("预演模式，加 --apply 写入。")
        return

    stamp = time.strftime("%Y%m%d-%H%M%S")
    for path in (SOURCES, WATCH_YAML, Path(watchlist.path())):
        if path.exists():
            shutil.copy2(path, path.with_name(path.name + f".bak-{stamp}"))
    apply_sources(list(stocks.values()))
    if new_stocks:
        apply_watch_yaml(list(new_stocks.values()))

    data = watchlist.load()
    refs = list(dict.fromkeys(data.get("refs") or []))
    order = list(dict.fromkeys(data.get("order") or []))
    for stock_key in mapping.values():
        if stock_key not in refs:
            refs.append(stock_key)
        if stock_key not in order:
            order.append(stock_key)
    data["refs"], data["order"] = refs, order
    p = Path(watchlist.path())
    p.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    p.chmod(0o600)

    MAP_JSON.write_text(
        json.dumps(dict(sorted(mapping.items())), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(f"已写入：新增正股 {len(new_stocks)}，映射 {len(mapping)}，备份后缀 .bak-{stamp}")


if __name__ == "__main__":
    main()
