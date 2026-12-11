#!/usr/bin/env bash
# FinPulse 每日备份：K 线库在线备份 + 用户配置只读复制。
#
# 设计要点：
#   * 用 SQLite 的 `.backup` 做在线备份（WAL 模式下安全，不复制半写状态）。
#   * 备份文件先写临时名，`PRAGMA integrity_check` 返回 ok 后再原子改名。
#   * K 线备份默认保留 7 天；配置备份目录同样保留 7 天。
#   * 生产数据目录旁的 kline.db.bak-* 超过 30 天只打印 dry-run 提示，
#     显式加 --purge-stale-bak 才真正删除。
#   * 任一步失败（库不存在、备份失败、完整性校验失败）以非 0 退出。
#
# 用法：
#   scripts/backup_kline.sh [选项]
#     --db PATH               默认 $FINPULSE_DB 或 ~/.local/share/finpulse/kline.db
#     --backup-dir DIR        默认 $FINPULSE_BACKUP_DIR 或 ~/.local/share/finpulse/backups
#     --config-dir DIR        默认 ~/.config/finpulse（旧 tboard 仅兼容回退）
#     --keep-days N           备份保留天数（默认 7）
#     --stale-bak-days N      kline.db.bak-* 清理阈值（默认 30）
#     --purge-stale-bak       真正删除过期 .bak（默认只 dry-run 提示）
#     --no-config             只备份 K 线库，不复制用户配置
#     -h, --help              显示本帮助
#
# 环境变量（命令行选项优先）：
#   FINPULSE_DB / FINPULSE_BACKUP_DIR / FINPULSE_CONFIG_DIR
#   FINPULSE_BACKUP_KEEP_DAYS / FINPULSE_STALE_BAK_DAYS
#   SQLITE3（sqlite3 可执行文件路径）/ PYTHON（无 sqlite3 时回退用 Python）
#
# 注意：本脚本不安装 systemd timer；示例见 desktop/finpulse-backup.{service,timer}
# 与 docs/OPS.md。默认 dry-run 意味着"只提示、不删除"，不会动生产库。
set -euo pipefail

umask 077

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd -- "$SCRIPT_DIR/.." && pwd)"

DB="${FINPULSE_DB:-$HOME/.local/share/finpulse/kline.db}"
BACKUP_DIR="${FINPULSE_BACKUP_DIR:-$HOME/.local/share/finpulse/backups}"
CONFIG_DIR="${FINPULSE_CONFIG_DIR:-}"
KEEP_DAYS="${FINPULSE_BACKUP_KEEP_DAYS:-7}"
STALE_BAK_DAYS="${FINPULSE_STALE_BAK_DAYS:-30}"
PURGE_STALE_BAK=0
BACKUP_CONFIG=1

TMP_FILE=""
CONFIG_BACKUP=""
CLEANUP_CONFIG=""

log() {
    printf '[%s] %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$*"
}

warn() {
    printf '[%s] WARN: %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$*" >&2
}

die() {
    printf '[%s] ERROR: %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$*" >&2
    exit 1
}

cleanup() {
    if [[ -n "$TMP_FILE" && -e "$TMP_FILE" ]]; then
        rm -f -- "$TMP_FILE" || true
    fi
    if [[ -n "$CLEANUP_CONFIG" && -d "$CLEANUP_CONFIG" ]]; then
        rm -rf -- "$CLEANUP_CONFIG" || true
    fi
}
trap cleanup EXIT

usage() {
    sed -n '2,/^set -euo pipefail$/p' "${BASH_SOURCE[0]}" | sed '$d' | sed 's/^# \{0,1\}//'
}

expand_path() {
    local p="$1"
    case "$p" in
        "~") printf '%s\n' "$HOME" ;;
        "~/"*) printf '%s\n' "$HOME/${p#\~/}" ;;
        *) printf '%s\n' "$p" ;;
    esac
}

is_uint() {
    [[ "$1" =~ ^[0-9]+$ ]]
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        --db)
            [[ $# -ge 2 ]] || die "--db 需要参数"
            DB="$2"; shift 2 ;;
        --db=*) DB="${1#*=}"; shift ;;
        --backup-dir)
            [[ $# -ge 2 ]] || die "--backup-dir 需要参数"
            BACKUP_DIR="$2"; shift 2 ;;
        --backup-dir=*) BACKUP_DIR="${1#*=}"; shift ;;
        --config-dir)
            [[ $# -ge 2 ]] || die "--config-dir 需要参数"
            CONFIG_DIR="$2"; shift 2 ;;
        --config-dir=*) CONFIG_DIR="${1#*=}"; shift ;;
        --keep-days)
            [[ $# -ge 2 ]] || die "--keep-days 需要参数"
            KEEP_DAYS="$2"; shift 2 ;;
        --keep-days=*) KEEP_DAYS="${1#*=}"; shift ;;
        --stale-bak-days)
            [[ $# -ge 2 ]] || die "--stale-bak-days 需要参数"
            STALE_BAK_DAYS="$2"; shift 2 ;;
        --stale-bak-days=*) STALE_BAK_DAYS="${1#*=}"; shift ;;
        --purge-stale-bak) PURGE_STALE_BAK=1; shift ;;
        --no-config) BACKUP_CONFIG=0; shift ;;
        -h|--help) usage; exit 0 ;;
        *) die "未知参数: $1（--help 查看用法）" ;;
    esac
done

DB="$(expand_path "$DB")"
BACKUP_DIR="$(expand_path "$BACKUP_DIR")"
if [[ -n "$CONFIG_DIR" ]]; then
    CONFIG_DIR="$(expand_path "$CONFIG_DIR")"
fi

is_uint "$KEEP_DAYS" && (( KEEP_DAYS > 0 )) || die "--keep-days 必须是正整数: $KEEP_DAYS"
is_uint "$STALE_BAK_DAYS" && (( STALE_BAK_DAYS > 0 )) || die "--stale-bak-days 必须是正整数: $STALE_BAK_DAYS"

if [[ -z "$CONFIG_DIR" ]]; then
    # 与 app/paths.py 的兼容策略一致：优先新目录 ~/.config/finpulse，
    # 旧 tboard 目录只在迁移前保留兼容回退。
    if [[ -d "$HOME/.config/finpulse" ]] && {
        [[ -f "$HOME/.config/finpulse/watchlist.json" ]] ||
        [[ -f "$HOME/.config/finpulse/alerts.json" ]] ||
        [[ -f "$HOME/.config/finpulse/paper_trading.json" ]]
    }; then
        CONFIG_DIR="$HOME/.config/finpulse"
    elif [[ -d "$HOME/.config/tboard" ]]; then
        CONFIG_DIR="$HOME/.config/tboard"
    elif [[ -d "$HOME/.config/finpulse" ]]; then
        CONFIG_DIR="$HOME/.config/finpulse"
    else
        CONFIG_DIR="$HOME/.config/finpulse"
    fi
fi

# ---- SQLite 后端：优先 sqlite3 CLI，缺失时回退 Python 内置 sqlite3 ----
# 两者都使用 SQLite 官方在线备份 API；在 timer 的精简环境里优先 CLI。
SQLITE_BACKEND=""
SQLITE3_BIN="${SQLITE3:-}"
PYTHON_BIN="${PYTHON:-}"

if [[ -n "$SQLITE3_BIN" ]]; then
    [[ -x "$SQLITE3_BIN" ]] || die "SQLITE3=$SQLITE3_BIN 不是可执行文件"
    SQLITE_BACKEND=cli
elif command -v sqlite3 >/dev/null 2>&1; then
    SQLITE3_BIN="$(command -v sqlite3)"
    SQLITE_BACKEND=cli
else
    for cand in \
        "$HOME/.nix-profile/bin/sqlite3" \
        "/run/current-system/sw/bin/sqlite3" \
        "/usr/local/bin/sqlite3" \
        "/usr/bin/sqlite3"; do
        if [[ -x "$cand" ]]; then
            SQLITE3_BIN="$cand"
            SQLITE_BACKEND=cli
            break
        fi
    done
fi

if [[ -z "$SQLITE_BACKEND" ]]; then
    if [[ -z "$PYTHON_BIN" ]]; then
        for cand in "$REPO_ROOT/.venv/bin/python" "$(command -v python3 2>/dev/null || true)" "$(command -v python 2>/dev/null || true)"; do
            if [[ -n "$cand" && -x "$cand" ]]; then
                PYTHON_BIN="$cand"
                break
            fi
        done
    fi
    [[ -n "$PYTHON_BIN" && -x "$PYTHON_BIN" ]] || \
        die "找不到 sqlite3 或可用的 Python；请安装 sqlite3，或用 SQLITE3=/path/to/sqlite3 指定"
    SQLITE_BACKEND=python
    warn "PATH 中没有 sqlite3，回退 ${PYTHON_BIN} 的 sqlite3 在线备份 API（与 .backup 等价）；建议为 timer 提供 sqlite3。"
fi

sqlite_query() {
    local db="$1" sql="$2"
    if [[ "$SQLITE_BACKEND" == "cli" ]]; then
        "$SQLITE3_BIN" -bail -noheader "$db" "$sql"
    else
        "$PYTHON_BIN" - "$db" "$sql" <<'PY'
import sqlite3
import sys

path, sql = sys.argv[1], sys.argv[2]
try:
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        for row in conn.execute(sql):
            print("|".join("" if value is None else str(value) for value in row))
    finally:
        conn.close()
except sqlite3.Error as exc:
    print(f"sqlite3 error: {exc}", file=sys.stderr)
    raise SystemExit(1)
PY
    fi
}

online_backup() {
    local src="$1" dst="$2"
    rm -f -- "$dst"
    if [[ "$SQLITE_BACKEND" == "cli" ]]; then
        "$SQLITE3_BIN" -bail "$src" ".backup '$dst'"
    else
        "$PYTHON_BIN" - "$src" "$dst" <<'PY'
import sqlite3
import sys

src_path, dst_path = sys.argv[1], sys.argv[2]
try:
    src = sqlite3.connect(f"file:{src_path}?mode=ro", uri=True)
    try:
        dst = sqlite3.connect(dst_path)
        try:
            with dst:
                src.backup(dst)
        finally:
            dst.close()
    finally:
        src.close()
except sqlite3.Error as exc:
    print(f"sqlite3 error: {exc}", file=sys.stderr)
    raise SystemExit(1)
PY
    fi
}

verify_integrity() {
    local file="$1" result
    if ! result="$(sqlite_query "$file" "PRAGMA integrity_check;" 2>&1)"; then
        die "备份无法被 SQLite 打开（可能损坏）: ${file} -> ${result:-<无输出>}"
    fi
    if [[ "$result" != "ok" ]]; then
        die "备份完整性校验失败: ${file} -> ${result:-<空输出>}"
    fi
    log "integrity_check=ok file=$file"
}

# ---- 前置检查 ----
log "备份开始 db=$DB backup_dir=$BACKUP_DIR config_dir=$CONFIG_DIR keep_days=$KEEP_DAYS backend=$SQLITE_BACKEND"
[[ -f "$DB" ]] || die "K 线库不存在: $DB"
[[ -r "$DB" ]] || die "K 线库不可读: $DB"
[[ -s "$DB" ]] || die "K 线库为空文件: $DB"

mkdir -p -- "$BACKUP_DIR"
chmod 700 -- "$BACKUP_DIR" 2>/dev/null || warn "无法把备份目录权限设为 700: $BACKUP_DIR"
[[ -w "$BACKUP_DIR" ]] || die "备份目录不可写: $BACKUP_DIR"

# 同一时间只允许一个备份进程，避免互相覆盖临时文件。
if command -v flock >/dev/null 2>&1; then
    exec 9>"$BACKUP_DIR/.backup.lock"
    if ! flock -n 9; then
        die "另一个备份进程正在运行（锁: $BACKUP_DIR/.backup.lock）"
    fi
fi

# 空间预检：在线备份期间源库仍在写，给 10 MiB 余量。
db_bytes="$(stat -c '%s' -- "$DB" 2>/dev/null || printf '0')"
need_kb=$(( db_bytes / 1024 + 10240 ))
avail_kb="$(df -Pk -- "$BACKUP_DIR" 2>/dev/null | awk 'NR==2 {print $4}' || true)"
if [[ -n "$avail_kb" ]] && (( avail_kb < need_kb )); then
    die "备份目录可用空间不足：需要约 ${need_kb}KB，实际 ${avail_kb}KB（$BACKUP_DIR）"
fi

STAMP="$(date +%Y%m%d-%H%M%S)"
DB_BACKUP="$BACKUP_DIR/kline-$STAMP.db"
CONFIG_BACKUP="$BACKUP_DIR/config-$STAMP"
TMP_FILE="$BACKUP_DIR/.kline-$STAMP.db.tmp"

# ---- K 线库在线备份 ----
started_at="$(date +%s)"
online_backup "$DB" "$TMP_FILE"
[[ -s "$TMP_FILE" ]] || die "sqlite .backup 未生成非空文件: $TMP_FILE"
verify_integrity "$TMP_FILE"

mv -f -- "$TMP_FILE" "$DB_BACKUP"
TMP_FILE=""
chmod 600 -- "$DB_BACKUP" 2>/dev/null || warn "无法把备份权限设为 600: $DB_BACKUP"
elapsed=$(( $(date +%s) - started_at ))
log "K 线备份完成 file=$DB_BACKUP size=$(du -h -- "$DB_BACKUP" | awk '{print $1}') elapsed=${elapsed}s"

# ---- 其他 SQLite 库：V2 权威库 / 衍生品库 ----
# 之前只备份 kline.db：market_data_v2.db（OI/资金费率/对账记录）和
# derivatives.db 一直没进备份，库坏了只能重建。
# trading.db 是**不可重建**的个人交易记录（订单/成交/风控事件），
# 迁到本地文件系统后必须一并备份 —— 丢了无法从交易所补回。
for extra_db in market_data_v2.db derivatives.db trading.db; do
    extra_src="$(dirname -- "$DB")/$extra_db"
    if [[ ! -f "$extra_src" ]]; then
        log "跳过 $extra_db（不存在）"
        continue
    fi
    extra_prefix="${extra_db%.db}"
    extra_tmp="$BACKUP_DIR/.$extra_prefix-$STAMP.db.tmp"
    extra_out="$BACKUP_DIR/$extra_prefix-$STAMP.db"
    if online_backup "$extra_src" "$extra_tmp" && [[ -s "$extra_tmp" ]] \
       && verify_integrity "$extra_tmp"; then
        mv -f -- "$extra_tmp" "$extra_out"
        chmod 600 -- "$extra_out" 2>/dev/null || true
        log "附加库备份完成 file=$extra_out size=$(du -h -- "$extra_out" | awk '{print $1}')"
    else
        warn "附加库备份失败，已跳过: $extra_db"
        rm -f -- "$extra_tmp"
    fi
done

# ---- 用户配置只读复制 ----
if [[ "$BACKUP_CONFIG" == "1" ]]; then
    if [[ ! -d "$CONFIG_DIR" ]]; then
        warn "配置目录不存在，跳过配置备份: $CONFIG_DIR"
    else
        mkdir -p -- "$CONFIG_BACKUP"
        CLEANUP_CONFIG="$CONFIG_BACKUP"
        chmod 700 -- "$CONFIG_BACKUP" 2>/dev/null || true
        copied=0
        for name in alerts.json watchlist.json paper_trading.json; do
            src="$CONFIG_DIR/$name"
            if [[ -f "$src" ]]; then
                cp -p -- "$src" "$CONFIG_BACKUP/$name"
                chmod 600 -- "$CONFIG_BACKUP/$name" 2>/dev/null || true
                copied=$((copied + 1))
            fi
        done
        if (( copied == 0 )); then
            rmdir -- "$CONFIG_BACKUP" 2>/dev/null || true
            CLEANUP_CONFIG=""
            warn "配置目录中没有 alerts/watchlist/paper 文件，跳过配置备份: $CONFIG_DIR"
        else
            CLEANUP_CONFIG=""
            log "配置备份完成 dir=$CONFIG_BACKUP files=$copied"
        fi
    fi
else
    log "配置备份已跳过 (--no-config)"
fi

# ---- 保留 7 天（数据库备份 + 配置备份目录） ----
pruned=0
while IFS= read -r -d '' old; do
    log "retention: 删除过期备份 $old"
    rm -f -- "$old"
    pruned=$((pruned + 1))
done < <(find "$BACKUP_DIR" -maxdepth 1 -mindepth 1 -type f \
    \( -name 'kline-*.db' -o -name 'market_data_v2-*.db' \
       -o -name 'derivatives-*.db' -o -name 'trading-*.db' \) \
    -mtime +"$KEEP_DAYS" -print0 2>/dev/null || true)

while IFS= read -r -d '' old; do
    [[ "$old" == "$BACKUP_DIR"/config-* ]] || continue
    log "retention: 删除过期配置备份 $old"
    rm -rf -- "$old"
    pruned=$((pruned + 1))
done < <(find "$BACKUP_DIR" -maxdepth 1 -mindepth 1 -type d -name 'config-*' -mtime +"$KEEP_DAYS" -print0 2>/dev/null || true)
log "retention: 清理 ${pruned} 项（保留 ${KEEP_DAYS} 天）"

# ---- kline.db.bak-*：默认 dry-run，不自动删除 ----
db_dir="$(dirname -- "$DB")"
db_name="$(basename -- "$DB")"
stale_pattern="${db_name}.bak-*"
stale_found=0
if [[ -d "$db_dir" ]]; then
    while IFS= read -r -d '' old; do
        stale_found=$((stale_found + 1))
        size="$(du -h -- "$old" 2>/dev/null | awk '{print $1}' || true)"
        if [[ "$PURGE_STALE_BAK" == "1" ]]; then
            rm -f -- "$old"
            log "stale-bak: 已删除 $old size=${size:-?}"
        else
            log "stale-bak: DRY-RUN 将删除 $old size=${size:-?}；如需执行请加 --purge-stale-bak"
        fi
    done < <(find "$db_dir" -maxdepth 1 -mindepth 1 -type f -name "$stale_pattern" -mtime +"$STALE_BAK_DAYS" -print0 2>/dev/null || true)
fi
if (( stale_found == 0 )); then
    log "stale-bak: 无超过 ${STALE_BAK_DAYS} 天的 ${stale_pattern}"
fi

log "备份结束 status=ok"
