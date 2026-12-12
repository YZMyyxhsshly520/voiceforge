# 架构说明

本文描述 Voiceforge 的模块边界、请求生命周期、流式协议和扩展方式。

相关文档：[运行说明](RUNBOOK.md) · [需求对照表](REQUIREMENTS.md) · [宠物接入](PETS.md) · [测试记录](TEST-REPORT.md) · [README](../README.md)

## 1. 目标与约束

- **桌宠优先**：低延迟、短句可播、可选情感和角色音色。
- **本地优先**：音色克隆和转换在本机完成；Edge TTS 只作为无模型时的拟人兜底。
- **渐进降级**：任何一个引擎挂掉，请求仍应返回可播放音频或明确错误。
- **前端无关**：对外只暴露 OpenAI 兼容接口，Trae 宠物、VPet、AIRI、my-neuro 共用同一套 API。
- **可视化调试**：服务端同源托管 `web/` 下的静态页面，打开 `/ui` 就能调声音，不需要另起前端工程。
- **不把模型塞进仓库**：代码与权重分离，`data/` 下的模型、音频、日志默认不入库。

## 2. 架构图

### 2.1 系统上下文

```mermaid
flowchart LR
    subgraph Users[使用者]
        Pet[桌宠 / AI 宠物<br/>Trae、VPet、AIRI、my-neuro]
        Dev[开发者浏览器]
    end

    subgraph Service[Voiceforge 本机服务 :8765]
        API[HTTP API<br/>OpenAI 兼容 / 通用协议]
        UI[声音调试台<br/>/ui]
        Pipe[文本 → 合成 → 变声 → 后处理]
        Store[(音色档案<br/>data/voices)]
    end

    subgraph Engines[本地推理引擎]
        GSV[GPT-SoVITS<br/>:5000]
        RVCE[RVC<br/>:9881]
        ASRE[SenseVoice ASR<br/>:9883]
    end

    Edge[Edge TTS<br/>在线拟人兜底]

    Pet -->|TTS / STT / 克隆 / 转换| API
    Dev --> UI
    UI --> API
    API --> Pipe
    API --> Store
    API -->|语音识别| ASRE
    Pipe --> GSV
    Pipe --> RVCE
    Pipe --> Edge
```

### 2.2 组件图

```mermaid
flowchart TB
    subgraph Client[桌宠 / 语音前端]
        Trae[Trae 宠物 / TRAE Pets]
        VPet
        AIRI
        MyNeuro[my-neuro]
        WebUI[声音调试台 /ui]
    end

    subgraph API[HTTP 层]
        Server[server.py<br/>OpenAI 兼容 / 路由 / 鉴权 / 静态页面]
        Pets[pets.py<br/>宠物接入清单]
        ASRMod[asr.py<br/>识别代理]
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
        ASRService[tools/asr_server.py<br/>SenseVoice :9883]
    end

    Client --> Server
    WebUI --> Server
    Server --> Pets
    Server --> ASRMod
    ASRMod --> ASRService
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
    Services --> ASRService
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
| `voiceforge/server.py` | HTTP 路由、OpenAI 兼容、鉴权、响应头、流式输出、静态页面托管 | 请求级参数覆盖档案参数；`web/` 只允许单层文件 |
| `voiceforge/pets.py` | Trae / VPet / CC Switch 多工具的接入清单与接口表 | 地址按请求 Host 生成，局域网可直接复制 |
| `voiceforge/petpack.py` | 通用宠物语音插件包：按协议族生成 openai / vpet / my-neuro / coopanion / generic / trae 的包与安装 | 包装 `speak.py` + `install.py`，换电脑后自动重探本机 TTS 地址 |
| `voiceforge/traeplugin.py` | Trae 宠物语音技能（SKILL.md + resources/speak.py + config.json） | Trae 没有 TTS 地址设置，只能由助手调用脚本 |
| `voiceforge/petbridge.py` | 通用宠物事件桥：Hook 载荷归一、台词生成、本机播放 | 不绑定具体工具，任何 HTTP/命令都能接 |
| `voiceforge/web/` | 声音调试台（无构建静态页） | 同源调用 `/v1/*`，token 存 localStorage |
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
gptsovits → edge → mock
```

选择规则：

1. 如果音色档案指定了后端且可用，优先使用。
2. 否则按 `voiceforge.json` 的 `backend.chain` 顺序尝试。
3. 端口不可达、模型缺失、请求超时都视为该后端不可用，继续下一个。
4. 全部失败时返回 `503`，响应体包含每个后端的失败原因。

RVC 默认不参与合成链：它依赖外部常驻进程和显卡，属于可选增强。把 `rvc` 加进 `backend.chain`（例如 `gptsovits → rvc → edge → mock`）即启用，带 `.pth` 权重的音色会走「底声 → RVC 换声」，`/convert` 也保持 RVC 优先。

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

## 5.2 AI 宠物接入层

`pets.py` 不参与合成，只负责把已有能力整理成宠物能照抄的配置：

```text
GET /v1/pet/manifest   → 一页式清单：openai.base_url、tts/stt/clone/convert、响应头名
GET /v1/pet/adapters   → 按可用性排序的接入方式
GET /v1/pet/adapters/{id} → 单个接入方式（trae / cc-switch / openai / vpet / generic / coopanion）
GET /v1/pet/tools      → CC Switch 16 个工具 + 常见桌宠的接入矩阵
POST /v1/pet/event     → 标准事件：tool/event/text/voice/speak/play/audio
POST /v1/pet/hook/{tool} → 原始 Hook JSON，自动识别事件并播放
GET /v1/pet/speech     → 各接入方式的服务端默认播放开关状态
POST /v1/pet/speech    → 切换 {adapter, enabled}，开启时立即试播一句
GET /v1/pet/trae/plugin.zip → 下载 Trae 宠物语音技能包（SKILL.md + speak.py + config.json）
POST /v1/pet/trae/install  → 安装技能到 ~/.trae-cn/skills，写入本机 TTS 地址并打开默认播放
GET /v1/pet/packages      → 通用插件包清单：openai / vpet / my-neuro / coopanion / generic / trae
GET /v1/pet/package.zip?target= → 下载对应目标的插件包（地址写本次请求 Host）
POST /v1/pet/package/install → 装到本机：Trae 写技能、VPet 改 settings.json、其余写 ~/.voiceforge/adapters
```

服务端播放开关按接入方式落盘在 `data/pet_speech.json`，重启后保持，只影响「事件在本机播放」这一件事。开启后 `/v1/pet/event` 未显式传 `play` 时默认播放；hook 里的工具名通过 `speech_owner()` 归到 `trae / vpet / coopanion / openai / cc-switch / generic` 之一，共用同一个开关。

地址统一由 `_base_url()` 根据请求的 `Host` 生成，所以 `127.0.0.1`、内网 IP、反向代理域名复制出来都能直接用。

Trae 宠物只提供语音输入，没有语音输出/TTS 地址设置。`traeplugin.py` 生成一个 Trae 技能包解决「让宠物说话」：

1. `POST /v1/pet/trae/install`：把技能写入 `~/.trae-cn/skills/voiceforge-pet`，`config.json` 记录本次请求 Host 对应的 TTS 地址、api_key、默认音色，并打开 `trae` 的服务端默认播放；
2. `GET /v1/pet/trae/plugin.zip`：下载同一份技能包，换电脑后由 Trae 的「技能与命令 → 导入」安装，`speak.py --install` 会自动探测新电脑的地址；
3. 技能里的 `speak.py` 直接 `POST /v1/audio/speech`，把 wav 取回客户端播放，不依赖服务端音频设备。

适配器里仍保留 `custom_tts / skill_tool / voice_input` 三种说明，方便其他支持 TTS 地址或 STT 地址的宠物复用。

### 5.2.1 通用宠物语音插件包

`petpack.py` 把「让桌宠出声」拆成三个协议族，而不是给每个产品写一份适配：

| 协议族 | 覆盖 | 包里的关键文件 |
|---|---|---|
| OpenAI 兼容 | AIRI、Amica、SillyTavern、Open-LLM-VTuber、VPetTTS、my-neuro | `voiceforge-pet.json` 里的 `api_base/api_key/model/voice` |
| 本地 HTTP | ChatWaifu、AI-vtuber、只支持 GET 的桌宠 | `voiceforge-pet.json` 里的 `get_tts_url` |
| 客户端技能 / 脚本 | Trae 宠物、任何能执行命令的桌宠 | `speak.py`（直连 `/v1/audio/speech` 并播放）或 Trae 的 `SKILL.md` |

`install.py` 是「换电脑后仍然能用」的关键：它复制到 `~/.voiceforge/adapters/<target>/` 后依次探测 `/health`、按 8765→8779 扫端口、必要时 `python -m voiceforge serve` 拉起服务，然后把可用地址写回 `config.json`，最后 `POST /v1/pet/speech` 打开该接入方式的默认播放并试播一句。

`install()` 在本机的落地方式按目标区分：`trae` 走 `traeplugin.install()`；`vpet` 额外改 `Documents/VPetLLM/TTS/settings.json`；其余只写 `~/.voiceforge/adapters/<target>/` 与 `data/install/<target>.json`。解析不到的 `target` 抛 `ValueError`，HTTP 层转成 400 并列出可选值。

## 5.3 声音调试台

页面是 `voiceforge/web/` 下的纯静态文件，由 `server.py` 的 `_static()` 同源托管：

| 路由 | 文件 | 说明 |
|---|---|---|
| `GET /ui`、`/debug` | `index.html` | 单页五个标签 |
| `GET /ui/app.js` | `app.js` | fetch 调用 `/v1/*`，token 加在 Authorization |
| `GET /ui/style.css` | `style.css` | 深色主题，无外部依赖 |
| `GET /`（Accept: text/html） | — | 302 跳到 `/ui`，脚本访问仍返回 JSON 帮助 |

五个标签分别复用现有接口，没有为页面新增合成逻辑：

- 合成调试 → `POST /v1/audio/speech`，读取 `X-Voiceforge-*` 响应头展示后端/情绪/分句/时间戳；情绪参数四滑块以 `emotion_params` 随请求发送，支持单独试听；
- 音色克隆 → `POST /v1/voices/import/upload`（参考音频，可选 `.pth`/`.index`）与 `POST /v1/voices/clone`（角色名检索）；页面默认只保留拖拽区 + 可选名称，音频放入后自动用文件名补名称，并用 `GET /v1/voices/match` 提示可复用的 RVC 权重；角色预设、参考文本、手动上传权重收进「高级选项」；
- 音色转换 → `POST /convert`（multipart：`file` + `voice` + `pitch` + `indexRate` + `protect`）；有 RVC 权重直接换声，只有参考音频时自动转写后用参考音色重新合成，响应头 `X-Voiceforge-Convert-Mode` 标明实际模式；
- 语音识别 → `POST /v1/audio/transcriptions`（multipart：`file` + `language`）；面板顶部用 `GET /v1/asr` 显示 ASR 在线状态、启用命令与日志路径，识别失败按「未启用 / 引擎未起 / 识别失败」给出不同提示；
- 接入 AI 宠物 → `GET /v1/pet/adapters`，展示可复制的配置与接口地址；每张卡片带「开启服务端默认播放」按键，能装插件的卡片另有「安装宠物语音插件」「下载插件包」，分别调用 `POST /v1/pet/package/install` 与 `GET /v1/pet/package.zip?target=`（Trae 卡片沿用 `/v1/pet/trae/*`）。

静态服务只取 `Path(name).name`，不接受子目录和 `..`，避免路径穿越；HTML/JS/CSS 全部 `no-cache`，改完刷新即生效。

## 5.4 音色克隆与转换

RVC 权重无法从一段音频即时训练出来，所以「放音频自动配置 RVC」实现为**自动匹配并复用**，匹配不到就走参考音色：

```text
上传音频（文件名 初音未来.wav）
  → matcher.rank_profiles() 对比档案 id / 名称 / 别名 / 角色描述
  → 命中已有 RVC 档案：/v1/voices/import/upload 带 reuse=<id>
      服务端复制 .pth / .index 到新档案目录（importer 跳过同源去重）
  → 没命中：建成 kind=reference 档案，只保留参考音频
```

`matcher.py` 的 `normalize / score / rank` 同时服务音色检索（`catalog.py`、`clone.py`），`rank_profiles()` 是给 HTTP 用的档案排序：低于 0.3 分不返回，带 RVC 权重的候选加 0.04 分。

`POST /convert` 的分支：

```text
profile.has_model()          → RVC 换声（pitch / indexRate / protect）
profile 只有 ref_audio       → ASR 转写 → app.speak(转写文本, 该音色)
RVC 不可用但档案有 ref_audio → 同上参考音色路径
两者都没有                   → 503，提示先准备权重或参考音频
```

参考路径复用现有 ASR（`asr.py::proxy_transcribe`）和合成管线，因此只还原「说什么」，不保留原始语速和情绪；返回头带 `X-Voiceforge-Transcript`（URL 编码）方便前端展示识别结果。

## 5.5 通用宠物事件桥

CC Switch 管理 16 个 AI 工具，但没有统一宠物 API。`petbridge.py` 把各工具的 Hook/notify/插件事件归一成 7 类：

| 标准事件 | 常见来源 | 情绪 |
|---|---|---|
| session_start | SessionStart | joy |
| prompt | UserPromptSubmit | soft |
| tool | PreToolUse / PostToolUse | soft |
| thinking | reasoning / thinking | soft |
| done | Stop / agent-turn-complete | joy |
| notification | Notification / permission | surprise |
| error | error / failed | sad |
| idle | SessionEnd / idle | sleepy |

流程：

```text
Hook JSON / ?event= / {tool,event,text}
  → 识别事件与正文（Stop 可读 transcript 最后一条 assistant）
  → 生成 140 字以内台词（已有 [emotion] 标记则保留）
  → app.speak 合成 wav
  → play=true 时 winsound / ffplay 异步播放
  → 返回 event/text/backend/bytes/played，可选 audio_base64
```

设计约束：

- `/v1/pet/hook/{tool}` 默认 `play=true`，不返回 `decision`，避免阻塞或改写宿主工具行为；
- `/v1/pet/event` 默认 `play=false`，给远端/插件按需取音频；
- 工具矩阵只声明 `native`、`conditional`、`generic` 三种支持级别，不假设未公开的宠物 API；
- 播放失败不影响返回，`played` 字段会给出真实结果。

各工具配置片段见 [PETS.md](PETS.md)。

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

`EMOTION_STYLES` 目前有 17 种情绪，每种都定义语速、音量、停顿、音高四个参数：

| 情绪 | 标签 | 语速 | 音量 | 停顿 | 音高（半音） |
|---|---|---|---|---|---|
| joy | 开心 | 1.03 | 1.03 | 0.95 | +0.45 |
| sad | 低落 | 0.92 | 0.97 | 1.15 | -0.60 |
| soft | 轻声 | 0.94 | 0.96 | 1.12 | -0.30 |
| excited | 兴奋 | 1.06 | 1.05 | 0.90 | +0.80 |
| shy | 害羞 | 0.95 | 0.98 | 1.08 | +0.25 |
| angry | 生气 | 1.02 | 1.06 | 1.00 | +0.15 |
| surprise | 惊讶 | 1.05 | 1.04 | 0.88 | +0.85 |
| fear | 害怕 | 1.04 | 0.95 | 0.95 | +0.55 |
| disgust | 嫌弃 | 0.98 | 1.01 | 1.02 | -0.25 |
| proud | 得意 | 1.02 | 1.03 | 0.96 | +0.55 |
| confused | 疑惑 | 0.96 | 1.00 | 1.10 | +0.30 |
| sleepy | 困倦 | 0.88 | 0.93 | 1.30 | -0.55 |
| tsundere | 傲娇 | 1.03 | 1.03 | 0.94 | +0.35 |
| love | 心动 | 0.97 | 1.00 | 1.08 | +0.40 |
| panic | 慌张 | 1.08 | 1.05 | 0.85 | +0.70 |
| cold | 冷淡 | 0.99 | 0.98 | 1.06 | -0.15 |
| neutral | 平静 | 1.00 | 1.00 | 1.00 | 0.00 |

`GET /v1/emotions` 直接暴露这份表，页面和第三方客户端不必各维护一份。中文标记通过 `TAG_ALIASES` 归一到同一套 key。

角色语气由 `speech.PERSONAS` 提供 11 种预设（xiaoxiao/companion/lively/calm/cool/cute/energetic/gentle/tsundere/narrator/sleepy），只覆盖 `SpeechConfig` 的韵律与采样字段，不改变后端选择。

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

| 预设 | 听感 | 主要处理 |
|---|---|---|
| off | 原声 | 不变 |
| crisp | 清晰清脆 | 90Hz 高通、300Hz 削减、3.6kHz 存在感 |
| cute | 可爱 | 轻升调 + 高频提亮 |
| deep | 低沉 | 降调 + 低频收敛 |
| chipmunk | 花栗鼠 | 大幅升调 |
| robot | 机器人 | 环形调制 + 频带限制 |
| radio | 电台 | 带通 + 轻失真 |
| alien | 外星人 | 移频 + 金属感 |
| whisper | 耳语 | 切低频 + 保留气声 + 轻混响 |
| child | 童声 | +3.2 半音 + 齿音控制 |
| ethereal | 空灵 | 轻升调 + 合唱 + 较多混响 |
| elder | 长者 | 略降调 + 胸腔厚度 + 高频收敛 |

`GET /v1/voice-changers` 返回预设与当前值；请求级 `voice_changer` 优先于音色档案，档案优先于全局配置。

## 10. 进程与端口

| 服务 | 默认端口 | 管理方式 |
|---|---|---|
| voiceforge HTTP | 8765 | `voiceforge serve` |
| GPT-SoVITS | 5000 | `voiceforge serve` 自动拉起，或 `voiceforge services start --name gptsovits` |
| RVC | 9881 | `voiceforge serve` 自动拉起，或 `voiceforge services start --name rvc` |
| SenseVoice ASR | 9883 | `voiceforge asr enable` 写入配置后随 `voiceforge serve` 自动拉起 |

`AppConfig.__post_init__` 把 `asr.enabled` 同步到 `engines["asr"]`：`enabled=true` 时引擎启用并默认 `autostart=true`，`asr.auto_start=false` 则只允许手动 `POST /v1/engines/start`。自动启动时每个引擎各自一个线程，ASR 不必排在 GPT-SoVITS 模型加载之后。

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

### 新增宠物接入方式

在 `voiceforge/pets.py` 的 `adapters()` 里追加一项，给出 `id`、`name`、`targets`、`summary`、`config` 即可；`/v1/pet/adapters`、`/v1/pet/adapters/{id}` 和调试页会自动列出，无需改路由。

## 12. 测试策略

- 默认使用 mock 后端和临时数据目录，单元测试不依赖网络、模型权重和真实音频设备。
- `tests/test_speech.py`：分句、停顿、韵律、口语填充、时间线、情绪参数覆盖。
- `tests/test_emotion_chat.py`：17 种情绪、中文别名、副语言、强度插值、聊天感、自言自语。
- `tests/test_stream.py`：流式分句、NDJSON、PCM、快速起播、Edge 音色。
- `tests/test_voicefx.py`：12 种变声器预设和 wav 有效性。
- `tests/test_services.py`：VPet 设置补丁、Trae 适配包、服务状态。
- `tests/test_petpack.py`：插件目标归一（AIRI/ChatWaifu 等别名）、包内容、Trae 技能复用、安装落盘与 `speak.py --install` 自动匹配本机地址。
- `tests/test_traeplugin.py`：Trae 技能包内容、安装落盘、`speak.py` 直连 TTS。
- `tests/test_http.py`：HTTP 路由、OpenAI 兼容、通用 `/tts`、Azure SSML、ElevenLabs 兼容、参考音色转换、音色匹配与权重复用、`/ui` 静态页、宠物接入清单、插件包下载/安装、情绪目录。
- `tests/test_compat.py`：SSML、语速/音高/音量、格式别名。
- `tests/test_petbridge.py`：Hook 载荷归一、Claude transcript 兜底、台词截断、工具 id。
- `tests/test_clone_recorder.py`：真实录音（m4a）的参考音频校验、名称留空推导、`/v1/voices/match` 匹配、RVC 权重复用、参考音色转换，以及 ASR 自启并发行为。
- `tests/test_docs.py`：必需文档存在、Markdown 内部链接、Mermaid/代码围栏完整性。
- 当前共 136 项测试，全部通过。CI 使用 `windows-latest` + Python 3.12，安装运行依赖后执行：

```powershell
python -m unittest discover -s tests -v
```

真实 RVC 转换、SenseVoice 识别、参考音频克隆和浏览器验证记录见 [测试记录](TEST-REPORT.md)。

## 13. 安全与隐私

- 服务默认只监听 `127.0.0.1`，不要直接暴露到公网。
- `server.token` 为空时表示不鉴权；需要局域网访问时设置 token，并在客户端加 `Authorization: Bearer <token>`。
- `voiceforge.json` 不应提交真实的云端 API Key；仓库里的 `token`、`base_tts_key`、`rvc_token` 均为空。
- 模型、参考音频、生成的语音可能包含个人信息，默认通过 `.gitignore` 排除。
