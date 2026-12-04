from __future__ import annotations

from pathlib import Path

import pytest

from app import tts


def test_clean_text_and_normalizers():
    assert tts.clean_text("<b>最新</b>&nbsp;消息  测试") == "最新 消息 测试"
    assert tts.clean_text("🔻 [EVAAUSDT] 币安期货价格在过去 2 小时内下跌了 50.7%") == (
        "EVAAUSDT 币安期货价格在过去 2 小时内下跌了 50.7%"
    )
    assert tts.clean_text("📉 【BTCUSDT】价格跌破 60,000 美元！") == "BTCUSDT 价格跌破 60,000 美元！"
    assert tts.normalize_voice("unknown") == tts.DEFAULT_VOICE
    assert tts.normalize_voice("zh-CN-XiaoxiaoNeural") == "zh-CN-XiaoxiaoNeural"
    assert tts.normalize_rate("+15%") == "+15%"
    assert tts.normalize_rate("fast") == tts.DEFAULT_RATE


@pytest.mark.asyncio
async def test_synthesize_uses_cache_and_falls_back_to_kokoro(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(tts, "_cache_dir", lambda: tmp_path)
    calls = {"edge": 0, "kokoro": 0}

    async def fake_edge(text, voice, rate):
        calls["edge"] += 1
        return b"EDGE"

    monkeypatch.setattr(tts, "_edge_synthesize", fake_edge)
    data, media, engine = await tts.synthesize("测试标题", "zh-CN-YunyangNeural", "+15%")
    assert (data, media, engine) == (b"EDGE", "audio/mpeg", "edge")
    # 第二次命中缓存，不再调用 Edge。
    data, media, engine = await tts.synthesize("测试标题", "zh-CN-YunyangNeural", "+15%")
    assert engine == "cache" and data == b"EDGE" and calls["edge"] == 1

    async def fail_edge(text, voice, rate):
        raise RuntimeError("edge down")

    def fake_kokoro(text, voice, rate):
        calls["kokoro"] += 1
        return b"WAV"

    monkeypatch.setattr(tts, "_edge_synthesize", fail_edge)
    monkeypatch.setattr(tts, "_kokoro_synthesize", fake_kokoro)
    data, media, engine = await tts.synthesize("另一条", "zh-CN-XiaoxiaoNeural", "+0%")
    assert (data, media, engine) == (b"WAV", "audio/wav", "kokoro")
    assert calls["kokoro"] == 1


@pytest.mark.asyncio
async def test_synthesize_reports_both_engines_failed(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(tts, "_cache_dir", lambda: tmp_path)

    async def fail_edge(text, voice, rate):
        raise RuntimeError("edge down")

    def fail_kokoro(text, voice, rate):
        raise RuntimeError("no model")

    monkeypatch.setattr(tts, "_edge_synthesize", fail_edge)
    monkeypatch.setattr(tts, "_kokoro_synthesize", fail_kokoro)
    with pytest.raises(tts.TTSUnavailable):
        await tts.synthesize("测试", None, None)
