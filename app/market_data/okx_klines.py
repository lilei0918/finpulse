"""OKX 永续 K 线（REST 历史 + 收盘判定），落 v2 库的独立命名空间。

## 命名空间

`bars.market = "okx_swap"`、`source = "okx"`。**绝不写进 `market="futures"`**：
那是 Binance 的原始时间序列，混进去就等于把两家交易所的 OHLCV 拼成一条，
之后再也分不清哪根是谁的（架构文档第 10 节明确禁止）。

## 单位（容易踩的坑）

OKX `/market/candles` 返回 9 列：

```
[ts, o, h, l, c, vol, volCcy, volCcyQuote, confirm]
```

- `vol`      = **合约张数**（BTC 1 张 = 0.01 BTC，不能当成交量用）
- `volCcy`   = 基础币数量  ← 这个才对应 Binance 的 `volume`
- `volCcyQuote` = 计价币成交额 ← 对应 `quote_volume`

## 收盘判定

`confirm == "1"` 才是已收盘。未收盘的根以 `closed=0` 写入，
后续 WS/轮询可以继续更新；写死 `closed=1` 会让它再也更新不了。
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Any, Iterable, Optional

import httpx

log = logging.getLogger(__name__)

REST_BASE = "https://www.okx.com"
HISTORY_PATH = "/api/v5/market/history-candles"
CANDLES_PATH = "/api/v5/market/candles"

#: FinPulse 周期 → OKX bar 参数（注意 OKX 的小时/天是大写 H/D）
BAR_MAP = {
    "1m": "1m", "3m": "3m", "5m": "5m", "15m": "15m", "30m": "30m",
    "1h": "1H", "2h": "2H", "4h": "4H", "6h": "6H", "12h": "12H", "1d": "1D",
}

#: 两个端点的单页上限不同：candles 300，history-candles 100。
PAGE_LIMIT = {"candles": 300, "history": 100}

MARKET = "okx_swap"
SOURCE = "okx"


def bar_param(interval: str) -> Optional[str]:
    return BAR_MAP.get(interval)


def parse_rows(rows: Iterable[list]) -> list[dict]:
    """把 OKX 原始行解析成统一结构，单位换算在这里一次做对。"""
    out: list[dict] = []
    for row in rows or []:
        if len(row) < 6:
            continue
        try:
            ts = int(row[0])
            o, h, l, c = (float(row[i]) for i in range(1, 5))
        except (TypeError, ValueError):
            continue
        def num(idx: int) -> Optional[float]:
            try:
                return float(row[idx])
            except (IndexError, TypeError, ValueError):
                return None
        out.append({
            "ts": ts, "o": o, "h": h, "l": l, "c": c,
            # vol=张数（不用）；volCcy=基础币数量；volCcyQuote=计价成交额
            "v": num(6) if len(row) > 6 else None,
            "quote_volume": num(7) if len(row) > 7 else None,
            "closed": str(row[8]) == "1" if len(row) > 8 else False,
        })
    out.sort(key=lambda r: r["ts"])
    return out


def to_stage_rows(parsed: Iterable[dict]) -> list[list]:
    """转成 KlineStore.stage_bars 需要的 12 列格式（缺失列留 None）。"""
    return [
        [r["ts"], r["o"], r["h"], r["l"], r["c"], r["v"], r["quote_volume"],
         None, None, None]
        for r in parsed
    ]


async def _get(client: httpx.AsyncClient, path: str, params: dict) -> list[list]:
    response = await client.get(REST_BASE + path, params=params, timeout=20,
                                follow_redirects=True)
    response.raise_for_status()
    payload = response.json()
    if str(payload.get("code")) != "0":
        raise RuntimeError(f"OKX {path} 返回错误：{payload.get('code')} {payload.get('msg')}")
    return payload.get("data") or []


async def fetch_latest(client: httpx.AsyncClient, inst_id: str, interval: str,
                       limit: int = 300) -> list[dict]:
    """最近 N 根（含未收盘）。用于首次填充与实时刷新。"""
    bar = bar_param(interval)
    if bar is None:
        raise ValueError(f"OKX 不支持该周期：{interval}")
    rows = await _get(client, CANDLES_PATH,
                      {"instId": inst_id, "bar": bar, "limit": str(min(limit, 300))})
    return parse_rows(rows)


async def fetch_history(client: httpx.AsyncClient, inst_id: str, interval: str,
                        pages: int = 3) -> list[dict]:
    """向更早方向翻页（`after` = 已取到的最早 ts）。"""
    bar = bar_param(interval)
    if bar is None:
        raise ValueError(f"OKX 不支持该周期：{interval}")
    collected: dict[int, dict] = {}
    cursor: Optional[int] = None
    for _ in range(max(1, pages)):
        params = {"instId": inst_id, "bar": bar, "limit": str(PAGE_LIMIT["history"])}
        if cursor is not None:
            params["after"] = str(cursor)
        rows = await _get(client, HISTORY_PATH, params)
        parsed = parse_rows(rows)
        if not parsed:
            break
        for item in parsed:
            collected[item["ts"]] = item
        oldest = min(item["ts"] for item in parsed)
        if cursor is not None and oldest >= cursor:
            break           # 没有更早的数据了，避免死循环
        cursor = oldest
        await asyncio.sleep(0.12)    # 温和限频，别把公共接口打急
    return sorted(collected.values(), key=lambda r: r["ts"])


class OkxKlineService:
    """OKX K 线维护：历史补齐 + 实时刷新 + 落库（独立命名空间）。"""

    def __init__(self, store: Any, mapping: Any, *, http: Any = None) -> None:
        self.store = store
        self.mapping = mapping
        self._http = http
        self._last_fill: dict[tuple[str, str], float] = {}

    def inst_id(self, base: str) -> Optional[str]:
        ref = self.mapping.get(base, "okx_swap") if self.mapping is not None else None
        return ref.native_symbol if ref is not None else None

    def _persist(self, inst_id: str, interval: str, bars: list[dict]) -> int:
        if not bars:
            return 0
        stage = self.store.stage_bars  # type: ignore[attr-defined]
        total = 0
        # 按收盘状态分组写：未收盘的根必须 closed=False，否则后续更新会被拒
        for closed in (True, False):
            chunk = [b for b in bars if b["closed"] is closed]
            if not chunk:
                continue
            total += stage(inst_id, interval, to_stage_rows(chunk),
                           source=SOURCE, closed=closed, market=MARKET)
        return total

    async def refresh(self, client: httpx.AsyncClient, base: str, interval: str,
                      *, pages: int = 2, min_gap_s: float = 30.0) -> int:
        """补齐历史 + 刷新最新，返回写入条数。带最小间隔，避免重复拉取。"""
        inst = self.inst_id(base)
        if inst is None:
            return 0
        key = (base, interval)
        now = time.monotonic()
        if now - self._last_fill.get(key, 0.0) < min_gap_s:
            return 0
        self._last_fill[key] = now

        bars = await fetch_latest(client, inst, interval)
        if pages > 0:
            try:
                older = await fetch_history(client, inst, interval, pages=pages)
                known = {b["ts"] for b in bars}
                bars = sorted(list(bars) + [b for b in older if b["ts"] not in known],
                              key=lambda r: r["ts"])
            except Exception as exc:  # noqa: BLE001 - 历史补齐失败不影响最新价
                log.warning("[okx-klines] %s %s 历史补齐失败: %r", base, interval, exc)
        # 落库键用交易所原始 instId（BTC-USDT-SWAP），不压缩成 base：
        # 保留完整身份，未来若要区分 USDT/USDC 保证金合约才不会混。
        written = self._persist(inst, interval, bars)
        log.info("[okx-klines] %s %s 写入 %d 根（最新收盘=%s）",
                 inst, interval, written, bars[-1]["closed"] if bars else "—")
        return written


# ---------------- WebSocket K 线流 ----------------

#: K 线频道在 **business** 端点，不在 public 端点（踩过：public 订阅 candle 无响应）
WS_BUSINESS = "wss://ws.okx.com/ws/v5/business"


class OkxKlineStream:
    """订阅 OKX `candle*` 频道，把实时 K 线写进独立命名空间。

    与 REST 的分工：REST 负责"历史与缺口补齐"，WS 负责"未收盘根的秒级更新"。
    两者写同一张表、同一个命名空间，靠 `closed` 区分能否继续更新。
    """

    name = "okx_klines"

    def __init__(self, service: "OkxKlineService", pairs: list[tuple[str, str]], *,
                 url: str = WS_BUSINESS, silence_s: float = 90.0,
                 status_cb: Any = None) -> None:
        self.service = service
        self.pairs = list(pairs)          # [(instId, interval), ...]
        self.url = url
        self.silence_s = silence_s
        self.status_cb = status_cb
        self._task: Optional[asyncio.Task] = None
        self._stop = False
        self._connected = False
        self._last_msg: Optional[int] = None
        self._msg_count = 0
        self._errors = 0
        self._reconnects = 0
        self._bars = 0
        self._last_push = 0.0
        self._detail = "stopped"

    # ---------------- 生命周期 ----------------

    def channels(self) -> list[dict]:
        out = []
        for inst, interval in self.pairs:
            bar = bar_param(interval)
            if bar is None:
                continue
            out.append({"channel": f"candle{bar}", "instId": inst})
        return out

    async def start(self) -> None:
        if self._task is not None and not self._task.done():
            return
        self._stop = False
        self._task = asyncio.create_task(self._run(), name="okx-kline-ws")
        log.info("[okx-kline-ws] 启动：%d 个订阅", len(self.channels()))

    async def stop(self) -> None:
        self._stop = True
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        self._connected = False
        self._detail = "stopped"
        self._push()

    def health(self) -> tuple[bool, str]:
        if not self._connected:
            return False, self._detail or "disconnected"
        if self._last_msg is None:
            return False, "no-data"
        age = (int(time.time() * 1000) - self._last_msg) / 1000
        return (age <= self.silence_s, f"{'ok' if age <= self.silence_s else 'stale'} {age:.0f}s")

    def _push_throttled(self, every_s: float = 1.0) -> None:
        """每秒最多推一次状态：否则 health 里的 msg_count 永远停在 0。"""
        now = time.monotonic()
        if now - self._last_push < every_s:
            return
        self._last_push = now
        self._push()

    def _push(self) -> None:
        if self.status_cb is None:
            return
        from ..models import SourceStatus
        try:
            self.status_cb(SourceStatus(
                name=self.name, connected=self._connected,
                last_msg_ts=self._last_msg, error_count=self._errors,
                reconnects=self._reconnects, detail=self._detail,
                msg_count=self._msg_count,
            ))
        except Exception:  # noqa: BLE001
            pass

    # ---------------- 收流 ----------------

    async def _run(self) -> None:
        import websockets

        backoff = 1.0
        while not self._stop:
            try:
                async with websockets.connect(self.url, open_timeout=15,
                                              ping_interval=20, ping_timeout=20,
                                              max_queue=2048) as ws:
                    subs = self.channels()
                    if subs:
                        await ws.send(json.dumps({"op": "subscribe", "args": subs}))
                    self._connected = True
                    self._detail = "streaming"
                    self._push()
                    log.info("[okx-kline-ws] 已连接 %s（%d 个订阅）", self.url, len(subs))
                    backoff = 1.0
                    while not self._stop:
                        try:
                            raw = await asyncio.wait_for(ws.recv(),
                                                         timeout=max(60.0, self.silence_s))
                        except asyncio.TimeoutError:
                            self._detail = f"静默 {self.silence_s:.0f}s，重连"
                            log.warning("[okx-kline-ws] 静默无消息，主动重连")
                            break
                        except Exception as exc:  # noqa: BLE001 - 含 ConnectionClosed
                            self._detail = f"closed {exc}"
                            break
                        self._msg_count += 1
                        self._push_throttled()
                        try:
                            msg = json.loads(raw)
                        except json.JSONDecodeError:
                            continue
                        self.handle_message(msg)
            except asyncio.CancelledError:
                break
            except Exception as exc:  # noqa: BLE001
                self._errors += 1
                self._detail = f"{type(exc).__name__}: {exc}"
                log.warning("[okx-kline-ws] 连接异常，%.0fs 后重连: %s", backoff, exc)
                try:
                    await asyncio.sleep(backoff)
                except asyncio.CancelledError:
                    break
                backoff = min(backoff * 2, 30.0)
            finally:
                self._connected = False
                self._reconnects += 1
                self._push()

    def handle_message(self, msg: dict) -> None:
        """处理一帧 candle 推送。独立方法，便于固定 payload 单测。"""
        arg = msg.get("arg") or {}
        channel = str(arg.get("channel") or "")
        if not channel.startswith("candle"):
            return
        inst = str(arg.get("instId") or "")
        rows = msg.get("data") or []
        if not rows or not inst:
            return
        interval = _interval_of(channel)
        if interval is None:
            return
        parsed = parse_rows(rows)
        if not parsed:
            return
        self._last_msg = int(time.time() * 1000)
        written = self.service._persist(inst, interval, parsed)
        self._bars += written


def _interval_of(channel: str) -> Optional[str]:
    """candle3m → 3m；candle1H → 1h（与内部周期命名对齐）。"""
    suffix = channel[len("candle"):]
    for key, bar in BAR_MAP.items():
        if bar == suffix:
            return key
    return None


# ---------------- 缺口检测与修复 ----------------

#: 周期 → 毫秒。OKX 的 bar 参数与内部周期名不同，这里用内部名索引。
INTERVAL_MS = {
    "1m": 60_000, "3m": 180_000, "5m": 300_000, "15m": 900_000,
    "30m": 1_800_000, "1h": 3_600_000, "2h": 7_200_000, "4h": 14_400_000,
    "6h": 21_600_000, "12h": 43_200_000, "1d": 86_400_000,
}


def missing_slots(ts_list: Iterable[int], interval: str,
                  *, now_ms: Optional[int] = None) -> list[int]:
    """找出序列里缺的时间槽（按周期步长）。

    只比较"已有最早 → 最新一根"之间：历史从哪开始是数据覆盖问题，
    不是缺口；把开头的空档也算进去会永远补不完。
    """
    step = INTERVAL_MS.get(interval)
    if step is None:
        return []
    ts = sorted(set(int(t) for t in ts_list))
    if len(ts) < 2:
        return []
    have = set(ts)
    out: list[int] = []
    cursor = ts[0]
    last = ts[-1]
    while cursor <= last:
        if cursor not in have:
            out.append(cursor)
        cursor += step
        if len(out) > 5000:      # 防御：异常数据不至于把循环拖死
            break
    return out


class OkxGapRepair:
    """把 OKX 序列里的空洞用 REST 历史补上（只补自己的命名空间）。"""

    def __init__(self, service: "OkxKlineService", store: Any) -> None:
        self.service = service
        self.store = store

    def gaps(self, inst: str, interval: str) -> list[int]:
        bars = self.store.load_bars(inst, interval, market=MARKET)
        return missing_slots(bars.keys(), interval)

    async def repair(self, client: httpx.AsyncClient, inst: str, interval: str,
                     *, pages: int = 3) -> int:
        gaps = self.gaps(inst, interval)
        if not gaps:
            return 0
        log.info("[okx-klines] %s %s 发现 %d 个缺口，开始补齐", inst, interval, len(gaps))
        older = await fetch_history(client, inst, interval, pages=pages)
        if not older:
            return 0
        # 只写缺口附近的根，避免把整段历史重复写一遍
        wanted = set(gaps)
        picked = [b for b in older if b["ts"] in wanted]
        written = self.service._persist(inst, interval, picked) if picked else 0
        log.info("[okx-klines] %s %s 缺口补齐 %d 根", inst, interval, written)
        return written
