"""OKX V5 demo trading client (spot + USD-M swap, limit orders only).

Live trading is deliberately disabled in this first iteration.  The module only
reads credentials from the local environment and never returns them to callers.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Optional
from urllib.parse import urlencode

import httpx

from .paths import env

BASE = "https://www.okx.com"
DEMO_HEADER = {"x-simulated-trading": "1"}


class OkxTradingError(RuntimeError):
    def __init__(self, message: str, *, code: str = "", status: int = 502) -> None:
        super().__init__(message)
        self.code = code
        self.status = status


@dataclass
class OkxSettings:
    enabled: bool
    environment: str
    api_key: str
    secret: str
    passphrase: str
    max_notional_usdt: float
    spot_inst: str
    swap_inst: str

    @property
    def configured(self) -> bool:
        return bool(self.api_key and self.secret and self.passphrase)

    @property
    def demo(self) -> bool:
        return self.environment != "live"


def settings() -> OkxSettings:
    return OkxSettings(
        enabled=env("OKX_TRADING_ENABLED", "0").lower() in ("1", "true", "yes", "on"),
        environment=env("OKX_TRADING_ENV", "demo").lower(),
        api_key=env("OKX_API_KEY", ""),
        secret=env("OKX_API_SECRET", ""),
        passphrase=env("OKX_API_PASSPHRASE", ""),
        max_notional_usdt=float(env("OKX_MAX_ORDER_USDT", "100") or 100),
        spot_inst=env("OKX_DEFAULT_SPOT", "BTC-USDT"),
        swap_inst=env("OKX_DEFAULT_SWAP", "BTC-USDT-SWAP"),
    )


def timestamp() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def sign(secret: str, ts: str, method: str, request_path: str, body: str) -> str:
    message = f"{ts}{method.upper()}{request_path}{body}"
    digest = hmac.new(secret.encode(), message.encode(), hashlib.sha256).digest()
    return base64.b64encode(digest).decode()


class OkxTradingClient:
    def __init__(self, client: httpx.AsyncClient, cfg: Optional[OkxSettings] = None) -> None:
        self.client = client
        self.cfg = cfg or settings()
        self._instrument_cache: dict[str, tuple[float, dict]] = {}

    def _headers(self, method: str, path: str, body: str = "") -> dict:
        ts = timestamp()
        headers = {
            "OK-ACCESS-KEY": self.cfg.api_key,
            "OK-ACCESS-SIGN": sign(self.cfg.secret, ts, method, path, body),
            "OK-ACCESS-TIMESTAMP": ts,
            "OK-ACCESS-PASSPHRASE": self.cfg.passphrase,
            "Content-Type": "application/json",
        }
        if self.cfg.demo:
            headers.update(DEMO_HEADER)
        return headers

    async def _request(self, method: str, path: str, *, params: Optional[dict] = None,
                       body: Optional[dict] = None, public: bool = False) -> list[dict]:
        query = urlencode({k: v for k, v in (params or {}).items() if v is not None})
        request_path = path + (f"?{query}" if query else "")
        raw_body = json.dumps(body, separators=(",", ":")) if body is not None else ""
        headers = {} if public else self._headers(method, request_path, raw_body)
        try:
            response = await self.client.request(
                method, BASE + request_path, headers=headers,
                content=raw_body if body is not None else None, timeout=20,
            )
        except httpx.HTTPError as exc:
            raise OkxTradingError(f"OKX 请求失败: {exc}") from exc
        try:
            payload = response.json()
        except ValueError as exc:
            raise OkxTradingError(f"OKX 返回非 JSON ({response.status_code})") from exc
        if response.status_code >= 400 or payload.get("code") != "0":
            raise OkxTradingError(
                str(payload.get("msg") or f"HTTP {response.status_code}"),
                code=str(payload.get("code") or response.status_code),
                status=502,
            )
        return list(payload.get("data") or [])

    async def balance(self) -> list[dict]:
        return await self._request("GET", "/api/v5/account/balance")

    async def positions(self) -> list[dict]:
        return await self._request("GET", "/api/v5/account/positions",
                                   params={"instType": "SWAP"})

    async def pending_orders(self) -> list[dict]:
        return await self._request("GET", "/api/v5/trade/orders-pending")

    async def instruments(self, inst_type: str) -> list[dict]:
        cached = self._instrument_cache.get(inst_type)
        if cached and time.time() - cached[0] < 300:
            return list(cached[1].values())
        rows = await self._request("GET", "/api/v5/public/instruments",
                                   params={"instType": inst_type}, public=True)
        self._instrument_cache[inst_type] = (time.time(), {r.get("instId"): r for r in rows})
        return rows

    async def instrument(self, inst_id: str) -> dict:
        inst_type = "SPOT" if inst_id.count("-") == 1 else "SWAP"
        rows = await self.instruments(inst_type)
        for row in rows:
            if row.get("instId") == inst_id:
                return row
        raise OkxTradingError(f"未知 OKX 产品: {inst_id}", status=400)

    async def place_limit_order(self, *, inst_id: str, side: str, size: float,
                                price: float, td_mode: Optional[str] = None) -> dict:
        inst = await self.instrument(inst_id)
        inst_type = inst.get("instType")
        if inst_type not in ("SPOT", "SWAP"):
            raise OkxTradingError("第一版仅支持现货与永续", status=400)
        if not self.cfg.demo:
            raise OkxTradingError("实盘交易未启用；当前仅允许模拟盘", status=403)
        if side not in ("buy", "sell"):
            raise OkxTradingError("side 必须是 buy 或 sell", status=400)
        if size <= 0 or price <= 0:
            raise OkxTradingError("数量与价格必须大于 0", status=400)
        min_sz = float(inst.get("minSz") or 0)
        lot_sz = float(inst.get("lotSz") or 0)
        tick_sz = float(inst.get("tickSz") or 0)
        if size < min_sz:
            raise OkxTradingError(f"数量低于最小下单量 {min_sz}", status=400)
        if lot_sz > 0 and abs(round(size / lot_sz) * lot_sz - size) > 1e-12:
            raise OkxTradingError(f"数量必须是最小变动 {lot_sz} 的整数倍", status=400)
        if tick_sz > 0 and abs(round(price / tick_sz) * tick_sz - price) > 1e-12:
            raise OkxTradingError(f"价格必须是最小变动 {tick_sz} 的整数倍", status=400)
        if inst_type == "SWAP":
            ct_val = float(inst.get("ctVal") or 0)
            notional = size * ct_val * price
        else:
            notional = size * price
        if notional > self.cfg.max_notional_usdt + 1e-9:
            raise OkxTradingError(
                f"名义金额 {notional:.2f} USDT 超过上限 {self.cfg.max_notional_usdt:.2f}",
                status=400)
        order = {
            "instId": inst_id,
            "tdMode": td_mode or ("cash" if inst_type == "SPOT" else "cross"),
            "side": side,
            "ordType": "limit",
            "px": f"{price:g}",
            "sz": f"{size:g}",
        }
        rows = await self._request("POST", "/api/v5/trade/order", body=order)
        if not rows:
            raise OkxTradingError("下单返回为空")
        row = rows[0]
        if str(row.get("sCode", "0")) != "0":
            raise OkxTradingError(str(row.get("sMsg") or "下单被拒绝"),
                                  code=str(row.get("sCode") or ""), status=422)
        return {**row, "notional_usdt": round(notional, 8), "instType": inst_type}

    async def cancel_order(self, *, inst_id: str, ord_id: str) -> dict:
        rows = await self._request("POST", "/api/v5/trade/cancel-order",
                                   body={"instId": inst_id, "ordId": ord_id})
        if not rows:
            raise OkxTradingError("撤单返回为空")
        row = rows[0]
        if str(row.get("sCode", "0")) != "0":
            raise OkxTradingError(str(row.get("sMsg") or "撤单被拒绝"),
                                  code=str(row.get("sCode") or ""), status=422)
        return row


def account_summary(balance_rows: list[dict], positions: list[dict]) -> dict:
    details = (balance_rows[0].get("details") if balance_rows else None) or []
    usdt = next((d for d in details if d.get("ccy") == "USDT"), {})
    return {
        "balance": float(usdt.get("availBal") or 0),
        "equity": float(balance_rows[0].get("totalEq") or 0) if balance_rows else 0,
        "positions": positions,
    }
