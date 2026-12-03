#!/usr/bin/env bash
# FinPulse 备份校验 / 恢复演练辅助：检查指定备份能否被安全打开。
#
# 默认检查 $FINPULSE_BACKUP_DIR（缺省 ~/.local/share/finpulse/backups）
# 下最新的 kline-*.db，执行 PRAGMA integrity_check 并输出体积、表数、bars 根数。
# 任一步失败以非 0 退出，可直接用于恢复演练与人工验收。
#
# 用法：
#   scripts/verify_backup.sh [备份文件] [--backup-dir DIR] [--quiet]
#
# 环境变量：
#   FINPULSE_BACKUP_DIR   默认备份目录
#   SQLITE3 / PYTHON      显式指定 sqlite3 或 Python 可执行文件
#
# 本脚本只读备份文件，不接触生产库，也不安装/启动任何服务。
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd -- "$SCRIPT_DIR/.." && pwd)"

BACKUP_DIR="${FINPULSE_BACKUP_DIR:-$HOME/.local/share/finpulse/backups}"
TARGET=""
QUIET=0

log() {
    if [[ "$QUIET" != "1" ]]; then
        printf '%s\n' "$*"
    fi
}

die() {
    printf 'ERROR: %s\n' "$*" >&2
    exit 1
}

usage() {
    sed -n '2,/^set -euo pipefail$/p' "${BASH_SOURCE[0]}" | sed '$d' | sed 's/^# \{0,1\}//'
}

expand_path() {
    case "$1" in
        "~") printf '%s\n' "$HOME" ;;
        "~/"*) printf '%s\n' "$HOME/${1#\~/}" ;;
        *) printf '%s\n' "$1" ;;
    esac
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        --backup-dir)
            [[ $# -ge 2 ]] || die "--backup-dir 需要参数"
            BACKUP_DIR="$2"; shift 2 ;;
        --backup-dir=*) BACKUP_DIR="${1#*=}"; shift ;;
        --quiet|-q) QUIET=1; shift ;;
        -h|--help) usage; exit 0 ;;
        -*) die "未知参数: $1（--help 查看用法）" ;;
        *)
            [[ -z "$TARGET" ]] || die "只能指定一个备份文件"
            TARGET="$1"; shift ;;
    esac
done

BACKUP_DIR="$(expand_path "$BACKUP_DIR")"

if [[ -z "$TARGET" ]]; then
    [[ -d "$BACKUP_DIR" ]] || die "备份目录不存在: $BACKUP_DIR"
    for candidate in "$BACKUP_DIR"/kline-*.db; do
        [[ -e "$candidate" ]] || continue
        if [[ -z "$TARGET" || "$candidate" -nt "$TARGET" ]]; then
            TARGET="$candidate"
        fi
    done
    [[ -n "$TARGET" ]] || die "备份目录中没有 kline-*.db: $BACKUP_DIR"
else
    TARGET="$(expand_path "$TARGET")"
fi

[[ -f "$TARGET" ]] || die "备份文件不存在: $TARGET"
[[ -r "$TARGET" ]] || die "备份文件不可读: $TARGET"
[[ -s "$TARGET" ]] || die "备份文件为空: $TARGET"

# ---- SQLite 后端：优先 sqlite3 CLI，缺失时回退 Python ----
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

log "备份文件: $TARGET"
log "体积: $(du -h -- "$TARGET" | awk '{print $1}')"
log "修改时间: $(date -r "$TARGET" '+%Y-%m-%d %H:%M:%S %z')"

if ! integrity="$(sqlite_query "$TARGET" 'PRAGMA integrity_check;' 2>&1)"; then
    die "备份无法被 SQLite 打开（可能损坏）: $integrity"
fi
if [[ "$integrity" != "ok" ]]; then
    die "integrity_check 失败: ${integrity:-<空输出>}"
fi
log "integrity_check: ok"

table_count="$(sqlite_query "$TARGET" "SELECT COUNT(*) FROM sqlite_master WHERE type='table';")"
[[ -n "$table_count" ]] && (( table_count > 0 )) || die "备份中没有表（疑似空备份）"
log "表数量: $table_count"

if [[ "$(sqlite_query "$TARGET" "SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name='bars';")" == "1" ]]; then
    bars="$(sqlite_query "$TARGET" 'SELECT COUNT(*) FROM bars;')"
    log "bars 根数: $bars"
    (( bars > 0 )) || die "bars 表为空，备份不可用于恢复"
else
    log "bars 表: 不存在（非 K 线库备份？）"
fi

log "OK: 备份可用"
