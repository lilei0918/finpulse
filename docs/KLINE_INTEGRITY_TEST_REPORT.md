# K 线完整性测试报告（实测数据）

> 所有数字来自 `/api/kline-health` 与直接 SQL 查询，不是估算。
> 记录时间：2026-12-10 08:12 → 08:47（同一进程内的前后对比）。

## 一、本轮定位到的三个真实缺陷

### 1. 解封只看计时、不探测 → 白白空转 9 小时

`app/binance_ratelimit.py::unban_watch` 原本只做：

```python
if self.is_banned():
    await self._sleep(min(interval_s, max(0.2, self.ban_remaining_s())))
    if not self.is_banned():
        self.clear_ban()
```

418 的封禁**经常提前解除**。实测：日志记的冷却到 17:21，但 08:35 直连
`fapi.binance.com/fapi/v1/klines` 已经 200。进程却仍在"封禁"里空转，
修复队列全部 deferred —— 这就是"K 线一整天不更新"的直接原因之一。

**修复**：`unban_watch(probe=...)` 增加主动探测（weight=1 的 `/fapi/v1/ping`，
每分钟一次）。实测日志：

```
[binance-limit] 探测确认已解封（提前于计时），恢复请求
```

### 2. 尾部同步漏了 3m / 30m / 8h / 12h

`TAIL_INTERVALS = ("1m","5m","15m","1h","4h","1d")` —— 前端 `QUICK_INTERVALS`
里有 `3m/8h/12h`，但后台从不主动补。后果：**只有用户切到该周期才拉一次**，
不切就停在几天前。实测 ETHUSDT 3m 尾部滞后 **3541 分钟**。

**修复**：补齐为 `("1m","3m","5m","15m","30m","1h","4h","8h","12h","1d")`。

### 3. 前端增量合并漏检"前进方向"的跳空

`Chart.tsx` 增量分支只处理"旧根晚到"：

```ts
if (d.time < previous.time) { if (!map.has(d.time)) needsBackfill = true; continue; }
```

服务器回来的这一帧若与本地末根之间有空洞（休眠、断线、少给几根），
代码会直接 `push` 上去 —— 缺口被静默画出，没人知道它本来该有。
Freqtrade 的 `"Time jump detected. Evicting cache"` 防的正是这件事。

**修复**：抽出纯函数 `hasForwardGap()`（`web/src/klineMerge.ts`），
检测到跳空 → `requestBackfill()` → 走 `setData` 整段重建。
测试 `web/scripts/test-kline-merge.cjs`（4 条）。

## 二、前后对比（同一批序列）

**修复前（08:12）**

```
序列 196 | ok 2 | gapped 13 | stale 184 | missing_bars 3607
```

**修复后（08:47）**

```
序列 196 | ok 192 | gapped 0 | stale 4 | missing_bars 0
```

| 指标 | 修复前 | 修复后 |
|---|---|---|
| 完整序列（ok） | 2 | **192** |
| 有缺口序列 | 13 | **0** |
| 缺根总数 | 3,607 | **0** |
| 滞后序列 | 184 | 4 |

修复队列在 90 秒内消化了全部积压：

```
pending 295 → 0 | done 393 → 688 | 608 次补齐操作
```

## 三、用户反馈的两个标的（复测）

| 序列 | 修复前 | 修复后 |
|---|---|---|
| SKHYNIXUSDT 1m | 85.7%，缺 1442 | **100%，缺 0，尾部 0 分钟** |
| SKHYNIXUSDT 3m | 缺口 480 | **100%，缺 0，尾部 1 分钟** |
| NVDAUSDT 1m | 86.4%，缺 1367 | **100%，缺 0，尾部 0 分钟** |
| NVDAUSDT 3m | 缺口 441 | **100%，缺 0，尾部 1 分钟** |

## 四、多标的多周期快照（6 标的 × 7 周期）

| 标的 | 1m | 3m | 5m | 15m | 1h | 4h | 1d |
|---|---|---|---|---|---|---|---|
| BTCUSDT | 100% | 100% | 100% | 100% | 100% | 100% | 100% |
| ETHUSDT | 100% | 100% | 100% | 100% | 100% | 100% | 100% |
| ZECUSDT | 100% | 100% | — | 100% | 100% | 100% | 100% |
| HYPEUSDT | 100% | 100% | 100% | 100% | 100% | 100% | 100% |
| SKHYNIXUSDT | 100% | 100% | — | 100% | 100% | — | 100% |
| NVDAUSDT | 100% | 100% | 100% | 100% | 100% | 100% | 100% |

`—` 表示该序列尚未创建（用户从未打开过这一档），不是缺失。

## 五、故障注入验证（可重复）

1. 删除 BTCUSDT 1h `2026-12-08 16:00` 一根；
2. 打开界面 → 健康徽标显示「缺 12 根」；
3. 界面内触发修复 → 5 秒后「缺 11 根」；
4. 该根从归档补回，值完全一致：`close 47781.4 / vol 13555.807 / source=vision`。

## 六、剩余 4 条滞后序列（如实记录）

| 序列 | 尾部滞后 | 原因 |
|---|---|---|
| BTCUSDT **spot** 15m | 6.5 天 | UI 用的是 futures 那条；spot 序列无人请求 |
| EVAAUSDT 1m/15m/1h | 4.7 天 | 该标的已不在自选，成为孤儿序列 |

均不是缺陷，健康中心已把它们标注为「长期未更新（该周期近期未被请求）」。

## 六点五、本轮又挖出的两个"退避单位"bug（比前面几个更致命）

### A. 失败退避写的是秒，列是毫秒

`app/kline_repair.py`：

```python
self.db.finish_repair(task["id"], ok=False,
                      next_ts=time.time() + delay,   # ← 秒
```

数据库里 `next_ts` 全程按毫秒（`_now_ms()`）使用。写秒的后果：
值落在 1970 年，`next_ts <= now_ms` 恒成立 → **退避完全没有生效**，
失败任务立刻重试、日志狂刷（实测 spot 任务的 next_ts 显示 `1970-01-22`）。

### B. 取任务时用秒去比毫秒

`app/kline_db.py`：

```python
def next_repair(self, now=None):
    now = time.time() if now is None else now     # ← 秒
    ... WHERE status='pending' AND next_ts<=?     # ← next_ts 是毫秒
```

`next_ts`（约 1.79e12）永远大于 `now`（约 1.79e9）→ **任何"退避到未来"的任务
永远不会再被取到**，等于静默丢弃。

这两个 bug 互相掩盖：A 把 next_ts 写成过去值，让 B 的比较恰好成立，
所以"看起来能跑"；而一旦把 A 修对（退避真的推后），B 立刻让任务全部卡死
（本轮就是这么暴露出来的：修 A 之后有 3 条测试立刻失败）。

**修复**：两处统一毫秒；退避节奏参数化（`backoff_base_s`）以便测试压缩节奏；
**把错把秒当毫秒的三条测试改成正确契约**（其中一条测试原本是靠 bug 才通过的）。

## 七、尚未解决

1. **接缝改造未做**：现在是"历史先到、WS 后到"，靠 30 秒冷却的重载兜底；
   Hummingbot 的"WS 先落一根 → 向左回补"能从构造上消除接缝。见
   `docs/OPEN_SOURCE_KLINE_COMPARISON.md` 第六节。
2. **WS 重连不触发补数**：Klinehouse 是"重连即补"，我们靠 10 分钟定时器。
3. **cryptofeed 是 AGPL-3.0**：已登记风险与迁移路径（`docs/THIRD_PARTY_LICENSES.md`）。
4. 长时间运行（24h）的稳定性曲线尚未采集。
