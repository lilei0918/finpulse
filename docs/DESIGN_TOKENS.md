# FinPulse Design Tokens (B1)

## 文件

```text
web/src/theme/tokens.css       语义 token、兼容别名
web/src/theme/themes.css       九套主题变量
web/src/theme/market.css       红涨绿跌 / 绿涨红跌
web/src/theme/typography.css   字体 token
web/src/theme/density.css      行高/密度 token
```

在 `styles.css` 顶部导入，组件继续使用原有 `--bg`、`--panel`、`--line` 等变量，不需要一次性重写。

## 语义 Token

Surface：

```text
--surface-canvas / --surface-panel / --surface-raised
--surface-hover / --surface-active
```

Border / Text：

```text
--border-subtle / --border-default / --border-strong
--text-primary / --text-secondary / --text-tertiary / --text-inverse
--focus-ring
```

Color：

```text
--price-up / --price-down
--positive / --negative
--success / --warning / --error / --info
--accent / --accent-muted
```

Typography / Density / Chart：

```text
--font-ui / --font-mono / --font-note
--text-xs … --text-xl
--space-1 … --space-5
--radius-xs / --radius-sm / --radius-md
--density-row / --density-header / --density-toolbar
--chart-grid / --chart-crosshair / --chart-up / --chart-down
```

## 主题

```text
dark / tradingview   -> 默认 TradingView
hyperliquid          -> 当前 Hyperliquid
light
bloomberg
gruvbox
tokyo-night
catppuccin
nord
linear
```

`data-theme` 切换主题；`data-updown="red-up" | "green-up"` 切换涨跌方向。  
连接状态使用独立的 `--success / --warning / --error / --info`，不会随涨跌方向翻转。

## 已接入

- Chart 顶栏数据源 badge / 市场状态 badge
- 行情列表、K 线、资讯、弹窗继续读取兼容变量
- 备注字体使用 `--font-note`（LXGW WenKai）
- 红涨绿跌默认，绿涨红跌选择器已具备；主题选择器 UI 留到 B2
