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
| R14 | 调试页支持音色克隆、音色转换、语音识别 | `/v1/voices/import/upload`、`/v1/voices/clone`、`/convert`、`/v1/audio/transcriptions`；克隆页含拖拽/波形/预设/结果卡 | 浏览器实测、真实 RVC 转换、SenseVoice 识别、参考音频建档 | ✅ |
| R15 | 增加更多音色和情绪参数 | 17 种情绪、11 种语气、14 个 Edge 中文音色、12 种变声器；`GET /v1/emotions`；情绪参数可微调 | `tests/test_http.py`、`tests/test_stream.py`、`tests/test_voicefx.py`、浏览器实测 | ✅ |
| R16 | 完善架构图、README、运行说明、需求对照、测试记录 | `docs/ARCHITECTURE.md`、`docs/RUNBOOK.md`、`docs/REQUIREMENTS.md`、`docs/TEST-REPORT.md`、`README.md` | 文档链接检查 + 全量测试 | ✅ |
| R17 | 接口适用于 CC Switch 中所有/大部分 AI 的宠物形态 | `petbridge.py` 通用事件桥；`/v1/pet/hook/{tool}`、`/v1/pet/event`、`/v1/pet/tools`；20 个工具矩阵 | `tests/test_petbridge.py`、`tests/test_http.py`、真实 Hook 请求 | ✅ |
| R18 | 调试页提供音色克隆与情绪参数的可视化配置 | 克隆拖拽区/波形/角色预设/RVC 开关/结果卡；情绪四滑块 + 单独试听 + `emotion_params` 后端支持 | 浏览器实测、`test_emotion_params_override_prosody`、`test_plan_accepts_emotion_params` | ✅ |
| R19 | ASR 随主服务自动启动，并写入程序默认行为 | `AsrConfig.auto_start`；`AppConfig.__post_init__` 同步 `engines["asr"]`；`cli._autostart_engines` 每引擎独立线程启动 | `tests/test_clone_recorder.py::AsrAutoStartTest`、重启服务后 `/health` 显示 `engines.asr.state=running`、`asr.reachable=true` | ✅ |
| R20 | 克隆页简化：放入音频即自动配置可复用的 RVC 权重 | `GET /v1/voices/match` 匹配已有档案；上传带 `reuse=<id>` 时服务端复制 `.pth`/`.index`；名称留空用文件名；手动权重收进「高级选项」 | `tests/test_clone_recorder.py`（真实录音上传、匹配、复用 `.pth`+`.index`）、`test_voice_match_and_reuse_rvc`、浏览器实测 | ✅ |
| R21 | 音色转换支持直接走参考音频克隆 | `/convert` 无 RVC 权重时 `_reference_convert`：ASR 转写 → 用参考音色合成；RVC 不可用也回退；响应头 `X-Voiceforge-Convert-Mode` / `X-Voiceforge-Transcript` | `tests/test_clone_recorder.py::test_recorder_convert_falls_back_to_reference`、真实录音 `/convert` 返回 `reference` 模式、ASR 识别成功 | ✅ |
| R22 | 桌宠 / AI 宠物的事件可在服务端默认播放 | 接入卡片「开启服务端默认播放」按钮；`GET/POST /v1/pet/speech` 落盘 `data/pet_speech.json`；开启后 `/v1/pet/event` 默认播放，切换时立即试播（不改变桌宠自身能力） | `tests/test_http.py::test_pet_speech_toggle`、浏览器实测 | ✅ |
| R23 | 服务端播放失败可诊断，语音输入（ASR）可自查 | 试播失败不落盘；`played=false` 时返回 `audio_base64`，页面自动改用浏览器播放；`GET /v1/asr` 返回状态/指引/日志；识别失败按「未启用 / 引擎未起 / 识别失败」给不同 hint | `tests/test_http.py`（试播失败、audio 回退、`/v1/asr`、未启用 hint）、浏览器实测 | ✅ |
| R24 | 旧进程缺新接口时可诊断 | 未知路由统一 404 且 hint 提示重启/升级；`/health` 返回 `version` 与路由数；旧版服务上调试页禁用播放按钮并说明 | `tests/test_http.py`（`/health` version、未知路由 hint）、浏览器实测 | ✅ |
| R25 | Trae 宠物安装后自动调用本机 TTS 说话 | `traeplugin.py` 生成技能包；`POST /v1/pet/trae/install` 写入 `~/.trae-cn/skills/voiceforge-pet` 与本机 TTS 地址、默认音色，并打开 `trae` 默认播放；`GET /v1/pet/trae/plugin.zip` 供换机安装；`speak.py` 直连 `/v1/audio/speech` 并在客户端播放 | `tests/test_traeplugin.py`、`tests/test_http.py`（技能包与安装接口）、`voiceforge install --plugin trae --apply` | ✅ |
| R26 | 通用宠物语音插件包：安装后自动使用下载它的电脑的 TTS 地址，覆盖主流桌宠 | `petpack.py` 按协议族生成 openai / vpet / my-neuro / coopanion / generic / trae 六种包；`GET /v1/pet/packages` 列清单、`GET /v1/pet/package.zip?target=` 下载、`POST /v1/pet/package/install` 安装；包内 `install.py` 自动探测/拉起本机服务、写回 `config.json`、打开对应默认播放并试播；`voiceforge install --plugin <target> --apply` 与 `voiceforge package --target` 等价 | `tests/test_petpack.py`、`tests/test_http.py`（清单/下载/安装）、`GET /v1/pet/packages`、`voiceforge package --target openai --out packages/voiceforge-pet-openai` | ✅ |

> R19 说明：ASR 的启用开关是 `asr.enabled`，写入配置后 `voiceforge serve` 会自动拉起；`auto_start=false` 时只允许手动启动。RVC 权重无法从一段音频即时训练，R20 的“自动配置”是自动匹配并复用已有权重，未命中则建参考音频档案，由 R21 负责转换。

> R13 说明：Trae 官方宠物目前只支持语音输入，没有语音输出开关或自定义 TTS 地址；因此 R25 通过 Trae 技能在客户端调用本机 TTS 地址，不改动 Trae 本体，也不假设不存在的插件 API。

> R26 说明：主流桌宠的 TTS 接入归为三类协议（OpenAI 兼容 / 本地 HTTP / 客户端脚本），插件包按协议族生成而不是逐产品定制；能填地址的桌宠填 `voiceforge-pet.json`，不能填的用 `speak.py` 出声。插件不控制动画与口型。

## 2. 功能与接口对照

| 功能 | 接口 | 代码位置 |
|---|---|---|
| OpenAI 兼容合成 | `POST /v1/audio/speech` | `server.py::_speech_payload` |
| 通用桌宠协议 | `GET/POST /tts`、`/api/tts`、`/v1/tts` | `server.py::_compat_tts`、`compat.py` |
| Azure SSML | `POST /cognitiveservices/v1` | `server.py::_azure_tts` |
| ElevenLabs | `POST /v1/text-to-speech/{id}` | `server.py::_elevenlabs_tts` |
| 音色列表 | `GET /v1/voices`、`/voice`、`/voices` | `server.py::_voices`、`_compat_voices` |
| 参考音频/权重建档 | `POST /v1/voices/import`、`/v1/voices/import/upload`（`reuse=<id>` 复用权重） | `importer.py`、`server.py::_import_upload` |
| 音色匹配 | `GET /v1/voices/match?q=` | `matcher.py::rank_profiles`、`server.py::_voices` |
| 角色名克隆 | `POST /v1/voices/clone`、`GET /v1/voices/search` | `clone.py` |
| 音色转换 | `POST /convert`（RVC；无权重时 ASR→参考音色） | `server.py::_convert`、`_reference_convert`、`backends/rvc.py` |
| 语音识别 | `POST /v1/audio/transcriptions` | `asr.py::proxy_transcribe` |
| 情绪参数目录 | `GET /v1/emotions` | `emotion.py`、`server.py` |
| 语气预设 | `GET /v1/personas` | `speech.py` |
| 流式与口型同步 | `POST /v1/audio/speech?stream=1&stream_format=ndjson` | `backends/engine.py`、`server.py::_stream_speech` |
| 变声器 | `GET /v1/voice-changers` | `voicefx.py` |
| 自言自语 | `GET/POST /v1/pet/murmur` | `murmur.py` |
| AI 宠物接入 | `GET /v1/pet/manifest`、`GET /v1/pet/adapters` | `pets.py` |
| 多工具宠物矩阵 | `GET /v1/pet/tools` | `pets.py::tool_matrix` |
| 通用宠物事件 | `POST /v1/pet/event` | `petbridge.py`、`server.py::_pet_event` |
| Hook/notify 桥接 | `POST /v1/pet/hook/{tool}` | `petbridge.py`、`server.py::_pet_hook` |
| 调试页面 | `GET /ui` | `voiceforge/web/` |

## 3. 非功能需求

| 项 | 目标 | 现状 |
|---|---|---|
| 延迟 | 首句尽快起播 | 逐句合成 + `fast_start` 首句逗号切分；NDJSON 逐句返回 |
| 可用性 | 单个引擎故障不阻断整条链路 | `gptsovits → edge → mock` 自动降级，`X-Voiceforge-Note` 说明原因；RVC 可选加入链路 |
| 本地性 | 默认只监听本机 | 默认 `127.0.0.1:8765`；局域网访问可配 token |
| 安全 | 写操作可控 | `server.token` 开启后写请求校验 Bearer token |
| 可维护性 | 模块边界清晰 | `server / compat / engine / emotion / speech / voicefx / pets / web` 分层 |
| 可测试性 | 不依赖模型即可测 | mock 后端 + 临时数据目录，164 项测试无网络/权重依赖 |
| 引擎启动 | 主服务一个命令拉起全部本地引擎 | `voiceforge serve` 按 `engine.enabled/autostart` 并发拉起，ASR 不被 GPT-SoVITS 阻塞 |
