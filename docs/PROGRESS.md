# T0 基线测量 · PROGRESS

> **性能口径补注（2026-12-02）**：本文所有长稳结论均为 **5 分钟稳定态替代测量**；**T7 60 分钟长稳未执行 / 未验收**，不能据此宣称通过。测试数口径（如 `pytest passed` 数）**已由 QA 全量回归：`.venv/bin/python -m pytest -q` → 218 passed（2026-12-02）**，本文历史数字不作为当前验收结果。权威状态见 `docs/CURRENT_STATE.md`。

基线提交：`839bee8f771958e529d932b813d6cad4c865eff8`（T0 采集时只新增测量夹具，未改 `app/`；T1–T3 的业务改动见本文件后续段落）。
测量时间：2026-11-29T02:41:40.914862+00:00。机器：nixos，AMD Ryzen 5 5600H with Radeon Graphics，12 核，27.2 GiB 内存。
系统：NixOS `7.3.4`；Python `Python 3.12.13`；Node `v22.23.4`；Chrome `Google Chrome 157.0.8103.50`。
临时配置：229 个展示项（221 个 TradFi 永续、2 个加密永续、6 个隐藏现货基准），4 个默认收藏。

## 方法

- 每个场景使用独立临时目录：复制 `config/`、临时 `FINPULSE_DATA_DIR` / `FINPULSE_CACHE_DIR` / `FINPULSE_NEWS_DIR`（旧 `TBOARD_*` 仍为 fallback），不读写个人自选、提醒、资讯库或 Telegram。
- 上游全部指向本地 `scripts/bench/t0_mock.py`：模拟 Binance REST、组合流 WS、`data.binance.vision` 合约日/月归档 ZIP 和空资讯。REST 正常场景返回 K 线；归档场景让 `/fapi/v1/klines` 返回 451，迫使 `FuturesKlines` 走归档。
- 四图使用生产默认 15m；0 图场景不打开浏览器；1 图场景通过 React fiber 只保留一个 ChartPanel；4 图场景使用默认四图。
- 冷启动：从后端进程 `Popen` 到首个 WS 快照、首图、四图首次画出货真价实的蜡烛像素。暖缓存：首图完成后立即 `Page.reload`，后端 K 线缓存 30s 内命中。
- 稳定态：每个场景 3 轮，每轮 60s；后端/浏览器按 1Hz 采样 CPU、RSS、PSS；后端事件循环每 20ms 采样一次延迟；另开一个 WS 客户端接收快照，按 `server_ts` 计算送达延迟。
- 浏览器为 headless Chromium，非 Electron；CPU/内存绝对值不能直接等同 Electron，但同机同构建下的前后对比可用。Chrome 的 RSS 是整棵进程树求和，会重复计算共享库；PSS 来自 `smaps_rollup`，更适合看实际占用，两者都保留。
- 测量期间机器上还有用户桌面 Chrome/QQ 等进程，未做整机独占；这里记录的是后端/浏览器进程树 CPU，不是整机占用。交互到下一次绘制的延迟属于 T5，T0 只测首图/四图完成和快照送达。

复现：

```bash
.venv/bin/python -m scripts.bench.t0 --seconds 60 --rounds 3
.venv/bin/python -m scripts.bench.t0_report
```

原始数据：`build/t0/t0-results.json`；每次运行的 mock/backend/Chrome 日志：`build/t0/logs/`。
基线回归：`.venv/bin/pytest -q` → `33 passed in 2.96s`。

## 冷启动与首图

| 场景 | 轮次 | /healthz | 首个快照 | 首图（进程起） | 四图（进程起） | 暖首图（导航起） | 暖四图（导航起） |
|---|---:|---:|---:|---:|---:|---:|---:|
| 0-normal | 1 | 526 ms | 572 ms | — | — | — | — |
| 0-normal | 2 | 472 ms | 502 ms | — | — | — | — |
| 0-normal | 3 | 527 ms | 560 ms | — | — | — | — |
| **0-normal 汇总** | p50/p95 | 526 ms / 527 ms | 560 ms / 572 ms | — / — | — / — | — / — | — / — |
| 0-burst | 1 | 522 ms | 556 ms | — | — | — | — |
| 0-burst | 2 | 472 ms | 497 ms | — | — | — | — |
| 0-burst | 3 | 422 ms | 464 ms | — | — | — | — |
| **0-burst 汇总** | p50/p95 | 472 ms / 522 ms | 497 ms / 556 ms | — / — | — / — | — / — | — / — |
| 1-normal | 1 | 471 ms | 512 ms | 1,706 ms | 1,706 ms | 300 ms | 300 ms |
| 1-normal | 2 | 525 ms | 552 ms | 1,772 ms | 1,772 ms | 303 ms | 303 ms |
| 1-normal | 3 | 471 ms | 499 ms | 1,688 ms | 1,688 ms | 314 ms | 314 ms |
| **1-normal 汇总** | p50/p95 | 471 ms / 525 ms | 512 ms / 552 ms | 1,706 ms / 1,772 ms | 1,706 ms / 1,772 ms | 303 ms / 314 ms | 303 ms / 314 ms |
| 1-burst | 1 | 523 ms | 551 ms | 1,779 ms | 1,779 ms | 335 ms | 335 ms |
| 1-burst | 2 | 469 ms | 494 ms | 1,722 ms | 1,722 ms | 344 ms | 344 ms |
| 1-burst | 3 | 526 ms | 559 ms | 1,775 ms | 1,775 ms | 353 ms | 353 ms |
| **1-burst 汇总** | p50/p95 | 523 ms / 526 ms | 551 ms / 559 ms | 1,775 ms / 1,779 ms | 1,775 ms / 1,779 ms | 344 ms / 353 ms | 344 ms / 353 ms |
| 4-rest-normal | 1 | 484 ms | 511 ms | 2,180 ms | 2,676 ms | 387 ms | 755 ms |
| 4-rest-normal | 2 | 524 ms | 551 ms | 2,271 ms | 2,753 ms | 341 ms | 731 ms |
| 4-rest-normal | 3 | 525 ms | 551 ms | 2,294 ms | 2,799 ms | 328 ms | 718 ms |
| **4-rest-normal 汇总** | p50/p95 | 524 ms / 525 ms | 551 ms / 551 ms | 2,271 ms / 2,294 ms | 2,753 ms / 2,799 ms | 341 ms / 387 ms | 731 ms / 755 ms |
| 4-rest-burst | 1 | 473 ms | 496 ms | 2,426 ms | 2,907 ms | 347 ms | 739 ms |
| 4-rest-burst | 2 | 471 ms | 502 ms | 2,256 ms | 2,756 ms | 383 ms | 718 ms |
| 4-rest-burst | 3 | 524 ms | 553 ms | 2,332 ms | 2,816 ms | 327 ms | 735 ms |
| **4-rest-burst 汇总** | p50/p95 | 473 ms / 524 ms | 502 ms / 553 ms | 2,332 ms / 2,426 ms | 2,816 ms / 2,907 ms | 347 ms / 383 ms | 735 ms / 739 ms |
| 4-archive-normal | 1 | 526 ms | 550 ms | 1,714 ms | 2,434 ms | 301 ms | 644 ms |
| 4-archive-normal | 2 | 523 ms | 553 ms | 1,686 ms | 2,420 ms | 376 ms | 621 ms |
| 4-archive-normal | 3 | 476 ms | 498 ms | 1,605 ms | 2,386 ms | 367 ms | 642 ms |
| **4-archive-normal 汇总** | p50/p95 | 523 ms / 526 ms | 550 ms / 553 ms | 1,686 ms / 1,714 ms | 2,420 ms / 2,434 ms | 367 ms / 376 ms | 642 ms / 644 ms |
| 4-archive-burst | 1 | 525 ms | 549 ms | 1,737 ms | 2,511 ms | 402 ms | 636 ms |
| 4-archive-burst | 2 | 526 ms | 551 ms | 1,714 ms | 2,503 ms | 404 ms | 656 ms |
| 4-archive-burst | 3 | 472 ms | 497 ms | 1,649 ms | 2,431 ms | 301 ms | 632 ms |
| **4-archive-burst 汇总** | p50/p95 | 525 ms / 526 ms | 549 ms / 551 ms | 1,714 ms / 1,737 ms | 2,503 ms / 2,511 ms | 402 ms / 404 ms | 636 ms / 656 ms |

## 稳定态（每场景 3×60s 合并）

| 场景 | 指标 | 样本 | p50 | p95 | 均值 | 最小 | 最大 |
|---|---|---:|---:|---:|---:|---:|---:|
| 0-normal | 后端 CPU（核） | 180 | 0.029 | 0.048 | 0.032 | 0.010 | 0.058 |
| 0-normal | 浏览器树 CPU（核） | 180 | 0.000 | 0.000 | 0.000 | 0.000 | 0.000 |
| 0-normal | 渲染进程 CPU（核） | 180 | 0.000 | 0.000 | 0.000 | 0.000 | 0.000 |
| 0-normal | 后端 RSS（MB） | 180 | 68.6 | 70.9 | 68.4 | 64.2 | 71.3 |
| 0-normal | 浏览器树 RSS（MB，含共享重复） | 180 | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 |
| 0-normal | 渲染进程 RSS（MB，含共享重复） | 180 | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 |
| 0-normal | 后端 PSS（MB） | 180 | 52.6 | 54.9 | 52.4 | 48.2 | 55.2 |
| 0-normal | 浏览器树 PSS（MB） | 180 | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 |
| 0-normal | 渲染进程 PSS（MB） | 180 | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 |
| 0-normal | 事件循环延迟（ms） | 9309 | 0.00 | 1.00 | 0.16 | 0.00 | 7.00 |
| 0-normal | 快照送达延迟（ms） | 184 | 5.23 | 9.49 | 5.86 | 0.73 | 37.82 |
| 0-burst | 后端 CPU（核） | 180 | 0.145 | 0.193 | 0.149 | 0.097 | 0.232 |
| 0-burst | 浏览器树 CPU（核） | 180 | 0.000 | 0.000 | 0.000 | 0.000 | 0.000 |
| 0-burst | 渲染进程 CPU（核） | 180 | 0.000 | 0.000 | 0.000 | 0.000 | 0.000 |
| 0-burst | 后端 RSS（MB） | 180 | 77.9 | 88.4 | 77.7 | 64.5 | 89.7 |
| 0-burst | 浏览器树 RSS（MB，含共享重复） | 180 | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 |
| 0-burst | 渲染进程 RSS（MB，含共享重复） | 180 | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 |
| 0-burst | 后端 PSS（MB） | 180 | 61.8 | 72.3 | 61.7 | 48.5 | 73.7 |
| 0-burst | 浏览器树 PSS（MB） | 180 | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 |
| 0-burst | 渲染进程 PSS（MB） | 180 | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 |
| 0-burst | 事件循环延迟（ms） | 9309 | 0.00 | 1.00 | 0.20 | 0.00 | 22.00 |
| 0-burst | 快照送达延迟（ms） | 183 | 5.30 | 10.40 | 5.89 | 1.37 | 31.47 |
| 1-normal | 后端 CPU（核） | 180 | 0.036 | 0.063 | 0.040 | 0.018 | 0.269 |
| 1-normal | 浏览器树 CPU（核） | 180 | 0.137 | 0.453 | 0.197 | 0.036 | 0.716 |
| 1-normal | 渲染进程 CPU（核） | 180 | 0.037 | 0.210 | 0.065 | 0.000 | 0.320 |
| 1-normal | 后端 RSS（MB） | 180 | 117.6 | 120.8 | 117.5 | 113.1 | 121.5 |
| 1-normal | 浏览器树 RSS（MB，含共享重复） | 180 | 1,392.7 | 1,938.1 | 1,560.9 | 1,302.7 | 1,963.7 |
| 1-normal | 渲染进程 RSS（MB，含共享重复） | 180 | 544.5 | 1,093.0 | 713.1 | 454.9 | 1,103.9 |
| 1-normal | 后端 PSS（MB） | 180 | 101.0 | 104.3 | 100.9 | 96.5 | 105.0 |
| 1-normal | 浏览器树 PSS（MB） | 180 | 431.2 | 535.2 | 441.6 | 355.7 | 558.6 |
| 1-normal | 渲染进程 PSS（MB） | 180 | 191.4 | 304.4 | 204.3 | 116.4 | 314.3 |
| 1-normal | 事件循环延迟（ms） | 9935 | 0.00 | 1.00 | 0.22 | 0.00 | 70.00 |
| 1-normal | 快照送达延迟（ms） | 198 | 5.63 | 72.22 | 11.71 | 0.77 | 109.30 |
| 1-burst | 后端 CPU（核） | 180 | 0.145 | 0.182 | 0.150 | 0.110 | 0.350 |
| 1-burst | 浏览器树 CPU（核） | 180 | 0.137 | 0.524 | 0.194 | 0.009 | 0.653 |
| 1-burst | 渲染进程 CPU（核） | 180 | 0.036 | 0.211 | 0.063 | 0.000 | 0.279 |
| 1-burst | 后端 RSS（MB） | 180 | 123.1 | 133.5 | 123.7 | 113.4 | 135.1 |
| 1-burst | 浏览器树 RSS（MB，含共享重复） | 180 | 1,404.9 | 1,941.3 | 1,563.0 | 1,304.1 | 1,976.8 |
| 1-burst | 渲染进程 RSS（MB，含共享重复） | 180 | 555.3 | 1,099.9 | 714.9 | 455.3 | 1,105.6 |
| 1-burst | 后端 PSS（MB） | 180 | 106.5 | 117.0 | 107.2 | 96.8 | 118.5 |
| 1-burst | 浏览器树 PSS（MB） | 180 | 398.8 | 538.5 | 442.6 | 356.1 | 557.3 |
| 1-burst | 渲染进程 PSS（MB） | 180 | 157.8 | 310.4 | 204.9 | 115.7 | 314.0 |
| 1-burst | 事件循环延迟（ms） | 9947 | 0.00 | 1.00 | 0.25 | 0.00 | 61.00 |
| 1-burst | 快照送达延迟（ms） | 198 | 5.54 | 56.26 | 11.27 | 3.32 | 108.36 |
| 4-rest-normal | 后端 CPU（核） | 180 | 0.036 | 0.063 | 0.038 | 0.018 | 0.081 |
| 4-rest-normal | 浏览器树 CPU（核） | 180 | 0.145 | 0.697 | 0.259 | 0.018 | 0.892 |
| 4-rest-normal | 渲染进程 CPU（核） | 180 | 0.037 | 0.517 | 0.113 | 0.000 | 0.710 |
| 4-rest-normal | 后端 RSS（MB） | 180 | 115.9 | 118.7 | 116.1 | 112.8 | 119.1 |
| 4-rest-normal | 浏览器树 RSS（MB，含共享重复） | 180 | 1,591.3 | 2,165.0 | 1,748.9 | 1,528.3 | 2,172.1 |
| 4-rest-normal | 渲染进程 RSS（MB，含共享重复） | 180 | 735.6 | 1,321.7 | 894.2 | 675.2 | 1,329.9 |
| 4-rest-normal | 后端 PSS（MB） | 180 | 99.4 | 102.1 | 99.5 | 96.2 | 102.5 |
| 4-rest-normal | 浏览器树 PSS（MB） | 180 | 612.6 | 764.9 | 630.3 | 575.0 | 768.2 |
| 4-rest-normal | 渲染进程 PSS（MB） | 180 | 367.7 | 534.4 | 389.0 | 332.7 | 537.8 |
| 4-rest-normal | 事件循环延迟（ms） | 9999 | 0.00 | 1.00 | 0.18 | 0.00 | 30.00 |
| 4-rest-normal | 快照送达延迟（ms） | 198 | 5.90 | 63.89 | 11.85 | 3.64 | 129.68 |
| 4-rest-burst | 后端 CPU（核） | 180 | 0.145 | 0.178 | 0.149 | 0.108 | 0.204 |
| 4-rest-burst | 浏览器树 CPU（核） | 180 | 0.150 | 0.683 | 0.239 | 0.054 | 0.844 |
| 4-rest-burst | 渲染进程 CPU（核） | 180 | 0.037 | 0.549 | 0.103 | 0.000 | 0.712 |
| 4-rest-burst | 后端 RSS（MB） | 180 | 126.5 | 137.2 | 126.4 | 113.0 | 140.7 |
| 4-rest-burst | 浏览器树 RSS（MB，含共享重复） | 180 | 1,589.4 | 2,249.6 | 1,793.1 | 1,544.0 | 2,299.2 |
| 4-rest-burst | 渲染进程 RSS（MB，含共享重复） | 180 | 736.3 | 1,404.3 | 939.2 | 687.3 | 1,451.3 |
| 4-rest-burst | 后端 PSS（MB） | 180 | 109.9 | 120.8 | 109.9 | 96.5 | 124.3 |
| 4-rest-burst | 浏览器树 PSS（MB） | 180 | 637.0 | 847.0 | 674.9 | 588.2 | 900.2 |
| 4-rest-burst | 渲染进程 PSS（MB） | 180 | 394.6 | 615.7 | 434.6 | 346.5 | 659.9 |
| 4-rest-burst | 事件循环延迟（ms） | 10008 | 0.00 | 1.00 | 0.21 | 0.00 | 45.00 |
| 4-rest-burst | 快照送达延迟（ms） | 198 | 5.96 | 51.17 | 10.59 | 3.34 | 100.92 |
| 4-archive-normal | 后端 CPU（核） | 180 | 0.036 | 0.055 | 0.039 | 0.018 | 0.080 |
| 4-archive-normal | 浏览器树 CPU（核） | 180 | 0.146 | 0.649 | 0.244 | 0.081 | 0.837 |
| 4-archive-normal | 渲染进程 CPU（核） | 180 | 0.037 | 0.474 | 0.108 | 0.000 | 0.702 |
| 4-archive-normal | 后端 RSS（MB） | 180 | 109.9 | 112.3 | 109.8 | 104.4 | 112.7 |
| 4-archive-normal | 浏览器树 RSS（MB，含共享重复） | 180 | 1,723.7 | 2,121.8 | 1,793.8 | 1,538.4 | 2,224.6 |
| 4-archive-normal | 渲染进程 RSS（MB，含共享重复） | 180 | 868.0 | 1,275.9 | 940.4 | 683.4 | 1,379.2 |
| 4-archive-normal | 后端 PSS（MB） | 180 | 93.3 | 95.8 | 93.3 | 87.8 | 96.2 |
| 4-archive-normal | 浏览器树 PSS（MB） | 180 | 666.7 | 804.0 | 673.1 | 584.1 | 820.0 |
| 4-archive-normal | 渲染进程 PSS（MB） | 180 | 425.9 | 561.7 | 432.4 | 341.8 | 588.3 |
| 4-archive-normal | 事件循环延迟（ms） | 10008 | 0.00 | 1.00 | 0.18 | 0.00 | 13.00 |
| 4-archive-normal | 快照送达延迟（ms） | 200 | 5.85 | 39.58 | 11.63 | 3.36 | 129.78 |
| 4-archive-burst | 后端 CPU（核） | 180 | 0.151 | 0.181 | 0.153 | 0.117 | 0.218 |
| 4-archive-burst | 浏览器树 CPU（核） | 180 | 0.145 | 0.674 | 0.248 | 0.090 | 0.916 |
| 4-archive-burst | 渲染进程 CPU（核） | 180 | 0.044 | 0.460 | 0.105 | 0.000 | 0.672 |
| 4-archive-burst | 后端 RSS（MB） | 180 | 120.2 | 130.7 | 120.1 | 106.0 | 131.9 |
| 4-archive-burst | 浏览器树 RSS（MB，含共享重复） | 180 | 1,636.4 | 2,239.3 | 1,791.8 | 1,521.5 | 2,287.2 |
| 4-archive-burst | 渲染进程 RSS（MB，含共享重复） | 180 | 777.3 | 1,379.3 | 935.6 | 667.5 | 1,421.4 |
| 4-archive-burst | 后端 PSS（MB） | 180 | 103.6 | 114.1 | 103.5 | 89.4 | 115.3 |
| 4-archive-burst | 浏览器树 PSS（MB） | 180 | 634.0 | 835.8 | 670.0 | 570.6 | 872.5 |
| 4-archive-burst | 渲染进程 PSS（MB） | 180 | 390.5 | 590.7 | 428.0 | 326.9 | 607.8 |
| 4-archive-burst | 事件循环延迟（ms） | 10021 | 0.00 | 1.00 | 0.22 | 0.00 | 41.00 |
| 4-archive-burst | 快照送达延迟（ms） | 201 | 5.77 | 81.01 | 13.21 | 3.35 | 106.67 |

### 吞吐与 WS

| 场景 | 上游事件/秒 | 上游字节/秒 | 每个快照 tick 数 p50 | 快照消息/轮 | WS 字节/秒 | mock 连接 |
|---|---:|---:|---:|---:|---:|---:|
| 0-normal | 666 | 105,509 | 229 | 61 | 119,959 | 4 |
| 0-burst | 2,944 | 380,927 | 229 | 61 | 121,337 | 4 |
| 1-normal | 685 | 108,542 | 229 | 66 | 123,560 | 4 |
| 1-burst | 2,970 | 384,857 | 229 | 66 | 124,844 | 4 |
| 4-rest-normal | 670 | 106,248 | 229 | 66 | 124,581 | 4 |
| 4-rest-burst | 2,959 | 382,979 | 229 | 66 | 124,485 | 4 |
| 4-archive-normal | 680 | 107,729 | 229 | 67 | 126,255 | 4 |
| 4-archive-burst | 2,966 | 384,092 | 229 | 67 | 126,052 | 4 |

## 四图 K 线交付

| 场景 | 首轮 fapi 请求 | 首轮归档日/月 | 首轮归档合计 | 冷启动请求样本 | 暖缓存归档增量 | K 线来源/缓存 |
|---|---:|---:|---:|---|---:|---|
| 0-normal | 0 | 0/0 | 0 | 0 / 0 / 0 | 0 | — |
| 0-burst | 0 | 0/0 | 0 | 0 / 0 / 0 | 0 | — |
| 1-normal | 14 | 0/0 | 0 | 0 / 0 / 0 | 0 | binance/-:20000 |
| 1-burst | 14 | 0/0 | 0 | 0 / 0 / 0 | 0 | binance/-:20000 |
| 4-rest-normal | 56 | 0/0 | 0 | 0 / 0 / 0 | 0 | binance/-:20000<br>binance/-:20000<br>binance/-:20000<br>binance/-:20000 |
| 4-rest-burst | 56 | 0/0 | 0 | 0 / 0 / 0 | 0 | binance/-:20000<br>binance/-:20000<br>binance/-:20000<br>binance/-:20000 |
| 4-archive-normal | 1 | 112/24 | 136 | 136 / 136 / 136 | 0 | binance-contract-stream/archive:20000<br>binance-contract-stream/archive:20000<br>binance-contract-stream/archive:20000<br>binance-contract-stream/archive:20000 |
| 4-archive-burst | 1 | 112/24 | 136 | 136 / 136 / 136 | 0 | binance-contract-stream/archive:20000<br>binance-contract-stream/archive:20000<br>binance-contract-stream/archive:20000<br>binance-contract-stream/stream:20000 |

四图默认标的由页面实际渲染决定：当前基线为 `BTCUSDT / ETHUSDT / NVDAUSDT / XAUUSDT`（默认 `ANTUSDT.WATCH` 在全新临时自选中不存在，前端按顺序回退到 ETH）。

## 本轮发现与后续

- 四图冷启动主要成本不在后端首快照：`/healthz` 与首快照约 0.5s 已可达，四图完成在 2–3s 量级；四图 REST 正常路径约 56 个分页请求，451 归档路径约 136 个归档候选（约为 REST 的 2.4 倍）。本次本地 mock 下归档 ZIP 解析没有网络等待，需在 T3 用真实延时/真实归档再分辨下载、解析、合并。
- 451 归档场景首轮枚举并请求 **136** 个候选（日文件 + 月文件），与 REVIEW 的枚举数一致；同进程暖缓存二次打开时，合约 feed 已保留历史，未再下载归档。T3 仍需处理跨进程/容量/失败重试。
- burst 场景显著抬高后端 CPU、事件循环最大延迟和 WS 送达 p95；T1 仍需用同毫秒多笔、断流、自选移除再添加等边界逐笔对照旧算法。
- 本轮所有测量轮次均完成，无超时或采集错误。

当前进度：T0 基线、T1 五分钟扫描、T2 启动、T3 四图首轮（分片复用/解析线程化）已交付；下一步补齐 T3 的缓存容量、跨进程暖缓存和前端历史补齐提示，再按结果选择 T4–T6。任何优化前后都用同一 `scripts/bench/t0.py` 场景与 60s×3 稳定态复验。

## T1 五分钟历史扫描

实现：`app/store.py` 把 6 分钟价格历史从 `deque` + 每笔从队首扫描，改为 `list` + 头下标 + 五分钟基准下标单向推进；同一毫秒取最后一笔，300s/330s 边界保持原语义，系统时钟回拨时退回线性扫描。`tests/test_store.py` 增加 8 个边界用例。

### 微测（预填 6 分钟，单标的 500 次/秒，101 次调用）

| 实现 | p50 | p95 | 逐笔差异 |
|---|---:|---:|---:|
| 旧：`_update_five_minute` 线性扫描 | 1,037.5 µs | 1,123.2 µs | — |
| 新：整条 `update_tick` | 6.1 µs | 8.8 µs | 0 |
| **p95 降幅** |  | **99.25%**（98.86–99.35%） |  |

事件循环微测：同一 500 次/秒回放，预填 6 分钟，监控循环每 10ms 采样。

| 实现 | 事件循环 p50 | 事件循环 p95 |
|---|---:|---:|
| 旧 | 0.64 ms | 2.42 ms |
| 新 | 0.53 ms | 0.99 ms |

### 应用级 60s×3 对照

| 场景 | 指标 | T0 p50 / p95 | T1 p50 / p95 | 说明 |
|---|---|---:|---:|---|
| 0-burst | 后端 CPU（核） | 0.145 / 0.193 | 0.136 / 0.173 | 无退化 |
| 0-burst | 事件循环延迟（ms） | 0.00 / 1.00 | 0.00 / 1.00 | p95 0.0% |
| 0-burst | 快照送达延迟（ms） | 5.30 / 10.40 | 5.15 / 8.20 | 无退化 |
| 4-rest-burst | 后端 CPU（核） | 0.145 / 0.178 | 0.145 / 0.170 | 无退化 |
| 4-rest-burst | 事件循环延迟（ms） | 0.00 / 1.00 | 0.00 / 1.00 | p95 0.0% |
| 4-rest-burst | 快照送达延迟（ms） | 5.96 / 51.17 | 5.74 / 61.57 | 无退化 |

说明：T0/T1 的 60s 稳定态还不足以填满 6 分钟历史，因此应用级主要验证“无退化”；完整 6 分钟窗口的收益由上面的预填微测给出。`pytest -q` 当时为 43 passed（历史值，当前权威值 218 passed（2026-12-02））。

## T2 行情窗口启动

实现：`app/main.py` 的 lifespan 先启动数据源、提醒引擎、广播器和 `/healthz`，然后 `yield`；1ms/EQN 预加载、SQLite 归档导入/清理放在后台 `news-init` 任务里并行执行。`/api/news*` 在 `news_ready` 前返回 503（latest 为空），不阻塞行情。`NewsCollector` 用独立线程运行归档导入和首次清理，取消时等待线程真正结束，lifespan 再在线程中关闭 SQLite 连接。

| 场景 | 轮次 | /healthz | 首个行情快照 | 资讯库 ready | EQN 预加载完成 | 启动中 status/news | ready 后 status/news |
|---|---:|---:|---:|---:|---:|---:|---:|
| archive-block-5s | 1 | 473 ms | 487 ms | 5,460 ms | 456 ms | 503/503 | 200/200 |
| archive-block-5s | 2 | 471 ms | 475 ms | 5,477 ms | 464 ms | 503/503 | 200/200 |
| archive-block-5s | 3 | 472 ms | 475 ms | 5,459 ms | 452 ms | 503/503 | 200/200 |
| news-http-5s | 1 | 471 ms | 474 ms | 467 ms | 5,475 ms | 200/200 | 200/200 |
| news-http-5s | 2 | 474 ms | 477 ms | 470 ms | 5,483 ms | 200/200 | 200/200 |
| news-http-5s | 3 | 420 ms | 423 ms | 426 ms | 5,415 ms | 200/200 | 200/200 |

| 场景 | 首快照中位数 | 资讯库 ready 中位数 | EQN 预加载中位数 | 阻塞前送达 |
|---|---:|---:|---:|---|
| archive-block-5s | 475 ms | 5,460 ms | 456 ms | 是 |
| news-http-5s | 474 ms | 467 ms | 5,475 ms | 是 |

中途关闭：归档导入阻塞 2s 时在约 0.5s 发 SIGTERM，进程 **1,517 ms** 后退出，`returncode=-15`，无 traceback；等待时间覆盖了归档线程剩余工作，确认没有在线程仍在读归档时关闭 SQLite。

说明：`news-http-5s` 只阻塞 EQN/1ms 预加载，资讯库本身在约 0.47s 已可用，所以启动中查询返回 200；`archive-block-5s` 阻塞本地资讯库，启动中查询为 503，ready 后恢复 200。两个场景的首个行情快照均在 0.5s 左右，早于 5s 阻塞释放。Telegram 在测量中禁用，未触发历史补发。

## T3 四图 K 线交付（首轮）

实现：`app/sources/futures_klines.py` 的 `ContractFeed` 使用进程内 `FeedCache` 记录已成功读取的归档分片，`history(..., cache)` 后续只补新日期/月份；404 按 60/120/300/600 秒有限退避重试，上游随后发布文件时可补齐，成功分片仍零重复下载。ZIP/CSV 解析移到 `asyncio.to_thread`，避免 136 个分片同时解析时阻塞事件循环；`FuturesKlines.stats` 记录请求数、下载等待和解析 CPU。

| 回放 | 冷读 wall | 冷读请求 | 每标的 bars | 下载等待累计 | 解析累计 | 暖读 wall | 暖读请求 |
|---|---:|---:|---:|---:|---:|---:|---:|
| 本地 ZIP，无额外延时 | 596.41 ms | 136 | 20,352 | 36.675 s | 1.783 s | 0.23 ms | 0 |
| 每个分片额外 20ms | 752.47 ms | 136 | 20,352 | 47.882 s | 1.925 s | 0.22 ms | 0 |

说明：下载等待是 136 个请求任务在信号量（并发 6）队列中的累计等待，不是 wall 时间；wall 受并发和解析线程池重叠影响。暖读为同一 feed 第二次 `history`，136 个已完成分片全部命中 `loaded_parts`，请求为 0。
应用级验证（T3 后单轮 4 图 15m，30s 稳定态）：

- 冷启动四图完成 **2,530 ms**，归档请求 **136**；暖重载四图 **693 ms**，归档增量 **0**；稳定态归档请求 **0**。
- 与 T0 基线（冷 2.39–2.43s、暖 0.64–0.66s）相比，单轮冷/暖在负载波动范围内。旧实现成功取得历史后每 **30 分钟**才刷新一次归档，60 秒是 feed 的空闲巡检间隔；因此“每分钟节省 136 次请求”不成立。本轮实际收益是：30 分钟刷新和闲置回收后重开时，已成功的 136 个分片零重复下载。冷启动解析线程化的收益仍需真实网络延时和更长稳定态继续验证。

仍未完成：跨进程暖缓存和前端“历史已补齐”提示。进程内缓存已按 64 个非活跃图上限淘汰，单图历史保留最近 20,000 根，闲置回收后重开可复用已成功分片。返工后测试与四图对照见下一节（56 passed，历史值，当前权威值 218 passed（2026-12-02））。


## 复审返工（2026-11-29）

按 `docs/REVIEW.md` 优先级修复；后端 `pytest -q` 为 **56 passed in 4.01s**（历史值，当前权威值 218 passed（2026-12-02）），前端 `pnpm build` 成功（500.14 kB JS，gzip 175.01 kB）。

| 审查项 | 修复 | 回归 |
|---|---|---|
| P1 慢启动漏首批资讯 | `OneMsNews.start` / `EqnNews.start` 在首拉完成后主动广播完整 `news_*_snapshot`；首拉期间已连接的窗口由空快照转成完整历史。历史只走快照，不逐条广播，Telegram 仍只处理 `news_1ms` / `news_eqn`。 | `tests/test_news_snapshot.py`：两个来源均只产生一条快照且包含预加载历史。 |
| P1 归档 404 永久跳过 | 404 不再写入 `loaded_parts`；`FeedCache.missing` 记录尝试次数和下次时间，按 60/120/300/600 秒退避。到期后只重试缺口分片，成功分片零重复下载。 | `test_404_backs_off_then_recovers_once_file_appears`；`test_month_start_retry_uses_actual_part_frequency`。 |
| P1 四图基准连真实 Binance | `scripts/bench/t0_backend.py` 同时替换 `futures_klines.WS_MARKET`；mock 记录 `streams_seen` / `kline_last`。T0 与 T3 增加四图订阅和末根价格断言。 | `tests/test_bench_isolation.py`；T3 图表入口四路 `@kline_15m` 全部命中，末根价格均在 0.5% 内。 |
| P2 SQLite 启动阻塞 | 新增 `_open_news_store()`：`NewsStore()` 构造放到可等待退出线程；取消时等线程结束并关闭已建连接，lifespan 仍在线程中关闭 SQLite。 | `tests/test_news_startup.py`：持锁期间事件循环可按时调度；取消后释放锁可重开。 |
| P2 启动中添加自选不重建索引 | 新增待办标记；资讯就绪前添加的标的在 `_drain_pending_news_reindex` 中同步补跑，重建期间再次添加会继续循环。 | `test_watchlist_added_before_ready_runs_reindex_once`。 |
| P2 时钟回拨五分钟差异 | 价格历史上出现回拨后标记为乱序，后续更新全部退回旧实现的队首线性扫描，不再用下标推进跳过队首终止样本。正常单调序列仍走 O(1) 下标路径。 | `test_clock_rollback_matches_legacy_scan` 使用审查给出的 (1000000,100)/(900000,105)/(1200000,110)，断言无 `change_5m`；另有后续乱序回归。 |
| P2 缓存容量 | `FuturesKlines.cache` 进程内复用 `(symbol, interval)` 结果，最多保留 64 个非活跃图，活跃图不淘汰；单图历史上限 20,000 根；日/月滚动淘汰窗口外分片，月初月文件未发布时保留上月日文件兜底。 | `test_cache_reused_after_feed_reclaim_and_capacity_eviction`、`test_history_is_trimmed_to_capacity`、`test_month_start_prune_keeps_previous_month_daily_fallback`。 |
| P2 月初测试 | `history()` 支持固定 `today`；测试按实际分片频率生成 URL，并增加 `2026-12-01` 首候选为 monthly 的重试用例。 | 同上；不再硬编码 daily。 |

### 四图对照（2026-11-29 返工后）

- T3 微测：无延时冷读 **565.13 ms / 136 请求**，每分片 +20 ms 时 **760.37 ms / 136 请求**；两者暖读均 **0.23–0.48 ms / 0 请求**。此前的 596/752 ms 同一夹具下没有退化。
- 图表入口验证：四个 feed 均订阅 mock 的 `btcusdt/ethusdt/nvdausdt/xauusdt@kline_15m`，末根价格与 mock 当前价相对误差均 < 0.5%，不再连接生产地址。
- 前端日内周期默认历史从 20,000 根降到 5,000 根；用户点“全部”时再按需补拉完整 20,000 根。默认四图暖重载不再传输/解析/绘制四份 20k K 线。
- T0 归档场景 3×5s 稳定态，冷/暖中位数：`4-archive-normal` 冷 **2,232 ms**、暖 **362 ms**（基线 642 ms，**降低 43.7%**）；`4-archive-burst` 冷 **2,418 ms**、暖 **367 ms**（基线 636 ms，**降低 42.3%**）。两种场景每轮冷归档均为 **136** 请求，暖归档增量均为 **0**，四图订阅/末根价格断言三轮全部通过。
- T0 REST 场景 3×5s：`4-rest-normal` 暖 **373 ms**（基线 731 ms，降低 48.9%）；`4-rest-burst` 暖 **388 ms**（基线 735 ms，降低 47.2%）。四图暖重载 30% 目标已达成，且暖缓存归档复用没有退化。
- 刷新周期更正：旧实现成功取得历史后是每 **30 分钟**刷新归档，60 秒只是空闲巡检；新增的缓存复用保证 30 分钟刷新与闲置回收后重开时已成功分片零重复下载，而不是“每分钟节省 136 次请求”。

### 仍未完成

跨进程暖缓存、T7 长稳复验。前端日内周期默认取 5,000 根，点击“全部”时按需补拉完整 20,000 根；T4–T6 按 T0 结果选取。

---

## UX P0 交互落地（2026-12-03）

按 `docs/UX_P0_IMPLEMENTATION.md` 落地三项 P0，针对用户旅程中「扫全局」与「设护栏」两个情绪谷值。

| 项 | 实现 | 验收 |
|---|---|---|
| 市场状态条 | `GET /api/market-sessions` 纯规则推算（4 市场，逐行 `quality`/`source`/`coverage_start`）+ 顶栏 4 胶囊；点击切「全部」并滚动定位，Alt+点击跨会话记住 | `tests/test_market_sessions.py` 含 DST 边界；端点冒烟 HTTP 200、4 行字段齐全；静态门禁断言胶囊只订阅 `marketSessions` |
| 命令面板 ⌘K | 本地搜索（拼音首字母 + 8 档评分，零网络调用）；打开时冻结行情、关闭补最新帧；IME 选词守卫 | `tsc -p tsconfig.search-tests.json && node --test scripts/test-search-logic.cjs` → 15/15 |
| 异动条 | `quoteClock`/`turnover` 4s 级派生，`change_5m` 前 3 + 无量纲成交额占比前 2；pin / 折叠 / 离开摘要持久化；`null` 不参与排序 | 搜索测试含窗口有界、基准过旧、`null` 跳过；静态门禁断言依赖仅 `[quoteClock, turnover]` |

门禁（2026-12-03）：`.venv/bin/python -m pytest -q` → **273 passed**；`tsc --noEmit` 通过；`tsc -p tsconfig.indicator-tests.json` + `node --test scripts/indicator-tests.cjs` → **23/23**；`tsc -p tsconfig.search-tests.json` + `node --test scripts/test-search-logic.cjs` → **15/15**；`npm run test:static` → **57/57**；`tsc -b && vite build` 成功。

**未验证项（需真机手工确认，不声称已通过）**：Electron 打包后 `Intl.Collator("zh-Hans-CN")` 的 ICU 行为、Windows 11 上 ⌘K 与系统菜单加速键冲突、`prefers-reduced-motion` 在 Electron 中的实际生效情况。

## 合约 K 线缺口补齐（2026-12-03）

**现象**：部分 tradfi 永续（NVDA/ANT/AAPL 等）的 15m K 线在 12-02 缺一整段（约 96 根）。

**根因**：`data.binance.vision` 归档日文件 T+1 发布，UTC 00:00–04:00 昨天的日文件常未生成（12-02 全天 404，其余日期 200）。加密品种因走 OKX 兜底看似完整，tradfi 走归档+实时流就暴露缺口；实时流只补订阅后的 K 线，无法补历史。币安 REST 此刻有完整数据，但可能被 418/429/451 限频。

**修复**（全程币安数据源，按用户要求未引入其他交易所）：`FuturesKlines` 新增 `rest_fill`（默认关闭，`main.py` 显式开启）。归档 daily 分片 404 时，用币安 fapi `/fapi/v1/klines` 按 `startTime`/`endTime` 补齐该天，行格式与归档 CSV 一致；独立的 5 分钟补齐窗口避免重复请求；限频时保留原退避机制；归档一旦发布仍按退避拉 ZIP，自动切回归档数据。`FuturesKlines` 构造新增 `fapi_base`（默认币安 fapi）与 `stats["rest_filled"]` 诊断计数。

**验收**：新增 `tests/test_futures_rest_gapfill.py` 4 例（补齐范围、默认关闭、限频退避、补齐窗口）。全量 pytest **277 passed**；前端 `tsc --noEmit` 与 `test:static` 57/57 通过。重启后端后线上抽查 7 个合约（NVDA/ANT/AAPL/TSLA/MSFT/XAU/BTC）15m 500 根全部 `gaps=0`；指标接口 `/api/indicators/series` 同得 500 根。

**说明**：REST 解禁时 `api_klines` 本就走币安 REST 主路径、数据完整；归档补齐针对「REST 限频 + 归档未发布」的最坏组合，单元覆盖，未在线上制造该组合复现。

## K 线数据生命周期工程（2026-12-03）

**目标**：从整个数据生命周期解决 K 线缺失、重复、延迟、断线、限频与数据不一致，不做针对单次故障的临时补丁。**所有币安标的只使用币安官方数据（REST / WebSocket / Binance Vision 归档），禁止用其他交易所数据自动替代。**

### 审查结论（既有缺陷）

| 缺陷 | 位置 |
|---|---|
| 无任何 K 线本地持久化，每次前端请求重拉完整历史 | 全链路 |
| 5 套各自为政的限频状态（`binance_ban_until` / `_binance_ban_until` / 模块自管） | `app/main.py` 及各源 |
| WS 断线重连后不回补历史 K 线 | `app/sources/binance_ws.py` |
| 无统一完整性检测（缺失/重复/乱序/时间戳/OHLC/未收盘） | 无 |
| 归档分片 404 无统一退避与补齐 | `app/sources/futures_klines.py` |
| OKX 会自动顶替币安 K 线 | `app/main.py` `_fallback_klines` / `contract_fallback` |
| 指标引擎对缺口静默出值 | `app/indicators/*` |

### 新增模块（纯增量，复用已有 SQLite 与 `paths.cache_dir()`，无新依赖/服务）

| 文件 | 职责 |
|---|---|
| `app/kline_db.py` | SQLite 持久化。bars 幂等 upsert：`SOURCE_RANK` archive30 > rest20 > ws10，**已收盘根不被旧数据覆盖**，未收盘根持续更新，缺失列写 `null` 不写 0；shards 表存分片状态（跨重启免重下）；repair_tasks 表存修复队列 |
| `app/kline_integrity.py` | 纯函数 `analyze()`：检缺失/重复/乱序/时间戳错位/OHLC 矛盾/未收盘根。误判防护：只在 `[coverage_start, 最后已收盘根]` 内判缺失、上市前不算、周期边界按 UTC 对齐、末根未收盘单列不计入。输出 `completeness` 完整率 |
| `app/kline_merge.py` | `MergeBuffer` 统一 ZIP/REST/WS 合并规则：幂等、去重、已收盘根拒绝 WS 覆盖、迟到数据按 ts 归位 |
| `app/binance_ratelimit.py` | 全局限频器：统一权重、并发（3）、418/429/451、`Retry-After`、`X-MBX-USED-WEIGHT`；`unban_watch()` 到期唤醒等待者 |
| `app/kline_repair.py` | 持久化修复队列：去重合并、优先级、指数退避（30s→30min）、重启恢复（`reset_stale_running`）、封禁期跳过 |

### 链路接线

- `app/sources/futures_klines.py`：注入 `limiter` / `kline_db` / `repair`；REST 补齐改走统一限频；新增 `detect_gaps()` / `detect_gaps_in()` 入队；`ContractFeed._on_ws_state` 按「最后一根已确认收盘的 K 线 + 断线时刻 + 当前时刻」计算**真实缺失区间**回补（不是固定根数）；`on_kline` 直接用币安 `x` 标记推进 `last_closed_ts`；`maintain()` 周期巡检 + 批量 flush + 分片状态落库。
- `app/main.py`：lifespan 装配 db/limiter/repair/worker/unban_watch，关停时 flush + close；**移除对 `market == "crypto"` 的 OKX 自动兜底**（用户显式切 OKX 模式保留，币安合约不可用时回退的是**币安现货**）；新增 `/api/kline-health`；指标四端点（`series`/`snapshot`/`events`/`judge`）统一返回 `quality` / `completeness` / `missing_count` / `coverage_start`，数据不完整时标记 `partial`，不静默出可信值。
- **历史本地优先**：`_local_contract_bars()` 先查本地库，覆盖足够且最新根不陈旧时直接返回（`source=binance-local`），尾部由 `_schedule_local_sync()` 按标的周期节流增量同步（20 秒一次，只拉 30 根）；本地数据过期或不足时自动回落到币安 REST 主路径，落库后再切回本地。

### 修复的真实缺陷（测试暴露）

| 缺陷 | 位置 | 影响 |
|---|---|---|
| `missing_count` 按 `(end-start)//step` 少算一半 | `app/kline_integrity.py` | 缺口根数被低估，修复任务区间不对 |
| `period_start` 对 `1w` 用 epoch 对齐而非 ISO 周一 | `app/kline_integrity.py` | 归档的全部周线被误判成「时间戳异常」 |
| `period_start` 两处实现口径不一致 | `futures_klines.py` / `kline_integrity.py` | 同上；现统一由 `kline_integrity` 提供 |
| 末根未收盘时其后的真缺口被跳过 | `app/kline_integrity.py` | 断线跨收盘边界产生的缺口检测不到 |
| `load_bars` 把 trades 与 taker_buy_quote 装反 | `app/kline_db.py` | 落库回读后成交笔数与主动买入额互换 |
| 空数据被判为「完整」 | `app/kline_integrity.py` | 没有任何数据也显示完整率 100% |
| `on_kline` 收到已收盘根时不推进游标 | `app/sources/futures_klines.py` | 断线回补起点偏保守 |

### 测试覆盖

| 文件 | 覆盖 |
|---|---|
| `tests/test_kline_integrity.py`（20 例） | 缺失/重复/乱序/时间戳错位/OHLC 矛盾/未收盘/上市前不误判/各周期/边界一致性 |
| `tests/test_kline_db.py`（16 例） | 幂等写入、已收盘不被低权重覆盖、未收盘持续更新、缺失列 null、分片状态跨重启、任务去重合并/优先级/退避/重启恢复 |
| `tests/test_kline_merge.py`（10 例） | 幂等、去重、已收盘拒绝 WS 覆盖、迟到数据按 ts 归位、缺失写 None |
| `tests/test_binance_ratelimit.py`（13 例） | 418/429/451、`banned until`、`Retry-After`、权重头、解禁唤醒、并发上限 |
| `tests/test_kline_faults.py`（20 例） | 断线 3s/30s/5min/1h、跨收盘边界、ZIP 404、REST 429/418、**404+418+WS 断线三合一**、限频解除后自动补齐、进程异常退出重启、重复/乱序/迟到数据、多标的并发、前端缓存与库一致性、修复后指标重算 |
| `web/scripts/test-kline-health.cjs`（11 例） | 禁止 OKX 自动替代、统一限频器接线、指标质量字段、健康端点字段、前端不订阅高频状态、缺失值不填 0、合并与回补规则 |

### 门禁结果（2026-12-03）

`.venv/bin/python -m pytest -q` → **356 passed**（原 277 + 新增 79）；`tsc --noEmit` 通过；`npm run test:static` → **68/68**（原 57 + 新增 11）；`tsc -b && vite build` 成功。

### 线上验证（重启后实测）

- 后端已重启，`/api/kline-health` HTTP 200；本地库 `/home/lilei/.local/share/finpulse/kline.db` 已生成。
- 7 个合约 15m 500 根全部 `gaps=0`；健康面板：BTCUSDT 20001 根、ETHUSDT/NVDAUSDT 5001 根、ANTUSDT 1511 根，**缺失 0 根、完整率 1.0**。
- 指标端点线上返回 `quality=ok`、`completeness=1.0`、`missing_count=0`；判读端点 `quality=ok`、`degraded_intervals=[]`。
- 日志可见修复队列实际在跑：`缺口修复完成 BTCUSDT 15m [...]: 30 根`。

**API 请求权重变化（实测）**：模拟前端 20.8 秒内 48 次 K 线请求（12 轮 × 4 标的），上游币安请求只增 **8 次**（4 标的 × 2 轮 20 秒节流同步），即**约 83% 的请求由本地库直接满足**；此前每次请求都要走币安 REST 分页（limit=20000 时单次即 14 个请求）。

### 尚未完成 / 已知限制

- 组合故障测试全部基于 Mock 与故障注入，**没有在线上制造真实的最坏组合**（如真的把币安 IP 打到 418）；限频解除后的自动补齐只在单测里以注入方式验证过。
- 本地优先路径下 K 线专属 WS 流不常驻（行情报价 WS 仍常驻）；最新一根的实时性依赖 20 秒节流的尾部同步，最坏滞后约 20 秒。
- 归档 T+1 延迟仍由币安侧决定，客户端只能在文件发布后自动切回归档数据。
- 前端健康徽标与判读质量提示的**真机视觉与交互未做人工确认**。


### 提交

`dd97c5e` 持久化+完整性+合并规则 · `b002d1a` 限频器 · `0d2ccb4` 修复队列 · `3bdee1d` 链路接入 · `6c9b2ab` 前端健康类型与接口 · `f072380` 设计文档（`docs/KLINE_LIFECYCLE_DESIGN.md`）。

**门禁**：`.venv/bin/python -m pytest -q` → **277 passed**；`tsc --noEmit` 通过。

**状态**：前端健康状态 UI 已接入；组合故障测试与新模块单测已补齐；本批改动已重启上线并完成线上验证（见下节）。
