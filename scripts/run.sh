#!/usr/bin/env bash
# 启动 FinPulse：优先使用 systemd 后端；否则临时启动后端，再打开独立 Electron 窗口。
set -euo pipefail

cd "$(dirname "$0")/.."
HOST="127.0.0.1"
# FINPULSE_* 优先；TBOARD_* 为 legacy fallback。
PORT="${FINPULSE_PORT:-${TBOARD_PORT:-8765}}"
URL="http://${HOST}:${PORT}"

if curl -fsS "$URL/healthz" >/dev/null 2>&1; then
  echo "后端已在运行，打开独立窗口"
  exec bash scripts/open-window.sh
fi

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
for i in $(seq 1 120); do
  if curl -fsS "$URL/healthz" >/dev/null 2>&1; then echo " ✓"; break; fi
  echo -n "."
  sleep 0.5
  if [[ $i -eq 120 ]]; then
    echo " ✗ 后端未就绪，查看 logs/server.log" >&2
    exit 1
  fi
done

bash scripts/open-window.sh
