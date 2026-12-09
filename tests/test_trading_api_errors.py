"""交易 API 的错误语义：区分「还没就绪」和「上游真的坏了」。

初始化期间账户不可用是正常状态。历史实现里 `/api/trading/v1/account/{id}`
在 SYNCING 阶段返回 502，前端按网关错误渲染、运维也会误判成服务崩溃。
"""
from __future__ import annotations

from starlette.responses import JSONResponse

from app.main import _trading_error, app
from app.trading.service import TradingServiceError


def _body(response: JSONResponse) -> dict:
    import json

    return json.loads(response.body)


def test_not_ready_maps_to_409_not_502():
    response = _trading_error(
        TradingServiceError("account not ready: okx-demo (SYNCING)"), account_id="okx-demo")
    assert response.status_code == 409
    body = _body(response)
    assert body["quality"] == "not_ready"
    assert body["retryable"] is True
    assert body["account_id"] == "okx-demo"


def test_real_upstream_failure_stays_502():
    response = _trading_error(RuntimeError("exchange timeout"))
    assert response.status_code == 502
    assert _body(response)["quality"] == "error"


def test_uncaught_service_error_is_handled_globally():
    """没有各路由 try/except 兜底时，也必须是结构化响应而不是框架 500。"""
    assert TradingServiceError in app.exception_handlers
