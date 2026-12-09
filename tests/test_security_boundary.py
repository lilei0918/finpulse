"""本地安全边界单元测试：纯逻辑 / 内存对象，不启动真实服务。"""
from __future__ import annotations

import asyncio
import shutil
import socket
import subprocess
import time
from pathlib import Path
from typing import Any

import pytest

from app import live_news, main, telegram

ROOT = Path(__file__).resolve().parents[1]


# ---------------------------------------------------------------------------
# 1. Logo 缓存统一有界
# ---------------------------------------------------------------------------
def test_logo_cache_put_evicts_oldest_and_is_shared():
    cache: dict[str, tuple[bytes, str]] = {}
    limit = main._LOGO_CACHE_MAX
    for idx in range(limit + 10):
        main._logo_cache_put(cache, f"K{idx}", (bytes([idx % 256]), "image/png"), limit=limit)

    assert len(cache) == limit
    assert "K0" not in cache
    assert f"K{limit + 9}" in cache

    first = next(iter(cache))
    main._logo_cache_put(cache, first, (b"updated", "image/png"), limit=limit)
    assert next(iter(cache)) == first  # 刷新既有 key 不改变淘汰顺序
    assert cache[first][0] == b"updated"


def test_logo_cache_helper_bounds_small_limit():
    cache: dict[str, tuple[bytes, str]] = {}
    for key in ("a", "b", "c"):
        main._logo_cache_put(cache, key, (b"x", "image/png"), limit=2)
    assert list(cache) == ["b", "c"]


# ---------------------------------------------------------------------------
# 2. Host / Origin 校验（宽松默认，严格模式可选）
# ---------------------------------------------------------------------------
def test_host_allowed_local_forms():
    allowed = main._allowed_hosts()
    for value in ("127.0.0.1", "127.0.0.1:8765", "localhost", "localhost:8765",
                  "[::1]", "[::1]:8765", socket.gethostname()):
        assert main._host_allowed(value, allowed), value
    for value in ("evil.example.com", "evil.example.com:8765", "127.0.0.1.evil.com", ""):
        assert not main._host_allowed(value, allowed), value


@pytest.mark.parametrize("origin", [
    "", "null", "file://", "file:///home/user/index.html",
    "http://127.0.0.1:8765", "http://localhost:5173", "https://LOCALHOST",
])
def test_origin_allowed_for_local_sources(origin: str):
    assert main._origin_allowed(origin)


@pytest.mark.parametrize("origin", [
    "http://evil.example", "https://binance.com.evil.example",
    "http://127.0.0.1.evil.example", "javascript:alert(1)",
])
def test_origin_rejected_for_foreign_sources(origin: str):
    assert not main._origin_allowed(origin)


def test_lenient_mode_preserves_local_tools_and_all_reads():
    for method in ("GET", "HEAD", "OPTIONS", "POST"):
        assert main._origin_guard_verdict(method, "127.0.0.1:8765", "", False) is None
    # 即使 Host / Origin 可疑，读请求与 WS 握手也照常放行。
    assert main._origin_guard_verdict("GET", "evil.example", "http://evil.example", False) is None
    assert main._origin_guard_verdict("OPTIONS", "", "http://evil.example", False) is None


def test_lenient_mode_blocks_only_cross_site_writes():
    for method in ("POST", "PUT", "PATCH", "DELETE"):
        assert main._origin_guard_verdict(method, "127.0.0.1:8765", "http://evil.example", False) == "bad_origin"
        for local_origin in ("", "null", "file://", "http://127.0.0.1:8765"):
            assert main._origin_guard_verdict(method, "127.0.0.1:8765", local_origin, False) is None


def test_strict_mode_checks_host_and_origin():
    assert main._origin_guard_verdict("GET", "evil.example:8765", "", True) == "bad_host"
    assert main._origin_guard_verdict("GET", "127.0.0.1:8765", "http://evil.example", True) == "bad_origin"
    assert main._origin_guard_verdict("POST", "localhost:8765", "http://evil.example", True) == "bad_origin"
    # 无 Origin（curl / 本地工具）、file:// / null、本机主机名均放行。
    assert main._origin_guard_verdict("GET", "127.0.0.1:8765", "", True) is None
    assert main._origin_guard_verdict("POST", "127.0.0.1:8765", "file://", True) is None
    assert main._origin_guard_verdict("GET", "", "", True) is None  # HTTP/1.0 无 Host


def test_strict_flag_defaults_off(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("FINPULSE_STRICT_ORIGIN", raising=False)
    monkeypatch.delenv("TBOARD_STRICT_ORIGIN", raising=False)
    assert main._strict_origin_enabled() is False
    monkeypatch.setenv("FINPULSE_STRICT_ORIGIN", "1")
    assert main._strict_origin_enabled() is True
    monkeypatch.setenv("FINPULSE_STRICT_ORIGIN", "0")
    assert main._strict_origin_enabled() is False


def test_allowed_hosts_can_be_extended(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("FINPULSE_ALLOWED_HOSTS", "lan.host, 192.168.1.9")
    assert main._host_allowed("lan.host:8765")
    assert main._origin_allowed("http://192.168.1.9:8765")


# ---------------------------------------------------------------------------
# 3. Telegram 有界队列与有上限重试
# ---------------------------------------------------------------------------
@pytest.fixture
def notifier(monkeypatch: pytest.MonkeyPatch) -> telegram.TelegramNotifier:
    monkeypatch.setattr(telegram, "load_token", lambda: "test-token")
    monkeypatch.setattr(telegram, "load_chat_id", lambda: "test-chat")
    monkeypatch.setattr(telegram, "load_key", lambda: "test-key")
    return telegram.TelegramNotifier(None)  # type: ignore[arg-type]


def test_telegram_queue_is_bounded_and_drops_oldest(notifier: telegram.TelegramNotifier):
    assert notifier.queue.maxsize == telegram.TELEGRAM_QUEUE_MAX
    for idx in range(telegram.TELEGRAM_QUEUE_MAX + 5):
        notifier.handle({"type": "news_1ms", "data": {"id": idx, "title": f"news-{idx}"}})

    assert notifier.queue.qsize() == telegram.TELEGRAM_QUEUE_MAX
    assert notifier.queue.get_nowait()["id"] == 5  # 最旧的 5 条被丢弃
    assert notifier.queue.get_nowait()["id"] == 6


class _RateLimitedResponse:
    status_code = 429

    def json(self) -> dict[str, Any]:
        return {"parameters": {"retry_after": 0}}

    def raise_for_status(self) -> None:
        raise AssertionError("429 不应调用 raise_for_status")


class _AlwaysRateLimitedClient:
    def __init__(self) -> None:
        self.calls = 0

    async def post(self, *args: Any, **kwargs: Any) -> _RateLimitedResponse:
        self.calls += 1
        return _RateLimitedResponse()


@pytest.mark.asyncio
async def test_telegram_429_retries_are_bounded(
    monkeypatch: pytest.MonkeyPatch, notifier: telegram.TelegramNotifier
):
    client = _AlwaysRateLimitedClient()
    notifier.http = client  # type: ignore[assignment]
    delays: list[float] = []
    real_sleep = asyncio.sleep

    async def record_sleep(seconds: float) -> None:
        delays.append(seconds)
        await real_sleep(0)

    monkeypatch.setattr(telegram.asyncio, "sleep", record_sleep)
    await notifier._send_one("限频消息")

    assert client.calls == telegram.TELEGRAM_MAX_429_RETRIES + 1
    assert delays == [1, 2, 4, 8, 16]


# ---------------------------------------------------------------------------
# 4. 资讯广播任务登记与停止时清理
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_one_ms_broadcast_is_tracked_and_cancelled(
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setattr(live_news, "load_key", lambda: "")
    monkeypatch.setattr(live_news, "_save_last_id", lambda value: None)
    started = asyncio.Event()
    release = asyncio.Event()

    async def broadcast(payload: dict[str, Any]) -> None:
        started.set()
        await release.wait()

    feed = live_news.OneMsNews(None, broadcast)  # type: ignore[arg-type]
    feed._add({"id": 1, "title": "测试新闻", "ts": int(time.time() * 1000)})
    await asyncio.wait_for(started.wait(), timeout=1)

    task = next(iter(feed._broadcast_tasks))
    await feed.stop()
    assert task.cancelled()
    assert not feed._broadcast_tasks


@pytest.mark.asyncio
async def test_eqn_broadcast_done_callback_removes_task(
    monkeypatch: pytest.MonkeyPatch,
):
    async def broadcast(payload: dict[str, Any]) -> None:
        return None

    feed = live_news.EqnNews(None, broadcast)  # type: ignore[arg-type]
    feed._add({"id": "eqn:1", "title": "测试新闻", "ts": int(time.time() * 1000)})
    await asyncio.sleep(0)
    await asyncio.sleep(0)  # 让 done_callback 有机会执行
    assert not feed._broadcast_tasks

    started = asyncio.Event()
    release = asyncio.Event()

    async def slow_broadcast(payload: dict[str, Any]) -> None:
        started.set()
        await release.wait()

    feed = live_news.EqnNews(None, slow_broadcast)  # type: ignore[arg-type]
    feed._add({"id": "eqn:2", "title": "待取消新闻", "ts": int(time.time() * 1000)})
    await asyncio.wait_for(started.wait(), timeout=1)
    task = next(iter(feed._broadcast_tasks))
    await feed.stop()
    assert task.cancelled()
    assert not feed._broadcast_tasks


# ---------------------------------------------------------------------------
# 5. Electron 外链白名单（直接执行 main.cjs 中的纯函数，不启动 Electron）
# ---------------------------------------------------------------------------
@pytest.mark.skipif(shutil.which("node") is None, reason="node 不可用")
def test_electron_external_link_allowlist():
    source = (ROOT / "web" / "electron" / "main.cjs").read_text(encoding="utf-8")
    start = source.index("function env(")
    # 只取 env() 与外链白名单纯函数，避开后面的 Electron app 初始化代码。
    end = source.index("// 与 app/paths.py")
    snippet = source[start:end]
    checks = r"""
for (const key of ["FINPULSE_ALLOW_ALL_EXTERNAL", "TBOARD_ALLOW_ALL_EXTERNAL",
                   "FINPULSE_EXTERNAL_DOMAINS", "TBOARD_EXTERNAL_DOMAINS"]) delete process.env[key];
const assert = (ok, msg) => { if (!ok) throw new Error(msg); };
assert(isAllowedExternalUrl("https://www.binance.com/zh-CN/futures/BTCUSDT"), "binance");
assert(isAllowedExternalUrl("https://www.tradingview.com/chart/"), "tradingview");
assert(isAllowedExternalUrl("https://1ms.ai/news"), "1ms.ai");
assert(isAllowedExternalUrl("https://1ms.news/events/1"), "1ms.news");
assert(isAllowedExternalUrl("https://api.eqn.news/public"), "eqn");
assert(isAllowedExternalUrl("https://www.coindesk.com/markets/"), "rss");
assert(isAllowedExternalUrl("https://www.cls.cn/detail/1"), "rss cls");
assert(!isAllowedExternalUrl("https://evil.example.com/?a=1"), "foreign host");
assert(!isAllowedExternalUrl("https://binance.com.evil.example.com/"), "suffix trap");
assert(!isAllowedExternalUrl("javascript:alert(1)"), "bad protocol");
assert(!isAllowedExternalUrl("file:///etc/passwd"), "bad protocol file");
"""
    result = subprocess.run(
        ["node", "-e", snippet + checks],
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    assert result.returncode == 0, result.stderr


def test_trading_browser_origin_policy():
    from app.main import _trading_origin_allowed
    assert _trading_origin_allowed({"host": "127.0.0.1:8765", "origin": "http://localhost:5173"})
    assert not _trading_origin_allowed({"host": "localhost", "origin": "null"})
    assert not _trading_origin_allowed({"host": "example.org"})
