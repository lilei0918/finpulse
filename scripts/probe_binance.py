#!/usr/bin/env python3
"""
阶段 0：Binance 数据可得性探测（只读）

任务：
  1. 拉取合约列表，筛出 BTC/ETH 永续
  2. 筛出 TradFi 永续，列出其中跟踪指数/ETF 的合约
  3. 测 WS 连通性与延迟（markPrice / bookTicker / aggTrade / forceOrder）
  4. 验证 REST 轮询接口：premiumIndex（资金费率+结算时间）、openInterest、
     持仓量历史、多空比（/futures/data/*，区分是否需要签名）
  5. 测现货 WS（BTCUSDT 现货）—— 用于计算基差

本脚本绝不发送任何订单、撤单、划转请求。
"""
import asyncio
import json
import os
import sys
import time

BASE = "https://fapi.binance.com"
SPOT = "https://api.binance.com"
# 2026-03 起 Binance 拆分 WS 端点：
#   /public  = 高频盘口 (bookTicker, depth, trade)
#   /market  = 常规行情 (markPrice, aggTrade, kline, ticker, forceOrder)
# 未带路由路径的旧连接只会收到 /public 数据。
WS_FUT_PUBLIC = "wss://fstream.binance.com/public/stream"
WS_FUT_MARKET = "wss://fstream.binance.com/market/stream"
WS_SPOT = "wss://stream.binance.com:9443/stream"

# 关注的指数/宏观代理候选（在 TradFi 永续中查找）
MACRO_TARGETS = {
    "SPX/S&P": ["SPYUSDT", "SPXUSDT", "SPYXLUSDT", "UPROUSDT", "SPY"],
    "NASDAQ": ["QQQUSDT", "TQQQUSDT", "SQQQUSDT", "QQQ"],
    "半导体": ["SMHUSDT", "SOXXUSDT", "SOXSUSDT", "NVDLUSDT"],
    "黄金/白银": ["GDXUSDT", "GLDUSDT", "SLVUSDT"],
    "债券": ["TMFUSDT", "TBTUSDT", "TLTUSDT"],
    "美元": ["UUPUSDT", "DXYUSDT"],
    "BTC ETF": ["BITOUSDT", "IBITUSDT"],
    "韩国指数": ["KODEX200USDT"],
    "原油": ["USOUSDT", "CLUSDT"],
}


async def get_json(url, timeout=15):
    import httpx
    async with httpx.AsyncClient(timeout=timeout) as client:
        r = await client.get(url)
        return r.json()


async def probe_exchange_info():
    print("\n=== 1. 合约列表 ===")
    data = await get_json(f"{BASE}/fapi/v1/exchangeInfo")
    symbols = data["symbols"]
    perpetuals = [s for s in symbols
                  if s["contractType"] in ("PERPETUAL", "TRADIFI_PERPETUAL")
                  and s["status"] == "TRADING"]
    print(f"交易中合约总数: {len(symbols)}，永续(含TradFi): {len(perpetuals)}")

    print("\n--- BTC / ETH 永续 ---")
    for s in symbols:
        if s["baseAsset"] in ("BTC", "ETH") and s["contractType"] == "PERPETUAL":
            print(f"  {s['symbol']:<14} quote={s['quoteAsset']:<6} "
                  f"pricePrec={s['pricePrecision']} fundingCap={s.get('fundingCap')} "
                  f"fundingRateBase={s.get('fundingRateBase')} fundingRateMax={s.get('fundingRateMax')}")

    print("\n--- TradFi 永续：指数/宏观相关候选 ---")
    tradifi = [s for s in symbols if s["contractType"] == "TRADIFI_PERPETUAL"]
    print(f"TradFi 永续总数: {len(tradifi)}，underlyingType 分布:")
    types = {}
    for s in tradifi:
        t = s.get("underlyingType", "?")
        types[t] = types.get(t, 0) + 1
    for t, n in sorted(types.items()):
        print(f"    {t}: {n}")
    all_tsyms = {s["symbol"] for s in tradifi}
    for label, cands in MACRO_TARGETS.items():
        found = [c for c in cands if c in all_tsyms]
        if found:
            print(f"  {label}: {found}")
    # 列出所有含 SPX/NQ/VIX/USD/INDEX 关键词的符号
    print("\n--- 关键词匹配（SPX/NQ/VIX/USD/DXY/INDEX/DJI/IXIC）---")
    for s in tradifi:
        sym = s["symbol"]
        if any(k in sym for k in ("SPX", "NQ", "VIX", "DXY", "INDEX", "DJI", "IXIC", "SPY")):
            print(f"  {sym:<20} type={s.get('underlyingType')} sub={s.get('underlyingSubType')}")

    # 汇总：完整 TradFi 符号表（写入临时 JSON，便于后续填 config）
    with open("/tmp/finpulse_tradifi.json", "w") as f:
        json.dump([{"symbol": s["symbol"], "underlyingType": s.get("underlyingType"),
                    "underlyingSubType": s.get("underlyingSubType")} for s in tradifi], f)
    print(f"  (完整 TradFi 列表已存 /tmp/finpulse_tradifi.json, {len(tradifi)} 条)")


def _ssl_context():
    """NixOS 上系统 CA 库缺失，必须显式用 certifi 的 CA bundle。"""
    import certifi
    import ssl
    ctx = ssl.create_default_context(cafile=certifi.where())
    return ctx


async def probe_ws(tag, url, payload, n_msgs=3, timeout=15):
    """订阅 WS 流并测量延迟。"""
    import websockets
    t0 = time.time()
    try:
        async with websockets.connect(url, open_timeout=timeout,
                                      ssl=_ssl_context()) as ws:
            await ws.send(json.dumps(payload))
            lat = (time.time() - t0) * 1000
            delays = []
            first_ts = None
            for i in range(n_msgs):
                msg = json.loads(await asyncio.wait_for(ws.recv(), timeout=timeout))
                if "data" in msg and "E" in msg["data"]:
                    ts_ex = msg["data"]["E"]
                    delay = int(time.time() * 1000) - ts_ex
                    delays.append(delay)
                    if first_ts is None:
                        first_ts = ts_ex
            print(f"  ✓ {tag}: 连接耗时 {lat:.0f}ms, 首包交易所时间戳={first_ts}, "
                  f"最新延迟={delays[-1]}ms (共{len(delays)}包)")
            return True
    except Exception as e:
        print(f"  ✗ {tag}: {type(e).__name__}: {e}")
        return False


async def probe_rest_endpoints():
    print("\n=== 3. REST 轮询接口验证 ===")
    checks = [
        ("永续标记价/资金费率/结算时间", f"{BASE}/fapi/v1/premiumIndex"),
        ("永续资金费率历史", f"{BASE}/fapi/v1/fundingRate?symbol=BTCUSDT&limit=3"),
        ("持仓量(现时)", f"{BASE}/fapi/v1/openInterest?symbol=BTCUSDT"),
        ("持仓量历史", f"{BASE}/futures/data/openInterestHist?symbol=BTCUSDT&period=5m&limit=3"),
        ("大户多空账户数比", f"{BASE}/futures/data/globalLongShortAccountRatio?symbol=BTCUSDT&period=5m&limit=3"),
        ("大户持仓量比", f"{BASE}/futures/data/topLongShortPositionRatio?symbol=BTCUSDT&period=5m&limit=3"),
        ("多空人数比(全网)", f"{BASE}/futures/data/globalLongShortAccountRatio?symbol=BTCUSDT&period=5m&limit=3"),
        ("taker 买卖量比", f"{BASE}/futures/data/takerlongshortRatio?symbol=BTCUSDT&period=5m&limit=3"),
        ("现货价格(算基差)", f"{SPOT}/api/v3/ticker/price?symbol=BTCUSDT"),
        ("现货24h(算涨跌)", f"{SPOT}/api/v3/ticker/24hr?symbol=BTCUSDT"),
        ("现货最新成交", f"{SPOT}/api/v3/trades?symbol=BTCUSDT&limit=2"),
    ]
    for name, url in checks:
        try:
            r = await get_json(url, timeout=12)
            if isinstance(r, list):
                ok = len(r) > 0
                sample = r[0] if ok else {}
            else:
                ok = isinstance(r, dict) and r != {}
                sample = r
            if "code" in sample:
                print(f"  ✗ {name}: API 错误 code={sample['code']} msg={sample.get('msg')}")
            else:
                print(f"  ✓ {name}: {json.dumps(sample)[:140]}")
        except Exception as e:
            print(f"  ✗ {name}: {type(e).__name__}: {e}")


async def main():
    print(f"本地时间: {time.strftime('%Y-%m-%d %H:%M:%S %Z')} (UTC{time.timezone/3600:+.0f}h)")
    await probe_exchange_info()
    print("\n=== 2. WS 连通性与延迟 ===")
    streams = [
        ("永续标记价 markPrice@1s", WS_FUT_MARKET, {"method": "SUBSCRIBE",
                                                     "params": ["btcusdt@markPrice@1s", "ethusdt@markPrice@1s"]}),
        ("永续盘口 bookTicker", WS_FUT_PUBLIC, {"method": "SUBSCRIBE",
                                                "params": ["btcusdt@bookTicker"]}),
        ("永续成交 aggTrade", WS_FUT_MARKET, {"method": "SUBSCRIBE",
                                              "params": ["btcusdt@aggTrade"]}),
        ("爆仓流 !forceOrder@arr", WS_FUT_MARKET, {"method": "SUBSCRIBE",
                                                   "params": ["!forceOrder@arr"]}),
        ("现货 bookTicker", WS_SPOT, {"method": "SUBSCRIBE",
                                      "params": ["btcusdt@bookTicker"]}),
        ("现货 kline 1m", WS_SPOT, {"method": "SUBSCRIBE",
                                    "params": ["btcusdt@kline_1m"]}),
    ]
    for tag, url, payload in streams:
        await probe_ws(tag, url, payload)
    await probe_rest_endpoints()
    print("\n✓ Binance 探测完成。结果写入 docs/FINDINGS.md 以人工整理。")


if __name__ == "__main__":
    asyncio.run(main())
