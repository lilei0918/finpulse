const { app, BrowserWindow, ipcMain, screen, shell } = require("electron");
const { spawn, spawnSync } = require("child_process");
const fs = require("fs");
const os = require("os");
const path = require("path");
const http = require("http");

/** FINPULSE_* 优先，TBOARD_* 仅作为 legacy fallback。 */
function env(name, fallback = "") {
  const value = process.env[`FINPULSE_${name}`] ?? process.env[`TBOARD_${name}`];
  return value == null || value === "" ? fallback : value;
}

const PORT = Number(env("PORT", "8765"));
const APP_URL = env("URL") || `http://127.0.0.1:${PORT}/`;

// 允许打开的系统浏览器外链域名（按域名后缀匹配，含子域）。
// 覆盖应用内固定链接（币安 / TradingView）与实际资讯源（1ms / EQN / RSS）。
// 资讯正文来自外部服务，不允许任意 http(s) 链接直接交给 shell.openExternal。
const EXTERNAL_ALLOWED_DOMAINS = [
  "binance.com",
  "tradingview.com",
  // 图卡「详情」对 A 股 / 港股 / 美股正股跳到雪球个股页（xueqiu.com）。
  "xueqiu.com",
  "1ms.ai",
  "1ms.news",
  "eqn.news",
  "news.google.com",
  "reuters.com",
  "bloomberg.com",
  "wsj.com",
  "ft.com",
  "cnbc.com",
  "finance.yahoo.com",
  "yahoo.com",
  "marketwatch.com",
  "barrons.com",
  "benzinga.com",
  "seekingalpha.com",
  "investing.com",
  "nikkei.com",
  "theinformation.com",
  "digitimes.com",
  "semianalysis.com",
  "cls.cn",
  "wallstreetcn.com",
  "caixin.com",
  "yicai.com",
  "stcn.com",
  "eastmoney.com",
  "sina.com.cn",
  "jiemian.com",
  "nbd.com.cn",
  "zhitongcaijing.com",
  "gelonghui.com",
  "futunn.com",
  "laoyaoba.com",
  "chinastarmarket.cn",
  "coindesk.com",
  "cointelegraph.com",
];

function externalDomainAllowed(hostname) {
  const host = String(hostname || "").toLowerCase();
  const extra = env("EXTERNAL_DOMAINS", "")
    .split(",")
    .map((item) => item.trim().toLowerCase().replace(/^\./, ""))
    .filter(Boolean);
  return [...EXTERNAL_ALLOWED_DOMAINS, ...extra].some(
    (domain) => host === domain || host.endsWith(`.${domain}`)
  );
}

/** 只放行白名单 http(s) 外链；FINPULSE_ALLOW_ALL_EXTERNAL=1 可恢复旧的宽松行为。 */
function isAllowedExternalUrl(rawUrl) {
  let parsed;
  try {
    parsed = new URL(rawUrl);
  } catch {
    return false;
  }
  if (!/^https?:$/i.test(parsed.protocol)) return false;
  const all = env("ALLOW_ALL_EXTERNAL", "0").toLowerCase();
  if (all === "1" || all === "true" || all === "yes") return true;
  return externalDomainAllowed(parsed.hostname);
}

// 可移动数据根：U 盘/数据盘根目录放 portable.json + watchlist.json 时启用。
// Windows 自动扫描 D:–Z: 下的 FINPULSE 数据目录，Linux 使用固定挂载点。
function findPortableRoot() {
  const candidates = [];
  const override = env("PORTABLE_DIR");
  if (override) candidates.push(path.resolve(override));
  else if (process.platform === "win32") {
    for (const letter of "DEFGHIJKLMNOPQRSTUVWXYZ") candidates.push(`${letter}:\\FinPulse`);
  } else {
    candidates.push("/run/media/lilei/DATATB/FinPulse");
  }
  return candidates.find((candidate) =>
    fs.existsSync(path.join(candidate, "portable.json"))
    && fs.existsSync(path.join(candidate, "watchlist.json"))) || null;
}

// 与 app/paths.py 的 data_dir() 使用同一套解析规则：默认 FinPulse（目录名不随品牌改名），
// 旧 Tboard 目录已有用户数据时继续沿用，避免丢失自选/提醒/密钥。
function resolveUserDataDir() {
  const override = env("DATA_DIR");
  if (override) return path.resolve(override);
  const portable = findPortableRoot();
  if (portable) return portable;
  const markers = ["watchlist.json", "alerts.json", "telegram_bot_token", "1ms_key"];
  let current;
  let legacy;
  if (process.platform === "win32") {
    const base = process.env.APPDATA || path.join(os.homedir(), "AppData", "Roaming");
    current = path.join(base, "FinPulse");
    legacy = path.join(base, "Tboard");
  } else if (process.platform === "darwin") {
    const base = path.join(os.homedir(), "Library", "Application Support");
    current = path.join(base, "FinPulse");
    legacy = path.join(base, "Tboard");
  } else {
    const base = path.join(os.homedir(), ".config");
    current = path.join(base, "finpulse");
    legacy = path.join(base, "tboard");
  }
  if (fs.existsSync(legacy) && !fs.existsSync(current)) return legacy;
  if (fs.existsSync(legacy) && markers.some((m) => fs.existsSync(path.join(current, m)))) return current;
  if (fs.existsSync(legacy)) return legacy;
  return current;
}

// 打包版显式固定 userData，保证与后端 app/paths.py 解析出的目录一致。
// 开发版不改动 Electron 默认 userData。
if (app.isPackaged) {
  app.setName("FINPULSE");
  app.setPath("userData", resolveUserDataDir());
}

if (process.env.WAYLAND_DISPLAY) {
  app.commandLine.appendSwitch("ozone-platform", "wayland");
}

let win = null;
let backend = null;
let backendOwned = false;
let stopping = false;
let saveTimer = null;

function stateFile() {
  return path.join(app.getPath("userData"), "finpulse-window.json");
}

function legacyStateFile() {
  return path.join(app.getPath("userData"), "tboard-window.json");
}

function loadWindowState() {
  // 首次升级读取旧文件名，之后统一写 finpulse-window.json。
  for (const file of [stateFile(), legacyStateFile()]) {
    try {
      return JSON.parse(fs.readFileSync(file, "utf8"));
    } catch { /* try legacy */ }
  }
  return {};
}

function saveWindowState() {
  if (!win || win.isDestroyed()) return;
  try {
    const bounds = win.getNormalBounds();
    fs.mkdirSync(path.dirname(stateFile()), { recursive: true });
    fs.writeFileSync(stateFile(), JSON.stringify({
      ...bounds,
      maximized: win.isMaximized(),
    }, null, 2));
  } catch { /* ignore */ }
}

function scheduleSaveWindowState() {
  if (saveTimer) clearTimeout(saveTimer);
  saveTimer = setTimeout(() => { saveTimer = null; saveWindowState(); }, 400);
}

function backendExecutable() {
  // 打包产物已改名为 finpulse-backend；tboard-backend 作为旧安装包兼容回退。
  const names = process.platform === "win32"
    ? ["finpulse-backend.exe", "tboard-backend.exe"]
    : ["finpulse-backend", "tboard-backend"];
  const base = path.join(process.resourcesPath, "backend");
  return names.map((name) => path.join(base, name)).find((candidate) => fs.existsSync(candidate))
    || path.join(base, names[0]);
}

function pingHealth(timeout = 700) {
  return new Promise((resolve) => {
    const req = http.get(`http://127.0.0.1:${PORT}/healthz`, { timeout }, (res) => {
      res.resume();
      resolve(res.statusCode === 200);
    });
    req.on("timeout", () => { req.destroy(); resolve(false); });
    req.on("error", () => resolve(false));
  });
}

async function waitForBackend(maxMs = 30000) {
  const started = Date.now();
  while (Date.now() - started < maxMs) {
    if (await pingHealth()) return true;
    await new Promise((resolve) => setTimeout(resolve, 300));
  }
  return false;
}

function startBackend() {
  if (!app.isPackaged || backend) return;
  const exe = backendExecutable();
  if (!fs.existsSync(exe)) {
    console.error(`[finpulse] backend not found: ${exe}`);
    return;
  }
  const dataDir = app.getPath("userData");
  const logDir = path.join(dataDir, "logs");
  fs.mkdirSync(logDir, { recursive: true });
  const logStream = fs.createWriteStream(path.join(logDir, "backend.log"), { flags: "a" });
  logStream.on("error", () => { /* 日志不可写时不影响主进程 */ });
  backend = spawn(exe, [], {
    cwd: path.dirname(exe),
    windowsHide: true,
    stdio: ["ignore", "pipe", "pipe"],
    env: {
      ...process.env,
      FINPULSE_HOST: "127.0.0.1",
      FINPULSE_PORT: String(PORT),
      FINPULSE_DATA_DIR: dataDir,
      // legacy fallback：兼容旧的 tboard-backend 二进制。
      TBOARD_HOST: "127.0.0.1",
      TBOARD_PORT: String(PORT),
      TBOARD_DATA_DIR: dataDir,
    },
  });
  backendOwned = true;
  backend.stdout?.pipe(logStream, { end: false });
  backend.stderr?.pipe(logStream, { end: false });
  console.log(`[finpulse] backend started pid=${backend.pid} exe=${exe}`);
  backend.on("exit", (code, signal) => {
    console.log(`[finpulse] backend exited code=${code} signal=${signal}`);
    backend = null;
    backendOwned = false;
    try { logStream.end(); } catch { /* ignore */ }
  });
  backend.on("error", (err) => {
    console.error("[finpulse] backend spawn failed", err);
    backend = null;
    backendOwned = false;
    try { logStream.end(); } catch { /* ignore */ }
  });
}

async function ensureBackend() {
  if (env("URL")) return true;
  if (await pingHealth()) return true;
  if (!app.isPackaged) {
    console.warn("[finpulse] dev backend is not running; start uvicorn manually");
    return false;
  }
  startBackend();
  return waitForBackend(30000);
}

function stopBackend() {
  const proc = backend;
  const owned = backendOwned;
  backend = null;
  backendOwned = false;
  if (!owned || !proc || !proc.pid) return;
  if (process.platform === "win32") {
    try {
      spawnSync("taskkill", ["/pid", String(proc.pid), "/T", "/F"], { windowsHide: true });
    } catch { /* ignore */ }
    return;
  }
  try { process.kill(proc.pid, "SIGTERM"); } catch { /* ignore */ }
  // 父进程可能先退出，交给一个 detached shell 到点后强制清理。
  try {
    const killer = spawn("/bin/sh", ["-c", `sleep 2; kill -9 ${proc.pid} 2>/dev/null || true`], {
      detached: true,
      stdio: "ignore",
    });
    killer.unref();
  } catch { /* ignore */ }
}

function shutdown() {
  if (stopping) return;
  stopping = true;
  saveWindowState();
  stopBackend();
  try {
    if (win && !win.isDestroyed()) win.destroy();
  } catch { /* ignore */ }
  app.quit();
  setTimeout(() => app.exit(0), 1500);
}

process.on("SIGTERM", shutdown);
process.on("SIGINT", shutdown);
app.on("before-quit", () => { stopping = true; stopBackend(); });

function chooseDisplay(saved) {
  const primary = screen.getPrimaryDisplay();
  const mode = env("DISPLAY", "external");
  if (mode === "primary") return primary;
  const external = screen.getAllDisplays()
    .filter((d) => d.id !== primary.id)
    .sort((a, b) => b.workArea.width * b.workArea.height - a.workArea.width * a.workArea.height)[0];
  if (!external) return primary;
  // 已保存的位置在外接屏上则沿用，否则把窗口居中放到外接屏。
  const a = external.workArea;
  if (Number.isFinite(saved.x) && Number.isFinite(saved.y)
    && saved.x + 80 > a.x && saved.x < a.x + a.width - 80
    && saved.y + 40 > a.y && saved.y < a.y + a.height - 40) {
    return { display: external, savedPosition: true };
  }
  return { display: external, savedPosition: false };
}

ipcMain.handle("finpulse:open-external", async (_event, rawUrl) => {
  if (!isAllowedExternalUrl(String(rawUrl || ""))) {
    console.warn("[finpulse] 已拦截非白名单外链");
    return false;
  }
  await shell.openExternal(String(rawUrl));
  return true;
});

function createWindow() {
  const renderUrl = new URL(APP_URL);
  renderUrl.searchParams.set("v", Date.now().toString());
  const saved = loadWindowState();
  const target = chooseDisplay(saved);
  const display = target.display || target;
  const area = display.workArea;
  const width = Math.min(Number(saved.width) || 1680, area.width);
  const height = Math.min(Number(saved.height) || 1050, area.height);
  const x = target.savedPosition ? saved.x : Math.round(area.x + (area.width - width) / 2);
  const y = target.savedPosition ? saved.y : Math.round(area.y + (area.height - height) / 2);
  win = new BrowserWindow({
    width,
    height,
    x,
    y,
    minWidth: 1200,
    minHeight: 760,
    title: "FINPULSE",
    backgroundColor: "#eef2f7",
    autoHideMenuBar: true,
    webPreferences: {
      contextIsolation: true,
      nodeIntegration: false,
      // 渲染进程放进 sandbox：即使页面被注入脚本，也拿不到 Node 能力。
      // preload 只用到 contextBridge / ipcRenderer，这两个在 sandbox 下可用。
      sandbox: true,
      webviewTag: false,
      preload: path.join(__dirname, "preload.cjs"),
    },
  });
  if (saved.maximized) win.maximize();
  console.log(`[finpulse] display=${display.id} bounds=${x},${y} ${width}x${height}`);
  win.setMenuBarVisibility(false);
  win.loadURL(renderUrl.toString()).catch(() => {});
  // 主框架导航守卫：同源放行；跨源一律不让它「替换掉应用界面」，
  // 白名单内的链接交给系统浏览器打开。没有这层时，一个被注入的 <a href> 就能
  // 把整个应用换成钓鱼页，而 preload 暴露的 finpulseDesktop 仍然可用。
  win.webContents.on("will-navigate", (event, targetUrl) => {
    let appOrigin = "";
    try {
      appOrigin = new URL(APP_URL).origin;
    } catch {
      appOrigin = "";
    }
    let origin = "";
    try {
      origin = new URL(targetUrl).origin;
    } catch {
      origin = "";
    }
    if (appOrigin && origin === appOrigin) return;
    event.preventDefault();
    if (isAllowedExternalUrl(targetUrl)) {
      shell.openExternal(targetUrl).catch(() => {});
    } else {
      console.warn(`[finpulse] 已拦截主框架导航: ${targetUrl}`);
    }
  });
  win.webContents.setWindowOpenHandler(({ url }) => {
    if (isAllowedExternalUrl(url)) {
      shell.openExternal(url);
    } else {
      console.warn(`[finpulse] 已拦截非白名单外链: ${url}`);
    }
    return { action: "deny" };
  });
  win.webContents.on("did-fail-load", () => {
    setTimeout(() => {
      if (win && !win.isDestroyed()) win.loadURL(renderUrl.toString()).catch(() => {});
    }, 1500);
  });
  win.on("resize", scheduleSaveWindowState);
  win.on("move", scheduleSaveWindowState);
  win.on("maximize", scheduleSaveWindowState);
  win.on("unmaximize", scheduleSaveWindowState);
  win.on("close", saveWindowState);
  win.on("closed", () => { win = null; });
}

async function bootstrap() {
  try {
    await ensureBackend();
  } catch (err) {
    console.error("[finpulse] backend startup failed", err);
  }
  createWindow();
}

const gotLock = app.requestSingleInstanceLock();
if (!gotLock) {
  app.quit();
} else {
  app.on("second-instance", () => {
    if (!win || win.isDestroyed()) return;
    if (win.isMinimized()) win.restore();
    win.show();
    win.focus();
  });
  app.whenReady().then(bootstrap);
  app.on("activate", () => {
    if (BrowserWindow.getAllWindows().length === 0) bootstrap();
  });
  app.on("window-all-closed", () => app.quit());
}
