# FinPulse 视觉与美化资源

## 当前视觉基调

- 深色交易终端：深蓝灰背景 + 青绿色强调 + 红涨绿跌。
- 数字使用等宽字体，中文正文使用无衬线字体；合约备注使用 **LXGW WenKai / 霞鹜文楷**。
- 布局目标：信息密度高，但层级清楚；少用大面积渐变，多用细边框、弱背景和局部强调色。

## 配色与设计系统

- [Radix Colors](https://www.radix-ui.com/colors)：深色模式语义色阶，适合做涨跌/状态色。
- [Tailwind CSS 色板](https://tailwindcss.com/docs/colors)：快速取中性色与强调色。
- [shadcn/ui](https://ui.shadcn.com/)：React + Tailwind 组件和主题变量参考。
- [IBM Carbon Design System](https://carbondesignsystem.com/)：数据密集型后台的排版和表格规范。
- [Ant Design](https://ant.design/)：中文金融/后台产品常用的交互模式参考。
- [Realtime Colors](https://realtimecolors.com/)：实时预览字体、背景和强调色组合。
- [Coolors](https://coolors.co/)：生成和对比配色方案。

## 参考产品与界面灵感

- [TradingView](https://www.tradingview.com/)：K 线图、图例、工具栏、深色主题。
- [Hyperliquid](https://app.hyperliquid.xyz/)：极简交易终端、紧凑行情表。
- [CoinGaja](https://coingaja.com/)：跨市场溢价和股票合约对比页面。
- [Linear](https://linear.app/)：深色 SaaS 的层级、间距和细节。
- [Vercel Dashboard](https://vercel.com/dashboard)：数据卡片、状态色和排版。
- [Raycast](https://www.raycast.com/)：紧凑列表、命令面板和快捷键提示。
- [Mobbin](https://mobbin.com/) / [Dribbble](https://dribbble.com/)：成品界面截图和交互参考。

## 字体

- [LXGW WenKai](https://github.com/lxgw/LxgwWenKai)：已用于合约备注。
- [Inter](https://rsms.me/inter/)：界面正文与英文。
- [Geist](https://vercel.com/font)：现代 SaaS 字体。
- [JetBrains Mono](https://www.jetbrains.com/lp/mono/)：价格、代码、时间戳。
- [Noto Sans SC](https://fonts.google.com/noto/specimen/Noto+Sans+SC)：中文后备字体。
- [IBM Plex Mono](https://www.ibm.com/plex/)：金融数据等宽字体。

## 图标

- [Lucide](https://lucide.dev/)：项目已在用，风格统一。
- [Tabler Icons](https://tabler.io/icons)：线性图标数量多。
- [Phosphor Icons](https://phosphoricons.com/)：可选多种字重。
- [Iconoir](https://iconoir.com/)：轻量线性图标。

## 图表

- [TradingView Lightweight Charts](https://www.tradingview.com/lightweight-charts/)：项目当前 K 线库。
- [Apache ECharts](https://echarts.apache.org/)：适合做溢价历史、资金流、热力图。
- [Recharts](https://recharts.org/)：React 小型统计图。
- [uPlot](https://github.com/leeoniya/uPlot)：高性能时间序列图。

## 动效与背景

- [Motion](https://motion.dev/)：React 动画。
- [AutoAnimate](https://auto-animate.formkit.com/)：列表增删和排序过渡。
- [Hero Patterns](https://heropatterns.com/)：低对比 SVG 背景。
- [SVG Backgrounds](https://www.svgbackgrounds.com/)：轻量背景纹理。
- [Noise & Gradient](https://www.noiseandgradient.com/)：低噪点渐变背景。

## 适合 FinPulse 的下一步

1. 统一设计 token：背景、面板、边框、上涨/下跌、警告、强调色。
2. 把行情数字统一成等宽字体，并启用 tabular-nums。
3. 给数据源状态、溢价、备注、告警分别固定一种颜色语义。
4. 减少大色块，优先用 1px 边框 + 半透明面板 + 局部高亮。
5. 给「产业 / 概念 / 市场 / 我的分组」做更明确的视图切换层级。
6. 给 Windows 安装包补一张 FinPulse 应用图标和多尺寸 ico。
