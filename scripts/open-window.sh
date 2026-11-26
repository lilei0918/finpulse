#!/usr/bin/env bash
# 独立 Electron 窗口（不启动 Chrome UI）。
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
URL="http://127.0.0.1:${TBOARD_PORT:-8765}/"

# 等待后端就绪（最多 120s）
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

cd "$ROOT/web"
export TBOARD_URL="$URL"
ARGS=(--no-sandbox)
if [[ -n "${WAYLAND_DISPLAY:-}" ]]; then
  ARGS+=(--ozone-platform=wayland)
fi
exec "$ELECTRON" "${ARGS[@]}" electron/main.cjs
