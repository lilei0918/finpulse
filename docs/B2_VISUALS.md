# B2 Visual System Implementation

## 已完成

- 九套主题：TradingView（默认）、Hyperliquid、Light、Bloomberg、Gruvbox、Tokyo Night、Catppuccin、Nord、Linear。
- 设置面板新增主题选择器。
- 设置面板新增涨跌颜色切换：红涨绿跌 / 绿涨红跌。
- 默认 `dark` 兼容为 TradingView；旧 `tboard_theme_v3` 自动迁移。
- `data-updown` 与主题均持久化到版本化 localStorage：
  - `finpulse_theme_v1`
  - `finpulse_updown_v1`
- Chart 颜色读取 CSS token：背景、边框、文字、涨跌色同步当前主题。
- K 线顶栏新增数据源 badge 与市场状态 badge。
- 涨跌分级：
  - 0–阈值1：普通颜色
  - 阈值1–阈值2：百分比加粗
  - 阈值2–阈值3：左侧色条 + 弱背景
  - 阈值3–阈值4：增强背景
  - >=阈值4：整行弱背景 + 强调
  - 默认 2/4/7/10，可按 market 覆盖；当前配置在 `web/src/thresholds.ts`。
- 滚动条改为 4–6px 细滚动条；增加 `:focus-visible` 焦点环。
- 主题与涨跌色独立：连接/警告/错误使用 `--success / --warning / --error / --info`，不随红绿方向翻转。

## 验证

- `pnpm build` 成功。
- Headless 切换 `gruvbox` + `green-up` 后，`--bg`、`--up-red`、`--down-green` 均正确切换。
- 后端回归 `69 passed`。

## B 之后仍待处理

- Tooltip / 右键菜单 / 按钮体系的完整统一。
- 监控模式、分析模式和工作区保存（阶段 C）。
- 图表明细和资讯深度优化（阶段 D）。
