"""权益口径：必须和用户在 OKX 里看到的数字一致。

线上症状：FP 显示 2,864，OKX 显示 3,038。差 174 正好是一条持仓的未实现亏损：
旧实现用的是 ccxt `balance['total']['USDT']`（USDT 现金口径），
而 OKX 的「权益」是 `details[USDT].eq`（含未实现盈亏）。
"""
from __future__ import annotations

from decimal import Decimal

from app.trading.adapters.ccxt_adapter import CcxtAdapter


def raw(total_eq="61280.26", eq="3038.81", cash="3038.81", avail="3038.81"):
    return {"code": "0", "data": [{
        "totalEq": total_eq, "adjEq": "", "availEq": "", "uTime": "1796816400000",
        "details": [{"ccy": "USDT", "eq": eq, "cashBal": cash,
                     "availBal": avail, "eqUsd": "3037.29"}],
    }]}


def test_usdt_equity_is_used_instead_of_total_equity():
    m = CcxtAdapter.okx_account_metrics(raw())
    assert m["usdt_eq"] == Decimal("3038.81")   # 用户在 OKX 看到的
    assert m["total_eq"] == Decimal("61280.26") # 全币种折算，不是同一个数
    assert m["usdt_avail"] == Decimal("3038.81")
    assert m["u_time"] == 1796816400000


def test_unrealized_loss_keeps_equity_below_cash():
    # 有持仓浮亏时 cashBal 高于 eq，权益必须取 eq
    m = CcxtAdapter.okx_account_metrics(raw(eq="3038.81", cash="3212.81"))
    assert m["usdt_eq"] == Decimal("3038.81")
    assert m["usdt_cash"] == Decimal("3212.81")


def test_missing_details_falls_back_to_zero_not_crash():
    m = CcxtAdapter.okx_account_metrics({"code": "0", "data": [{}]})
    assert m["usdt_eq"] == 0 and m["total_eq"] == 0
    m2 = CcxtAdapter.okx_account_metrics({})
    assert m2["usdt_eq"] == 0
