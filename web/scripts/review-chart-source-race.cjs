// Run after installing web dependencies: node scripts/review-chart-source-race.cjs
const assert = require("node:assert/strict");
const path = require("node:path");
const { execFileSync } = require("node:child_process");
const { createRequire } = require("node:module");
const { chromium } = require("playwright-core");
const esbuild = createRequire(require.resolve("vite/package.json"))("esbuild");

async function run() {
  const bundle = await esbuild.build({
    entryPoints: [path.join(__dirname, "fixtures/chart-source-race.tsx")],
    bundle: true, write: false, jsx: "automatic",
    define: { "process.env.NODE_ENV": '"production"', __BUILD_TS__: '"review"' },
  });
  const browser = await chromium.launch({
    executablePath: process.env.CHROME_PATH || execFileSync("which", ["google-chrome"], { encoding: "utf8" }).trim(),
    args: ["--no-sandbox"],
  });
  try {
    const page = await browser.newPage();
    await page.route("http://review.test/**", route => route.fulfill({
      contentType: "text/html", body: '<div id="root"></div>',
    }));
    await page.goto("http://review.test/");
    await page.addScriptTag({ content: bundle.outputFiles[0].text });
    await page.waitForSelector(".chart-host canvas");
    await page.getByRole("button", { name: "指标", exact: true }).click();
    await page.getByRole("button", { name: "全部", exact: true }).click();
    await page.waitForFunction(() => window.scenario.pending());
    await page.evaluate(() => window.scenario.switchWhenPending());
    await page.waitForSelector(".chart-src.backup");
    // Wait for at least one tail poll on the recovered feed to exercise interleaved WS.
    await page.waitForFunction(() => window.scenario.okxPolls() >= 2);
    const snapshot = await page.evaluate(() => window.scenario.history(5000));
    assert.equal(snapshot.source, "okx-swap");
    const last = snapshot.bars.at(-1);
    assert.equal(last[4], 105);
    assert.deepEqual([last[6], last[8], last[11]], [last[0] + 59999, 77, 33]);
    await page.evaluate(() => window.scenario.release());
    // Allow the pending fetch continuation and React commit to run.
    await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
    assert.equal(await page.locator(".chart-src.backup").count(), 1, "late Binance response replaced active OKX chart");
    const full = await page.evaluate(() => window.scenario.history(20000));
    assert.equal(full.source, "okx-swap");
    // 5000 档仍应保持 OKX 归属并命中缓存，不能被迟到 Binance 响应清掉。
    const five = await page.evaluate(async () => {
      await window.scenario.history(5000);
      return window.scenario.history(5000);
    });
    assert.equal(five.source, "okx-swap");
    assert.equal(five.cache, "client-memory", "5000 档应继续命中 OKX 缓存");
  } finally {
    await browser.close();
  }
}
run().catch(error => { console.error(error); process.exitCode = 1; });
