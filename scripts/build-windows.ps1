# FinPulse Windows 11 打包脚本（在 Windows 11 / Windows Server 2022 上运行）
# 用法（PowerShell）：
#   powershell -ExecutionPolicy Bypass -File scripts\build-windows.ps1
$ErrorActionPreference = "Stop"

$Root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
Set-Location $Root

foreach ($cmd in @("uv", "pnpm", "node")) {
  if (-not (Get-Command $cmd -ErrorAction SilentlyContinue)) {
    throw "缺少命令：$cmd。请先安装 uv / Node.js 22+ / pnpm。"
  }
}

Write-Host "==> 1/4 安装 Python 依赖"
uv sync --group dev

Write-Host "==> 2/4 构建前端"
Push-Location web
pnpm install --frozen-lockfile
pnpm build
Pop-Location

Write-Host "==> 3/4 打包 Python 后端（PyInstaller onedir）"
if (Test-Path backend-dist) { Remove-Item -Recurse -Force backend-dist }
if (Test-Path build\pyinstaller) { Remove-Item -Recurse -Force build\pyinstaller }
uv run pyinstaller finpulse-backend.spec --noconfirm --clean `
  --distpath backend-dist --workpath build/pyinstaller

if (-not (Test-Path "backend-dist\finpulse-backend\finpulse-backend.exe")) {
  throw "后端打包失败：backend-dist\finpulse-backend\finpulse-backend.exe 不存在"
}

Write-Host "==> 4/4 生成 Windows 安装包"
Push-Location web
pnpm exec electron-builder --win nsis
Pop-Location

Write-Host ""
Write-Host "完成：$Root\release"
Get-ChildItem "$Root\release" -Filter "*.exe" | ForEach-Object {
  Write-Host "  $($_.FullName)"
}
