# C/D Implementation · Workspace, Analysis and News

## C：工作区与布局

新增 `web/src/workspace.ts`：

```json
{
  "version": 1,
  "mode": "monitor",
  "sidebarWidth": 400,
  "newsHeight": 260
}
```

存储键：`finpulse_workspace_v1`

- 兼容旧 TBoard UI/自选/主题/分组配置，不覆盖已有用户数据。
- 支持监控模式 / 分析模式。
- 分析模式只显示当前选中的大图。
- 侧栏宽度可拖动，范围 320–600px。
- 资讯面板高度可拖动，范围 140–620px。
- 主题、当前标的、周期、分组折叠、备注等继续沿用现有持久化键。
- 窗口小于 960px 时自动禁用拖拽并恢复自适应布局。

## 快捷键

```text
/        聚焦过滤输入
1–4      切换当前图
F        专注模式
Esc      清空过滤 / 退出专注
```

## D：图表与资讯

- K 线顶栏已显示当前 K 线源与市场状态。
- 可选主题覆盖图表背景、边框、文字和涨跌色。
- 资讯列表已虚拟化，保留筛选、来源状态和滚动位置。
- 资讯标题栏新增最新消息更新时间。
- 行情行支持 2/4/7/10% 分级强调，并按市场配置阈值。

## 回归

- 前端 `pnpm build` 成功。
- 后端未修改，`pytest -q` 69 passed。
- Headless 验证：监控 4 图、分析 1 图、workspace 恢复侧栏 480px / 资讯 320px。
