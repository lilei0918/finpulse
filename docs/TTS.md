# 资讯语音播报（Edge TTS + Kokoro 本地兜底）

## 架构

```
1ms / EQN 新资讯
      │
      ▼
NewsVoice (React)
      │ POST /api/tts {text, voice, rate}
      ▼
FastAPI app/tts.py
      ├─ Edge TTS（在线，默认）    → MP3
      ├─ Kokoro 82M + sherpa-onnx → WAV（Edge 失败时）
      └─ 都失败 → 503 → 前端 SpeechSynthesis 最后兜底
```

## Edge TTS（默认）

- 依赖：`edge-tts`（已加入 `pyproject.toml`，Windows 安装包内含）
- 默认音色：`zh-CN-YunyangNeural`（云扬，新闻男声）
- 可选：Yunxi / Yunjian / Xiaoxiao / Xiaoyi
- 默认语速：`+15%`；设置里可选 `+0% / +15% / +30%`
- 网络：需要访问微软 Edge Read Aloud 服务；非官方接口，可能限频/变更
- 缓存：`cache/tts/<sha>.mp3`，最多 200 条 / 80MB
- 设置位置：设置 → 资讯语音播报 → 开启；播报音色/语速

## Kokoro 82M + Sherpa-ONNX（本地备用）

源码/NixOS 环境启用：

```bash
uv sync --extra tts-local
.venv/bin/python scripts/setup_kokoro_tts.py
# 下载 ~348MB 模型到 ~/.config/finpulse/tts/kokoro-multi-lang-v1_1
# 旧 tboard 目录仅作兼容读取，新目录 finpulse 已为默认。
systemctl --user restart finpulse-backend.service
```

- 模型：`kokoro-multi-lang-v1_1`（中文 + 英文，103 音色，24kHz）
- 只在不安装 GPU、CPU 上运行；推理在线程池中，不阻塞事件循环
- 模型目录可用 `FINPULSE_KOKORO_DIR` 覆盖
- 只有 Edge 失败/超时后才会加载；首次加载约 1-3 秒

**Windows 安装包默认只带 Edge TTS**：包内不包含 348MB 的 Kokoro 模型和
`sherpa-onnx`；如需 Windows 离线兜底，需要在源码环境安装 `tts-local` 并下载模型
后自行重新打包。Edge 不可用时 Windows 会回退浏览器 `SpeechSynthesis`（需要系统
中文语音）。

## 缓存与失败处理

- 文本清理：去 HTML/实体、emoji/箭头、方括号、Markdown 标记，保留代码/数字/%，上限 300 字
  - 例：`🔻 [EVAAUSDT] 币安期货价格在过去 2 小时内下跌了 50.7%`
  - 朗读为：`EVAAUSDT 币安期货价格在过去 2 小时内下跌了 50.7%`
- 音色/语速白名单，避免任意参数
- 失败返回 503，前端回退浏览器语音；不会静默当成功
- 播报来源：1ms、EQN，以及 RSS/财联社/CNBC 等 `/api/news/latest` 本地资讯
- 只播报最近 3 分钟的新资讯；历史快照/重连旧闻不朗读
- 同一标题 10 分钟内只播一次，避免重复朗读
- 连续播报队列最多 5 条，避免开盘刷屏

## 测试

- `tests/test_tts.py`：文本清理、音色/语速归一、Edge→Kokoro 回退、缓存、双引擎失败
- 本地实测 Edge：`{"text":"测试播报..."}` → 200，`audio/mpeg`，`X-Tboard-TTS-Engine: edge`
- 本地实测 Kokoro：84KB WAV，约 3.2s
