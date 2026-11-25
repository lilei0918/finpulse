#!/usr/bin/env bash
# 启动 Tboard：后端(127.0.0.1:8765) + Chromium app 窗口。
# 退出时清理后端进程。Wayland 下加 --ozone-platform=wayland。
set -euo pipefail

cd "$(dirname "$0")/.."
ROOT="$(pwd)"
HOST="127.0.0.1"
PORT="${TBOARD_PORT:-8765}"
URL="http://${HOST}:${PORT}"

# 优先用 chromium，退回 google-chrome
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

# 等 /healthz 就绪（最多 30s）
echo -n "等待后端就绪"
for i in $(seq 1 60); do
  if curl -fsS "http://${HOST}:${PORT}/healthz" >/dev/null 2>&1; then
    echo " ✓"
    break
  fi
  echo -n "."
  sleep 0.5
  if [[ $i -eq 60 ]]; then
    echo " ✗ 后端未就绪，查看 logs/server.log" >&2
    exit 1
  fi
done

# 拉起 app 窗口
ARGS=(--app="$URL" --class=Tboard --no-first-run --no-default-browser-check)
if [[ "${XDG_SESSION_TYPE:-}" == "wayland" ]]; then
  ARGS+=(--ozone-platform=wayland)
fi
echo "启动窗口: $BROWSER ${ARGS[*]}"
"$BROWSER" "${ARGS[@]}" >/dev/null 2>&1 &

# 等待浏览器退出，或后端退出
BROWSER_PID=$!
wait "$BROWSER_PID" 2>/dev/null || true
