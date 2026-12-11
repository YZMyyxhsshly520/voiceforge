# 架构说明

本文描述 Desktop Pet Voiceforge 的模块边界、请求生命周期、流式协议和扩展方式。

## 1. 目标与约束

- **桌宠优先**：低延迟、短句可播、可选情感和角色音色。
- **本地优先**：音色克隆和转换在本机完成；Edge TTS 只作为无模型时的拟人兜底。
- **渐进降级**：任何一个引擎挂掉，请求仍应返回可播放音频或明确错误。
- **前端无关**：对外只暴露 OpenAI 兼容接口，VPet、AIRI、my-neuro 共用同一套 API。
- **不把模型塞进仓库**：代码与权重分离，`data/` 下的模型、音频、日志默认不入库。

## 2. 组件图

```mermaid
flowchart TB
    subgraph Client[桌宠 / 语音前端]
        VPet
        AIRI
        MyNeuro[my-neuro]
    end

    subgraph API[HTTP 层]
        Server[server.py<br/>OpenAI 兼容 / 路由 / 鉴权]
    end

    subgraph Text[文本与韵律]
        Emotion[emotion.py<br/>标记解析 / 情绪样式]
        Speech[speech.py<br/>清理 / 分句 / 韵律 / 口语填充]
    end

    subgraph Engine[合成引擎]
        Synth[backends/engine.py<br/>链路选择 / 流式 / 时间戳]
        GPT[gptsovits.py]
        RVC[rvc.py]
        Edge[edge.py]
        Mock[mock.py]
    end

    subgraph Audio[音频处理]
        VoiceFX[voicefx.py<br/>变声器]
        FX[fx.py<br/>变调 / 混响 / 限幅]
        Humanize[humanize.py<br/>EQ / 压缩 / 响度]
        AudioUtil[audio.py<br/>拼接 / 转码 / 裁静音]
    end

    subgraph State[状态与运维]
        Store[store.py<br/>音色档案]
        Presets[presets.py<br/>内置档案]
        Services[services.py<br/>引擎进程]
        Murmur[murmur.py<br/>自言自语]
    end

    Client --> Server
    Server --> Emotion
    Emotion --> Speech
    Speech --> Synth
    Synth --> GPT
    Synth --> RVC
    Synth --> Edge
    Synth --> Mock
    GPT --> VoiceFX
    RVC --> VoiceFX
    Edge --> VoiceFX
    Mock --> VoiceFX
    VoiceFX --> FX
    FX --> Humanize
    Humanize --> AudioUtil
    AudioUtil --> Server
    Store --> Server
    Presets --> Store
    Services --> GPT
    Services --> RVC
    Murmur --> Speech
```

## 3. 请求生命周期

以 `POST /v1/audio/speech` 为例：

```mermaid
sequenceDiagram
    participant C as Client
    participant S as server.py
    participant E as emotion.py
    participant P as speech.py
    participant N as SynthEngine
    participant B as Backend
    participant V as voicefx/fx
    participant H as humanize
    participant A as audio.py

    C->>S: input / voice / options
    S->>S: 解析鉴权、格式、音色档案
    S->>E: parse_markup(input)
    E-->>S: 文本片段 + 情绪 + 副语言标记
    S->>P: prepare_request(...)
    P-->>S: 分句 + 停顿 + 语速 + 情绪计划
    alt 非流式
        S->>N: synthesize(...)
        N->>B: 逐句合成
        B-->>N: wav
        N->>V: 变声 + 情绪后处理
        V->>H: 轻压缩 / 响度归一
        H->>A: 拼接 / 转码
        A-->>S: 整段 wav/mp3
        S-->>C: 音频 + 元数据头
    else 流式
        S->>N: synthesize_stream(...)
        loop 每个分句
            N->>B: 合成当前句
            B-->>N: wav + words
            N->>V: 句级变声/后处理
            V-->>N: 可播放片段
            N-->>S: StreamChunk
            S-->>C: NDJSON 事件 / PCM
        end
    end
```

关键点：

1. **先分句再合成**：避免整段等待，首句完成即可播放。
2. **每句独立后处理**：变声器、情绪音高、混响按句应用，句间停顿单独插入。
3. **时间戳随句返回**：Edge 使用 `WordBoundary` 精确时间；其他后端用文本长度估算。
4. **降级在引擎层完成**：`SynthEngine` 按配置链路逐个尝试，记录 note，不把异常抛给前端。

## 4. 模块职责

| 模块 | 职责 | 关键点 |
|---|---|---|
| `voiceforge/server.py` | HTTP 路由、OpenAI 兼容、鉴权、响应头、流式输出 | 请求级参数覆盖档案参数 |
| `voiceforge/compat.py` | 协议兼容、SSML、字段归一 | GPT-SoVITS / Azure / ElevenLabs / 表单 |
| `voiceforge/backends/engine.py` | 链路选择、分句合成、流式生成、变声/后处理、时间戳 | 唯一知道“如何把文本变成音频”的地方 |
| `voiceforge/backends/gptsovits.py` | GPT-SoVITS HTTP 后端 | 支持参考音频、语种、采样参数 |
| `voiceforge/backends/rvc.py` | RVC 音色转换 | 输入 wav，输出目标音色 |
| `voiceforge/backends/edge.py` | Edge TTS | 在线、低延迟、`WordBoundary` |
| `voiceforge/backends/mock.py` | 兜底提示音 | 测试和无引擎环境 |
| `voiceforge/emotion.py` | 标记解析、情绪样式、强度插值 | `[joy]` 只影响后续文本 |
| `voiceforge/speech.py` | 文本清理、分句、停顿、语速、口语填充、时间线估算 | 所有韵律逻辑集中在这里 |
| `voiceforge/voicefx.py` | 变声器预设 | 清晰度三件套 + 角色效果 |
| `voiceforge/fx.py` | pedalboard 后处理 | 无 pedalboard 时安静跳过 |
| `voiceforge/humanize.py` | ffmpeg EQ/压缩/响度 | 无 ffmpeg 时返回原音频 |
| `voiceforge/audio.py` | wav 拼接、裁静音、转码、元信息 | 只依赖标准库 + ffmpeg |
| `voiceforge/store.py` | 音色档案读写 | `data/voices/<id>/meta.json` |
| `voiceforge/presets.py` | 内置档案 | 首次启动自动建 Edge 晓晓 |
| `voiceforge/services.py` | 引擎进程管理 | 端口探测、启动、停止、状态 |
| `voiceforge/murmur.py` | 自言自语/吐槽 | 事件 + 防复读 |
| `voiceforge/cli.py` | 命令行 | 所有运维入口 |

## 5. 后端链路与降级

默认链路：

```text
gptsovits → rvc → edge → mock
```

选择规则：

1. 如果音色档案指定了后端且可用，优先使用。
2. 否则按 `voiceforge.json` 的 `backend.chain` 顺序尝试。
3. 端口不可达、模型缺失、请求超时都视为该后端不可用，继续下一个。
4. 全部失败时返回 `503`，响应体包含每个后端的失败原因。

`edge` 是唯一需要联网的后端；不希望联网时把 `edge` 从链路移除即可。

## 5.1 协议兼容层

`compat.py` 负责把不同桌宠生态的请求归一成同一条合成管线：

| 入口 | 兼容对象 | 处理方式 |
|---|---|---|
| `POST /v1/audio/speech` | OpenAI / VPet / AIRI / SillyTavern | 保持 OpenAI 字段，额外接受 `voiceforge_options` |
| `GET/POST /tts` | GPT-SoVITS / Edge TTS / 通用客户端 | `text`、`ref_audio_path`、`media_type` 等字段映射 |
| `GET/POST /api/tts`、`/v1/tts` | ChatWaifu / AI-vtuber 等 | 与 `/tts` 共用实现 |
| `POST /cognitiveservices/v1` | Azure Speech | 解析 SSML 的 `voice`、`prosody rate/pitch/volume`、`break` |
| `POST /v1/text-to-speech/{id}` | ElevenLabs | `{text}` + `voice_id` 映射到音色档案或 Edge 音色 |
| `GET /voice`、`/voices`、`/api/voices`、`/v1/audio/voices` | GPT-SoVITS / ElevenLabs / 通用 | 同时返回 `voices`、`data` 和 `default` |

归一规则：

- 文本：`text` / `input` / `message` / `content` / `prompt` / `ssml`。
- 音色：`voice` / `voice_id` / `speaker` / `speaker_id`；Edge 音色名会写入 `options.edge_voice`。
- 格式：`format` / `response_format` / `media_type` / `audio_format` / `output_format`。
- 语速：`speed` / `rate` / `speed_ratio` / `time_scale`；支持 `+10%`、`slow`、`1.2`。
- 音高：`pitch` / `pitch_shift`；支持 `+2Hz` 与 `+2st`（半音）。
- 音量：`volume` / `gain` / `loudness`；支持 `+2dB` 与 `loud`。
- 请求体：JSON、`application/x-www-form-urlencoded`、`multipart/form-data`、纯文本。

兼容层只做字段转换，最终仍调用 `_speech_payload`，因此情绪、流式、变声器和降级逻辑对全部入口一致生效。

## 6. 流式协议

### NDJSON

每个分句一行，字段：

| 字段 | 说明 |
|---|---|
| `index` | 分句序号 |
| `text` | 该句文本 |
| `format` | `wav` 或 `pcm` |
| `backend` | 实际后端 |
| `sample_rate` | 采样率 |
| `pause` | 该句后的停顿秒数 |
| `speed` / `gain` | 该句语速/音量 |
| `emotion` / `tags` | 情绪和副语言标记 |
| `words` | `[{text,start,end}]`，相对该句音频 |
| `audio` | base64 wav |
| `elapsed` | 该句合成耗时 |

### PCM

`stream_format=pcm` 时直接输出 16-bit little-endian PCM，响应头：

```text
X-Voiceforge-Sample-Rate: 24000
X-Voiceforge-Channels: 1
X-Voiceforge-Format: pcm
```

PCM 适合直接喂音频设备；需要字幕/口型时用 NDJSON。

## 7. 配置优先级

```text
请求参数
  > 音色档案 params
    > voiceforge.json
      > 代码默认值
```

示例：

- 请求传 `speed=1.1`，覆盖档案和全局。
- 档案里 `voice_changer=crisp`，请求没传时使用它。
- 请求传 `voice_changer=robot`，只影响这次请求。
- `voiceforge changer robot` 修改默认档案，后续所有未显式传参的请求生效。

## 8. 文本与情绪管线

```text
原始文本
  → 清理 Markdown / 控制字符
  → parse_markup 提取 [emotion] / [laugh] 等标记
  → conversationalize 按 oral 插入口语填充
  → split_sentences 按标点分句
  → plan_segments 计算停顿、语速、音量、情绪
  → 逐句合成
```

情绪强度 `emotion_strength ∈ [0, 1.5]` 会在「平静样式」和「情绪样式」之间线性插值；1.0 为完整情绪，0 为平静。

## 9. 音频处理链

```text
引擎直出
  → voicefx：清晰度 EQ / 角色效果 / 变声
  → fx：轻微音高抖动 + 混响 + 限幅
  → humanize：高通 / 存在感 / 轻压缩 / loudnorm
  → audio：裁静音 / 拼接 / 转码
```

设计原则：

- 任何一步缺少依赖都跳过，不影响主链路。
- 压缩只做一次：`humanize` 开启时，`fx` 不再压缩。
- 流式模式跳过整段 loudnorm，保留句级音量与裁静音，优先低延迟。

## 10. 进程与端口

| 服务 | 默认端口 | 管理方式 |
|---|---|---|
| voiceforge HTTP | 8765 | `voiceforge serve` |
| GPT-SoVITS | 5000 | `voiceforge services start --name gptsovits` |
| RVC | 9881 | `voiceforge services start --name rvc` |
| SenseVoice ASR | 9883 | `voiceforge asr enable` |

`services.py` 只负责“确保端口可用”，不负责安装模型。模型和环境准备见 `voiceforge doctor` 的提示。

## 11. 扩展点

### 新增 TTS 后端

1. 在 `voiceforge/backends/` 新建模块，实现 `Backend` 接口的 `synthesize()`。
2. 在 `backends/__init__.py` 注册。
3. 在 `SynthEngine` 的链路映射中加入名称。
4. 在 `voiceforge.json` 的 `backend.chain` 中启用。
5. 增加一个使用 mock HTTP 的单元测试。

### 新增变声器预设

在 `voiceforge/voicefx.py` 的 `PRESETS` 中增加一项：

```python
"my_preset": {
    "label": "我的预设",
    "pitch": 1.0,
    "presence": (3600.0, 1.5, 0.9),
    "reverb": 0.01,
}
```

无需改路由，`/v1/voice-changers` 和 `voiceforge changer` 会自动列出。

### 新增情绪

在 `voiceforge/emotion.py` 的 `EMOTION_STYLES` 中增加样式，并在解析器的别名表中注册。建议同时补充测试，确保未知标记不会被误删。

### 新增桌宠前端

只要支持 OpenAI TTS，就可以直接把 BaseUrl 指向 `http://127.0.0.1:8765/v1`。如果需要流式/口型同步，使用 `stream=true&stream_format=ndjson`，按 `words` 驱动动画。

## 12. 测试策略

- `tests/test_speech.py`：分句、停顿、韵律、口语填充、时间线。
- `tests/test_emotion_chat.py`：情绪标记、强度插值、聊天感。
- `tests/test_stream.py`：流式分句、NDJSON、PCM、快速起播。
- `tests/test_voicefx.py`：变声器预设和 wav 有效性。
- `tests/test_services.py`：VPet 设置补丁、服务状态。
- `tests/test_http.py`：HTTP 路由、OpenAI 兼容、通用 `/tts`、Azure SSML、ElevenLabs 兼容。
- `tests/test_compat.py`：SSML、语速/音高/音量、格式别名。

CI 使用 `windows-latest` + Python 3.12，安装运行依赖后执行：

```powershell
python -m unittest discover -s tests -v
```

## 13. 安全与隐私

- 服务默认只监听 `127.0.0.1`，不要直接暴露到公网。
- `server.token` 为空时表示不鉴权；需要局域网访问时设置 token，并在客户端加 `Authorization: Bearer <token>`。
- `voiceforge.json` 不应提交真实的云端 API Key；仓库里的 `token`、`base_tts_key`、`rvc_token` 均为空。
- 模型、参考音频、生成的语音可能包含个人信息，默认通过 `.gitignore` 排除。
