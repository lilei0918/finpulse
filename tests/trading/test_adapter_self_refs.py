"""把「self.xxx() 调用了不存在的方法」变成测试失败。

线上症状：交易所一拒绝订单就报 `AttributeError: 'CcxtAdapter' object has no
attribute 'is_definite_rejection'`，于是本该判 REJECTED 的单被记成 UNKNOWN，
界面提示"请求已发出但未收到确认"，用户以为卡住了。
根因是定义叫 `is_definitive_rejection`、调用写 `is_definite_rejection`（差一个字母）。

这类错误语法检查发现不了，跑起来也只在异常分支才炸。这里做静态扫描：
源码里出现的每个 `self.<name>(` 都必须能在类上找到。
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from app.trading.adapters.ccxt_adapter import CcxtAdapter
from app.trading.oms import OrderManager
from app.trading.service import TradingService

ROOT = Path(__file__).resolve().parents[2] / "app" / "trading"

#: 动态挂载、由适配器/依赖注入提供的可调用属性，不算缺失。
ALLOW: dict[str, set[str]] = {
    "CcxtAdapter": {"client"},          # ccxt 实例，运行时注入
    # 依赖注入进来的可调用对象（__init__ 里赋值）
    "TradingService": {"_adapter_factory", "_stream_factory", "price_provider"},
    "OrderManager": set(),
}


def _self_calls(path: Path) -> set[str]:
    src = path.read_text(encoding="utf-8")
    return set(re.findall(r"self\.([A-Za-z_]\w*)\s*\(", src))


@pytest.mark.parametrize(("cls", "rel"), [
    (CcxtAdapter, "adapters/ccxt_adapter.py"),
    (TradingService, "service.py"),
    (OrderManager, "oms.py"),
])
def test_every_self_call_exists(cls, rel):
    missing = sorted(name for name in _self_calls(ROOT / rel)
                     if not hasattr(cls, name) and name not in ALLOW[cls.__name__])
    assert not missing, f"{cls.__name__} 调用了不存在的方法: {missing}"


@pytest.mark.asyncio
async def test_exchange_rejection_maps_to_rejected_not_crash(monkeypatch):
    """交易所拒绝必须落成 SubmitRejected（可安全重下），不能变成 AttributeError。

    这条覆盖的就是线上那个 bug：错误分支里调用不存在的方法，
    结果所有拒绝都变成 UNKNOWN + "请求已发出但未收到确认"。
    """
    import ccxt

    from app.trading.adapters.base import SubmitRejected
    from app.trading.models import (MarginMode, OrderIntent, OrderType, Side,
                                    TimeInForce, dec)

    adapter = CcxtAdapter.__new__(CcxtAdapter)
    adapter.account_id = "okx-demo"
    adapter.exchange = "okx"
    adapter.mode = "demo"
    adapter._trade_permission = True
    adapter._last_complete_sync = __import__("time").monotonic()

    class Client:
        apiKey = "k"

        async def create_order(self, *a, **k):
            raise ccxt.InvalidOrder('okx {"code":"1","sCode":"51008","sMsg":"Insufficient margin"}')

    adapter.client = Client()
    intent = OrderIntent("okx-demo", "okx", "BTC/USDT:USDT", Side.BUY, OrderType.LIMIT,
                         dec("1"), price=dec("48000"), margin_mode=MarginMode.CROSS,
                         time_in_force=TimeInForce.GTC)
    with pytest.raises(SubmitRejected):
        await adapter.create_order(intent)


def test_describe_error_extracts_okx_batch_scode():
    """批量下单的业务错误在 data[0].sCode/sMsg，顶层只有 "All operations failed"。"""
    exc = RuntimeError('okx {"code":"1","msg":"","data":[{"sCode":"51008",'
                       '"sMsg":"Order failed. Insufficient USDT margin in account"}]}')
    text = CcxtAdapter.describe_error(exc)
    assert "51008" in text
    assert "Insufficient USDT margin" in text
    assert "All operations failed" not in text
