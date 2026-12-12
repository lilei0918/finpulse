#!/usr/bin/env node
// 这个脚本是"工具"，不是测试。被 `node --test scripts/*.cjs` 扫到时会缺少子命令，
// 此时应视为跳过而不是失败（否则门禁永远红一条，掩盖真实回归）。
if (!process.argv[2]) {
  console.log("[skip] ui-harness 需要子命令：record | shots | perf | gallery");
  process.exit(0);
}
/**
 * FinPulse UI 回放 / 截图 / 性能基线工具。
 *
 * 为什么要「回放」：行情是实时源，同一脚本两次跑出来的渲染次数、截图都不一样，
 * 无法做前后对比。这里先对着真实后端录一段（HTTP 响应 + WebSocket 帧 + 时间戳），
 * 之后的截图和性能测量都对着这段录像回放 —— 数据是真的，但每次完全相同。
 *
 * 用法（在 web/ 下）：
 *   node scripts/ui-harness.cjs record [--seconds 30]      对着 127.0.0.1:8765 录制
 *   node scripts/ui-harness.cjs shots  --label before      明暗主题截图（回放）
 *   node scripts/ui-harness.cjs perf   --label before      性能基线（回放）
 *   node scripts/ui-harness.cjs gallery --label x          组件展示页明暗主题截图（不需要录像）
 *
 * 录像放在仓库根 build/ui-replay/（已被 .gitignore 忽略）：里面可能含账户接口响应，
 * 不得提交。截图只截行情主界面，不打开交易面板。
 *
 * 浏览器：NixOS 上 Playwright 自带的 Chromium 跑不起来，统一用系统 google-chrome。
 * 这里测的是 headless Chrome，不是 Electron renderer —— 绝对值不可直接等同，
 * 同机前后对比有效。Windows 11 / Wayland 实机表现本工具无法验证。
 */
const fs = require("node:fs");
const path = require("node:path");
const http = require("node:http");
const zlib = require("node:zlib");
const { execSync } = require("node:child_process");
const { chromium } = require("playwright-core");

const WEB = path.resolve(__dirname, "..");
const ROOT = path.resolve(WEB, "..");
const DIST = path.join(WEB, "dist");
const REPLAY_DIR = path.join(ROOT, "build", "ui-replay");
const SESSION = path.join(REPLAY_DIR, "session.json");
const THEMES = ["dark", "light"];
const VIEWPORTS = { "1920x1080": { width: 1920, height: 1080, dpr: 1 }, "2560x1600": { width: 2560, height: 1600, dpr: 1 }, "1280x800@2x": { width: 1280, height: 800, dpr: 2 } };

function arg(name, fallback) {
  const i = process.argv.indexOf("--" + name);
  return i > 0 && process.argv[i + 1] ? process.argv[i + 1] : fallback;
}

function chromePath() {
  if (process.env.CHROME_PATH) return process.env.CHROME_PATH;
  for (const name of ["google-chrome", "google-chrome-stable", "chromium", "chromium-browser"]) {
    try { return execSync(`which ${name}`, { stdio: ["ignore", "pipe", "ignore"] }).toString().trim(); } catch { /* next */ }
  }
  throw new Error("找不到系统 Chrome；用 CHROME_PATH 指定可执行文件");
}

const MIME = { ".html": "text/html; charset=utf-8", ".js": "text/javascript", ".css": "text/css", ".woff2": "font/woff2", ".png": "image/png", ".svg": "image/svg+xml", ".json": "application/json", ".ico": "image/x-icon" };

/** 只托管 web/dist 的静态服务器；/api 与 /ws 由 Playwright 路由接管，不会真的打到这里。 */
function serveDist() {
  const server = http.createServer((req, res) => {
    const url = decodeURIComponent((req.url || "/").split("?")[0]);
    let file = path.join(DIST, url === "/" ? "index.html" : url);
    if (!file.startsWith(DIST) || !fs.existsSync(file) || fs.statSync(file).isDirectory()) {
      if (url.startsWith("/api") || url.startsWith("/ws")) { res.statusCode = 503; return res.end("{}"); }
      file = path.join(DIST, "index.html");
    }
    res.setHeader("content-type", MIME[path.extname(file)] || "application/octet-stream");
    res.end(fs.readFileSync(file));
  });
  return new Promise((resolve) => server.listen(0, "127.0.0.1", () => resolve({ server, base: `http://127.0.0.1:${server.address().port}` })));
}

/** 注入：渲染计数开关、React commit 计数、长任务、帧计数。必须在页面脚本之前执行。 */
const PERF_INJECT = `(() => {
  window.__FINPULSE_PERF__ = true;
  window.__perfCommits = 0;
  window.__longTasks = [];
  window.__frames = 0;
  try { new PerformanceObserver((list) => { for (const e of list.getEntries()) window.__longTasks.push({ start: e.startTime, duration: e.duration }); }).observe({ type: "longtask", buffered: true }); } catch (e) {}
  const tick = () => { window.__frames += 1; requestAnimationFrame(tick); };
  requestAnimationFrame(tick);
  const hook = window.__REACT_DEVTOOLS_GLOBAL_HOOK__ || {};
  hook.supportsFiber = true; hook.renderers = hook.renderers || new Map();
  hook.inject = function (r) { const id = hook.renderers.size + 1; hook.renderers.set(id, r); return id; };
  hook.onCommitFiberRoot = function () { window.__perfCommits += 1; };
  hook.onPostCommitFiberRoot = function () {}; hook.onCommitFiberUnmount = function () {}; hook.checkDCE = function () {};
  try { Object.defineProperty(window, "__REACT_DEVTOOLS_GLOBAL_HOOK__", { value: hook, configurable: true }); } catch (e) {}
})();`;

/** 把页面里的 Date 平移到录制时刻：否则回放的行情会被判成「过期」，倒计时也全错。 */
function dateShim(recordedAt) {
  return `(() => {
    const RealDate = Date; const offset = ${recordedAt} - RealDate.now();
    class ShiftedDate extends RealDate {
      constructor(...args) { if (args.length === 0) super(RealDate.now() + offset); else super(...args); }
      static now() { return RealDate.now() + offset; }
    }
    window.Date = ShiftedDate;
  })();`;
}

function routeKey(method, url, body) {
  const u = new URL(url);
  return `${method} ${u.pathname}${u.search}${body ? " " + body : ""}`;
}

async function record() {
  const seconds = Number(arg("seconds", "30"));
  const base = arg("base", "http://127.0.0.1:8765");
  fs.mkdirSync(REPLAY_DIR, { recursive: true });
  const browser = await chromium.launch({ executablePath: chromePath(), headless: true, args: ["--no-sandbox"] });
  const page = await browser.newPage({ viewport: { width: 1920, height: 1080 } });
  const http_ = {}; const frames = []; let wsOpenedAt = 0;
  const pending = [];
  page.on("response", (response) => {
    const req = response.request();
    const u = new URL(response.url());
    if (!u.pathname.startsWith("/api")) return;
    pending.push((async () => {
      try {
        const body = await response.body();
        const key = routeKey(req.method(), response.url(), req.postData());
        (http_[key] = http_[key] || []).push({ status: response.status(), type: response.headers()["content-type"] || "application/json", body: body.toString("base64") });
      } catch { /* 页面关闭时的在途响应 */ }
    })());
  });
  page.on("websocket", (ws) => {
    if (new URL(ws.url()).pathname !== "/ws") return;
    wsOpenedAt = wsOpenedAt || Date.now();
    ws.on("framereceived", (frame) => {
      const payload = typeof frame.payload === "string" ? frame.payload : frame.payload.toString("utf8");
      frames.push({ t: Date.now() - wsOpenedAt, d: payload });
    });
  });
  const recordedAt = Date.now();
  await page.goto(base + "/", { waitUntil: "load" });
  await page.waitForTimeout(seconds * 1000);
  await Promise.all(pending);
  await browser.close();
  const session = { recordedAt, seconds, base, http: http_, frames };
  fs.writeFileSync(SESSION, JSON.stringify(session));
  const bytes = fs.statSync(SESSION).size;
  console.log(`录制完成：${Object.keys(http_).length} 个接口、${frames.length} 帧 WS、${(bytes / 1e6).toFixed(1)} MB → ${path.relative(ROOT, SESSION)}`);
}

function loadSession() {
  if (!fs.existsSync(SESSION)) throw new Error(`没有录像：先运行 node scripts/ui-harness.cjs record（需要后端在 127.0.0.1:8765）`);
  return JSON.parse(fs.readFileSync(SESSION, "utf8"));
}

/** 在一个 page 上装好回放：HTTP 按 method+url+body 命中，同一接口的多次响应按录制顺序给，用完后重复最后一次。 */
async function installReplay(page, session, stats) {
  const cursor = {};
  await page.addInitScript(dateShim(session.recordedAt));
  await page.route((url) => url.pathname.startsWith("/api"), async (route) => {
    const req = route.request();
    const key = routeKey(req.method(), req.url(), req.postData());
    const list = session.http[key];
    if (!list) {
      stats.missed.add(key.slice(0, 160));
      return route.fulfill({ status: 404, contentType: "application/json", body: JSON.stringify({ detail: "not in replay" }) });
    }
    const index = Math.min(cursor[key] || 0, list.length - 1);
    cursor[key] = index + 1;
    const hit = list[index];
    return route.fulfill({ status: hit.status, contentType: hit.type, body: Buffer.from(hit.body, "base64") });
  });
  await page.routeWebSocket((url) => url.pathname === "/ws", (ws) => {
    const timers = session.frames.map((frame) => setTimeout(() => { try { ws.send(frame.d); } catch { /* 页面已关 */ } }, frame.t));
    ws.onClose(() => timers.forEach(clearTimeout));
  });
  // 交易推送与第三方盘口：回放里保持静默，不连外网。
  await page.routeWebSocket((url) => url.pathname !== "/ws", () => {});
}

async function waitForCharts(page) {
  await page.waitForSelector(".chart-slot canvas", { timeout: 15000 }).catch(() => {});
  await page.waitForTimeout(2500);
}

async function shots() {
  const label = arg("label", "current");
  const session = loadSession();
  const outDir = path.join(ROOT, "docs", "shots", "ui-refactor", label);
  fs.mkdirSync(outDir, { recursive: true });
  const { server, base } = await serveDist();
  const browser = await chromium.launch({ executablePath: chromePath(), headless: true, args: ["--no-sandbox"] });
  const stats = { missed: new Set() };
  const plan = [];
  for (const theme of THEMES) plan.push({ theme, viewport: "1920x1080" });
  plan.push({ theme: "dark", viewport: "2560x1600" }, { theme: "light", viewport: "2560x1600" }, { theme: "dark", viewport: "1280x800@2x" });
  for (const { theme, viewport } of plan) {
    const vp = VIEWPORTS[viewport];
    const context = await browser.newContext({ viewport: { width: vp.width, height: vp.height }, deviceScaleFactor: vp.dpr });
    const page = await context.newPage();
    await page.addInitScript(`try { localStorage.setItem("finpulse_theme_v2", ${JSON.stringify(theme)}); } catch (e) {}`);
    await installReplay(page, session, stats);
    await page.goto(base + "/", { waitUntil: "load" });
    await waitForCharts(page);
    const file = path.join(outDir, `monitor-${theme}-${viewport.replace("@", "-")}.png`);
    await page.screenshot({ path: file });
    console.log(path.relative(ROOT, file));
    await context.close();
  }
  await browser.close(); server.close();
  if (stats.missed.size) console.log(`回放未命中的接口 ${stats.missed.size} 个（界面上显示为不可用）：\n  ` + [...stats.missed].slice(0, 12).join("\n  "));
}

function bundleSizes() {
  const dir = path.join(DIST, "assets");
  const out = { js: 0, jsGzip: 0, css: 0, cssGzip: 0, entryJs: 0, entryJsGzip: 0, files: {} };
  for (const name of fs.readdirSync(dir)) {
    if (!/\.(js|css)$/.test(name)) continue;
    const buf = fs.readFileSync(path.join(dir, name));
    const gz = zlib.gzipSync(buf).length;
    out.files[name.replace(/-[\w-]{8}\.(js|css)$/, ".$1")] = { bytes: buf.length, gzip: gz };
    if (name.endsWith(".js")) { out.js += buf.length; out.jsGzip += gz; if (name.startsWith("index-")) { out.entryJs = buf.length; out.entryJsGzip = gz; } }
    else { out.css += buf.length; out.cssGzip += gz; }
  }
  return out;
}

async function perf() {
  const label = arg("label", "current");
  const session = loadSession();
  const { server, base } = await serveDist();
  const browser = await chromium.launch({ executablePath: chromePath(), headless: true, args: ["--no-sandbox", "--enable-precise-memory-info"] });
  const context = await browser.newContext({ viewport: { width: 1920, height: 1080 } });
  const page = await context.newPage();
  const stats = { missed: new Set() };
  await page.addInitScript(PERF_INJECT);
  await installReplay(page, session, stats);
  const cdp = await context.newCDPSession(page);
  await cdp.send("Performance.enable");
  const metrics = async () => Object.fromEntries((await cdp.send("Performance.getMetrics")).metrics.map((m) => [m.name, m.value]));
  const sample = () => page.evaluate(() => ({
    commits: window.__perfCommits, frames: window.__frames, now: performance.now(),
    renders: { ...(window.__finpulsePerf ? window.__finpulsePerf.renders : {}) },
    snapshots: window.__finpulsePerf ? window.__finpulsePerf.snapshots : 0,
    longTasks: window.__longTasks.slice(),
    dom: document.getElementsByTagName("*").length,
  }));
  const delta = (a, b) => {
    const renders = {};
    for (const k of new Set([...Object.keys(a.renders), ...Object.keys(b.renders)])) renders[k] = (b.renders[k] || 0) - (a.renders[k] || 0);
    const lt = b.longTasks.filter((t) => t.start >= a.now);
    const seconds = (b.now - a.now) / 1000;
    return { seconds: +seconds.toFixed(2), commits: b.commits - a.commits, snapshots: b.snapshots - a.snapshots, renders,
      fps: +((b.frames - a.frames) / seconds).toFixed(1), longTasks: lt.length, longestTaskMs: +Math.max(0, ...lt.map((t) => t.duration)).toFixed(1),
      longTaskTotalMs: +lt.reduce((s, t) => s + t.duration, 0).toFixed(1) };
  };

  const t0 = Date.now();
  await page.goto(base + "/", { waitUntil: "load" });
  await page.waitForSelector(".chart-slot canvas", { timeout: 15000 }).catch(() => {});
  const startup = {
    firstChartCanvasMs: Date.now() - t0,
    fcpMs: await page.evaluate(() => { const e = performance.getEntriesByName("first-contentful-paint")[0]; return e ? +e.startTime.toFixed(0) : null; }),
    domContentLoadedMs: await page.evaluate(() => +performance.getEntriesByType("navigation")[0].domContentLoadedEventEnd.toFixed(0)),
  };

  // 1) 稳态：等 6 秒让首屏请求落定，再取 10 秒窗口。
  await page.waitForTimeout(6000);
  const m0 = await metrics(); const s0 = await sample();
  await page.waitForTimeout(10000);
  const m1 = await metrics(); const s1 = await sample();
  const steady = delta(s0, s1);
  steady.cpuTaskSeconds = +(m1.TaskDuration - m0.TaskDuration).toFixed(3);
  steady.scriptSeconds = +(m1.ScriptDuration - m0.ScriptDuration).toFixed(3);
  steady.layoutSeconds = +(m1.LayoutDuration - m0.LayoutDuration).toFixed(3);
  steady.styleSeconds = +(m1.RecalcStyleDuration - m0.RecalcStyleDuration).toFixed(3);
  steady.domNodes = s1.dom;
  steady.jsHeapMB = +(m1.JSHeapUsedSize / 1048576).toFixed(1);

  // 2) 拖动侧栏分隔条：60 步、约 1 秒。看拖动期间 App / ChartPanel 重渲染与掉帧。
  const drag = await (async () => {
    const handle = await page.$(".side-resizer, [data-resize-handle='sidebar']");
    if (!handle) return { skipped: "找不到侧栏分隔条" };
    const box = await handle.boundingBox();
    const x = box.x + box.width / 2, y = box.y + box.height / 2;
    const a = await sample(); const ma = await metrics();
    await page.mouse.move(x, y); await page.mouse.down();
    for (let i = 1; i <= 60; i++) { await page.mouse.move(x - (i <= 30 ? i * 4 : (60 - i) * 4), y); await page.waitForTimeout(16); }
    await page.mouse.up();
    await page.waitForTimeout(300);
    const b = await sample(); const mb = await metrics();
    const d = delta(a, b);
    d.cpuTaskSeconds = +(mb.TaskDuration - ma.TaskDuration).toFixed(3);
    d.layoutSeconds = +(mb.LayoutDuration - ma.LayoutDuration).toFixed(3);
    return d;
  })();

  // 3) 布局切换 4 → 1 → 4：图表实例是否重建看 ChartPanel 渲染增量与 K 线请求数。
  const layoutSwitch = await (async () => {
    const buttons = await page.$$(".layout-presets button");
    if (buttons.length < 5) return { skipped: "找不到布局预设按钮" };
    let klineRequests = 0;
    let klineHistoryRequests = 0;
    let klineTailRequests = 0;
    const klineHistoryUrls = [];
    const onReq = (req) => {
      const url = new URL(req.url());
      if (!url.pathname.startsWith("/api/klines")) return;
      klineRequests += 1;
      // limit=24 是 5 秒尾部轮询；年线历史 limit=300 也是历史，不能用 500 阈值。
      // 除 24 外的历史请求才计入布局重建成本，布局切换必须为 0。
      if (Number(url.searchParams.get("limit") || 0) > 24) {
        klineHistoryRequests += 1;
        klineHistoryUrls.push(req.url());
      } else klineTailRequests += 1;
    };
    page.on("request", onReq);
    const a = await sample();
    const beforeCanvas = await page.evaluate(() => {
      const active = document.querySelector(".chart-slot.active canvas");
      window.__activeCanvas = active;
      return { active: Boolean(active), total: document.querySelectorAll(".chart-slot canvas").length };
    });
    await buttons[0].click(); await page.waitForTimeout(800);
    await buttons[4].click(); await page.waitForTimeout(1500);
    const b = await sample();
    const afterCanvas = await page.evaluate(() => {
      const active = document.querySelector(".chart-slot.active canvas");
      return {
        active: Boolean(active),
        total: document.querySelectorAll(".chart-slot canvas").length,
        sameNode: window.__activeCanvas === active,
      };
    });
    page.off("request", onReq);
    return { ...delta(a, b), klineRequests, klineHistoryRequests, klineTailRequests,
      klineHistoryUrls, canvasBefore: beforeCanvas, canvasAfter: afterCanvas };
  })();

  await browser.close(); server.close();
  const result = { label, measuredAt: new Date().toISOString(), viewport: "1920x1080", replay: { recordedAt: new Date(session.recordedAt).toISOString(), frames: session.frames.length, seconds: session.seconds },
    startup, steady, drag, layoutSwitch, bundle: bundleSizes(), replayMisses: stats.missed.size };
  const outDir = path.join(ROOT, "build", "ui-perf"); fs.mkdirSync(outDir, { recursive: true });
  fs.writeFileSync(path.join(outDir, `${label}.json`), JSON.stringify(result, null, 2));
  console.log(JSON.stringify(result, null, 2));
}

async function gallery() {
  const label = arg("label", "current");
  const outDir = path.join(ROOT, "docs", "shots", "ui-refactor", label);
  fs.mkdirSync(outDir, { recursive: true });
  const { server, base } = await serveDist();
  const browser = await chromium.launch({ executablePath: chromePath(), headless: true, args: ["--no-sandbox"] });
  for (const theme of THEMES) {
    const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
    const pageErrors = [];
    page.on("pageerror", (error) => pageErrors.push(error));
    await page.addInitScript(`try { localStorage.setItem("finpulse_theme_v2", ${JSON.stringify(theme)}); } catch (e) {}`);
    // 唯一正确入口是 /ui.html；缺文件时静态服务器会回退 index.html，
    // 因此必须等待 Gallery 根节点，避免把主界面截图当组件截图。
    await page.goto(base + "/ui.html", { waitUntil: "load" });
    await page.waitForSelector(".gallery", { timeout: 5000 });
    await page.waitForFunction((expected) => document.documentElement.dataset.theme === expected, theme);
    const computed = await page.evaluate(() => {
      const button = document.querySelector(".fp-btn");
      const style = button ? getComputedStyle(button) : null;
      return {
        theme: document.documentElement.dataset.theme,
        fontScale: getComputedStyle(document.documentElement).getPropertyValue("--font-scale").trim(),
        ui: getComputedStyle(document.documentElement).getPropertyValue("--ui").trim(),
        textXs: getComputedStyle(document.documentElement).getPropertyValue("--text-xs").trim(),
        priceUp: getComputedStyle(document.documentElement).getPropertyValue("--price-up").trim(),
        priceDown: getComputedStyle(document.documentElement).getPropertyValue("--price-down").trim(),
        updown: document.documentElement.dataset.updown || "",
        buttonFontSize: style?.fontSize || "",
        buttonFontFamily: style?.fontFamily || "",
      };
    });
    if (computed.theme !== theme) throw new Error(`gallery theme mismatch: ${computed.theme} != ${theme}`);
    if (!computed.fontScale) throw new Error("gallery 缺少 --font-scale");
    if (!computed.ui) throw new Error("gallery 缺少 --ui 字体栈");
    if (!computed.textXs) throw new Error("gallery 缺少 --text-xs 字号 token");
    if (!computed.priceUp || !computed.priceDown) throw new Error("gallery 缺少涨跌方向 token");
    if (computed.updown !== "red-up") throw new Error(`gallery 红涨初始化缺失: ${computed.updown}`);
    if (!computed.buttonFontSize || computed.buttonFontSize === "16px") {
      throw new Error(`gallery 按钮未使用生产字号: ${computed.buttonFontSize}`);
    }
    if (pageErrors.length) throw new Error(`gallery pageerror: ${pageErrors[0].message}`);
    const file = path.join(outDir, `gallery-${theme}.png`);
    await page.screenshot({ path: file, fullPage: true });
    console.log(JSON.stringify({ file: path.relative(ROOT, file), ...computed }));
    await page.close();
  }
  await browser.close(); server.close();
}

const command = process.argv[2];
const run = { record, shots, perf, gallery }[command];
if (!run) { console.error("用法：ui-harness.cjs <record|shots|perf|gallery> [--label x] [--seconds n]"); process.exit(2); }
run().catch((error) => { console.error(error); process.exit(1); });
