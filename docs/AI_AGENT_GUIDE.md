# FinPulse AI Agent 协作指南

本仓库是 **FinPulse**（前 TBoard）跨市场终端：一个 Python FastAPI 后端 + React/TypeScript 前端（Vite + lightweight-charts）的本地金融行情与分析工具。本文档供其他 AI Agent 接手、扩展或排障时快速建立上下文。

---

## 1. 项目概览

| 模块 | 路径 | 技术栈 | 职责 |
|---|---|---|---|
| 后端 | `app/` | Python 3.12、FastAPI、uvicorn、httpx、SQLite | K 线/衍生品数据采集、指标计算、API、模拟交易 |
| 前端 | `web/src/` | React 19、TypeScript、Vite、lightweight-charts v4.2.3 | 四图行情、指标叠加、UI 状态 |
| 配置 | `config/` | JSON/YAML | 观察列表、提醒、模拟交易配置 |
| 文档 | `docs/` | Markdown | 设计、公式、性能、审计、进度 |
| 测试 | `tests/` | pytest | Python 单元/集成测试 |
| 脚本 | `scripts/` | Python/PowerShell | 打包、基准、压测 |
| 桌面 | `desktop/` | systemd service + Electron | 自启动与独立窗口 |

后端默认监听 `127.0.0.1:8765`，前端开发服务器 `5173`，生产构建产物在 `web/dist/`。

交易边界：允许模拟交易；真实 Binance 账户只读查询（账户/持仓/订单），禁止真实下单、撤单、平仓；`BINANCE_REAL_TRADING` 不再生效。

---

## 2. 关键约定

### 2.1 Git

- 主分支：`main`
- 提交信息前缀：`feat(...)`、`fix(...)`、`chore(...)`、`docs(...)`、`test(...)`
- Python 测试通过前不要提交；TS 类型检查 `0 error` 是硬性门槛

### 2.2 代码风格

- Python：类型注解、PEP 8、避免裸 `except`
- TypeScript：严格模式、`type` 优先、避免 `any`
- 配置文件使用 ASCII 直引号（JSON/YAML/代码），自然语言内容可用中文标点

### 2.3 数据流

```
用户操作 → React state (Zustand) → API → FastAPI → 数据源/归档/SQLite → 返回 JSON
                              ↘ 前端本地指标 (TypeScript)
```

- **K 线**：前端请求 `/api/klines?symbol=&interval=&limit=`，后端按优先级取数：
  1. 内存缓存（短时）
  2. Binance REST / data.binance.vision 归档
  3. OKX 备用
  4. 陈旧缓存（限频时）
- **指标**：
  - 图表覆盖线/副图由前端 `web/src/indicators/` 本地计算（即时参数反馈）
  - 后端 `app/indicators/` 用于 snapshot、事件、API（`/api/indicators/*`）
  - Python 与 TypeScript 实现必须数值一致，通过 `tests/fixtures/indicator_golden.json` 校验
- **衍生品**：`app/derivatives.py` 维护 OI、资金费率、爆仓，SQLite WAL，独立 retention

---

## 3. 目录速查

### 3.1 后端 (`app/`)

| 文件 | 作用 |
|---|---|
| `main.py` | FastAPI 入口、所有 `/api/*` 端点、启动生命周期 |
| `models.py` | Pydantic 模型 |
| `store.py` | 本地配置/状态持久化（SnapshotStore） |
| `kline_cache.py` | K 线内存缓存与限频降级 |
| `derivatives.py` | `DerivativeStore`：OI / funding / liquidation |
| `paper_trading.py` | 模拟交易撮合与保证金 |
| `watchlist.py` | 观察列表与 symbol 元数据 |
| `premium.py` | 美股/港股正股溢价计算 |
| `sources/futures_klines.py` | Binance 合约归档下载与流拼接 |
| `sources/okx_klines.py` | OKX K 线备用源 |
| `sources/stock_*.py` | 股票数据源（腾讯 / Yahoo） |

### 3.2 指标 (`app/indicators/` + `web/src/indicators/`)

| 文件 | 作用 |
|---|---|
| `base.py` / `base.ts` | 指标基类：warmup/update/correction/checkpoint |
| `types.py` / `types.ts` | `Candle`、`IndicatorResult`、能力状态常量 |
| `registry.py` / `registry.ts` | 指标注册表、能力判定、参数元数据 |
| `engine.py` / `engine.ts` | 指标引擎、共享缓存 |
| `chartIndicators.ts` | 前端图表渲染层（覆盖线、副图、OI） |
| `config.ts` | 默认配置、预设、localStorage 持久化 |
| `compute/*.ts` | 各指标 TS 实现：trend/momentum/volatility/volume/vwap/cvd/structure |
| `events.py` | 事件引擎：FVG、BOS、CHoCH、爆仓、资金费率异常等 |

### 3.3 前端 (`web/src/`)

| 文件 | 作用 |
|---|---|
| `App.tsx` | 四图布局、周期/模式传递 |
| `Chart.tsx` | 单图组件：K 线、成交量、指标层、状态栏 |
| `store.ts` | Zustand 全局状态 |
| `api.ts` | API 封装 |
| `components/IndicatorPicker.tsx` | 指标选择器与参数编辑 |
| `components/IndicatorJudge.tsx` | 每张图的「判读」弹层：多周期多空指标汇总 |
| `app/indicators/judge.py` | 多周期判读规则与 `/api/indicators/judge` 数据组装 |

---

## 4. 常用命令

```bash
# 工作目录
cd /home/lilei/Documents/finpulse

# Python 测试（硬性门槛）
.venv/bin/python -m pytest -q

# TS 类型检查（硬性门槛）
cd web && ./node_modules/.bin/tsc --noEmit

# TS 指标测试
cd .. && node --test web/scripts/indicator-tests.cjs

# 生产构建
cd web && ./node_modules/.bin/vite build

# 启动后端开发服务器
.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8765 --reload

# 启动前端开发服务器
cd web && ./node_modules/.bin/vite

# systemd 用户服务（生产环境）
systemctl --user restart finpulse-backend.service
systemctl --user status finpulse-backend.service
journalctl --user -u finpulse-backend.service -f
```

> 注意：当前环境沙箱内 `systemctl`、`cat`、`grep`、`ls` 等可能不在 PATH 上，需使用绝对路径如 `/run/current-system/sw/bin/systemctl`。

---

## 5. 添加新指标的标准流程

1. **Python 实现**：在 `app/indicators/<category>.py` 新建类，继承 `Indicator`
   - 实现 `_initial_state`、`_step`、可选 `apply_correction`
   - 声明 `name`、`version`、`outputs`、`min_bars`
   - 提供参考实现或 TA-Lib 兼容开关（如 RSI `flatMode`）
2. **TypeScript 实现**：在 `web/src/indicators/compute/<category>.ts` 新建类，继承 `Indicator`
   - 保持公式、默认值、边界行为与 Python 一致
3. **注册表**：同时在 `app/indicators/registry.py` 和 `web/src/indicators/registry.ts` 注册
   - 参数类型：`int`、`enum`、`choice`
   - 默认值必须合法；避免空字符串作为默认值传递给会 reject 它的类
4. **图表层**：如需要在 `chartIndicators.ts` 渲染，更新 `OverlayName`/`PaneName`、`ensureInstance` 参数
5. **选择器**：在 `IndicatorPicker.tsx` 添加默认创建逻辑与参数编辑 UI
6. **公式文档**：更新 `docs/INDICATOR_FORMULAS.md`
7. **测试**：
   - Python：精度测试（与 golden fixture 或参考实现对比）、增量一致性、边界
   - TS：通过 `web/scripts/indicator-tests.cjs` 与 Python 交叉校验
8. **能力判定**：在 `registry.py` 的 `capability()` 中补充数据源/市场限制

---

## 6. 已知陷阱

| 问题 | 原因 | 处理 |
|---|---|---|
| 指标线在图表上不可见 | `chartIndicators.ts` 的 `toTime()` 把时间戳单位弄错 | 确保秒级时间戳不再除以 1000 |
| `/api/indicators/series` 500 | VWAP 等指标的注册表默认参数非法 | 默认值必须被构造函数接受 |
| 分钟 K 线空白 | `futures_klines.py` 归档窗口不够 | 1m/3m/5m 需要 5/11/18 天日文件 |
| 后端修改不生效 | systemd 服务未重启 | 改代码后执行 `systemctl --user restart finpulse-backend.service` |
| 双服务冲突 | 旧 `tboard-backend.service` 与新 `finpulse-backend.service` 并存 | 停用并删除旧服务 |
| TS 类型报错 `ParamSpec` | `registry.ts` 的 type 字段枚举不全 | 使用 `"int"`、`"enum"`、`"choice"` |
| CVD 在 OKX 不可用 | OKX K 线无主动买卖量 | capability 返回 `UNSUPPORTED` |

---

## 7. 测试策略

- **Python**：`pytest -q` 覆盖指标精度、增量、引擎、事件、衍生品、归档、API
- **TypeScript 指标**：`node --test web/scripts/indicator-tests.cjs`，基于 `tests/fixtures/indicator_golden.json`
- **类型检查**：`tsc --noEmit` 必须 0 error
- **构建**：`vite build` 必须成功
- **长稳**：`scripts/indicator_soak.py` 可选，用于检测内存泄漏与延迟退化

---

## 8. 扩展建议

- 新增数据源：实现 `app/sources/base.py` 风格的数据源类，接入 `main.py` 的 fallback 链
- 新增面板：在 `Chart.tsx` 管理布局，在 `chartIndicators.ts` 添加 pane series
- 新增事件：在 `app/indicators/events.py` 的 `EventEngine.detect()` 中添加规则，注意 cooldown 与去重
- 新增交易对/股票：更新 `config/` 下的观察列表，后端启动时会加载

---

## 9. 相关文档索引

- `AGENTS.md` — 当前 Agent 的自主开发规则
- `docs/INDICATOR_DESIGN.md` — 指标系统设计
- `docs/INDICATOR_FORMULAS.md` — 公式与口径声明
- `docs/INDICATOR_AUDIT.md` — 能力矩阵与源码审计
- `docs/INDICATOR_PERFORMANCE.md` — 性能基准
- `docs/INDICATOR_FINAL_REPORT.md` — I0–I6 交付总结
- `docs/FEATURE_IMPORT_CANDIDATES.md` — 可引入的 peer 项目功能

---

*最后更新：2026-12-02*
