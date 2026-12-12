#!/usr/bin/env bash
# 把交易账户的 API 凭据写入系统密钥环（与 FP 读取的位置一致）。
#
#   scripts/set-trading-credentials.sh binance-demo
#   scripts/set-trading-credentials.sh okx-demo
#   scripts/set-trading-credentials.sh --check binance-demo
#
# 为什么不用 export / 命令行参数：密钥会留在 shell 历史与 `ps` 输出里。
# 这里用隐藏输入 + stdin 传给 secret-tool，密钥不落到命令行。
set -euo pipefail

SERVICE="finpulse-trading"
SECRET_TOOL="$(command -v secret-tool || true)"
if [[ -z "$SECRET_TOOL" && -x /run/current-system/sw/bin/secret-tool ]]; then
  SECRET_TOOL=/run/current-system/sw/bin/secret-tool
fi
if [[ -z "$SECRET_TOOL" ]]; then
  echo "找不到 secret-tool：请先安装 libsecret（NixOS: security.pam.services.*.enableGnomeKeyring 或 gnome-keyring）" >&2
  exit 1
fi

mode="set"
if [[ "${1:-}" == "--check" ]]; then mode="check"; shift; fi
account="${1:-}"
if [[ -z "$account" ]]; then
  echo "用法: $0 [--check] <account_id>   (如 binance-demo / okx-demo)" >&2
  exit 2
fi

if [[ "$mode" == "check" ]]; then
  if "$SECRET_TOOL" lookup service "$SERVICE" account "$account" >/dev/null 2>&1; then
    echo "已配置：account=$account（密钥内容不显示）"
  else
    echo "未配置：account=$account"
    exit 1
  fi
  exit 0
fi

read -rp  "API Key: " api_key
read -rsp "API Secret: " api_secret; echo
passphrase=""
if [[ "$account" == okx* ]]; then
  read -rsp "Passphrase（OKX 需要）: " passphrase; echo
fi

if [[ -z "$api_key" || -z "$api_secret" ]]; then
  echo "Key/Secret 不能为空" >&2
  exit 1
fi

# 转义 JSON 特殊字符（密钥一般是字母数字，这里只是兜底）
json_escape() { printf '%s' "$1" | sed -e 's/\\/\\\\/g' -e 's/"/\\"/g'; }
payload=$(printf '{"api_key":"%s","secret":"%s","passphrase":"%s"}' \
  "$(json_escape "$api_key")" "$(json_escape "$api_secret")" "$(json_escape "$passphrase")")

printf '%s' "$payload" | "$SECRET_TOOL" store \
  --label "FinPulse trading $account" service "$SERVICE" account "$account"

echo
echo "已写入密钥环：service=$SERVICE account=$account"
echo "重启后端生效：systemctl --user restart finpulse-backend.service"
