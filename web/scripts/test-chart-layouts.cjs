/**
 * 多图布局与跨图联动的静态契约。
 *
 * 布局是"少挂一张图就少一条 K 线请求"的地方，规则错了不会报错，
 * 只会悄悄多取数据或把图挤成空白格，所以用门禁钉住。
 */
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const read = (p) => fs.readFileSync(path.resolve(__dirname, "..", p), "utf8");
const app = read("src/App.tsx");
const ws = read("src/workspace.ts");
const css = read("src/styles.css");
const chart = read("src/Chart.tsx");
const bus = read("src/chartSync.ts");

test("布局预设：1 / 2h / 2v / 3 / 4，槽位数量显式声明", () => {
  assert.match(ws, /export type ChartLayout = "1" \| "2h" \| "2v" \| "3" \| "4";/);
  assert.match(ws, /export const LAYOUT_SLOTS: Record<ChartLayout, number> = \{ "1": 1, "2h": 2, "2v": 2, "3": 3, "4": 4 \};/);
  // 每种布局都要有对应 CSS，不能只改状态不改网格
  for (const cls of ["layout-1", "layout-2h", "layout-2v", "layout-3", "layout-4"]) {
    assert.match(css, new RegExp(`\\.chart-grid\\.${cls} \\{`), `缺少 .chart-grid.${cls}`);
  }
});

test("超出布局张数的槽位不挂载（避免白取 K 线）", () => {
  assert.match(app, /const slotCount = omsActive \? 1 : LAYOUT_SLOTS\[chartLayout\];/);
  assert.match(app, /idx >= slotCount/);
  // 隐藏必须在「空占位」分支之前判断，否则没配标的的槽位仍会渲染占位卡片
  assert.match(app, /\{slotHidden \? null : item == null \? \(/);
});

test("布局与单图、交易模式的关系", () => {
  assert.match(app, /setChartLayout\(next === "1" \? "1" : "1"\)|setChartLayout\("1"\)/);
  assert.match(app, /chart-grid layout-\$\{omsActive \? "1" : chartLayout\}/);
  // 布局持久化到工作区（与交易工作区的偏好互不影响）
  assert.match(app, /writeWorkspace\(\{ version: 1,[\s\S]{0,160}chartLayout[\s\S]{0,80}crosshairLink/);
});

test("十字光标联动：总线 + 发布/订阅 + 自激抑制", () => {
  assert.match(bus, /export function publishCrosshair/);
  assert.match(bus, /export function subscribeCrosshair/);
  assert.match(chart, /chart\.subscribeCrosshairMove\(onMove\)/);
  assert.match(chart, /if \(event\.slot === slot\) return;/);
  assert.match(chart, /applyingCrosshair/);
  // 关闭联动要清掉残留光标
  assert.match(chart, /chart\.clearCrosshairPosition\(\)/);
});
