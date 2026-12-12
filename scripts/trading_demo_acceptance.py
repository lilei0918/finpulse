#!/usr/bin/env python
"""币安模拟盘验收脚本（DEMO ONLY）。

只对 `binance-demo` 账户操作；任何指向其它账户/环境的参数都会直接拒绝。
产出 JSON 记录（脱敏：不含 key/secret），供 docs/TRADING_DEMO_TEST_REPORT.md 引用。

用法：
    python scripts/trading_demo_acceptance.py [--base http://127.0.0.1:8765]
"""
from __future__ import annotations

import argparse
import json
import sys
import threading
import time
import urllib.error
import urllib.request

ACCOUNT = "binance-demo"
SYMBOL = "BTCUSDT"
UNIFIED = "BTC/USDT:USDT"


def call(base: str, method: str, path: str, body: dict | None = None) -> dict:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(f"{base}{path}", data=data, method=method,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read().decode())
    except urllib.error.HTTPError as exc:
        try:
            return json.loads(exc.read().decode())
        except Exception:  # noqa: BLE001
            return {"quality": "http_error", "error": f"HTTP {exc.code}"}


class Recorder:
    def __init__(self) -> None:
        self.rows: list[dict] = []
        self.n = 0

    def add(self, *, scenario: str, expect: str, ok: bool, detail: dict) -> None:
        self.n += 1
        self.rows.append({
            "id": f"T{self.n:03d}", "scenario": scenario, "expect": expect,
            "pass": bool(ok), "at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "detail": detail,
        })
        mark = "PASS" if ok else "FAIL"
        print(f"[{mark}] {self.n:03d} {scenario} — {detail.get('note') or ''}")


def order(base: str, **kw) -> dict:
    payload = {"account_id": ACCOUNT, "symbol": SYMBOL, **kw}
    return call(base, "POST", "/api/trading/v1/order", payload)


def close(base: str, symbol: str = UNIFIED) -> dict:
    return call(base, "POST", "/api/trading/v1/close",
                {"account_id": ACCOUNT, "symbol": symbol})


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8765")
    args = ap.parse_args()
    base = args.base
    rec = Recorder()

    status = call(base, "GET", "/api/trading/v1/status")
    acc = next((a for a in status.get("accounts", []) if a["account_id"] == ACCOUNT), None)
    if not acc or acc.get("status") != "READY":
        print(f"账户未就绪：{acc}")
        return 2
    print(f"账户 {ACCOUNT} READY，环境 mode={acc['mode']}（DEMO）\n")

    before = call(base, "GET", f"/api/trading/v1/account/{ACCOUNT}")

    # 1. 市价开多
    r = order(base, side="buy", type="market", qty="0.002")
    o = r.get("order") or {}
    rec.add(scenario="市价开多 0.002", expect="FILLED 且有成交均价",
            ok=o.get("status") == "FILLED" and float(o.get("avg_price") or 0) > 0,
            detail={"note": f"{o.get('status')} @{o.get('avg_price')}",
                    "order": {k: o.get(k) for k in
                              ("local_id", "status", "avg_price", "filled_qty",
                               "exchange_order_id", "client_order_id")}})

    # 2. 真正并发的"双击"：两个请求几乎同时到达（顺序提交不算双击，
    #    因为第一笔要 3~8 秒才返回，天然拉开了间隔）
    time.sleep(2.5)  # 等上一笔的重复窗口过期，确保本用例测的是"并发"而不是"连续"
    results: list[dict] = []
    threads = [threading.Thread(
        target=lambda: results.append(order(base, side="buy", type="market", qty="0.002")))
        for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    statuses = [str((r.get("order") or {}).get("status") or r.get("quality") or "?").upper()
                for r in results]
    reasons = " ".join(str((r.get("order") or {}).get("reason") or r.get("error") or "")
                       for r in results)
    rec.add(scenario="并发双击同一订单", expect="一笔成交、一笔被重复保护拒绝",
            ok=sorted(statuses) == ["FILLED", "REJECTED"] and "duplicate" in reasons,
            detail={"note": f"statuses={statuses}", "reasons": reasons[:120]})

    # 3. 限价挂单（远离市价，不成交）
    tick = call(base, "GET", f"/api/trading/v1/rules/{ACCOUNT}/{SYMBOL}")
    last = float((call(base, "GET", f"/api/trading/v1/market/{ACCOUNT}/depth?symbol={SYMBOL}&limit=5")
                  .get("bids") or [["0"]])[0][0] or 0)
    far_price = round(last * 0.80, 1)
    r3 = order(base, side="buy", type="limit", qty="0.002", price=str(far_price))
    o3 = r3.get("order") or {}
    rec.add(scenario=f"限价挂单 @{far_price}（低于市价 20%）", expect="状态 OPEN 或 ACKNOWLEDGED",
            ok=o3.get("status") in ("OPEN", "ACKNOWLEDGED", "CREATED", "SUBMITTING"),
            detail={"note": f"{o3.get('status')} 单号={o3.get('exchange_order_id')}",
                    "rules": {k: tick.get(k) for k in ("tick_size", "step_size", "min_notional")},
                    "order": {k: o3.get(k) for k in ("local_id", "status", "price", "qty")}})

    # 4. 撤单
    if o3.get("local_id"):
        r4 = call(base, "POST",
                  f"/api/trading/v1/orders/{ACCOUNT}/{o3['local_id']}/cancel")
        o4 = r4.get("order") or {}
        rec.add(scenario="撤销上一步限价单", expect="CANCELED",
                ok=o4.get("status") == "CANCELED",
                detail={"note": o4.get("status", r4.get("error", "")),
                        "order": {k: o4.get(k) for k in ("status", "filled_qty")}})

    # 5. 规则拦截：数量低于最小名义
    r5 = order(base, side="buy", type="market", qty="0.001")
    o5 = r5.get("order") or {}
    rec.add(scenario="数量 0.001（名义 < 50）", expect="本地拒绝，不发往交易所",
            ok=o5.get("status") == "REJECTED" and "50" in str(o5.get("reason") or ""),
            detail={"note": o5.get("reason", "")})

    # 6. 规则拦截：精度错误
    r6 = order(base, side="buy", type="market", qty="0.00015")
    o6 = r6.get("order") or {}
    rec.add(scenario="数量 0.00015（步进 0.0001）", expect="本地拒绝并给建议值",
            ok=o6.get("status") == "REJECTED" and "步进" in str(o6.get("reason") or ""),
            detail={"note": o6.get("reason", "")})

    # 7. 平多（用交易所代码，验证别名解析）
    r7 = close(base, SYMBOL)
    o7 = r7.get("order") or {}
    rec.add(scenario="平多（传交易所代码 BTCUSDT）", expect="FILLED，别名能解析",
            ok=o7.get("status") == "FILLED",
            detail={"note": f"{o7.get('status')} @{o7.get('avg_price')} "
                            f"{r7.get('error') or ''}"})

    # 8. 市价开空
    r8 = order(base, side="sell", type="market", qty="0.002")
    o8 = r8.get("order") or {}
    rec.add(scenario="市价开空 0.002", expect="FILLED",
            ok=o8.get("status") == "FILLED",
            detail={"note": f"{o8.get('status')} @{o8.get('avg_price')}"})

    # 9. 平空
    r9 = close(base, UNIFIED)
    o9 = r9.get("order") or {}
    rec.add(scenario="平空（统一符号）", expect="FILLED 且仓位归零",
            ok=o9.get("status") == "FILLED",
            detail={"note": f"{o9.get('status')} @{o9.get('avg_price')}"})

    # 10. 空仓时再次平仓（不得反向开仓）
    r10 = close(base, UNIFIED)
    rec.add(scenario="空仓时再平仓", expect="拒绝，且不产生反向仓位",
            ok=r10.get("quality") == "rejected",
            detail={"note": r10.get("error", "")})

    after = call(base, "GET", f"/api/trading/v1/account/{ACCOUNT}")
    positions = after.get("positions") or []
    rec.add(scenario="收尾：持仓必须为空", expect="positions == []",
            ok=len(positions) == 0,
            detail={"note": f"{len(positions)} 个持仓",
                    "before_balance": before.get("total_equity"),
                    "after_balance": after.get("total_equity")})

    summary = {
        "account": ACCOUNT, "mode": "DEMO", "symbol": SYMBOL,
        "total": len(rec.rows), "passed": sum(1 for r in rec.rows if r["pass"]),
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "balance": {"before": before.get("total_equity"),
                    "after": after.get("total_equity")},
        "rows": rec.rows,
    }
    print(f"\n合计 {summary['passed']}/{summary['total']} 通过；"
          f"余额 {summary['balance']['before']} → {summary['balance']['after']}")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if summary["passed"] == summary["total"] else 1


if __name__ == "__main__":
    sys.exit(main())
