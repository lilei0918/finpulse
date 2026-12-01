{
  description = "FinPulse - 跨市场行情终端 (NixOS + uv + FastAPI + Wayland)";

  inputs = {
    # 固定 nixpkgs：flake.lock 提交到仓库后即为锁定版本
    nixpkgs.url = "github:NixOS/nixpkgs/nixos-unstable";
  };

  outputs = { self, nixpkgs }:
    let
      systems = [ "x86_64-linux" "aarch64-linux" ];
      forAllSystems = nixpkgs.lib.genAttrs systems;
    in
    {
      devShells = forAllSystems (system:
        let
          pkgs = nixpkgs.legacyPackages.${system};
        in
        {
          default = pkgs.mkShell {
            packages = with pkgs; [
              python312
              uv
              chromium
              curl
              jq
              # 长桥 SDK 若需要原生动态库时使用（见 docs/FINDINGS.md）
              stdenv.cc.cc.lib
            ];

            shellHook = ''
              export LD_LIBRARY_PATH="${pkgs.stdenv.cc.cc.lib}/lib:$LD_LIBRARY_PATH"
              echo "✓ FinPulse 开发环境"
              echo "  首次:  uv sync                      # 安装 Python 依赖"
              echo "  探测:  uv run python scripts/probe_binance.py"
              echo "         uv run python scripts/probe_longbridge.py"
              echo "  启动:  bash scripts/run.sh          # 后端 + 浏览器窗口"
            '';
          };
        });
    };
}
