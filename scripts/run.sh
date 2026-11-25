#!/usr/bin/env bash
# 启动 Tboard：优先使用已运行的 systemd 后端；否则临时启动后端。
# 退出时只清理本脚本启动的后端。
set -euo pipefail

cd "$(dirname "$0")/.."
HOST="127.0.0.1"
PORT="${TBOARD_PORT:-8765}"
URL="http://${HOST}:${PORT}"

# 后端已由 systemd 运行时，直接打开窗口
if curl -fsS "$URL/healthz" >/dev/null 2>&1; then
  echo "后端已在运行（systemd），直接打开窗口"
  exec bash scripts/open-window.sh
fi

# 选择浏览器
BROWSER="${TBOARD_BROWSER:-}"
if [[ -z "$BROWSER" ]]; then
  for c in chromium chromium-browser google-chrome google-chrome-stable; do
    if command -v "$c" >/dev/null 2>&1; then BROWSER="$c"; break; fi
  done
fi
if [[ -z "$BROWSER" ]]; then
  echo "✗ 未找到 chromium / google-chrome" >&2
  exit 1
fi

# 启动后端
mkdir -p logs
uv run uvicorn app.main:app --host "$HOST" --port "$PORT" --log-level info \
  > logs/server.log 2>&1 &
SERVER_PID=$!
cleanup() {
  echo "停止后端 (pid=$SERVER_PID)..."
  kill "$SERVER_PID" 2>/dev/null || true
  wait "$SERVER_PID" 2>/dev/null || true
}
trap cleanup EXIT INT TERM

echo -n "等待后端就绪"
for i in $(seq 1 60); do
  if curl -fsS "$URL/healthz" >/dev/null 2>&1; then echo " ✓"; break; fi
  echo -n "."
  sleep 0.5
  if [[ $i -eq 60 ]]; then
    echo " ✗ 后端未就绪，查看 logs/server.log" >&2
    exit 1
  fi
done

ARGS=(--app="$URL" --class=Tboard --no-first-run --no-default-browser-check)
if [[ "${XDG_SESSION_TYPE:-}" == "wayland" ]]; then
  ARGS+=(--ozone-platform=wayland)
fi
echo "启动窗口: $BROWSER ${ARGS[*]}"
"$BROWSER" "${ARGS[@]}" >/dev/null 2>&1 &
BROWSER_PID=$!
wait "$BROWSER_PID" 2>/dev/null || true
