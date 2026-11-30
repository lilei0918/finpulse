const { app, BrowserWindow, screen, shell } = require("electron");
const { spawn, spawnSync } = require("child_process");
const fs = require("fs");
const path = require("path");
const http = require("http");

const PORT = Number(process.env.TBOARD_PORT || 8765);
const APP_URL = process.env.TBOARD_URL || `http://127.0.0.1:${PORT}/`;

// 打包版使用 %APPDATA%/Tboard；开发版保持原来的 Electron 默认 userData。
if (app.isPackaged) app.setName("FinPulse");

if (process.env.WAYLAND_DISPLAY) {
  app.commandLine.appendSwitch("ozone-platform", "wayland");
}

let win = null;
let backend = null;
let backendOwned = false;
let stopping = false;
let saveTimer = null;

function stateFile() {
  return path.join(app.getPath("userData"), "tboard-window.json");
}

function loadWindowState() {
  try {
    return JSON.parse(fs.readFileSync(stateFile(), "utf8"));
  } catch {
    return {};
  }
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
  const name = process.platform === "win32" ? "tboard-backend.exe" : "tboard-backend";
  return path.join(process.resourcesPath, "backend", name);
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
    console.error(`[tboard] backend not found: ${exe}`);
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
      TBOARD_HOST: "127.0.0.1",
      TBOARD_PORT: String(PORT),
      TBOARD_DATA_DIR: dataDir,
    },
  });
  backendOwned = true;
  backend.stdout?.pipe(logStream, { end: false });
  backend.stderr?.pipe(logStream, { end: false });
  console.log(`[tboard] backend started pid=${backend.pid} exe=${exe}`);
  backend.on("exit", (code, signal) => {
    console.log(`[tboard] backend exited code=${code} signal=${signal}`);
    backend = null;
    backendOwned = false;
    try { logStream.end(); } catch { /* ignore */ }
  });
  backend.on("error", (err) => {
    console.error("[tboard] backend spawn failed", err);
    backend = null;
    backendOwned = false;
    try { logStream.end(); } catch { /* ignore */ }
  });
}

async function ensureBackend() {
  if (process.env.TBOARD_URL) return true;
  if (await pingHealth()) return true;
  if (!app.isPackaged) {
    console.warn("[tboard] dev backend is not running; start uvicorn manually");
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
  const mode = process.env.TBOARD_DISPLAY || "external";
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
    title: "FinPulse",
    backgroundColor: "#eef2f7",
    autoHideMenuBar: true,
    webPreferences: {
      contextIsolation: true,
      nodeIntegration: false,
    },
  });
  if (saved.maximized) win.maximize();
  console.log(`[tboard] display=${display.id} bounds=${x},${y} ${width}x${height}`);
  win.setMenuBarVisibility(false);
  win.loadURL(renderUrl.toString()).catch(() => {});
  win.webContents.setWindowOpenHandler(({ url }) => {
    if (/^https?:/i.test(url)) shell.openExternal(url);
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
    console.error("[tboard] backend startup failed", err);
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
