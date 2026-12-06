#!/usr/bin/env bash
# 独立日历窗口：右侧 1/4，和主窗（3/4）并排。
#
# 为什么不用 window-rule：niri 的规则在 Home Manager 里，改一次要 rebuild；
# 这里起窗后用 niri IPC 直接把这列钉成 25%，立即生效。
# 两处都写 25%，规则落地后这里只是重复设同一个值。
#
# 为什么按标题找窗口：Electron 在 Wayland 下不接受 --class，app-id 恒为 "Electron"，
# 主窗和日历窗的 app-id 完全一样，只能靠标题区分（标题由 calendar.cjs 固定）。
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
URL="http://127.0.0.1:${FINPULSE_PORT:-${TBOARD_PORT:-8765}}/"
WIDTH="${FINPULSE_CALENDAR_WIDTH:-25%}"
MAIN_TITLE="${FINPULSE_MAIN_TITLE:-FINPULSE · 跨市场终端}"
CAL_TITLE="${FINPULSE_CALENDAR_TITLE:-FINPULSE · 日历}"

# 0. 已经开着就什么都不做（systemd start 幂等，避免多开一个窗口）
if niri msg --json windows 2>/dev/null | grep -qF "\"title\":\"${CAL_TITLE}\""; then
  echo "日历窗口已在运行"
  exit 0
fi

# 1. 后端必须就绪：日历数据来自它的 /api/calendar/*
for _ in $(seq 1 120); do
  if curl -fsS "${URL}healthz" >/dev/null 2>&1; then break; fi
  sleep 1
done
if ! curl -fsS "${URL}healthz" >/dev/null 2>&1; then
  echo "✗ 后端未就绪: ${URL}healthz" >&2
  exit 1
fi

ELECTRON="$ROOT/web/node_modules/electron/dist/electron"
if [[ ! -x "$ELECTRON" ]]; then
  echo "✗ Electron 未安装：cd $ROOT/web && pnpm install" >&2
  exit 1
fi

# 2. 等主窗出现，保证 3/4 在左、1/4 在右（主窗没起来也不阻塞，超时继续）
for _ in $(seq 1 30); do
  if niri msg --json windows 2>/dev/null | grep -qF "\"title\":\"${MAIN_TITLE}\""; then break; fi
  sleep 1
done

# 3. 起窗
# Electron 若被 ELECTRON_RUN_AS_NODE 置成 Node 模式，下面的开关会被当成 node 参数报错。
unset ELECTRON_RUN_AS_NODE

cd "$ROOT/web"
export FINPULSE_URL="$URL"
export FINPULSE_CALENDAR_TITLE="$CAL_TITLE"
ARGS=()
if [[ "${FINPULSE_ELECTRON_NO_SANDBOX:-1}" != "0" ]]; then
  ARGS+=(--no-sandbox)
fi
if [[ -n "${WAYLAND_DISPLAY:-}" ]]; then
  ARGS+=(--ozone-platform=wayland)
fi

"$ELECTRON" "${ARGS[@]}" electron/calendar.cjs &
WINDOW_PID=$!

# 4. 钉宽度：把日历这一列设成 25%，并挪到主窗所在工作区的最右
split_windows() { niri msg --json windows 2>/dev/null | sed 's/},{/}\n{/g'; }

pin_column() {
  local line wid main_ws main_output main_idx
  line="$(split_windows | grep -F "\"title\":\"${CAL_TITLE}\"" | head -n 1)" || true
  [[ -z "$line" ]] && return 1
  wid="$(printf '%s' "$line" | sed -n 's/.*"id":\([0-9]\+\).*/\1/p')"
  [[ -z "$wid" ]] && return 1
  niri msg action focus-window --id "$wid" >/dev/null 2>&1 || return 1

  # 主窗可能在别的工作区/显示器（手动启动时常见）：跟过去，否则并排无从谈起。
  main_ws="$(split_windows | grep -F "\"title\":\"${MAIN_TITLE}\"" \
    | sed -n 's/.*"workspace_id":\([0-9]\+\).*/\1/p' | head -n 1)" || true
  if [[ -n "$main_ws" ]]; then
    main_output="$(niri msg --json workspaces 2>/dev/null | sed 's/},{/}\n{/g' \
      | grep -F "\"id\":${main_ws}," | sed -n 's/.*"output\":\"\([^\"]*\)\".*/\1/p' | head -n 1)" || true
    main_idx="$(niri msg --json workspaces 2>/dev/null | sed 's/},{/}\n{/g' \
      | grep -F "\"id\":${main_ws}," | sed -n 's/.*"idx\":\([0-9]\+\).*/\1/p' | head -n 1)" || true
    if [[ -n "$main_output" ]]; then
      niri msg action move-column-to-monitor "$main_output" >/dev/null 2>&1 || true
    fi
    if [[ -n "$main_idx" ]]; then
      niri msg action move-column-to-workspace "$main_idx" >/dev/null 2>&1 || true
    fi
  fi

  niri msg action set-column-width "$WIDTH" >/dev/null 2>&1 || true
  niri msg action move-column-to-last >/dev/null 2>&1 || true
  return 0
}

# Chromium 冷启动可能要十几秒，给 60 秒耐心
pinned=0
for _ in $(seq 1 120); do
  if pin_column; then pinned=1; break; fi
  sleep 0.5
done
# 窗口刚映射时列宽会被后续插入重置一次，稍等再钉一遍（幂等）
if [[ "$pinned" -eq 1 ]]; then
  sleep 1.5
  pin_column >/dev/null 2>&1 || true
fi

# 本脚本在 systemd 里是主进程：等窗口退出后再结束，服务才能跟着重启
wait "$WINDOW_PID"
