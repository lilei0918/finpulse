/**
 * 桌面壳安全门禁（静态检查）。
 *
 * 这些配置一旦被改回去，Electron 就从「沙箱里的网页」变回「带 Node 的浏览器」，
 * 而且不会有任何报错——所以必须用门禁钉住。
 */
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");

const root = path.resolve(__dirname, "..");
const main = fs.readFileSync(path.join(root, "electron/main.cjs"), "utf8");
const preload = fs.readFileSync(path.join(root, "electron/preload.cjs"), "utf8");

test("渲染进程必须开 contextIsolation 且关掉 Node 能力", () => {
  assert.match(main, /contextIsolation:\s*true/);
  assert.match(main, /nodeIntegration:\s*false/);
  assert.match(main, /sandbox:\s*true/);
  assert.match(main, /webviewTag:\s*false/);
  assert.doesNotMatch(main, /nodeIntegrationInWorker:\s*true/);
  assert.doesNotMatch(main, /enableRemoteModule:\s*true/);
});

test("preload 只暴露最小能力，不透传 ipcRenderer 本身", () => {
  assert.match(preload, /contextBridge\.exposeInMainWorld/);
  assert.match(preload, /openExternal/);
  // 直接把 ipcRenderer 暴露给页面，等于把任意 IPC 通道交出去
  assert.doesNotMatch(preload, /exposeInMainWorld\([^)]*ipcRenderer\s*\)/);
  assert.doesNotMatch(preload, /nodeIntegration/);
});

test("外链必须走白名单，并由系统浏览器打开", () => {
  assert.match(main, /function isAllowedExternalUrl/);
  assert.match(main, /setWindowOpenHandler/);
  assert.match(main, /action:\s*"deny"/);
});

test("主框架导航必须被拦截（防整页替换成钓鱼页）", () => {
  assert.match(main, /"will-navigate"/);
  assert.match(main, /event\.preventDefault\(\)/);
});

test("打开外链的 IPC 处理器要做校验", () => {
  assert.match(main, /ipcMain\.handle\("finpulse:open-external"/);
  const handler = main.slice(main.indexOf('ipcMain.handle("finpulse:open-external"'));
  const block = handler.slice(0, handler.indexOf("});"));
  assert.match(block, /isAllowedExternalUrl/, "open-external 必须先校验再 openExternal");
});
