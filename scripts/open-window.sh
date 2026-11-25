#!/usr/bin/env bash
# 等待后端就绪后用 Chromium/Chrome 打开 Tboard app 窗口（供 systemd 自启使用）。
set -euo pipefail

cd "$(dirname "$0")/.."
HOST="127.0.0.1"
PORT="${TBOARD_PORT:-8765}"
URL="http://${HOST}:${PORT}"

# 发现 Wayland 显示
export XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
if [[ -z "${WAYLAND_DISPLAY:-}" ]]; then
  for sock in "$XDG_RUNTIME_DIR"/wayland-*; do
    if [[ -S "$sock" ]]; then export WAYLAND_DISPLAY="$(basename "$sock")"; break; fi
  done
fi

# 选择浏览器
BROWSER="${TBOARD_BROWSER:-}"
if [[ -z "$BROWSER" ]]; then
  for c in chromium chromium-browser google-chrome google-chrome-stable; do
    if command -v "$c" >/dev/null 2>&1; then BROWSER="$c"; break; fi
  done
fi
if [[ -z "$BROWSER" && -x /etc/profiles/per-user/lilei/bin/google-chrome ]]; then
  BROWSER=/etc/profiles/per-user/lilei/bin/google-chrome
fi
if [[ -z "$BROWSER" ]]; then
  echo "✗ 未找到 chromium / google-chrome" >&2
  exit 1
fi

# 等后端就绪（最多 120s）
for _ in $(seq 1 120); do
  if curl -fsS "$URL/healthz" >/dev/null 2>&1; then break; fi
  sleep 1
done
if ! curl -fsS "$URL/healthz" >/dev/null 2>&1; then
  echo "✗ 后端未就绪: $URL/healthz" >&2
  exit 1
fi

ARGS=(--app="$URL" --class=Tboard --no-first-run --no-default-browser-check)
if [[ -n "${WAYLAND_DISPLAY:-}" ]]; then
  ARGS+=(--ozone-platform=wayland)
fi

echo "打开窗口: $BROWSER ${ARGS[*]}"
exec "$BROWSER" "${ARGS[@]}"
