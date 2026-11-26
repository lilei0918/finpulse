const { app, BrowserWindow, screen, shell } = require("electron");
const fs = require("fs");
const path = require("path");

const APP_URL = process.env.TBOARD_URL || "http://127.0.0.1:8765/";

if (process.env.WAYLAND_DISPLAY) {
  app.commandLine.appendSwitch("ozone-platform", "wayland");
}

let win = null;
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

function shutdown() {
  if (stopping) return;
  stopping = true;
  saveWindowState();
  try {
    if (win && !win.isDestroyed()) win.destroy();
  } catch { /* ignore */ }
  app.quit();
  setTimeout(() => app.exit(0), 1500);
}

process.on("SIGTERM", shutdown);
process.on("SIGINT", shutdown);
app.on("before-quit", () => { stopping = true; });

function createWindow() {
  const renderUrl = new URL(APP_URL);
  renderUrl.searchParams.set("v", Date.now().toString());
  const saved = loadWindowState();
  const displays = screen.getAllDisplays();
  const visible = Number.isFinite(saved.x) && Number.isFinite(saved.y)
    && displays.some((d) => {
      const a = d.workArea;
      return saved.x + 80 > a.x && saved.x < a.x + a.width - 80
        && saved.y + 40 > a.y && saved.y < a.y + a.height - 40;
    });
  win = new BrowserWindow({
    width: Number(saved.width) || 1680,
    height: Number(saved.height) || 1050,
    ...(visible ? { x: saved.x, y: saved.y } : {}),
    minWidth: 1200,
    minHeight: 760,
    title: "Tboard",
    backgroundColor: "#eef2f7",
    autoHideMenuBar: true,
    webPreferences: {
      contextIsolation: true,
      nodeIntegration: false,
    },
  });
  if (saved.maximized) win.maximize();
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

app.whenReady().then(createWindow);
app.on("activate", () => {
  if (BrowserWindow.getAllWindows().length === 0) createWindow();
});
app.on("window-all-closed", () => app.quit());
