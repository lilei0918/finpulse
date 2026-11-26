const { app, BrowserWindow, shell } = require("electron");

const APP_URL = process.env.TBOARD_URL || "http://127.0.0.1:8765/";

if (process.env.WAYLAND_DISPLAY) {
  app.commandLine.appendSwitch("ozone-platform", "wayland");
}

let win = null;
let stopping = false;

function shutdown() {
  if (stopping) return;
  stopping = true;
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
  win = new BrowserWindow({
    width: 1680,
    height: 1050,
    minWidth: 1200,
    minHeight: 760,
    title: "Tboard",
    backgroundColor: "#090d13",
    autoHideMenuBar: true,
    webPreferences: {
      contextIsolation: true,
      nodeIntegration: false,
      backgroundThrottling: false,
    },
  });
  win.setMenuBarVisibility(false);
  win.loadURL(APP_URL).catch(() => {});
  win.webContents.setWindowOpenHandler(({ url }) => {
    if (/^https?:/i.test(url)) shell.openExternal(url);
    return { action: "deny" };
  });
  win.webContents.on("did-fail-load", () => {
    setTimeout(() => {
      if (win && !win.isDestroyed()) win.loadURL(APP_URL).catch(() => {});
    }, 1500);
  });
  win.on("closed", () => { win = null; });
}

app.whenReady().then(createWindow);
app.on("activate", () => {
  if (BrowserWindow.getAllWindows().length === 0) createWindow();
});
app.on("window-all-closed", () => app.quit());
