# B0 Correctness Check · Structural Sharing 时间字段

## 问题

A1 为了复用未变化的行情对象，`sameQuote` 忽略了：

- `ts_exchange`
- `ts_recv`
- `age_ms`
- `stale_secs`

如果直接复用旧 tick 对象，界面会读到旧时间戳，影响新鲜度、STALE、延迟显示和重连判断。

## 修复

新增 `web/src/snapshotMerge.ts`：

- `Tick` 继续作为行情实体，价格/涨跌幅/extra 未变时复用引用。
- `TickQuality` 独立保存时间与质量字段：
  - `ts_exchange / ts_recv / age_ms / stale_secs`
  - `stale / data_status / session / source / quality`
- 每个快照都更新 `tickQuality`，即使行情实体引用不变。
- Store 新增 `tickQuality` 字段；不增加第二个 Store。
- `useTickQuality(key)` 供图表状态行等需要时间/质量的组件使用。
- `useWatchTick(key)` 通过 shallow selector 合并行情实体与质量字段；只订阅行内实际展示的内容。

## 回归测试

`web/scripts/test-snapshot-merge.mjs`（由 `tests/test_snapshot_merge.py` 调用）覆盖：

1. 价格不变、交易所时间更新：tick 引用稳定，quality 时间更新。
2. 价格不变、接收时间更新：tick 引用稳定，quality 接收时间更新。
3. 行情停止后进入 STALE：tick 替换，quality 的 stale/data_status/stale_secs 更新。
4. 断线重连：sources 状态更新。
5. 仅时间变化：不增加行情实体变化计数，避免无关行重渲染。

验证：后端 `pytest -q` 69 passed；前端构建成功。

## 受影响功能确认

- 新鲜度/延迟/STALE：读取 `tickQuality`，时间不再丢失。
- 断线重连：`sources` 仍按原逻辑更新，顶部 `LIVE` 状态使用连接状态。
- 价格提醒/异动：后端数据与 store 的完整 tick/extra 保留；A1 仅复用未变化引用。
- 溢价：后端 `/api/premium` 使用后端 store，不受前端引用复用影响。
- K 线：ChartPanel 继续使用自身 tick 与 `series.update()`；时间状态行读取 quality。
