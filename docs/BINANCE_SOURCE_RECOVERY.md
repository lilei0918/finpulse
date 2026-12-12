# Binance 行情重连排查（2026-12-12）

## 根因

cryptofeed 启动 `binanceusdm` / `binance` feed 时请求：

```text
https://fapi.binance.com/fapi/v1/exchangeInfo
```

当前网络返回：

```text
HTTP 451 ClientResponseError
```

这是**地域/合规限制**，不是 TCP 断线、WS 静默或 IP 418 限频，重试不会改变结果。
旧 supervisor 每 15 秒重启一次，导致 `reconnects` 持续增长（实测 275 次、
`error_count` 6348），看起来像“一直连不上”。

## 现在的处理

- 451 被识别为 legal restriction：
  - 不再每 15 秒重启；
  - 不再重启 cryptofeed；每 15 秒做一次轻量 CCXT ticker 探测；
  - 任意真实 WS 消息到达也立即清除旧 legal 记录；探测成功/恢复后马上重启 feed；
  - 日志不再打印完整 traceback；
  - `binance_futures` / `binance_spot` 状态显示明确原因。
- 普通短断线：
  - supervisor 5 秒巡检；
  - 重启退避 5 / 10 / 20 / 40 / 60 秒；
  - 收到行情后重置失败计数。
- 路由回切观察期从 90 秒降到 30 秒：主源恢复健康 30 秒后回到 Binance，
  不在 OKX 停留过久。
- 451 期间 ticker 也不再每 20 秒撞一次 fapi，避免日志和限制记录持续刷新。

## 为什么仍会看到 OKX 源

- `/api/klines` 按标的独立选择：
  - 有 Binance 本地/归档数据 → `binance-local` / `binance-contract-stream`；
  - Binance 没有该标的数据 → OKX `okx-swap` 兜底。
- 报价源路由在主源 451 期间会降级到 OKX；这是有意的失效转移，不是串源。
- 同一个页面出现两种来源是**按标的能力差异**，不是所有图都切换。

## 如何尽快恢复 Binance

- 若只是短网络断线：现在 5 秒巡检、30 秒健康观察，恢复后会较快回切。
- 若是持续 451：需要改变出口网络/地区（VPN、代理或合规线路）。
  继续重连、重启服务、提高并发都不会解决 451。
