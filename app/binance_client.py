"""币安 USD-M 合约 API 客户端（异步）。

安全设计：
- API Key / Secret 只从环境变量读取，绝不落盘到代码或日志。
- 正式网只读：账户/持仓/订单可查询，禁止真实下单/撤单/平仓。
- 测试网通过 BINANCE_FUTURES_TESTNET=true 开启，使用 testnet.binancefuture.com（仅模拟练习）。
- 所有请求带 recvWindow，并对参数做 HMAC-SHA256 签名。
"""
from __future__ import annotations

import hmac
import hashlib
import logging
import os
import time
from typing import Any, Optional
from urllib.parse import urlencode

import httpx

log = logging.getLogger(__name__)

REAL_REST = "https://fapi.binance.com"
TESTNET_REST = "https://testnet.binancefuture.com"
DEFAULT_RECV_WINDOW = 5000


class BinanceAPIError(Exception):
    def __init__(self, msg: str, code: int | None = None, response: dict | None = None):
        super().__init__(msg)
        self.code = code
        self.response = response or {}


class BinanceRealTradingDisabledError(Exception):
    """未显式开启真实交易时，拒绝正式网下单。"""


class BinanceClient:
    """币安 USD-M 合约 API 客户端。"""

    def __init__(
        self,
        api_key: str,
        api_secret: str,
        *,
        testnet: bool | None = None,
        real_trading: bool | None = None,
        registry: Any = None,
        gate: Any = None,
    ) -> None:
        self.api_key = (api_key or "").strip()
        self.api_secret = (api_secret or "").strip()
        self.testnet = testnet if testnet is not None else os.environ.get("BINANCE_FUTURES_TESTNET", "").lower() in ("1", "true", "yes")
        # 正式网永远只读。保留参数以兼容旧调用，但忽略真金白银交易开关。
        self.real_trading = False
        self.base_url = TESTNET_REST if self.testnet else REAL_REST
        self._client: httpx.AsyncClient | None = None
        # 私有 REST 与公共 REST 打的是同一个 API 主机、同一条 IP 链路，
        # 所以同样受 429/418 约束。之前这里完全没有限频：封禁期间
        # 账户查询/下单仍然照发，只会把封禁越拖越久。
        self.registry = registry
        self.gate = gate

    @property
    def ready(self) -> bool:
        return bool(self.api_key and self.api_secret)

    @property
    def mode_label(self) -> str:
        if self.testnet:
            return "testnet"
        if self.real_trading:
            return "real"
        return "real-readonly"

    def _client_sync(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(timeout=30.0, base_url=self.base_url)
        return self._client

    def _sign(self, payload: dict[str, Any]) -> str:
        query = urlencode(payload, doseq=True)
        return hmac.new(
            self.api_secret.encode("utf-8"),
            query.encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()

    def _auth_headers(self) -> dict[str, str]:
        return {"X-MBX-APIKEY": self.api_key}

    def _signed_params(self, params: dict[str, Any] | None = None) -> dict[str, Any]:
        payload = dict(params or {})
        payload["timestamp"] = int(time.time() * 1000)
        payload["recvWindow"] = DEFAULT_RECV_WINDOW
        payload["signature"] = self._sign(payload)
        return payload

    async def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        signed: bool = False,
        data: dict[str, Any] | None = None,
    ) -> Any:
        if not self.ready:
            raise BinanceAPIError("Binance API key/secret 未配置")

        client = self._client_sync()
        headers = self._auth_headers() if signed else {}
        req_params = params or {}
        req_data = None

        if signed:
            if method.upper() in ("POST", "PUT", "DELETE") and data is not None:
                signed_payload = self._signed_params(data)
                req_data = signed_payload
            else:
                req_params = self._signed_params(req_params)

        # 封禁期间直接快速失败：此刻发出也一定被交易所拒绝，
        # 少发一次就少一分把封禁拖长的风险。错误信息要写清楚原因，
        # 别让上层误以为是网络抖动而无限重试。
        if self.gate is not None:
            try:
                allowed = self.gate.allow("futures")
            except Exception:  # noqa: BLE001 - 闸门异常不能拖垮交易查询
                allowed = True
            if not allowed:
                raise BinanceAPIError(
                    "Binance 请求已暂停（限频/封禁中），请等待解禁后重试")

        log.debug("Binance %s %s (signed=%s)", method, path, signed)
        r = await client.request(method, path, params=req_params, data=req_data, headers=headers)
        try:
            body = r.json()
        except Exception:  # noqa: BLE001
            body = {"raw": r.text}

        if self.registry is not None and not r.is_success:
            try:
                self.registry.record(r.status_code, "futures",
                                     headers=getattr(r, "headers", None),
                                     text=getattr(r, "text", ""))
            except Exception:  # noqa: BLE001 - 登记失败不影响主流程
                pass

        if not r.is_success:
            code = body.get("code") if isinstance(body, dict) else None
            msg = body.get("msg", r.text) if isinstance(body, dict) else r.text
            raise BinanceAPIError(f"Binance API {r.status_code}: {msg}", code=code, response=body)

        return body

    # ------------------------------------------------------------------
    # 只读接口
    # ------------------------------------------------------------------
    async def account(self) -> dict[str, Any]:
        """账户信息，包含余额、保证金、杠杆等。"""
        return await self._request("GET", "/fapi/v2/account", signed=True)

    async def positions(self) -> list[dict[str, Any]]:
        """当前持仓风险（包含持仓、杠杆、强平价等）。"""
        return await self._request("GET", "/fapi/v2/positionRisk", signed=True)

    async def open_orders(self, symbol: str | None = None) -> list[dict[str, Any]]:
        """当前未成交订单。"""
        params: dict[str, Any] = {}
        if symbol:
            params["symbol"] = symbol.upper()
        return await self._request("GET", "/fapi/v1/openOrders", params=params, signed=True)

    async def exchange_info(self) -> dict[str, Any]:
        """交易规则与符号精度。"""
        return await self._request("GET", "/fapi/v1/exchangeInfo", signed=False)

    # ------------------------------------------------------------------
    # 交易接口（正式网需要显式开启）
    # ------------------------------------------------------------------
    def _require_trading_allowed(self) -> None:
        if self.testnet:
            return
        raise BinanceRealTradingDisabledError(
            "真实账户仅支持只读查询；本项目不提供真实下单、撤单或平仓。"
        )

    async def place_order(
        self,
        symbol: str,
        side: str,  # BUY / SELL
        qty: float,
        order_type: str = "MARKET",
        price: float | None = None,
        time_in_force: str = "GTC",
        reduce_only: bool = False,
    ) -> dict[str, Any]:
        """下单。"""
        self._require_trading_allowed()
        data: dict[str, Any] = {
            "symbol": symbol.upper(),
            "side": side.upper(),
            "type": order_type.upper(),
            "quantity": str(qty),
            "reduceOnly": "true" if reduce_only else "false",
        }
        if order_type.upper() == "LIMIT":
            if price is None or price <= 0:
                raise BinanceAPIError("限价单必须提供有效 price")
            data["price"] = str(price)
            data["timeInForce"] = time_in_force
        return await self._request("POST", "/fapi/v1/order", signed=True, data=data)

    async def cancel_order(self, symbol: str, order_id: int | str) -> dict[str, Any]:
        """撤单。"""
        self._require_trading_allowed()
        return await self._request(
            "DELETE",
            "/fapi/v1/order",
            signed=True,
            data={"symbol": symbol.upper(), "orderId": str(order_id)},
        )

    async def close_position(self, symbol: str) -> dict[str, Any]:
        """市价平仓（reduceOnly）。会先查询持仓方向再下单。"""
        self._require_trading_allowed()
        pos_list = await self.positions()
        pos = next(
            (p for p in pos_list if p.get("symbol") == symbol.upper() and abs(float(p.get("positionAmt", 0) or 0)) > 0),
            None,
        )
        if pos is None:
            raise BinanceAPIError(f"没有 {symbol} 的持仓可平")
        amt = float(pos.get("positionAmt", 0) or 0)
        side = "SELL" if amt > 0 else "BUY"
        return await self.place_order(
            symbol=symbol,
            side=side,
            qty=abs(amt),
            order_type="MARKET",
            reduce_only=True,
        )

    async def close(self) -> None:
        if self._client and not self._client.is_closed:
            await self._client.aclose()


def _managed_binance_credentials() -> tuple[str, str]:
    try:
        from .trading.credentials import CredentialManager
        found = CredentialManager().get("binance-readonly", env_prefix="BINANCE")
        if found is not None:
            return found.api_key, found.secret
    except Exception:  # noqa: BLE001 - env fallback remains usable
        pass
    return os.environ.get("BINANCE_API_KEY", ""), os.environ.get("BINANCE_API_SECRET", "")


def build_client(config: Any | None = None) -> BinanceClient:
    """从 AppConfig / OS credential store / 环境变量构建客户端。"""
    managed_key, managed_secret = _managed_binance_credentials()
    if managed_key and managed_secret:
        return BinanceClient(managed_key, managed_secret)
    if config is not None:
        return BinanceClient(config.binance_api_key, config.binance_api_secret)
    return BinanceClient(
        os.environ.get("BINANCE_API_KEY", ""),
        os.environ.get("BINANCE_API_SECRET", ""),
    )
