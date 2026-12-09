#!/usr/bin/env bash
# 独立 Electron 窗口（不启动 Chrome UI）。
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
# FINPULSE_* 优先；TBOARD_* 为 legacy fallback。
URL="http://127.0.0.1:${FINPULSE_PORT:-${TBOARD_PORT:-8765}}/"

# 等待后端就绪（最多 120s）
for _ in $(seq 1 120); do
  if curl -fsS "${URL}healthz" >/dev/null 2>&1; then break; fi
  sleep 1
done
if ! curl -fsS "${URL}healthz" >/dev/null 2>&1; then
  echo "✗ 后端未就绪: ${URL}healthz" >&2
  exit 1
fi

# Electron 若被 ELECTRON_RUN_AS_NODE 置成 Node 模式，会把下面的开关当成 node 参数报错。
unset ELECTRON_RUN_AS_NODE

ELECTRON="$ROOT/web/node_modules/electron/dist/electron"
if [[ ! -x "$ELECTRON" ]]; then
  echo "✗ Electron 未安装：cd $ROOT/web && pnpm install" >&2
  exit 1
fi

cd "$ROOT/web"
export FINPULSE_URL="$URL"
export TBOARD_URL="$URL"  # legacy fallback
# Electron 沙箱默认开启（2026-12-09 实机确认，见 docs/SECURITY_AUDIT.md SEC-01）：
# 本机 chromium 沙箱无 setuid helper（chrome-sandbox 非 root:4755），但
# user namespace 可用（max_user_namespaces=111477），Electron 38 会自动走
# namespace 沙箱。实测（X11 与 --ozone-platform=wayland 两种）：不传 --no-sandbox
# 时窗口正常创建，且渲染进程内 require/process 均为 undefined。
# 若某台机器上窗口起不来，用 FINPULSE_ELECTRON_NO_SANDBOX=1 回退。
ARGS=()
if [[ "${FINPULSE_ELECTRON_NO_SANDBOX:-0}" == "1" ]]; then
  ARGS+=(--no-sandbox)
fi
if [[ -n "${WAYLAND_DISPLAY:-}" ]]; then
  ARGS+=(--ozone-platform=wayland)
fi
# 注意：Electron 在 Wayland 下不接受 --class，app-id 恒为 "Electron"（实测）。
# niri 的窗口规则只能靠标题匹配，主窗标题见 web/index.html。
# 默认核显。实测 Niri/Wayland 下强制 NVIDIA render node 会出现窗口只剩外框、
# 内容空白的合成问题；需要尝试独显低 CPU 模式时显式开启：
#   FINPULSE_GPU=nvidia scripts/open-window.sh
if [[ "${FINPULSE_GPU:-${TBOARD_GPU:-igpu}}" == "nvidia" ]]; then
  NV_RENDER="$(readlink -f /dev/dri/by-path/pci-0000:01:00.0-render 2>/dev/null || true)"
  if [[ -n "$NV_RENDER" && -e "$NV_RENDER" ]]; then
    ARGS+=(--render-node-override="$NV_RENDER")
  fi
fi
exec "$ELECTRON" "${ARGS[@]}" electron/main.cjs
