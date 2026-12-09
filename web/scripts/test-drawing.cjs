/**
 * 绘图对象纯逻辑测试。
 *
 * 这里锁的是「画在不同品种/周期上不能串」「坏数据不能画出错误结论」两条：
 * - key 必须包含交易所 + 标的 + 周期；
 * - sanitize 必须丢掉未知类型、缺点的对象，不能半渲染；
 * - 斐波那契与测量的数字要能被独立复算。
 */
const test = require("node:test");
const assert = require("node:assert/strict");

const model = require("../.tmp-trading-tests/drawing/model.js");

test("绘图对象按「交易所 + 标的 + 周期」隔离", () => {
  const a = model.drawKey("binance_futures", "BTCUSDT", "5m");
  const b = model.drawKey("binance_futures", "BTCUSDT", "15m");
  const c = model.drawKey("okx_swap", "BTCUSDT", "5m");
  const d = model.drawKey("binance_futures", "ETHUSDT", "5m");
  assert.equal(new Set([a, b, c, d]).size, 4, "四个维度任一不同都必须是不同的 key");
  assert.match(a, /^finpulse_drawings_v1\|/);
});

test("坏数据一律丢弃，不半渲染", () => {
  const doc = model.sanitizeDoc({
    version: 1,
    items: [
      { id: "1", kind: "trend", points: [{ t: 1, p: 2 }, { t: 3, p: 4 }], color: "#fff" },
      { id: "2", kind: "unknown", points: [{ t: 1, p: 2 }] },
      { id: "3", kind: "trend", points: [{ t: 1, p: 2 }] },              // 缺点
      { id: "4", kind: "hline", points: [{ t: "x", p: 2 }] },             // 非数字
      { id: "1", kind: "hline", points: [{ t: 1, p: 2 }] },              // 重复 id
      { id: "5", kind: "hline", points: [{ t: 10, p: 100 }] },           // 合法
    ],
  });
  assert.deepEqual(doc.items.map((i) => i.id), ["1", "5"]);
  assert.equal(doc.items[0].locked, false);
  assert.equal(doc.items[0].hidden, false);
  assert.equal(doc.items[0].color, "#fff");
});

test("水平线只接受一个点，其余工具要两个点", () => {
  assert.equal(model.needsTwoPoints("hline"), false);
  assert.equal(model.needsTwoPoints("trend"), true);
  const doc = model.sanitizeDoc({
    version: 1,
    items: [{ id: "h", kind: "hline", points: [{ t: 1, p: 2 }, { t: 3, p: 4 }] }],
  });
  assert.equal(doc.items.length, 0, "水平线带两个点属脏数据");
});

test("斐波那契回撤位按高低点等比例插值", () => {
  const levels = model.fibLevels([{ t: 0, p: 200 }, { t: 60, p: 100 }]);
  assert.equal(levels.length, model.FIB_RATIOS.length);
  const byRatio = Object.fromEntries(levels.map((l) => [l.ratio, l.price]));
  assert.equal(byRatio[0], 200);
  assert.equal(byRatio[1], 100);
  assert.equal(byRatio[0.5], 150);
  assert.ok(Math.abs(byRatio[0.618] - (200 - 100 * 0.618)) < 1e-9);
});

test("测量工具：价差、涨跌幅、时间跨度", () => {
  const stats = model.measureStats([{ t: 1000, p: 100 }, { t: 1300, p: 110 }]);
  assert.equal(stats.delta, 10);
  assert.ok(Math.abs(stats.pct - 10) < 1e-9);
  assert.equal(stats.spanT, 300);
  assert.equal(model.measureStats([{ t: 1, p: 0 }]), null, "只有一个点或除零时不可用");
  assert.equal(model.measureStats([{ t: 1, p: 0 }, { t: 2, p: 5 }]), null);
});

test("射线延伸到右边界时保持斜率", () => {
  const project = (p) => ({ x: p.t, y: p.p });
  const end = model.rayPoint({ t: 0, p: 10 }, { t: 10, p: 20 }, project, 100);
  assert.equal(end.x, 100);
  assert.equal(end.y, 110);
});

test("命中测试的距离与矩形判断", () => {
  assert.equal(model.distanceToSegment(5, 5, 0, 0, 10, 0), 5);
  assert.equal(model.distanceToSegment(5, 0, 0, 0, 10, 0), 0);
  assert.equal(model.distanceToSegment(0, 0, 0, 0, 0, 0), 0, "退化线段按点距计算");
  assert.equal(model.insideRect(5, 5, 0, 0, 10, 10), true);
  assert.equal(model.insideRect(15, 5, 0, 0, 10, 10), false);
  // 容差 3px：边界外 2px 仍算命中，便于点中细线
  assert.equal(model.insideRect(12, 5, 0, 0, 10, 10), true);
});

test("空文档与缺省字段可安全读取", () => {
  assert.deepEqual(model.sanitizeDoc(null).items, []);
  assert.deepEqual(model.sanitizeDoc({}).items, []);
  assert.deepEqual(model.emptyDoc(), { version: 1, items: [] });
});
