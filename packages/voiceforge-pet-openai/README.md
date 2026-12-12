# OpenAI 兼容 TTS 客户端 · VoiceForge 语音插件

适用：AIRI、Amica、SillyTavern、Open-LLM-VTuber、my-neuro、其他能填 TTS 地址的桌宠

## 三步接入

1. 在这台电脑上运行一次 `python install.py`（或 `python speak.py --install`）。
   它会探测本机 VoiceForge 的 TTS 地址，没跑就后台拉起服务，写回 `config.json`，
   打开 `openai` 的默认播放并试播一句；换电脑后重跑一次即可，不需要手改地址。
2. 按下面这一行把配置填进桌宠：
   > TTS 服务商选「OpenAI 兼容 / 自定义 TTS」，Base URL 填 api_base，API Key 填 api_key，Voice 填 voice。
3. 想单独说一句：`python speak.py "主人，我回来啦"`（可加 `--voice 音色id`）。

## 本包写好的配置

| 字段 | 值 |
|---|---|
| API Base | `http://127.0.0.1:8765/v1` |
| 语音合成 | `http://127.0.0.1:8765/v1/audio/speech` |
| 通用 GET | `http://127.0.0.1:8765/tts?text=你好` |
| 语音识别 | `http://127.0.0.1:8765/v1/audio/transcriptions` |
| 音色列表 | `http://127.0.0.1:8765/v1/voices` |
| 默认音色 | `（服务端默认）` |
| 模型名 | `voiceforge` |

`voiceforge-pet.json` 里有完整字段（含 api_key、请求体模板、情绪标记），
桌宠或插件可以直接读它，不必手工抄。

## 文件

| 文件 | 说明 |
|---|---|
| `install.py` | 换电脑后的一键安装：自动匹配本机 TTS 地址并试播 |
| `speak.py` | 请求 `/v1/audio/speech` 并在本机播放；`--status` 自检 |
| `voiceforge-pet.json` | 机器可读的接入配置 |
| `config.json` | speak.py 使用的地址、密钥、音色（install 会自动改写） |

## 边界

- 播放发生在**运行 VoiceForge 的那台电脑**；服务在远端时请把 `api_base` 改成内网地址并设置 `server.token`。
- 插件只负责「让桌宠出声」，不控制桌宠动画、口型或动作。
- 文本里的 `[joy]`、`[laugh]` 等标记由 VoiceForge 解析；桌宠如果会过滤方括号，记得关掉过滤。
