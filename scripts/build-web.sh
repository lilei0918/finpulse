#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../web"
if [[ ! -d node_modules ]]; then
  pnpm install
fi
pnpm build
echo "✓ web/dist 已生成"
