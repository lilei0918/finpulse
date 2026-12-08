"""OKX V5 demo trading client (spot + USD-M swap, limit orders only).

Live trading is deliberately disabled in this first iteration.  The module only
reads credentials from the local environment and never returns them to callers.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Optional
from urllib.parse import urlencode

import httpx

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


_CREDS_CACHE: tuple[float, tuple[str, str, str]] = (0.0, ("", "", ""))


def _managed_credentials() -> tuple[str, str, str]:
    """OS credential store first, explicit env fallback second."""
    global _CREDS_CACHE
    now = time.time()
    if now - _CREDS_CACHE[0] < 30:
        return _CREDS_CACHE[1]
    key = os.environ.get("OKX_API_KEY", "")
    secret = os.environ.get("OKX_API_SECRET", "")
    passphrase = os.environ.get("OKX_API_PASSPHRASE", "")
    try:
        from .trading.credentials import CredentialManager
        manager = CredentialManager()
        found = manager.get("okx-demo", env_prefix="OKX")
        if found is not None:
            key, secret, passphrase = found.api_key, found.secret, found.passphrase
    except Exception:  # noqa: BLE001 - env fallback remains usable
        pass
    _CREDS_CACHE = (now, (key, secret, passphrase))
    return key, secret, passphrase


def settings() -> OkxSettings:
    # OKX_* are deliberately not FINPULSE_-prefixed: they follow OKX's own
    # ecosystem naming and are loaded from the local .env by config.load_config().
    get = os.environ.get
    key, secret, passphrase = _managed_credentials()
    return OkxSettings(
        enabled=str(get("OKX_TRADING_ENABLED", "0")).lower() in ("1", "true", "yes", "on"),
        environment=str(get("OKX_TRADING_ENV", "demo")).lower(),
        api_key=key,
        secret=secret,
        passphrase=passphrase,
        max_notional_usdt=float(get("OKX_MAX_ORDER_USDT", "100") or 100),
        spot_inst=get("OKX_DEFAULT_SPOT", "BTC-USDT"),
        swap_inst=get("OKX_DEFAULT_SWAP", "BTC-USDT-SWAP"),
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
            detail = ""
            rows = payload.get("data") or []
            if rows:
                first = rows[0] or {}
                if first.get("sMsg"):
                    detail = str(first["sMsg"])
                if first.get("sCode") and str(first["sCode"]) != "0":
                    detail = f"[{first['sCode']}] {detail}"
            message = str(payload.get("msg") or f"HTTP {response.status_code}")
            if detail:
                message = f"{message}: {detail}"
            raise OkxTradingError(
                message,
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

    async def account_config(self) -> dict:
        rows = await self._request("GET", "/api/v5/account/config")
        return rows[0] if rows else {}

    async def ticker(self, inst_id: str) -> dict:
        rows = await self._request("GET", "/api/v5/market/ticker",
                                   params={"instId": inst_id}, public=True)
        if not rows:
            raise OkxTradingError(f"无行情: {inst_id}", status=404)
        return rows[0]

    async def max_size(self, inst_id: str, *, td_mode: str, lever: int,
                       px: Optional[float] = None) -> dict:
        params = {"instId": inst_id, "tdMode": td_mode, "lever": str(lever)}
        if px is not None:
            params["px"] = f"{px:g}"
        rows = await self._request("GET", "/api/v5/account/max-size", params=params)
        return rows[0] if rows else {}

    async def set_leverage(self, inst_id: str, *, lever: int, mgn_mode: str = "cross") -> dict:
        rows = await self._request("POST", "/api/v5/account/set-leverage",
                                   body={"instId": inst_id, "lever": str(lever),
                                         "mgnMode": mgn_mode})
        return rows[0] if rows else {}

    async def best_opponent_price(self, inst_id: str, side: str) -> float:
        row = await self.ticker(inst_id)
        key = "askPx" if side == "buy" else "bidPx"
        try:
            value = float(row.get(key) or 0)
        except (TypeError, ValueError):
            value = 0
        if value <= 0:
            raise OkxTradingError(f"{inst_id} 对手价不可用", status=502)
        return value

    @staticmethod
    def round_down(value: float, step: float) -> float:
        if step <= 0:
            return value
        return round(int(value / step) * step, 12)

    @staticmethod
    def round_to(value: float, step: float) -> float:
        if step <= 0:
            return value
        return round(round(value / step) * step, 12)

    async def order_history(self, limit: int = 50) -> list[dict]:
        return await self._request("GET", "/api/v5/trade/orders-history",
                                   params={"instType": "SWAP", "limit": min(max(limit, 1), 100)})

    async def algo_orders(self) -> list[dict]:
        return await self._request("GET", "/api/v5/trade/orders-algo-pending",
                                   params={"instType": "SWAP", "ordType": "conditional"})

    async def close_position(self, inst_id: str, *, pos_side: Optional[str] = None) -> list[dict]:
        body = {"instId": inst_id, "mgnMode": "cross", "autoCxl": True}
        if pos_side:
            body["posSide"] = pos_side
        return await self._request("POST", "/api/v5/trade/close-position", body=body)

    async def cancel_algo(self, inst_id: str, algo_id: str) -> list[dict]:
        return await self._request("POST", "/api/v5/trade/cancel-algos",
                                   body=[{"instId": inst_id, "algoId": algo_id}])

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
                                price: float, td_mode: Optional[str] = None,
                                attach_algo: Optional[list[dict]] = None,
                                pos_side: Optional[str] = None,
                                notional_cap: Optional[float] = None) -> dict:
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
        cap = self.cfg.max_notional_usdt if notional_cap is None else notional_cap
        if cap > 0 and notional > cap + 1e-9:
            raise OkxTradingError(
                f"名义金额 {notional:.2f} USDT 超过上限 {cap:.2f}",
                status=400)
        order = {
            "instId": inst_id,
            "tdMode": td_mode or ("cash" if inst_type == "SPOT" else "cross"),
            "side": side,
            "ordType": "limit",
            "px": f"{price:g}",
            "sz": f"{size:g}",
        }
        if pos_side and inst_type == "SWAP":
            order["posSide"] = pos_side
        if attach_algo:
            order["attachAlgoOrds"] = attach_algo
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


async def build_quick_plan(client: OkxTradingClient, *, inst_id: str, side: str,
                           leverage: int = 30, size_pct: float = 100.0,
                           sl_pct: float = -10.0) -> dict:
    """Build a 30x cross / opponent-price / 100% / -10% ROE stop plan.

    This never mutates the exchange; it only reads public/private state and sets
    leverage (the one allowed account mutation) when requested.
    """
    if side not in ("buy", "sell"):
        raise OkxTradingError("side 必须是 buy 或 sell", status=400)
    if not (0 < size_pct <= 100):
        raise OkxTradingError("size_pct 必须在 (0,100]", status=400)
    if leverage < 1 or leverage > 100:
        raise OkxTradingError("leverage 必须在 1..100", status=400)
    inst = await client.instrument(inst_id)
    if inst.get("instType") != "SWAP":
        raise OkxTradingError("快捷计划当前仅支持永续合约", status=400)
    config = await client.account_config()
    account_level = int(config.get("acctLv") or 0)
    pos_mode = str(config.get("posMode") or "net_mode")
    blockers: list[str] = []
    if account_level < 2:
        blockers.append(
            "当前模拟盘为简单模式（acctLv=1），请先在 OKX 模拟盘切换到合约/多币种保证金模式")
    price = await client.best_opponent_price(inst_id, side)
    max_row: dict = {}
    if not blockers:
        try:
            # max-size is based on the account's current leverage, so set it
            # before asking for the 100% size.  This call is idempotent.
            await client.set_leverage(inst_id, lever=leverage, mgn_mode="cross")
            max_row = await client.max_size(inst_id, td_mode="cross",
                                            lever=leverage, px=price)
        except OkxTradingError as exc:
            blockers.append(str(exc))
    else:
        max_row = {}
    raw_max = max_row.get("maxBuy" if side == "buy" else "maxSell", "0")
    try:
        max_size = float(raw_max or 0)
    except (TypeError, ValueError):
        max_size = 0.0
    min_sz = float(inst.get("minSz") or 0)
    lot_sz = float(inst.get("lotSz") or 0)
    tick_sz = float(inst.get("tickSz") or 0)
    ct_val = float(inst.get("ctVal") or 0)
    size = OkxTradingClient.round_down(max_size * size_pct / 100.0, lot_sz)
    if max_size <= 0:
        blockers.append("当前账户/模式下无法取得最大可开数量")
    if size < min_sz:
        blockers.append(f"100% 计算数量 {size:g} 低于最小下单量 {min_sz:g}")
    notional = size * ct_val * price
    cap = client.cfg.max_notional_usdt
    if cap > 0 and notional > cap + 1e-9:
        blockers.append(f"名义金额 {notional:.2f} USDT 超过 OKX_MAX_ORDER_USDT={cap:g}")
    move = abs(sl_pct) / 100.0 / leverage
    trigger = price * (1 - move) if side == "buy" else price * (1 + move)
    trigger = OkxTradingClient.round_to(trigger, tick_sz)
    pos_side = None
    if pos_mode == "long_short_mode":
        pos_side = "long" if side == "buy" else "short"
    return {
        "ok": not blockers,
        "blockers": blockers,
        "instId": inst_id,
        "side": side,
        "tdMode": "cross",
        "leverage": leverage,
        "size_pct": size_pct,
        "max_size": max_size,
        "size": size,
        "price": price,
        "price_mode": "opponent1",
        "notional_usdt": round(notional, 8),
        "max_order_usdt": cap,
        "sl_pct": sl_pct,
        "sl_trigger_px": trigger,
        "tp": None,
        "pos_mode": pos_mode,
        "pos_side": pos_side,
        "account_level": account_level,
        "attach_algo": [{
            "slTriggerPx": f"{trigger:g}",
            "slOrdPx": "-1",
            "slTriggerPxType": "last",
        }],
    }


async def execute_quick_plan(client: OkxTradingClient, plan: dict) -> dict:
    if not plan.get("ok"):
        raise OkxTradingError("；".join(plan.get("blockers") or ["计划不可执行"]),
                              status=400)
    await client.set_leverage(plan["instId"], lever=int(plan["leverage"]),
                              mgn_mode="cross")
    return await client.place_limit_order(
        inst_id=plan["instId"], side=plan["side"], size=float(plan["size"]),
        price=float(plan["price"]), td_mode="cross",
        attach_algo=plan.get("attach_algo"), pos_side=plan.get("pos_side"),
        notional_cap=float(plan.get("max_order_usdt") or 0),
    )
