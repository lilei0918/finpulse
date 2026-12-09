#!/usr/bin/env python3
"""双所口径与周期边界对照（只读验证，不改代码、不下单）。

回答三个问题：

1. **1d / 1w / 1M 的周期起点是否与交易所一致**：Binance 与 OKX 的日线都必须落在
   UTC 00:00，周线落在周一 00:00 UTC。任何偏离都会让「同一根 K 线」跨所错位。
2. **OI 的可用粒度**：Binance `openInterestHist` 支持哪些 period、能回溯多久；
   OKX 的 rubik 接口是日级还是可到分钟。决定我们的 `insufficient` 标注是否诚实。
3. **主动成交（CVD 基础）**：Binance K 线自带 taker buy base/quote（第 9/10 列）；
   OKX K 线没有买卖方向拆分 —— 因此 OKX 侧不能凭空算 CVD。

用法：
    .venv/bin/python scripts/audit_exchange_boundaries.py
"""
from __future__ import annotations

import json
import ssl
import sys
import urllib.parse
import urllib.request
from datetime import datetime, timezone

CTX = ssl.create_default_context(cafile="/etc/ssl/certs/ca-bundle.crt")
BINANCE = "https://fapi.binance.com"
OKX = "https://www.okx.com"


def get(url: str, params: dict | None = None):
    if params:
        url = url + "?" + urllib.parse.urlencode(params)
    request = urllib.request.Request(url, headers={"User-Agent": "finpulse-audit/1"})
    with urllib.request.urlopen(request, timeout=20, context=CTX) as response:
        return json.loads(response.read().decode())


def ts_label(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


def check_alignment() -> int:
    failed = 0
    print("== 1) 周期起点对齐（UTC 日界 / 周一起始） ==")
    for label, bn_interval, okx_bar in (("1d", "1d", "1D"), ("1w", "1w", "1W")):
        try:
            bn = get(f"{BINANCE}/fapi/v1/klines",
                     {"symbol": "BTCUSDT", "interval": bn_interval, "limit": 12})
            okx = get(f"{OKX}/api/v5/market/candles",
                      {"instId": "BTC-USDT-SWAP", "bar": okx_bar, "limit": 12})["data"]
        except Exception as exc:  # noqa: BLE001 - 审计脚本如实报错
            print(f"  {label}: 取数失败 {type(exc).__name__}: {exc}")
            failed += 1
            continue
        bn_ts = sorted(int(row[0]) for row in bn)
        okx_ts = sorted(int(row[0]) for row in okx)
        bad_bn = [t for t in bn_ts if not aligned(t, label)]
        bad_okx = [t for t in okx_ts if not aligned(t, label)]
        # 只用共同覆盖的时间段比较起点集合是否一致
        common = set(bn_ts) & set(okx_ts)
        only_bn = sorted(set(bn_ts) - set(okx_ts))[:3]
        only_okx = sorted(set(okx_ts) - set(bn_ts))[:3]
        print(f"  {label}: Binance {len(bn_ts)} 根 / OKX {len(okx_ts)} 根 / 完全重合 {len(common)} 根")
        print(f"     Binance 未对齐 {len(bad_bn)}；OKX 未对齐 {len(bad_okx)}")
        if bad_bn or bad_okx:
            print("     例：", [ts_label(t) for t in (bad_bn + bad_okx)[:3]])
            failed += 1
        if only_bn or only_okx:
            # 边界差异（例如最新一根尚未收盘）属正常，只做提示
            print("     仅在 Binance：", [ts_label(t) for t in only_bn])
            print("     仅在 OKX    ：", [ts_label(t) for t in only_okx])
    return failed


def aligned(ms: int, interval: str) -> bool:
    dt = datetime.fromtimestamp(ms / 1000, timezone.utc)
    if interval == "1d":
        return (dt.hour, dt.minute, dt.second) == (0, 0, 0)
    if interval == "1w":
        return dt.weekday() == 0 and (dt.hour, dt.minute, dt.second) == (0, 0, 0)
    return True


def check_oi() -> int:
    print("\n== 2) OI 可用粒度 ==")
    failed = 0
    periods = ["5m", "15m", "1h", "4h", "1d"]
    ok_periods = []
    for period in periods:
        try:
            rows = get(f"{BINANCE}/futures/data/openInterestHist",
                       {"symbol": "BTCUSDT", "period": period, "limit": 5})
            if rows:
                ok_periods.append(period)
        except Exception as exc:  # noqa: BLE001
            print(f"  Binance OI {period}: {type(exc).__name__}")
    print(f"  Binance openInterestHist 可用周期: {ok_periods or '无'}")
    # 最早一根：决定能回溯多久（官方约 30 天）
    try:
        rows = get(f"{BINANCE}/futures/data/openInterestHist",
                   {"symbol": "BTCUSDT", "period": "1d", "limit": 30})
        if rows:
            span = (int(rows[-1]["timestamp"]) - int(rows[0]["timestamp"])) / 86_400_000
            print(f"  1d 回溯跨度: {span:.1f} 天（{ts_label(int(rows[0]['timestamp']))} 起）")
    except Exception as exc:  # noqa: BLE001
        print(f"  OI 跨度探测失败: {type(exc).__name__}")
        failed += 1

    try:
        body = get(f"{OKX}/api/v5/rubik/stat/contracts/open-interest-volume",
                   {"ccy": "BTC", "period": "5m"})
        print(f"  OKX rubik OI period=5m → code={body.get('code')} msg={body.get('msg') or ''}")
        if body.get("code") != "0":
            print("  → OKX 无 5m OI 粒度：我们只应存日级/当前值，分钟级必须标 insufficient")
    except Exception as exc:  # noqa: BLE001
        print(f"  OKX OI 探测失败: {type(exc).__name__}: {exc}")
    return failed


def check_taker() -> int:
    print("\n== 3) 主动成交（CVD 基础） ==")
    try:
        bn = get(f"{BINANCE}/fapi/v1/klines",
                 {"symbol": "BTCUSDT", "interval": "5m", "limit": 2})
        sample = bn[-1]
        taker_base, taker_quote = float(sample[9]), float(sample[10])
        total = float(sample[5])
        ratio = (2 * taker_base / total - 1) if total else None
        print(f"  Binance K 线含 taker_buy_base={taker_base} / quote={taker_quote} "
              f"(总量 {total}, 主动买占比 {(taker_base / total * 100 if total else 0):.1f}%)")
        print(f"  → 可据此计算 CVD = Σ(2×taker_buy − volume)；本根净流入比例 {ratio:+.3f}"
              if ratio is not None else "  → 该根无成交量，跳过")
    except Exception as exc:  # noqa: BLE001
        print(f"  Binance 取数失败: {type(exc).__name__}: {exc}")
        return 1

    try:
        okx = get(f"{OKX}/api/v5/market/candles",
                  {"instId": "BTC-USDT-SWAP", "bar": "5m", "limit": 1})["data"][0]
        print(f"  OKX K 线字段数 = {len(okx)}：{okx}")
        print("  → OKX 无 taker 买卖拆分（仅 vol / volCcy / volCcyQuote / confirm），"
              "CVD 必须标 insufficient，不得用买卖价推断")
    except Exception as exc:  # noqa: BLE001
        print(f"  OKX 取数失败: {type(exc).__name__}: {exc}")
        return 1
    return 0


def main() -> int:
    failed = check_alignment()
    failed += check_oi()
    failed += check_taker()
    print("\n结论见 docs/DATA_QUALITY_AUDIT.md「OI / CVD / 双所边界」一节")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
