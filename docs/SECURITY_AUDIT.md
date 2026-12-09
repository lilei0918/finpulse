# 安全审计（SECURITY_AUDIT）

> 只记录有证据的结论；未验证项单列，不得当成"已通过"。
> 真实凭据全程未打印、未上传；本文出现的都只是变量名或脱敏片段。
> 最后更新：2026-12-09（阶段五：SEC-01/02/03 均已修）

## 已确认并修复

| ID | 级别 | 面 | 问题 | 证据 | 修复 |
|---|---|---|---|---|---|
| SEC-02 | P2 | Electron 桌面壳 | 主框架导航没有任何拦截：渲染进程里一个被注入的 `<a href>`/`location.href` 就能把整个应用替换成外部页面，而 preload 暴露的 `finpulseDesktop` 仍然可用；`webPreferences` 也没开 `sandbox` | `web/electron/main.cjs` 只有 `setWindowOpenHandler`（管新窗口，不管主框架导航），`webPreferences` 无 `sandbox` | 加 `sandbox: true`、`webviewTag: false`；新增 `will-navigate` 守卫：同源放行，跨源一律 `preventDefault()`，白名单域名交给系统浏览器。门禁：`web/scripts/test-desktop-security.cjs` |
| SEC-03 | P2 | 资讯抓取 | `httpx.AsyncClient(verify=False)` 关掉了 TLS 校验。RSS 正文会被渲染到前端，中间人可注入任意内容 | `app/news/feeds.py:288` | 恢复默认校验（certifi）。实测 6 个源（bloomberg/cnbc/seekingalpha/benzinga/coindesk/cointelegraph）在系统 CA 与 certifi 下 TLS 握手均正常（coindesk 返回 429 是应用层限流，不是证书问题） |

## 已核查、未发现问题

| 项目 | 证据 |
|---|---|
| 渲染进程隔离 | `contextIsolation: true`、`nodeIntegration: false`；preload 只 `exposeInMainWorld` 一个 `openExternal`，不透传 `ipcRenderer` |
| 外链打开 | `isAllowedExternalUrl()` 只允许 http/https + 域名白名单（`ALLOW_ALL_EXTERNAL` 显式放开）；`ipcMain.handle("finpulse:open-external")` 先校验再 `shell.openExternal`；`setWindowOpenHandler` 一律 `deny` |
| 凭据不出后端 | `GET /api/trading/v1/credentials/status` 只返回 `{backend, available, env_fallback, detail}`；活体验证无 secret 字段 |
| 仓库明文密钥 | 全库扫描 `OKX_SECRET|OKX_API_KEY|BINANCE_SECRET|api_secret=`，命中的全是占位符/变量名/测试 mock，无真实值 |
| SQL 注入 | 交易库与 K 线库查询均参数化；唯二 f-string 是 `PRAGMA synchronous=`（值被白名单收敛）与 `SELECT COUNT(*) FROM {table}`（表名为硬编码常量） |
| 本地监听面 | systemd 单元 `--host 127.0.0.1`，不对公网暴露 |
| 交易 API 边界 | `_trading_guard(request)` 校验来源；交易 WS 支持 `TRADING_API_TOKEN`；WS Origin 默认宽松记录、`FINPULSE_STRICT_ORIGIN=1` 拒绝 |

## 已确认并修复（第二批：需要实机验证后落地）

### SEC-01（P2，已修）桌面启动脚本带 `--no-sandbox`

```json
"desktop": "electron --no-sandbox electron/main.cjs"   # 修改前
scripts/open-window.sh: FINPULSE_ELECTRON_NO_SANDBOX 默认 "1"（＝关沙箱）
```

`--no-sandbox` 关掉的是 **Chromium 进程级沙箱**；`webPreferences.sandbox: true`
只能限制渲染进程拿不到 Node，拿不到 OS 级隔离。

**实机确认（2026-12-09，本机 NixOS + Wayland）**

```text
chrome-sandbox        -rwxr-xr-x lilei users      ← 非 setuid root，SUID 沙箱不可用
max_user_namespaces   111477                      ← user namespace 可用
探针（BrowserWindow + sandbox:true，不传 --no-sandbox）
  X11 默认            PROBE_OK require=undefined process=undefined
  --ozone-platform=wayland  PROBE_OK require=undefined process=undefined
```

即 Electron 38 在本机自动走 namespace 沙箱，**不需要** `--no-sandbox`。

修复：`scripts/open-window.sh` 默认不再加 `--no-sandbox`（改为
`FINPULSE_ELECTRON_NO_SANDBOX=1` 才加）；`package.json` 的 `desktop`/`start`
同样去掉，另留 `start:nosandbox` 兜底。

回退方式：`FINPULSE_ELECTRON_NO_SANDBOX=1 scripts/open-window.sh`。

说明：真实应用的完整启动由正在运行的窗口持有单实例锁（`requestSingleInstanceLock`）
挡住，本次只能验证到「探针窗口在相同环境下正常创建、渲染进程无 Node 能力」。
**桌面端下次重启时若窗口起不来，按上面的环境变量回退即可**，属已知回退路径。

## 未验证（不得当成已通过）

1. Windows 11 实机：凭据存 DPAPI 的路径、打包产物的签名、安装包权限。
2. `pip-audit` / `npm audit` / `osv-scanner` 未执行（本机未安装；如需运行需要先装工具，属外部依赖变更，等你确认）。
3. Git 历史全量密钥扫描（gitleaks）未跑，只扫了当前工作区。
4. 资讯正文的 XSS 面：前端渲染是否做 HTML 转义，本轮未逐条核对渲染路径。
5. 便携盘被拔掉时的 SQLite 错误是否会把绝对路径/内部状态回给前端。
