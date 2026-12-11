"""网关 ⇄ 闸门 的联动故障注入。

覆盖用户第 9 条要求里能在离线环境真实验证的部分：
- 418/429 时网关**不发请求**（快速失败，不排队堆满）
- 403 视为封禁、451 不冷却但也不放行
- RECOVERING 阶段**不掐**用户请求（概率放量只用于积压修复任务）
- 重启后闸门重新算出 BANNED（不因重启"忘记"封禁）
- 探测结果能推进状态机（曾经 report_result 无人调用 → 永远卡在 RECOVERING）
"""
from __future__ import annotations

import asyncio
import time

import pytest

from app.binance_gateway import BinanceRateLimitError, BinanceRequestGateway
from app.market_data.ban_registry import BanRegistry
from app.market_data.gate import BANNED, NORMAL, RATE_LIMITED, RECOVERING, RequestGate


class _Clock:
    def __init__(self, t: float = 1_800_000_000.0):
        self.now = t

    def __call__(self) -> float:
        return self.now

    def advance(self, s: float) -> None:
        self.now += s


class _Resp:
    def __init__(self, status_code: int = 200, body: dict | None = None,
                 text: str = "", headers: dict | None = None):
        self.status_code = status_code
        self._body = body if body is not None else {"ok": True}
        self.text = text
        self.headers = headers or {}

    def json(self):
        return self._body

    def raise_for_status(self) -> None:
        """网关会调用它（httpx 语义）。假响应只做 2xx 校验。"""
        if self.status_code >= 400 and self.status_code not in (418, 429, 451):
            raise RuntimeError(f"HTTP {self.status_code}")


class _Client:
    """记录调用次数的假 httpx 客户端。"""

    def __init__(self, response: _Resp | None = None):
        self.calls: list[str] = []
        self.response = response or _Resp()

    async def get(self, url, *, params=None, timeout=None):
        self.calls.append(url)
        return self.response


def _gw(tmp_path, clock, response=None):
    client = _Client(response)
    registry = BanRegistry(path=tmp_path / "ban.json", clock=clock)
    gate = RequestGate(registry, clock=clock)
    gw = BinanceRequestGateway(client, registry=registry, gate=gate,
                               ban_state_path=tmp_path / "legacy.json")
    return gw, gate, registry, client


def _run(coro):
    return asyncio.run(coro)


def test_banned_gateway_does_not_send_requests(tmp_path):
    clock = _Clock()
    gw, gate, registry, client = _gw(tmp_path, clock)
    registry.record(418, "futures", text="banned until 1800000900000")

    with pytest.raises(BinanceRateLimitError):
        _run(gw.get("https://fapi.binance.com/fapi/v1/klines"))
    assert client.calls == [], "封禁期间一次真实请求都不能发"


def test_rate_limited_gateway_stops_sending(tmp_path):
    clock = _Clock()
    gw, _gate, registry, client = _gw(tmp_path, clock)
    registry.record(429, "futures", headers={"Retry-After": "60"})

    with pytest.raises(BinanceRateLimitError):
        _run(gw.get("https://fapi.binance.com/fapi/v1/klines"))
    assert client.calls == []


def test_recovering_gateway_still_serves_user_requests(tmp_path):
    """RECOVERING 的概率放量只给积压修复用；用户请求不能被随机掐掉。"""
    clock = _Clock()
    gw, gate, registry, client = _gw(tmp_path, clock)
    registry.record(429, "futures", headers={"Retry-After": "10"})
    gate.update()                      # RATE_LIMITED
    clock.advance(11)
    assert gate.update() == RECOVERING

    resp = _run(gw.get("https://fapi.binance.com/fapi/v1/ticker/price"))
    assert resp.status_code == 200
    assert client.calls, "RECOVERING 期间用户请求必须放行"


def test_successful_request_advances_gate_to_normal(tmp_path):
    """网关成功 = 探测成功。之前没人调用 report_result，状态会卡在 RECOVERING。

    两次请求必须跑在**同一个事件循环**里：网关的 worker 是 create_task 出来的，
    绑定在创建它的 loop 上。分成两个 asyncio.run 的话第二个 loop 没有 worker，
    队列永远无人消费（写测试时实测这里挂死、EXIT=124）。
    """
    clock = _Clock()
    gw, gate, registry, client = _gw(tmp_path, clock)
    registry.record(429, "futures", headers={"Retry-After": "10"})
    gate.update()
    clock.advance(11)
    assert gate.update() == RECOVERING

    async def two_calls():
        await gw.get("https://fapi.binance.com/fapi/v1/ping")
        clock.advance(1)
        await gw.get("https://fapi.binance.com/fapi/v1/ping")

    asyncio.run(two_calls())
    assert gate.update() == NORMAL, "两次成功探测后应恢复正常"


def test_418_response_puts_gate_back_to_banned(tmp_path):
    clock = _Clock()
    gw, gate, registry, client = _gw(
        tmp_path, clock, _Resp(418, text="banned until 1800000900000"))

    with pytest.raises(BinanceRateLimitError):
        _run(gw.get("https://fapi.binance.com/fapi/v1/klines"))
    assert client.calls, "第一次应该真的发出去（此时还不知道被封）"
    assert gate.update() == BANNED
    assert registry.blocked("spot") is True, "418 必须按 IP 级标记全部域"


def test_ban_survives_restart(tmp_path):
    """后端重启：新 registry + 新 gate 必须重新算出 BANNED。"""
    clock = _Clock()
    gw, _gate, registry, _client = _gw(tmp_path, clock)
    registry.record(418, "futures", text="banned until 1800000900000")

    revived_registry = BanRegistry(path=tmp_path / "ban.json", clock=clock)
    revived_gate = RequestGate(revived_registry, clock=clock)
    assert revived_gate.update() == BANNED

    revived_gw = BinanceRequestGateway(
        _Client(), registry=revived_registry, gate=revived_gate,
        ban_state_path=tmp_path / "legacy2.json")
    with pytest.raises(BinanceRateLimitError):
        _run(revived_gw.get("https://fapi.binance.com/fapi/v1/klines"))


def test_403_treated_as_ban_but_451_not_cooling(tmp_path):
    clock = _Clock()
    gw, gate, registry, client = _gw(
        tmp_path, clock, _Resp(403, text="forbidden"))
    with pytest.raises(BinanceRateLimitError):
        _run(gw.get("https://fapi.binance.com/fapi/v1/klines"))
    assert gate.update() == BANNED

    # 451 是地域限制：记录、但不做时间冷却
    clock2 = _Clock()
    gw2, gate2, registry2, _ = _gw(tmp_path / "b", clock2,
                                   _Resp(451, text="restricted location"))
    with pytest.raises(BinanceRateLimitError):
        _run(gw2.get("https://fapi.binance.com/fapi/v1/klines"))
    assert registry2.active_kind("futures") is None
    assert gate2.update() in (NORMAL, RECOVERING)


def test_corrupt_state_file_blocks_then_self_heals(tmp_path):
    """状态文件损坏 → 保守冷却（不是"当作没封"），到期自动恢复。"""
    path = tmp_path / "ban.json"
    path.write_text("{broken", encoding="utf-8")
    clock = _Clock()
    registry = BanRegistry(path=path, clock=clock)
    gate = RequestGate(registry, clock=clock)

    assert gate.update() == RATE_LIMITED
    gw = BinanceRequestGateway(_Client(), registry=registry, gate=gate,
                               ban_state_path=tmp_path / "legacy3.json")
    with pytest.raises(BinanceRateLimitError):
        _run(gw.get("https://fapi.binance.com/fapi/v1/klines"))

    clock.advance(601)                 # 冷却到期
    assert gate.update() == RECOVERING
