from __future__ import annotations

import base64
import hashlib
import hmac

import httpx
import pytest

from app.okx_trading import (
    OkxSettings, OkxTradingClient, OkxTradingError, account_summary, settings, sign,
)


def cfg(**overrides):
    base = dict(enabled=True, environment="demo", api_key="k", secret="s",
                passphrase="p", max_notional_usdt=100.0,
                spot_inst="BTC-USDT", swap_inst="BTC-USDT-SWAP")
    base.update(overrides)
    return OkxSettings(**base)


def test_signature_matches_okx_recipe():
    expected = base64.b64encode(hmac.new(
        b"secret", b"2026-01-01T00:00:00.000ZGET/api/v5/account/balance",
        hashlib.sha256).digest()).decode()
    assert sign("secret", "2026-01-01T00:00:00.000Z", "GET",
                "/api/v5/account/balance", "") == expected


def test_demo_header_and_private_headers():
    client = OkxTradingClient(httpx.AsyncClient(), cfg())
    headers = client._headers("GET", "/api/v5/account/balance")
    assert headers["x-simulated-trading"] == "1"
    assert headers["OK-ACCESS-KEY"] == "k"
    assert headers["OK-ACCESS-PASSPHRASE"] == "p"
    assert "OK-ACCESS-SIGN" in headers


@pytest.mark.asyncio
async def test_limit_order_rejects_over_max_notional():
    class Fake(OkxTradingClient):
        async def instrument(self, inst_id):
            return {"instId": inst_id, "instType": "SWAP", "minSz": "1",
                    "lotSz": "1", "tickSz": "0.1", "ctVal": "0.01"}
        async def _request(self, *args, **kwargs):
            raise AssertionError("should reject before request")

    client = Fake(httpx.AsyncClient(), cfg(max_notional_usdt=100))
    with pytest.raises(OkxTradingError, match="超过上限"):
        await client.place_limit_order(inst_id="BTC-USDT-SWAP", side="buy",
                                       size=1, price=20000)


@pytest.mark.asyncio
async def test_swap_order_notional_uses_contract_value():
    class Fake(OkxTradingClient):
        async def instrument(self, inst_id):
            return {"instId": inst_id, "instType": "SWAP", "minSz": "1",
                    "lotSz": "1", "tickSz": "0.1", "ctVal": "0.001"}
        async def _request(self, method, path, **kwargs):
            assert path == "/api/v5/trade/order"
            assert kwargs["body"]["tdMode"] == "cross"
            return [{"ordId": "1", "sCode": "0", "sMsg": ""}]

    client = Fake(httpx.AsyncClient(), cfg(max_notional_usdt=100))
    result = await client.place_limit_order(inst_id="BTC-USDT-SWAP", side="buy",
                                             size=2, price=20000)
    assert result["notional_usdt"] == 40
    assert result["ordId"] == "1"


@pytest.mark.asyncio
async def test_live_trading_is_rejected_in_first_iteration():
    class Fake(OkxTradingClient):
        async def instrument(self, inst_id):
            return {"instId": inst_id, "instType": "SWAP", "minSz": "1",
                    "lotSz": "1", "tickSz": "0.1", "ctVal": "0.01"}

    client = Fake(httpx.AsyncClient(), cfg(environment="live"))
    with pytest.raises(OkxTradingError, match="实盘交易未启用"):
        await client.place_limit_order(inst_id="BTC-USDT-SWAP", side="buy",
                                       size=1, price=100)


def test_account_summary_reads_usdt():
    summary = account_summary([{"totalEq": "123.4", "details": [
        {"ccy": "USDT", "availBal": "100"}], "positions": []}], [{"instId": "BTC"}])
    assert summary["balance"] == 100
    assert summary["equity"] == 123.4
    assert summary["positions"] == [{"instId": "BTC"}]


@pytest.mark.asyncio
async def test_quick_plan_blocks_simple_account_mode():
    from app.okx_trading import build_quick_plan

    class Fake(OkxTradingClient):
        async def instrument(self, inst_id):
            return {"instId": inst_id, "instType": "SWAP", "minSz": "0.01",
                    "lotSz": "0.01", "tickSz": "0.1", "ctVal": "0.01"}
        async def account_config(self):
            return {"acctLv": "1", "posMode": "net_mode"}
        async def best_opponent_price(self, inst_id, side):
            return 47000.0

    plan = await build_quick_plan(Fake(httpx.AsyncClient(), cfg()), inst_id="BTC-USDT-SWAP",
                                  side="buy", leverage=30, size_pct=100, sl_pct=-10)
    assert plan["ok"] is False
    assert "acctLv=1" in plan["blockers"][0]


@pytest.mark.asyncio
async def test_quick_plan_opponent_price_and_roe_stop():
    from app.okx_trading import build_quick_plan

    class Fake(OkxTradingClient):
        async def instrument(self, inst_id):
            return {"instId": inst_id, "instType": "SWAP", "minSz": "0.01",
                    "lotSz": "0.01", "tickSz": "0.1", "ctVal": "0.01"}
        async def account_config(self):
            return {"acctLv": "3", "posMode": "net_mode"}
        async def best_opponent_price(self, inst_id, side):
            return 47000.0
        async def set_leverage(self, *args, **kwargs):
            return {"lever": "30"}
        async def max_size(self, *args, **kwargs):
            return {"maxBuy": "10", "maxSell": "10"}

    plan = await build_quick_plan(Fake(httpx.AsyncClient(), cfg(max_notional_usdt=0)),
                                  inst_id="BTC-USDT-SWAP", side="buy", leverage=30,
                                  size_pct=100, sl_pct=-10)
    assert plan["ok"] is True
    assert plan["size"] == 10
    assert plan["price"] == 47000
    expected = round(47000 * (1 - 0.10 / 30), 1)
    assert plan["sl_trigger_px"] == expected
    assert plan["attach_algo"][0]["slTriggerPx"] == str(expected)
    assert "tpTriggerPx" not in plan["attach_algo"][0]


@pytest.mark.asyncio
async def test_close_position_and_cancel_algo_payloads():
    calls = []

    class Fake(OkxTradingClient):
        async def _request(self, method, path, **kwargs):
            calls.append((method, path, kwargs))
            return [{"ok": "1"}]

    client = Fake(httpx.AsyncClient(), cfg())
    await client.close_position("BTC-USDT-SWAP", pos_side=None)
    await client.cancel_algo("BTC-USDT-SWAP", "123")
    assert calls[0][1] == "/api/v5/trade/close-position"
    assert calls[0][2]["body"]["autoCxl"] is True
    assert calls[1][1] == "/api/v5/trade/cancel-algos"
    assert calls[1][2]["body"] == [{"instId": "BTC-USDT-SWAP", "algoId": "123"}]
