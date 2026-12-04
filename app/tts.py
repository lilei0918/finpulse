"""资讯语音播报：Edge TTS 优先，Kokoro + Sherpa-ONNX 本地兜底。

设计：
- Edge TTS 使用微软在线神经网络音色（不依赖系统语音包），异步调用；
- 本地 Kokoro 82M 模型只在配置了模型目录且安装了可选依赖时启用；
- 文本/音色/语速做有界缓存，避免重复新闻标题反复请求在线服务；
- 所有失败都返回结构化异常，由 API 层转成 503，前端可回退浏览器语音。
"""
from __future__ import annotations

import asyncio
import hashlib
import io
import logging
import re
import struct
import threading
import time
import wave
from pathlib import Path
from typing import Any

from .paths import cache_dir, data_dir, env

log = logging.getLogger(__name__)

DEFAULT_VOICE = "zh-CN-YunyangNeural"
EDGE_VOICES: dict[str, str] = {
    "zh-CN-YunyangNeural": "云扬（新闻男声）",
    "zh-CN-YunxiNeural": "云希（自然男声）",
    "zh-CN-YunjianNeural": "云健（沉稳男声）",
    "zh-CN-XiaoxiaoNeural": "晓晓（自然女声）",
    "zh-CN-XiaoyiNeural": "晓伊（活泼女声）",
}
DEFAULT_RATE = "+15%"
_RATE_RE = re.compile(r"^[+-]\d{1,3}%$")
# 表情/箭头/象形符号：Edge 会把 🔻 读成“下箭头”，资讯标题里应跳过。
_EMOJI_RE = re.compile(
    "["
    "\U0001F1E6-\U0001F1FF"
    "\U0001F300-\U0001F5FF"
    "\U0001F600-\U0001F64F"
    "\U0001F680-\U0001F6FF"
    "\U0001F700-\U0001F77F"
    "\U0001F780-\U0001F7FF"
    "\U0001F800-\U0001F8FF"
    "\U0001F900-\U0001F9FF"
    "\U0001FA00-\U0001FAFF"
    "\u2600-\u27BF"
    "\u2B00-\u2BFF"
    "\uFE0F\u200D"
    "]+"
)
_TEXT_LIMIT = 300
_CACHE_LIMIT = 200
_CACHE_MAX_BYTES = 80 * 1024 * 1024

# Edge voice -> approximate Kokoro speaker id (v1.1: zf_* = 3..57, zm_* = 58..102).
_KOKORO_SID = {
    "zh-CN-YunyangNeural": 58,   # zm_009
    "zh-CN-YunxiNeural": 65,     # zm_016
    "zh-CN-YunjianNeural": 80,   # zm_054
    "zh-CN-XiaoxiaoNeural": 3,   # zf_001
    "zh-CN-XiaoyiNeural": 8,     # zf_006
}
_kokoro_lock = threading.Lock()
_kokoro_engine: Any = None
_kokoro_error: str | None = None


class TTSUnavailable(RuntimeError):
    """两个引擎都不可用。"""


def clean_text(text: str) -> str:
    """把资讯标题整理成适合朗读的纯文本。

    去掉 HTML/实体、emoji/箭头、方括号与 Markdown 标记；保留中文、
    英文代码、数字、% 和正常标点。例如：
    ``🔻 [EVAAUSDT] 币安期货价格…`` → ``EVAAUSDT 币安期货价格…``
    """
    value = re.sub(r"<[^>]+>", " ", str(text or ""))
    value = re.sub(r"&[a-zA-Z#0-9]+;", " ", value)
    value = _EMOJI_RE.sub(" ", value)
    # 方括号只保留里面的代码/文字，不朗读括号本身。
    value = re.sub(r"[\[\]【】〔〕]", " ", value)
    value = re.sub(r"[#*_`>|]+", " ", value)
    value = re.sub(r"^[\s\-–—•·]+", "", value)
    value = re.sub(r"\s+([，。！？：；、,.!?;:])", r"\1", value)
    value = re.sub(r"\s+", " ", value).strip()
    return value[:_TEXT_LIMIT]


def normalize_voice(voice: str | None) -> str:
    return voice if voice in EDGE_VOICES else DEFAULT_VOICE


def normalize_rate(rate: str | None) -> str:
    value = str(rate or DEFAULT_RATE)
    return value if _RATE_RE.fullmatch(value) else DEFAULT_RATE


def _rate_speed(rate: str) -> float:
    try:
        return 1.0 + int(rate.rstrip("%")) / 100.0
    except (TypeError, ValueError):
        return 1.15


def _cache_dir() -> Path:
    path = cache_dir() / "tts"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _cache_key(text: str, voice: str, rate: str) -> str:
    return hashlib.sha256(f"{text}|{voice}|{rate}".encode("utf-8")).hexdigest()[:32]


def _cache_lookup(text: str, voice: str, rate: str) -> tuple[bytes, str, str] | None:
    key = _cache_key(text, voice, rate)
    for suffix, media in ((".mp3", "audio/mpeg"), (".wav", "audio/wav")):
        path = _cache_dir() / f"{key}{suffix}"
        if path.exists():
            try:
                data = path.read_bytes()
            except OSError:
                continue
            if data:
                return data, media, "cache"
    return None


def _cache_store(text: str, voice: str, rate: str, data: bytes, suffix: str) -> None:
    try:
        path = _cache_dir() / f"{_cache_key(text, voice, rate)}{suffix}"
        path.write_bytes(data)
        files = sorted(_cache_dir().glob("*"), key=lambda p: p.stat().st_mtime)
        total = sum(p.stat().st_size for p in files)
        while len(files) > _CACHE_LIMIT or total > _CACHE_MAX_BYTES:
            oldest = files.pop(0)
            try:
                total -= oldest.stat().st_size
                oldest.unlink()
            except OSError:
                pass
    except OSError as exc:  # noqa: BLE001 - 缓存失败不影响播报
        log.debug("TTS 缓存写入失败: %s", exc)


async def _edge_synthesize(text: str, voice: str, rate: str) -> bytes:
    import edge_tts  # 延迟导入：打包环境/离线环境缺失时走本地兜底

    communicate = edge_tts.Communicate(text, voice, rate=rate, volume="+0%")
    audio = bytearray()
    async for chunk in communicate.stream():
        if chunk.get("type") == "audio" and chunk.get("data"):
            audio.extend(chunk["data"])
    if not audio:
        raise RuntimeError("Edge TTS 未返回音频")
    return bytes(audio)


def _kokoro_model_dir() -> Path:
    override = env("KOKORO_DIR")
    if override:
        return Path(override).expanduser()
    return data_dir() / "tts" / "kokoro-multi-lang-v1_1"


def kokoro_status() -> dict[str, Any]:
    path = _kokoro_model_dir()
    files = ("model.onnx", "voices.bin", "tokens.txt")
    return {
        "path": str(path),
        "model_present": all((path / name).exists() for name in files),
        "available": _kokoro_engine is not None,
        "error": _kokoro_error,
    }


def _get_kokoro():
    global _kokoro_engine, _kokoro_error
    with _kokoro_lock:
        if _kokoro_engine is not None:
            return _kokoro_engine
        if _kokoro_error:
            raise RuntimeError(_kokoro_error)
        path = _kokoro_model_dir()
        required = [path / "model.onnx", path / "voices.bin", path / "tokens.txt"]
        if not all(p.exists() for p in required):
            _kokoro_error = f"Kokoro 模型不存在：{path}"
            raise RuntimeError(_kokoro_error)
        try:
            import sherpa_onnx
        except Exception as exc:  # noqa: BLE001
            _kokoro_error = f"sherpa-onnx 未安装：{exc}"
            raise RuntimeError(_kokoro_error) from exc
        try:
            config = sherpa_onnx.OfflineTtsConfig(
                model=sherpa_onnx.OfflineTtsModelConfig(
                    kokoro=sherpa_onnx.OfflineTtsKokoroModelConfig(
                        model=str(path / "model.onnx"),
                        voices=str(path / "voices.bin"),
                        tokens=str(path / "tokens.txt"),
                        data_dir=str(path / "espeak-ng-data"),
                        lexicon=str(path / "lexicon-us-en.txt") + "," + str(path / "lexicon-zh.txt"),
                    ),
                    num_threads=2,
                    debug=False,
                ),
            )
            if not config.validate():
                raise RuntimeError("Kokoro 配置校验失败")
            _kokoro_engine = sherpa_onnx.OfflineTts(config)
            log.info("[tts] Kokoro 本地引擎就绪：%s", path)
            return _kokoro_engine
        except Exception as exc:  # noqa: BLE001
            _kokoro_error = f"Kokoro 初始化失败：{exc}"
            raise RuntimeError(_kokoro_error) from exc


def _wav_bytes(samples: list[float], sample_rate: int) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(max(8000, int(sample_rate)))
        clipped = [max(-32768, min(32767, int(float(s) * 32767))) for s in samples]
        wav.writeframes(struct.pack("<" + "h" * len(clipped), *clipped) if clipped else b"")
    return buf.getvalue()


def _kokoro_synthesize(text: str, voice: str, rate: str) -> bytes:
    engine = _get_kokoro()
    sid = _KOKORO_SID.get(voice, 58)
    audio = engine.generate(text=text, sid=sid, speed=_rate_speed(rate))
    if not audio.samples:
        raise RuntimeError("Kokoro 未返回音频")
    return _wav_bytes(list(audio.samples), int(audio.sample_rate))


async def synthesize(text: str, voice: str | None = None, rate: str | None = None) -> tuple[bytes, str, str]:
    """返回 (音频字节, mime, 引擎名)。"""
    cleaned = clean_text(text)
    if not cleaned:
        raise TTSUnavailable("文本为空")
    voice = normalize_voice(voice)
    rate = normalize_rate(rate)
    cached = _cache_lookup(cleaned, voice, rate)
    if cached:
        data, media, _ = cached
        return data, media, "cache"
    errors: list[str] = []
    try:
        data = await _edge_synthesize(cleaned, voice, rate)
        _cache_store(cleaned, voice, rate, data, ".mp3")
        return data, "audio/mpeg", "edge"
    except Exception as exc:  # noqa: BLE001
        errors.append(f"edge: {type(exc).__name__}: {exc}")
        log.warning("[tts] Edge TTS 失败，尝试 Kokoro: %s", exc)
    try:
        data = await asyncio.to_thread(_kokoro_synthesize, cleaned, voice, rate)
        _cache_store(cleaned, voice, rate, data, ".wav")
        return data, "audio/wav", "kokoro"
    except Exception as exc:  # noqa: BLE001
        errors.append(f"kokoro: {type(exc).__name__}: {exc}")
        log.warning("[tts] Kokoro 也失败: %s", exc)
    raise TTSUnavailable("；".join(errors))


def voices_payload() -> dict[str, Any]:
    return {
        "default": DEFAULT_VOICE,
        "rate": DEFAULT_RATE,
        "voices": [{"id": key, "label": label} for key, label in EDGE_VOICES.items()],
        "kokoro": kokoro_status(),
    }
