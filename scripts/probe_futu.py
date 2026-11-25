#!/usr/bin/env python3
"""阶段 0：富途 OpenAPI 探测（只读）。

验证认证、批量快照、各品种/市场权限。不调用任何交易接口。
用法：uv run python scripts/probe_futu.py
"""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import httpx  # noqa: E402

from app.futu_auth import API_HOST, FutuCredentials  # noqa: E402

GROUPS = {
    "美股个股": ["US.NVDA", "US.AAPL", "US.MSFT", "US.TSLA", "US.TSM"],
    "美股ETF": ["US.SPY", "US.QQQ", "US.DIA", "US.IWM", "US.VIXY", "US.UUP", "US.SMH"],
    "A股": ["SH.600519", "SZ.000001", "SH.000001", "SZ.399001"],
    "港股": ["HK.00700", "HK.800000"],
    "美股指数": ["US.DJI", "US.SPX", "US.IXIC"],
}
FUTURES = ["US.ESmain", "US.NQmain", "US.YMmain", "US.RTYmain", "US.VXmain", "US.CLmain", "US.GCmain"]


async def post(creds: FutuCredentials, path: str, payload: dict):
    body = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode()
    headers = await creds.headers("POST", path, body=body)
    headers["Content-Type"] = "application/json"
    async with httpx.AsyncClient(timeout=20) as c:
        r = await c.post(API_HOST + path, content=body, headers=headers)
    return r.status_code, r.json()


async def main() -> None:
    creds = FutuCredentials()
    print(f"认证方式: {creds.mode}")

    headers = await creds.headers("GET", "/api/v1.0/server-time")
    async with httpx.AsyncClient(timeout=15) as c:
        r = await c.get(API_HOST + "/api/v1.0/server-time", headers=headers)
    print(f"server-time: HTTP {r.status_code} {r.text[:80]}")

    all_codes = [c for group in GROUPS.values() for c in group]
    status, d = await post(creds, "/api/v1.0/quote/snapshot", {"code_list": all_codes})
    got = {s["code"]: s for s in (d.get("data") or {}).get("snapshot_list") or []}
    print(f"\n快照: HTTP {status} ret={d.get('ret_code')} 返回 {len(got)}/{len(all_codes)}")
    for name, codes in GROUPS.items():
        ok = [c for c in codes if c in got]
        missing = [c for c in codes if c not in got]
        print(f"  {name}: 可用 {len(ok)}/{len(codes)}  " + (f"缺失={missing}" if missing else ""))
        for c in ok:
            s = got[c]
            print(f"     {c:<12} last={s.get('last_price')} prev={s.get('prev_close_price')} "
                  f"pre={s.get('pre_price')} after={s.get('after_price')} overnight={s.get('overnight_price')}")

    status, fi = await post(creds, "/api/v1.0/quote/future-info", {"code_list": FUTURES})
    valid = [x["code"] for x in (fi.get("data") or {}).get("future_info_list") or []]
    print(f"\n期货合约信息: 有效 {len(valid)}/{len(FUTURES)} -> {valid}")
    status, fs = await post(creds, "/api/v1.0/quote/snapshot", {"code_list": FUTURES})
    fgot = [s["code"] for s in (fs.get("data") or {}).get("snapshot_list") or []]
    print(f"期货快照: 有报价 {len(fgot)}/{len(FUTURES)} -> {fgot}")
    if not fgot:
        print("  → 账户/AppKey 无期货行情权限（需期货账户 + CME 数据 + AppKey 期货授权）")


if __name__ == "__main__":
    asyncio.run(main())
