# 需求对照表

本文把项目历次需求、实现位置和验证证据对应起来，便于验收和后续迭代。状态说明：

- ✅ 已完成：功能可用，有自动化测试或真实接口验证。
- ⚠️ 条件达成：功能可用，但受第三方平台限制，需要按其支持的接入方式使用。

## 1. 总览

| 编号 | 需求 | 实现 | 验证 | 状态 |
|---|---|---|---|---|
| R1 | 桌宠语音更自然、更贴近真人 | `emotion.py` 情绪韵律、`humanize.py` 响度/压缩、`fx.py` 轻混响/变调、11 种 `personas` | `tests/test_emotion_chat.py`、`tests/test_speech.py`、真实 Edge 合成 | ✅ |
| R2 | 结合拟人 TTS、低延迟流式、音频后处理三项技术 | `backends/engine.py` 逐句合成；NDJSON/PCM 流式；`voicefx → fx → humanize` 后处理链 | `tests/test_stream.py`、`tests/test_voicefx.py` | ✅ |
| R3 | 引入情绪调试能力（Chatterbox / IndexTTS 思路） | `emotion_strength` 强度插值；每句独立语速/停顿/音高；`POST /v1/audio/plan` 预览 | `test_strength_changes_prosody`、`test_personas_and_plan` | ✅ |
| R4 | 桌宠自言自语/吐槽 | `murmur.py` 12 类事件；`GET/POST /v1/pet/murmur`；`voiceforge murmur` | `tests/test_emotion_chat.py::MurmurTest` | ✅ |
| R5 | 增强聊天感（ChatTTS 思路） | `speech.conversationalize()` 按 `oral` 插入「嗯/那个/笑声」 | `test_oral_fillers_are_deterministic`、`test_oral_zero_keeps_text` | ✅ |
| R6 | 文本内嵌情绪标记 + 文本语音同步 | `emotion.parse_markup()`；17 种情绪与 14 种副语言标记；NDJSON `words[{text,start,end}]` | `tests/test_emotion_chat.py`、`tests/test_stream.py` | ✅ |
| R7 | 插件内提供变声器 | `voicefx.py` 12 种预设；`/v1/voice-changers`；`voiceforge changer` | `tests/test_voicefx.py` | ✅ |
| R8 | 变声器去重音、清晰清脆 | `crisp` 预设：90Hz 高通、300Hz 浑浊削减、3.6kHz 存在感、齿音控制 | `test_presets_keep_valid_wav`、真实试听 | ✅ |
| R9 | 参数调整让声音更自然灵动 | `xiaoxiao` 语气预设 + 默认 Edge 晓晓音色档案 | `tests/test_stream.py::EdgeDefaultVoiceTest` | ✅ |
| R10 | 项目上传 GitHub 并持续集成 | 仓库 `YZMyyxhsshly520/voiceforge`；`.github/workflows/tests.yml` | GitHub Actions `tests` 全部成功 | ✅ |
| R11 | 插件接口能接入大部分桌宠 | OpenAI TTS、通用 `/tts`、Azure SSML、ElevenLabs、`/voice` 列表、CORS | `tests/test_http.py`、`tests/test_compat.py` | ✅ |
| R12 | 项目重命名为合适名称 | 仓库/包名 `voiceforge`；CLI、README、架构文档同步 | `git log`、CI | ✅ |
| R13 | 接入 AI 宠物（如 Trae），并提供声音调试页面 | `pets.py` + `/v1/pet/manifest` + `/v1/pet/adapters`；`web/` 调试台 `/ui` | `tests/test_http.py`、浏览器实测、`adapters/trae-pet.json` | ⚠️ |
| R14 | 调试页支持音色克隆、音色转换、语音识别 | `/v1/voices/import/upload`、`/v1/voices/clone`、`/convert`、`/v1/audio/transcriptions` | 真实 RVC 转换、SenseVoice 识别、参考音频建档 | ✅ |
| R15 | 增加更多音色和情绪参数 | 17 种情绪、11 种语气、14 个 Edge 中文音色、12 种变声器；`GET /v1/emotions` | `tests/test_http.py`、`tests/test_stream.py`、`tests/test_voicefx.py` | ✅ |
| R16 | 完善架构图、README、运行说明、需求对照、测试记录 | `docs/ARCHITECTURE.md`、`docs/RUNBOOK.md`、`docs/REQUIREMENTS.md`、`docs/TEST-REPORT.md`、`README.md` | 文档链接检查 + 全量测试 | ✅ |

> R13 说明：Trae 官方宠物暂未开放自定义 TTS 输出接口，因此按「OpenAI 兼容地址 → TRAE Work + Skill/Hooks 调本地 HTTP → STT 语音输入」三种方式接入；不改动 Trae 本体，也不假设不存在的插件 API。

## 2. 功能与接口对照

| 功能 | 接口 | 代码位置 |
|---|---|---|
| OpenAI 兼容合成 | `POST /v1/audio/speech` | `server.py::_speech_payload` |
| 通用桌宠协议 | `GET/POST /tts`、`/api/tts`、`/v1/tts` | `server.py::_compat_tts`、`compat.py` |
| Azure SSML | `POST /cognitiveservices/v1` | `server.py::_azure_tts` |
| ElevenLabs | `POST /v1/text-to-speech/{id}` | `server.py::_elevenlabs_tts` |
| 音色列表 | `GET /v1/voices`、`/voice`、`/voices` | `server.py::_voices`、`_compat_voices` |
| 参考音频/权重建档 | `POST /v1/voices/import`、`/v1/voices/import/upload` | `importer.py` |
| 角色名克隆 | `POST /v1/voices/clone`、`GET /v1/voices/search` | `clone.py` |
| 音色转换 | `POST /convert` | `server.py::_convert`、`backends/rvc.py` |
| 语音识别 | `POST /v1/audio/transcriptions` | `asr.py::proxy_transcribe` |
| 情绪参数目录 | `GET /v1/emotions` | `emotion.py`、`server.py` |
| 语气预设 | `GET /v1/personas` | `speech.py` |
| 流式与口型同步 | `POST /v1/audio/speech?stream=1&stream_format=ndjson` | `backends/engine.py`、`server.py::_stream_speech` |
| 变声器 | `GET /v1/voice-changers` | `voicefx.py` |
| 自言自语 | `GET/POST /v1/pet/murmur` | `murmur.py` |
| AI 宠物接入 | `GET /v1/pet/manifest`、`GET /v1/pet/adapters` | `pets.py` |
| 调试页面 | `GET /ui` | `voiceforge/web/` |

## 3. 非功能需求

| 项 | 目标 | 现状 |
|---|---|---|
| 延迟 | 首句尽快起播 | 逐句合成 + `fast_start` 首句逗号切分；NDJSON 逐句返回 |
| 可用性 | 单个引擎故障不阻断整条链路 | `gptsovits → rvc → edge → mock` 自动降级，`X-Voiceforge-Note` 说明原因 |
| 本地性 | 默认只监听本机 | 默认 `127.0.0.1:8765`；局域网访问可配 token |
| 安全 | 写操作可控 | `server.token` 开启后写请求校验 Bearer token |
| 可维护性 | 模块边界清晰 | `server / compat / engine / emotion / speech / voicefx / pets / web` 分层 |
| 可测试性 | 不依赖模型即可测 | mock 后端 + 临时数据目录，110 项测试无网络/权重依赖 |
