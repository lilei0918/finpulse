# FinPulse 运维手册（OPS）

适用版本：2026-12-03 工作区（W3 运维/CI 加固）。  
本文只描述**可复制执行的步骤**；仓库不自动安装 systemd unit / timer，也不自动删除生产数据。

---

## 0. 路径与环境变量

| 内容 | 默认路径 / 变量 | 说明 |
|---|---|---|
| K 线库 / 衍生品库 | `~/.local/share/finpulse/kline.db`、`derivatives.db` | SQLite WAL；`cache_dir()`，可用 `FINPULSE_CACHE_DIR` 覆盖；**不放 DATATB** |
| 备份目录 | `~/.local/share/finpulse/backups` | 可用 `FINPULSE_BACKUP_DIR` 覆盖 |
| 用户配置 | `~/.config/finpulse`；设置 `FINPULSE_PORTABLE_DIR` 时改用共享根 | 共享时默认 `/run/media/lilei/DATATB/FinPulse`，含 `watchlist.json`、`ui-groups.json`、密钥等；旧 tboard 仅兼容读取 |
| 后端服务 | `finpulse-backend.service` | 用户 systemd，`127.0.0.1:8765` |
| 日志 | `journalctl --user -u finpulse-backend.service` | `run.sh` 启动时另写 `logs/server.log` |

数据库文件属于 `cache_dir()`（Linux 为 `~/.local/share/finpulse/`），**不是** `~/.config/finpulse/`。恢复时不要放错目录。

---

## 1. 每日备份

脚本：`scripts/backup_kline.sh`（在线备份，不复制半写状态）。

```bash
cd ~/Documents/finpulse

# 1) 先跑一次手工备份并看输出
bash scripts/backup_kline.sh

# 2) 校验最新备份（integrity_check + bars 根数）
bash scripts/verify_backup.sh

# 3) 查看产物
ls -lh ~/.local/share/finpulse/backups/
```

脚本行为：

- 用 SQLite `.backup` 把 `kline.db` 备份为 `kline-YYYYmmdd-HHMMSS.db`，先写临时文件，`PRAGMA integrity_check` 返回 `ok` 后再改名。
- 同时只读复制 `alerts.json` / `watchlist.json` / `paper_trading.json` 到 `config-YYYYmmdd-HHMMSS/`。
- 数据库备份与配置备份默认**保留 7 天**（`--keep-days N` / `FINPULSE_BACKUP_KEEP_DAYS`）。
- 认证/密钥文件（`1ms_key`、`telegram_bot_token` 等）**不在备份范围**；需要时请用密码管理器单独保存。
- 失败（库不存在、备份失败、完整性校验失败、目录不可写）一律非 0 退出。

可选参数：

```bash
bash scripts/backup_kline.sh --backup-dir /mnt/backup/finpulse --keep-days 14
bash scripts/backup_kline.sh --no-config          # 只备份 K 线库
FINPULSE_DB=/path/to/kline.db bash scripts/backup_kline.sh
```

### 1.1 定时执行（示例，需手动安装）

仓库提供 `desktop/finpulse-backup.service` 与 `desktop/finpulse-backup.timer`，默认每天 03:30（带随机延迟）执行；**不自动安装**。

```bash
mkdir -p ~/.config/systemd/user
cp desktop/finpulse-backup.service desktop/finpulse-backup.timer ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now finpulse-backup.timer

systemctl --user list-timers finpulse-backup.timer
journalctl --user -u finpulse-backup.service -n 50 --no-pager
```

若 service 的 `PATH` 中没有 `sqlite3`，脚本会回退到仓库 `.venv/bin/python` 的 SQLite 在线备份 API；也可以显式：

```bash
# 写入 ~/.config/systemd/user/finpulse-backup.service.d/override.conf
[Service]
Environment=SQLITE3=/run/current-system/sw/bin/sqlite3
```

然后再 `systemctl --user daemon-reload && systemctl --user restart finpulse-backup.timer`。

> 若用 `--backup-dir` / `FINPULSE_BACKUP_DIR` 改到其他目录，请同步修改 `desktop/finpulse-backup.service` 的 `ReadWritePaths`；否则 `ProtectSystem=strict` 下该目录不可写。

### 1.2 清理历史 `.bak-*`（默认 dry-run）

`kline.db.bak-*` 可能是手工修复/重建留下的整库副本，体积很大。脚本默认**只打印**超过 30 天的候选文件，不删除：

```bash
bash scripts/backup_kline.sh                  # 输出 DRY-RUN 提示
bash scripts/backup_kline.sh --purge-stale-bak  # 确认后才真正删除 >30 天文件
```

生产库不会被修改；删除目标仅限数据库目录下匹配 `kline.db.bak-*` 且超过阈值的普通文件（包括手工 rebuild 留下的整库副本）。默认 dry-run 会先打印完整路径和大小。

---

## 2. 恢复演练（不写生产库）

建议每月至少演练一次，目标：证明备份可打开、K 线数据可查询。

```bash
cd ~/Documents/finpulse

# 1) 选出并校验一个备份
bash scripts/verify_backup.sh
BACKUP=$(ls -1t ~/.local/share/finpulse/backups/kline-*.db | head -n1)

# 2) 在临时目录启动一个隔离后端（不碰生产库）
TMP=$(mktemp -d /tmp/finpulse-restore-XXXXXX)
mkdir -p "$TMP/cache" "$TMP/data" "$TMP/news"
cp "$BACKUP" "$TMP/cache/kline.db"

FINPULSE_CACHE_DIR="$TMP/cache" \
FINPULSE_DATA_DIR="$TMP/data" \
FINPULSE_NEWS_DIR="$TMP/news" \
.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8876
```

另开终端验证：

```bash
curl -fsS http://127.0.0.1:8876/healthz
curl -fsS http://127.0.0.1:8876/api/kline-storage | jq '.storage | {path, bars_total, db_bytes}'
curl -fsS 'http://127.0.0.1:8876/api/kline-health?symbol=BTCUSDT&interval=15m&market=futures' \
  | jq '{quality, source, coverage_start, count: .items[0].count}'
```

确认 `bars_total > 0` 后停止临时后端并删除 `$TMP`。全程只读生产库；`FINPULSE_NEWS_DIR` 用于避免临时实例写入真实资讯目录。

### 2.1 真正恢复（仅生产库损坏时）

1. `systemctl --user stop finpulse-backend.service`
2. 保留现场：把当前 `kline.db`、`kline.db-wal`、`kline.db-shm` 改名为 `kline.db.bak-restore-$(date +%Y%m%d-%H%M%S)`。
3. 把备份复制为 `~/.local/share/finpulse/kline.db`，`chmod 600`；**不要**把旧 `-wal` / `-shm` 留给新库。
4. `systemctl --user start finpulse-backend.service`，按 §3 健康检查，确认 `/api/kline-storage` 的 `bars_total > 0`。
5. 若恢复失败，停服务，把第 2 步的 `kline.db.bak-restore-*` 改回原名后重启，再排查备份本身。

---

## 3. 健康检查命令

```bash
# 进程 / 服务
systemctl --user is-active finpulse-backend.service
systemctl --user status finpulse-backend.service --no-pager
systemctl --user show finpulse-backend.service -p MainPID -p LimitNOFILE -p NoNewPrivileges

# 存活与数据源（status=ok 表示当前应工作的源都连接）
curl -fsS http://127.0.0.1:8765/healthz | jq .
curl -fsS http://127.0.0.1:8765/api/health \
  | jq '{status, uptime_ms, websocket_clients, sources: [.source_list[] | {name, connected, detail}]}'

# Prometheus 文本指标（进程/行情/WS/K 线缓存/修复队列）
curl -fsS http://127.0.0.1:8765/metrics | head -30

# 单条 K 线健康（quality=ok / partial；有缺口时看 missing_count）
curl -fsS 'http://127.0.0.1:8765/api/kline-health?symbol=BTCUSDT&interval=15m&market=futures' \
  | jq '{quality, source, coverage_start, items: [.items[] | {count, missing_count, complete, completeness}]}'

# 本地库体积 / WAL / 磁盘剩余 / 保留策略预览
curl -fsS http://127.0.0.1:8765/api/kline-storage | jq '.storage, .retention_plan.would_delete'

# 最近日志
journalctl --user -u finpulse-backend.service -n 100 --no-pager
journalctl --user -u finpulse-backend.service --since today --no-pager | grep -i 'error\|traceback' || true
```

判定建议：`/healthz` 非 200 或 `status=degraded` 先看 `source_list`；`/api/kline-health` 的 `partial` 先看 `missing_count` 与 `pending_tasks`；`/api/kline-storage` 的 `disk_free_bytes` 低于备份空间需求时先清理。

---

## 4. 日志与轮转

### 4.1 结构化日志开关

`run_backend.py` 支持：

| 变量 | 作用 |
|---|---|
| `LOG_LEVEL` | 标准库根 logger 级别（`debug`/`info`/`warning`/`error`；默认 `info`）。优先读 `FINPULSE_LOG_LEVEL`，兼容 `TBOARD_LOG_LEVEL`，也接受裸 `LOG_LEVEL` |
| `FINPULSE_LOG_JSON=1` | 根 logger 输出单行 JSON：`ts`、`level`、`logger`、`msg`（有异常时附 `exc`） |

示例：

```bash
LOG_LEVEL=debug FINPULSE_LOG_JSON=1 .venv/bin/python run_backend.py
```

systemd 下用 drop-in：

```ini
# ~/.config/systemd/user/finpulse-backend.service.d/logging.conf
[Service]
Environment=FINPULSE_LOG_JSON=1
Environment=LOG_LEVEL=info
```

说明：uvicorn 自身的 access/error 日志仍由 uvicorn 的 LOGGING_CONFIG 输出，格式不变（本项不改 uvicorn 启动参数）；JSON 覆盖应用与第三方库经根 logger 输出的日志。

### 4.2 journald 配额（建议 SystemMaxUse=1G）

```bash
journalctl --disk-usage
sudo journalctl --vacuum-size=1G     # 立即回收
```

持久化配置（system 级；NixOS 可写 `services.journald.extraConfig`）：

```ini
# /etc/systemd/journald.conf.d/10-finpulse.conf
[Journal]
SystemMaxUse=1G
SystemMaxFileSize=100M
MaxRetentionSec=30day
```

```bash
sudo systemctl restart systemd-journald
```

`run.sh` 的 `logs/server.log` 不受 journald 管理；若使用该启动方式，建议加 logrotate：

```text
# /etc/logrotate.d/finpulse
/home/lilei/Documents/finpulse/logs/*.log {
    weekly
    rotate 4
    compress
    missingok
    notifempty
    copytruncate
}
```

不要删除或轮转 `kline.db` / `derivatives.db` / 配置 JSON；它们不是日志。

---

## 5. systemd 加固建议

当前 unit 模板较宽松（默认 `ProtectSystem=no`、`NoNewPrivileges=no`、`LimitNOFILE` 1024）。建议用 drop-in 逐项收紧并实测：

```ini
# ~/.config/systemd/user/finpulse-backend.service.d/hardening.conf
[Service]
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=strict
ProtectHome=read-only
# 只开放实际要写的目录；不存在的路径用 "-" 前缀忽略，避免 unit 启动失败。
ReadWritePaths=%h/.local/share/finpulse
ReadWritePaths=-%h/.config/finpulse
LimitNOFILE=65535
UMask=0077
```

应用与回滚：

```bash
systemctl --user daemon-reload
systemctl --user restart finpulse-backend.service
systemctl --user show finpulse-backend.service -p NoNewPrivileges -p LimitNOFILE -p ProtectSystem
curl -fsS http://127.0.0.1:8765/healthz
```

注意：

- 使用自定义 `FINPULSE_DATA_DIR` / `FINPULSE_CACHE_DIR` / `FINPULSE_NEWS_DIR` 时，把对应可写目录加入 `ReadWritePaths`，否则后端可能启动或写库失败。
- 不要设置 `ProtectHome=true`（后端需要读 `~/.config` 与仓库）。
- `LimitNOFILE=65535` 需要 user manager 的 hard limit 允许；`systemctl --user show -p LimitNOFILE` 验证。
- 加固后必须实际重启验证；失败时 `rm ~/.config/systemd/user/finpulse-backend.service.d/hardening.conf && systemctl --user daemon-reload` 即可回滚。
- 若 systemd 版本支持，可用 `systemd-analyze security --user finpulse-backend.service` 查看评分变化。

---

## 6. 升级与回滚（5 步）

> 原则：先备份、可验证、可回退；不使用 `git reset --hard` / force push；数据目录升级前必须备份。

1. **前置检查 + 备份**：记录当前提交 `git rev-parse --short HEAD`，跑 `bash scripts/backup_kline.sh` 和 `bash scripts/verify_backup.sh`，确认 `/healthz` 为 ok。
2. **取新代码**：`git fetch --tags`，`git checkout <tag 或 commit>`；`uv sync --frozen`（依赖锁定，不手改 lock）。
3. **重建前端**：`cd web && pnpm install --frozen-lockfile && pnpm build`；若版本说明涉及数据库迁移，先停后端并保留 `kline.db` 整库备份。
4. **重启并验收**：`systemctl --user restart finpulse-backend.service`，按 §3 检查 `/healthz`、`/api/health`、`/api/kline-health`、`/api/kline-storage`；必要时重启 `finpulse-window.service`。
5. **记录/回滚**：记录本次部署 commit 与备份文件。回滚：`git checkout <上一个 commit>` → 重建 web → 重启服务 → 健康检查；仅当数据不兼容时才按 §2.1 用备份恢复数据库，不要用代码回滚覆盖用户配置。

当前仓库**没有** tag / CHANGELOG，升级前请人工记录 commit（见 §7）。

---

## 7. 版本可见性问题（未修复）

当前状态：

- `pyproject.toml` 版本为 `0.1.0`，`web/package.json` 与 Electron 安装包版本为 `2.0.0`，两者不一致。
- `/healthz` 与 `/api/health` **不返回** version / commit / build sha；无法从运行中的服务判断它对应哪次提交。
- 无 git tag、无 CHANGELOG；`web/dist` 由 `.gitignore` 忽略，重启后页面可能已换而进程仍旧。
- PyInstaller 打包版没有 `.git`，只能靠安装包版本与 exe 时间判断。

在修复前，用以下方式人工建立"运行版本"记录：

```bash
cd ~/Documents/finpulse
git rev-parse HEAD && git status --short
systemctl --user show finpulse-backend.service -p MainPID --value
ps -o lstart= -p "$(systemctl --user show finpulse-backend.service -p MainPID --value)"
stat -c '%y %n' run_backend.py web/dist/index.html
```

建议的后续改动（**本 W3 未实施**，避免越界改 `app/*`）：统一 `pyproject`/`package.json` 版本；在 `/healthz` 增加 `version` 与 `build_sha` 字段；CI 构建产物写入 commit；打 tag 并维护 CHANGELOG。

---

## 8. 相关文件

| 文件 | 作用 |
|---|---|
| `scripts/backup_kline.sh` | 每日在线备份（默认 dry-run 清理旧 `.bak-*`） |
| `scripts/verify_backup.sh` | 备份完整性 / 恢复演练校验 |
| `desktop/finpulse-backup.service` | 备份 oneshot 示例（未安装） |
| `desktop/finpulse-backup.timer` | 每日触发示例（未安装） |
| `.github/workflows/test.yml` | CI：pytest + tsc + vite build + 静态测试 |
| `run_backend.py` | `LOG_LEVEL` / `FINPULSE_LOG_JSON` 日志开关 |


## 7. 自选/分组跨系统共享（DATATB）

共享根目录：`/run/media/lilei/DATATB/FinPulse`

- 根目录必须有 `portable.json` 和 `watchlist.json`，才会被识别为共享数据根。
- Linux 后端使用用户 systemd drop-in：
  `desktop/finpulse-shared-data.conf` → `~/.config/systemd/user/finpulse-backend.service.d/shared-data.conf`
  ```ini
  [Service]
  Environment=FINPULSE_PORTABLE_DIR=/run/media/lilei/DATATB/FinPulse
  ```
- Windows Electron 打包版会自动扫描 `D:`–`Z:` 下的 `FinPulse` 目录；找到后把
  userData 与后端 `FINPULSE_DATA_DIR` 都指向该目录，无需手填盘符。
- `watchlist.json` 包含三个 tab 的个股/合约；`ui-groups.json` 保存收藏/自定义分组，
  前端通过 `/api/ui/groups` 读写，NixOS 浏览器与 Windows Electron 看到同一组收藏。
- K 线库和衍生品库仍在本地 `cache_dir()`，不放在可移动盘，避免 SQLite WAL 在 NTFS 上锁/损坏；
  关机时后端不持有 DATATB 上的 SQLite，避免 umount busy。
- Linux 的 Kokoro 模型通过 `FINPULSE_KOKORO_DIR` 留在本地；Windows 仍可使用共享目录里的模型。
- 数据盘未挂载时自动回退 `~/.config/finpulse`；不要把两边的修改当成自动合并。
