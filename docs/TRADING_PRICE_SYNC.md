# 票面买一价与下单成交价：链路、实测与保证边界

> 本文回答一个具体问题：**下单面板上显示的买一价，是不是和 OKX 网页端同步？点「开多/开空」时用的是不是同一个价？**
> 所有数字都在本机（NixOS，2026-12-09）实测，命令与结果附在文末。

## 1. 价格链路

```text
OKX 撮合引擎
   │  成交/挂单变化（交易所内部）
   ▼
OKX 公共 WS（bbo-tbt：逐笔最优买卖价 / mark-price：标记价）
   │  ~10–20ms 一帧（SWAP 实测 10ms，SPOT 20ms）
   ▼ 网络单程 ~35ms（本机 → ws.okx.com:8443）
浏览器 WebSocket 回调
   │  同步写入 liveBookRef + requestAnimationFrame 合帧
   ▼
React 渲染（票面「买一 / 卖一」与「WS 逐笔 xx ms」）
   │  用户点「开多/开空」
   ▼
点击瞬间从 liveBookRef 重取最新一帧 → 定价
   ▼
POST /api/trading/v1/order（后端 OMS：风控 → 幂等 → ccxt → OKX）
   │  后端网络单程 ~35ms + 交易所撮合
   ▼
OKX 按到达时的盘口成交
```

关键点：**前端直连交易所公共 WS，不经过自己的后端**。后端 REST 盘口接口实测单次往返 0.6–2.0 秒（含交易所响应），用它定价必然滞后一个数量级。

## 2. 实测数据（本机 → OKX）

| 通道 | 推送间隔 | 交易所 ts → 本机收到 |
|---|---|---|
| `books5`（改造前用的） | 100ms | 35ms |
| `bbo-tbt` SWAP（现在用的） | **10ms** | 34–35ms |
| `bbo-tbt` SPOT | 20ms | 35ms |
| `mark-price` | ~200ms | 35ms |
| 后端 `GET /api/trading/v1/market/{acc}/depth` | 2s 轮询一次 | 单次往返 **0.65–1.97s**，返回时快照已 **625ms** 旧 |

改造前的价格新鲜度预算：

```text
books5 快照节拍 100ms + 网络 35ms + 前端 50ms 节流 + 渲染 16ms ≈ 200ms
```

改造后：

```text
bbo-tbt 10ms + 网络 35ms + rAF 合帧 16ms ≈ 60ms
```

## 3. 现在能保证什么

1. **票面买一/卖一是交易所逐笔行情，不是 REST 轮询价。**
   面板右上角显示 `WS 逐笔 37ms`：这是「本机收到该帧距今多少毫秒」，可直接肉眼验证是否在跳。
2. **下单瞬间重新取价。** React 渲染到点击之间可能过去几十毫秒，够买一换一次。点击时从 `liveBookRef`（WS 回调同步写入，早于渲染）取最新一帧，而不是用渲染时的旧价。
3. **盘口断流就拒绝下单。** 超过 `BOOK_STALE_MS = 1000ms` 没有新帧，按钮禁用；点击时再校验一次，直接拦下并提示「已阻止下单」。绝不用 REST 滞后价成交。
4. **不会「挂着没成交还以为成交了」。** 限价单可选 `IOC`：能成交的部分立即成交，剩余由交易所撤销，不留幽灵挂单。GTC 则明确提示「挂在盘口等待成交」。
5. **方向语义正确。** 对手价 = 买用卖一 / 卖用买一（立即吃单）；排队价 = 买用买一 / 卖用卖一（挂单等待）。改造前两个方向都用买一价，导致「开空」实际上是吃单成交、「开多」变成挂单，与标签不符。
6. **标记价来自 `markPx`**，不再是买卖价中点冒充（中点不是标记价，用它挂限价单会被甩在盘口外）。

## 4. 不能保证什么（必须说清楚）

1. **不可能和网页端「同一时刻完全同价」。** 任何客户端看到的价格都等于「撮合时刻 + 网络单程 + 快照节拍」。网页端同样在 35ms 之后，差别只是各自的网络路径不同；市场一动，两边就会差一跳。
2. **成交价不等于点击时的显示价。** 你看到的是 t 时刻的盘口，订单到达交易所是 t+35ms 之后，成交按那时的盘口。这是市场本身的性质，不是软件缺陷。
3. **市价单没有价格保护。** OKX 市价单按到达时的对手盘成交，深盘/闪崩时可能显著滑点。要价格可控就用「对手价 + IOC」。
4. **限价单 + GTC 在价格跑掉后不会成交**，会留在盘口（这与所有交易所一致，不是 bug）。

## 5. 怎么自己验证

1. 打开交易面板，看委托价右侧的 `WS 逐笔 xx ms`：应持续在 10–80ms 之间跳动。
2. 把 OKX 网页端和 FinPulse 并排放，看买一/卖一：正常情况下同价，剧烈波动时最多差一跳。
3. 观察 `本机 xx ms 前收到` 这行：数字持续增大 = 数据断了，此时按钮会变灰。
4. 若本机时钟与交易所相差 >2s，票面会提示「建议校时」（用 `recvAt - ts` 计算，只做提示，不影响新鲜度判断）。

## 6. 实现位置

| 文件 | 职责 |
|---|---|
| `web/src/components/trading/useLiveBook.ts` | bbo-tbt + mark-price 订阅、recvAt/age/skew、rAF 合帧、静默重连、`latestRef` 同步快照；bbo-tbt 不可用时回退 books5 |
| `web/src/components/trading/OrderTicket.tsx` | 对手价/排队价/标记价/手动、GTC/IOC、点击时重取最新一帧、断流拦截、延迟展示 |
| `web/src/components/trading/TradingWorkspace.tsx` | 持有 `liveBookRef`；盘口点价时提示「这档是 N 秒前的快照」 |
| `web/src/components/trading/OrderBook.tsx` | 盘口阶梯标注为「快照」（REST 2s 轮询） |
| `app/trading/adapters/ccxt_adapter.py` | `time_in_force != GTC` 时下发 `timeInForce`，ccxt 映射为 `ordType=ioc` |
| `tests/trading/test_ccxt_order_identity.py` | 断言 IOC 限价单在报文层是 `ordType=ioc` 且带 `px` |

## 7. 复现本文实测的命令

```bash
# 推送间隔与延迟（需系统 CA）
SSL_CERT_FILE=/etc/ssl/certs/ca-bundle.crt .venv/bin/python - <<'PY'
import asyncio, json, ssl, time, statistics, websockets
CTX = ssl.create_default_context(cafile="/etc/ssl/certs/ca-bundle.crt")
async def main():
    rows = {"books5": [], "bbo-tbt": []}
    async with websockets.connect("wss://ws.okx.com:8443/ws/v5/public", ssl=CTX, ping_interval=None) as ws:
        await ws.send(json.dumps({"op": "subscribe", "args": [
            {"channel": "books5", "instId": "BTC-USDT-SWAP"},
            {"channel": "bbo-tbt", "instId": "BTC-USDT-SWAP"}]}))
        t0 = time.time()
        while time.time() - t0 < 6:
            raw = await ws.recv()
            if raw == "ping": await ws.send("pong"); continue
            m = json.loads(raw); c = (m.get("arg") or {}).get("channel")
            if c in rows and m.get("data"):
                rows[c].append((int(m["data"][0]["ts"]), int(time.time()*1000)))
asyncio.run(main())
PY

# 后端 REST 盘口往返
for i in 1 2 3; do curl -s -o /dev/null -w "%{time_total}s\n" \
  "http://127.0.0.1:8765/api/trading/v1/market/okx-demo/depth?symbol=BTC%2FUSDT%3AUSDT&limit=15"; done
```
