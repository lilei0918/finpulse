"""下载 Kokoro 82M 多语言 TTS 模型（Kokoro + Sherpa-ONNX 本地备用引擎）。

用法：
    uv sync --extra tts-local
    .venv/bin/python scripts/setup_kokoro_tts.py

模型默认解压到用户数据目录：
    ~/.local/share/finpulse/tts/kokoro-multi-lang-v1_1
可用 FINPULSE_KOKORO_DIR 覆盖。

Windows 安装包默认只带 Edge TTS；如果要离线兜底，在源码环境安装可选依赖并
下载模型后，后端会自动检测并启用 Kokoro。
"""
from __future__ import annotations

import argparse
import shutil
import ssl
import sys
import tarfile
import tempfile
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.paths import data_dir  # noqa: E402

try:
    import certifi
except ImportError:  # pragma: no cover
    certifi = None

URL = "https://github.com/k2-fsa/sherpa-onnx/releases/download/tts-models/kokoro-multi-lang-v1_1.tar.bz2"
MODEL_DIR_NAME = "kokoro-multi-lang-v1_1"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default=URL)
    ap.add_argument("--force", action="store_true", help="重新下载/覆盖已有模型")
    args = ap.parse_args()

    target = data_dir() / "tts" / MODEL_DIR_NAME
    if target.exists() and not args.force:
        print(f"模型已存在：{target}（加 --force 重新下载）")
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        archive = Path(tmp) / "kokoro.tar.bz2"
        print(f"下载 {args.url}")
        context = ssl.create_default_context(cafile=certifi.where() if certifi else None)
        with urllib.request.urlopen(args.url, timeout=60, context=context) as response, archive.open("wb") as out:
            total = int(response.headers.get("content-length") or 0)
            read = 0
            while True:
                chunk = response.read(1024 * 1024)
                if not chunk:
                    break
                out.write(chunk)
                read += len(chunk)
                if total:
                    print(f"\r  {read / 1024 / 1024:.1f} / {total / 1024 / 1024:.1f} MB", end="")
        print()
        print("解压模型…")
        with tarfile.open(archive, "r:bz2") as tar:
            tar.extractall(tmp, filter="data")
        extracted = Path(tmp) / MODEL_DIR_NAME
        if not extracted.exists():
            raise SystemExit(f"压缩包内未找到 {MODEL_DIR_NAME}")
        if target.exists():
            shutil.rmtree(target)
        shutil.move(str(extracted), str(target))
    required = ["model.onnx", "voices.bin", "tokens.txt"]
    missing = [name for name in required if not (target / name).exists()]
    if missing:
        raise SystemExit(f"模型不完整，缺少：{', '.join(missing)}")
    print(f"完成：{target}")
    print("若尚未安装离线依赖：uv sync --extra tts-local")
    print("重启后端后，Edge TTS 失败会自动回退 Kokoro。")


if __name__ == "__main__":
    main()
