/**
 * 独立日历窗口（桌面右侧 1/4）。
 *
 * 复用主前端的产物：加载 `http://127.0.0.1:<port>/#calendar`，
 * 前端按 hash 只渲染 CalendarPanel，不建立行情 WebSocket。
 *
 * 与主窗的关键差别：
 *  - 独立 userData：窗口状态、缩放、缓存互不影响；
 *  - `--class=FINPULSE_CALENDAR`：让 niri 能把「3/4 终端 + 1/4 日历」写成窗口规则；
 *  - 单实例：重复启动只聚焦已有窗口，不再多开一个。
 */
const { app, BrowserWindow, Menu, screen, shell } = require("electron");
const path = require("node:path");

const URL_BASE = process.env.FINPULSE_URL || "http://127.0.0.1:8765/";
const CALENDAR_URL = new URL("#calendar", URL_BASE).toString();
/**
 * 窗口标题必须是固定值：niri 的窗口规则和起窗脚本都靠标题区分主窗与日历窗
 * （Electron 在 Wayland 下不接受 --class，两个窗口的 app-id 都是 "Electron"）。
 */
const WINDOW_TITLE = process.env.FINPULSE_CALENDAR_TITLE || "FINPULSE · 日历";

app.setName("FINPULSE Calendar");

// 单实例：日历窗口只应存在一个。
if (!app.requestSingleInstanceLock()) {
  app.quit();
  process.exit(0);
}

/** 独立 userData，避免和主窗共用 Preferences/缓存。 */
function resolveUserDataDir() {
  const override = process.env.FINPULSE_CALENDAR_DATA_DIR;
  if (override) return path.resolve(override);
  const base = process.env.XDG_CONFIG_HOME || path.join(app.getPath("home"), ".config");
  return path.join(base, "finpulse-calendar");
}

// userData 必须在 ready 之前定下来：Chromium 的缓存/GPU 目录在启动时就建立，
// ready 之后再改只会改一半，且可能和主窗抢同一个 profile。
app.setPath("userData", resolveUserDataDir());

let win = null;

function createWindow() {
  const { width, height } = screen.getPrimaryDisplay().workAreaSize;
  win = new BrowserWindow({
    // niri 会按窗口规则重排宽度，这里的尺寸只决定浮动状态下的观感。
    width: Math.round(width / 4),
    height,
    minWidth: 260,
    title: WINDOW_TITLE,
    backgroundColor: "#131722",
    autoHideMenuBar: true,
    webPreferences: {
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
      spellcheck: false,
    },
  });
  win.setMenuBarVisibility(false);
  // 页面 <title> 会覆盖窗口标题：只拦掉，不在事件里再 setTitle（会自激）。
  win.on("page-title-updated", (event) => event.preventDefault());
  win.setTitle(WINDOW_TITLE);
  win.loadURL(CALENDAR_URL);

  // 外部链接交给系统浏览器，窗口本身不允许被导航走。
  win.webContents.setWindowOpenHandler(({ url }) => {
    void shell.openExternal(url);
    return { action: "deny" };
  });
  win.webContents.on("will-navigate", (event, url) => {
    if (!url.startsWith(URL_BASE)) {
      event.preventDefault();
      void shell.openExternal(url);
    }
  });

  win.on("closed", () => {
    win = null;
  });
}

app.whenReady().then(() => {
  Menu.setApplicationMenu(null);
  createWindow();
});

app.on("second-instance", () => {
  if (!win) return;
  if (win.isMinimized()) win.restore();
  win.focus();
});

app.on("window-all-closed", () => {
  app.quit();
});
