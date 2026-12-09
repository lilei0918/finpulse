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


def test_margin_check_includes_fee_and_suggests_qty():
    """保证金刚好够、手续费不够时，要在本地拦下并给出可下的张数。

    线上：165 张 × 49,692 × 0.01 ÷ 30 = 2,733 保证金，可用 2,760，
    margin 检查放行 → 交易所 51008 Insufficient USDT margin。
    """
    from app.trading.models import (MarginMode, OrderIntent, OrderType, Side,
                                    TimeInForce, dec, AccountSnapshot, PositionState)
    from app.trading.risk import RiskContext, RiskEngine, RiskLimits

    engine = RiskEngine(RiskLimits(max_order_notional=dec("200000"),
                                   max_position_notional=dec("200000"),
                                   max_margin_usage=dec("1.0")))
    account = AccountSnapshot(account_id="okx-demo", exchange="okx", mode="demo",
                              total_equity=dec("2760"), available_balance=dec("2760"))
    intent = OrderIntent("okx-demo", "okx", "BTC/USDT:USDT", Side.BUY, OrderType.LIMIT,
                         dec("165"), price=dec("49692.6"), leverage=dec("30"),
                         margin_mode=MarginMode.CROSS, time_in_force=TimeInForce.GTC)
    intent.metadata["contract_size"] = "0.01"
    decision = engine.check(intent, RiskContext(account=account, quote_price=dec("49692.6")))
    assert not decision.allowed
    assert "保证金不足" in decision.detail
    assert "最多可下" in decision.detail
    # 161 张（约 2,667 + 手续费）应该放行
    ok = OrderIntent("okx-demo", "okx", "BTC/USDT:USDT", Side.BUY, OrderType.LIMIT,
                     dec("160"), price=dec("49692.6"), leverage=dec("30"),
                     margin_mode=MarginMode.CROSS, time_in_force=TimeInForce.GTC)
    ok.metadata["contract_size"] = "0.01"
    assert engine.check(ok, RiskContext(account=account, quote_price=dec("49692.6"))).allowed


def test_simulated_daily_loss_warning_does_not_skip_margin_check():
    """模拟盘"当日亏损只提示"不能提前 return，否则保证金检查被整段跳过。

    线上：demo 账户当日亏损超限 → 返回 allowed=True 的 warn 决策，
    比 165 张要 2,774 U 保证金、可用只有 2,675 U 也没被拦住，
    最后让交易所报 51008。
    """
    from app.trading.models import (AccountSnapshot, MarginMode, OrderIntent,
                                    OrderType, Side, TimeInForce, dec)
    from app.trading.risk import RiskContext, RiskEngine, RiskLimits

    engine = RiskEngine(RiskLimits(max_order_notional=dec("200000"),
                                   max_position_notional=dec("200000"),
                                   max_margin_usage=dec("1.0"),
                                   max_daily_loss_pct=dec("0.2")))
    account = AccountSnapshot(account_id="okx-demo", exchange="okx", mode="demo",
                              total_equity=dec("2675"), available_balance=dec("2675"))
    ctx = RiskContext(account=account, quote_price=dec("49692.6"),
                      daily_loss=dec("1589"))   # 已超当日上限
    intent = OrderIntent("okx-demo", "okx", "BTC/USDT:USDT", Side.BUY, OrderType.LIMIT,
                         dec("165"), price=dec("49692.6"), leverage=dec("30"),
                         margin_mode=MarginMode.CROSS, time_in_force=TimeInForce.GTC)
    intent.metadata["contract_size"] = "0.01"
    decision = engine.check(intent, ctx)
    assert not decision.allowed
    assert decision.rule == "available_margin"
    assert "最多可下" in decision.detail

def test_max_affordable_qty_matches_available_margin():
    from app.trading.models import dec as _dec
    globals().setdefault("dec", _dec)
    """可用 229 U、价格 49,600、30 倍 → 13 张（而不是按旧余额算出的 153 张）。"""
    from app.trading.risk import max_affordable_qty

    assert max_affordable_qty(dec("229.16"), dec("49600"), dec("0.01"), dec("30")) == 13
    # 无钱可开
    assert max_affordable_qty(dec("0"), dec("49600"), dec("0.01"), dec("30")) == 0
    # 1 倍杠杆：单位成本接近整张名义
    assert max_affordable_qty(dec("1000"), dec("50000"), dec("0.01"), dec("1")) == 1
