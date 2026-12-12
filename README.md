# Voiceforge

给桌宠和 AI 宠物用的本地语音服务：OpenAI 兼容 TTS、17 种情绪、11 种语气、低延迟流式、词级时间戳、变声器、音色克隆/转换、语音识别，以及一个开箱即用的声音调试台。

[![tests](https://github.com/YZMyyxhsshly520/voiceforge/actions/workflows/tests.yml/badge.svg)](https://github.com/YZMyyxhsshly520/voiceforge/actions/workflows/tests.yml)
[![license](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![python](https://img.shields.io/badge/python-3.10%2B-3776AB.svg)](https://www.python.org/)

## 项目定位

- **一个端口接所有桌宠**：OpenAI、GPT-SoVITS、Azure SSML、ElevenLabs、通用 `/tts` 共用 `8765`。
- **本地优先**：克隆/转换/识别都在本机完成；Edge TTS 只作为没有本地引擎时的拟人兜底。
- **渐进降级**：`GPT-SoVITS → Edge → mock`，任一引擎故障都不会让请求空响；RVC 作为可选增强，加入 `backend.chain` 即启用。
- **可视化调声**：打开 `/ui` 就能试听、克隆音色、做 RVC 转换和语音识别，不用另起前端。

## 功能一览

| 能力 | 说明 |
|---|---|
| OpenAI 兼容 TTS | `POST /v1/audio/speech`，支持 `stream=true` 的 NDJSON / PCM |
| 多协议兼容 | `/tts`、`/api/tts`、Azure SSML、ElevenLabs、`/voice` 列表 |
| 情绪系统 | 17 种情绪，内置语速/音量/停顿/音高参数，支持中文标记与 `emotion_strength` |
| 语气预设 | 11 种角色语气：自然、陪伴、活泼、治愈、傲娇、旁白、睡前… |
| 副语言 | `[laugh] [sigh] [breath] [gasp] [sniff] [scream] [hmph]` 等 14 种 |
| 流式同步 | 逐句合成、首句快速起播，`words[{text,start,end}]` 驱动字幕/口型 |
| 变声器 | 12 种预设：清晰、可爱、低沉、机器人、电台、童声、空灵、长者… |
| 音色档案 | RVC 权重、参考音频、Edge 内置音色、社区音色包、zip 导入导出 |
| 音色克隆/转换 | 参考音频零样本建档，自动匹配已有 RVC 权重；`/convert` 有 RVC 用 RVC，没有则走「识别 → 参考音色合成」 |
| 语音识别 | `/v1/audio/transcriptions` 代理本地 SenseVoice；启用后随主服务自动启动；`GET /v1/asr` 自查状态与修复指引 |
| 自言自语 | 12 类事件的内置台词，可直接合成 |
| AI 宠物接入 | `/v1/pet/manifest`、`/v1/pet/adapters`，含 Trae 宠物语音技能包（安装后助手每轮回复自动调用本机 TTS） |
| 通用宠物语音插件包 | `/v1/pet/packages`、`/v1/pet/package.zip?target=`、`/v1/pet/package/install`：一份包覆盖 OpenAI 兼容 / VPet / my-neuro / Coopanion / 通用 HTTP / Trae，包内 `install.py` 在下载它的电脑上自动匹配 TTS 地址 |
| 通用宠物事件桥 | `/v1/pet/hook/{tool}`、`/v1/pet/event`，覆盖 CC Switch 管理的 16 个 AI 工具与常见桌宠 |
| 声音调试台 | `/ui` 同源页面：试听、克隆、转换、识别、接入指引 |

## 架构

```mermaid
flowchart LR
    subgraph Clients[桌宠 / 调试入口]
        Pet[Trae 宠物 / VPet / AIRI / my-neuro]
        UI[声音调试台 /ui]
    end

    subgraph Service[Voiceforge :8765]
        API[HTTP API<br/>OpenAI + 通用协议]
        Text[文本与韵律<br/>emotion.py + speech.py]
        Engine[合成引擎<br/>backends/engine.py]
        Audio[变声与后处理<br/>voicefx + fx + humanize]
        Store[(音色档案<br/>data/voices)]
    end

    subgraph Local[本地推理]
        GSV[GPT-SoVITS :5000]
        RVC[RVC :9881]
        ASR[SenseVoice :9883]
    end

    Edge[Edge TTS<br/>在线兜底]

    Pet --> API
    UI --> API
    API --> Store
    API --> Text --> Engine
    Engine --> GSV
    Engine --> RVC
    Engine --> Edge
    GSV --> Audio --> API
    RVC --> Audio
    Edge --> Audio
    API --> ASR
    API -->|wav / mp3 / NDJSON| Pet
```

更完整的系统上下文、请求生命周期、流式协议和扩展点见 [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)。

## 快速开始

### 环境要求

- Python 3.10+（开发与验证使用 3.14）
- ffmpeg（mp3/wav 转换、响度归一）
- 可选：GPT-SoVITS、RVC、FunASR，分别用于克隆、转换和识别

### 安装

```powershell
git clone https://github.com/YZMyyxhsshly520/voiceforge.git
cd voiceforge

py -3.14 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -U pip
pip install -r requirements.txt
```

也可以按包安装，获得 `voiceforge` 命令：

```powershell
pip install -e .
```

### 启动

```powershell
python -m voiceforge serve
# 或安装后：
voiceforge serve

# 只启动 HTTP 服务，不拉起推理引擎
voiceforge serve --no-engines
```

默认监听 `http://127.0.0.1:8765`：

| 入口 | 地址 |
|---|---|
| OpenAI 兼容前缀 | `http://127.0.0.1:8765/v1` |
| 声音调试台 | `http://127.0.0.1:8765/ui` |
| AI 宠物接入清单 | `http://127.0.0.1:8765/v1/pet/manifest` |
| 健康检查 | `http://127.0.0.1:8765/health` |

### 第一次使用（让桌宠说话）

1. 打开 `http://127.0.0.1:8765/ui`，切到「接入 AI 宠物」，找到你的桌宠卡片；
2. 点「安装宠物语音插件」：Trae 写入技能目录，VPet 改自己的 `settings.json`，其余目标写到 `~/.voiceforge/adapters/<target>/`；
3. 按卡片里的提示把 `Base URL` / `API Key` / `Voice` 填进桌宠；不能填地址的（如 Trae 宠物）直接用生成的 `speak.py` 出声；
4. 验证一次：

```powershell
py -3 "$env:USERPROFILE\.voiceforge\speak.py" "测试一下语音通道"
```

返回 `"played": true` 且本机听到声音即接通；换电脑后在插件目录跑一次 `install.py`（或 `speak.py --install`），会自动匹配那台电脑的 TTS 地址。

Trae 宠物的完整步骤（TTS 地址字段、逐项验证、失败对照）见 [docs/TRAE-TTS.md](docs/TRAE-TTS.md)；其他桌宠的粘贴位置见 [docs/PETS.md](docs/PETS.md#7-通用宠物语音插件包)。

### 运行测试

```powershell
python -m unittest discover -s tests -v
```

当前 164 项测试，默认使用 mock 后端，不依赖模型权重和外部网络。

完整的安装、引擎管理、调试台操作和故障排查见 [docs/RUNBOOK.md](docs/RUNBOOK.md)。

## 声音调试台

启动服务后打开 `http://127.0.0.1:8765/ui`，页面与服务同源，无需配置 CORS：

| 标签页 | 能做什么 |
|---|---|
| 合成调试 | 文本、音色、语气、情绪、语速、音高、音量、情绪强度、口语填充、变声器；情绪参数四滑块可微调并单独试听 |
| 音色克隆 | 只需拖入参考音频（3–10 秒），名称可留空自动用文件名；本地有同名 RVC 权重会自动复用，其余收进「高级选项」 |
| 音色转换 | 上传源音频选目标音色：有 RVC 权重直接换声，只有参考音频时自动走「识别 → 参考音色合成」，页面会标注实际模式 |
| 语音识别 | 上传音频转文字，可一键把结果送回合成调试 |
| 接入 AI 宠物 | 列出 Trae、VPet、通用桌宠的配置与接口；每张卡片可一键安装/下载宠物语音插件（Trae 装技能，其余写 `~/.voiceforge/adapters`），并复制配置 |

![声音调试台 · 合成调试](docs/images/ui-synth.png)

五个标签页的界面截图与逐项功能说明见 [docs/UI.md](docs/UI.md)。

服务端设置 `server.token` 后，在页面顶部填入 token 即可（保存在浏览器 localStorage）。

## HTTP API

核心接口：

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/v1/audio/speech` | OpenAI 兼容合成；`stream=true` 可流式 |
| POST | `/v1/audio/plan` | 只返回分句/停顿/语速/情绪计划 |
| POST | `/v1/audio/transcriptions` | OpenAI 兼容语音识别 |
| GET | `/v1/asr` | ASR 状态、修复指引、日志路径与启用命令 |
| GET/POST | `/tts`、`/api/tts`、`/v1/tts` | 通用桌宠协议，字段自动归一 |
| POST | `/cognitiveservices/v1` | Azure SSML 兼容 |
| POST | `/v1/text-to-speech/{voice_id}` | ElevenLabs 兼容 |
| GET | `/v1/voices`、`/voice`、`/voices` | 音色列表 |
| GET | `/v1/voices/match?q=` | 按文件名/角色名匹配已有音色，返回是否带 RVC 权重 |
| POST | `/v1/voices/import/upload` | 上传参考音频/权重建档；带 `reuse=<id>` 时复用该音色的 RVC 权重 |
| POST | `/v1/voices/clone` | 按角色名检索并建档 |
| POST | `/convert` | 音色转换：有 RVC 走 RVC，只有参考音频时自动转写后用参考音色重新合成 |
| GET | `/v1/emotions` | 17 种情绪及其参数 |
| GET | `/v1/personas` | 11 种角色语气 |
| GET | `/v1/voice-changers` | 12 种变声器 |
| GET | `/v1/edge-voices` | 14 个 Edge 中文音色 |
| GET | `/v1/pet/manifest` | AI 宠物接入清单 |
| GET | `/v1/pet/adapters` | 各宠物/协议接入方式 |
| GET/POST | `/v1/pet/speech` | 各接入方式的服务端默认播放开关；开启时立即试播 |
| GET | `/v1/pet/trae/plugin.zip` | 下载 Trae 宠物语音技能包（含 SKILL.md、speak.py 与本机 TTS 地址） |
| POST | `/v1/pet/trae/install` | 把 Trae 宠物语音技能安装到本机并写入 TTS 地址、打开默认播放 |
| GET | `/v1/pet/packages` | 通用宠物语音插件包清单：openai / vpet / my-neuro / coopanion / generic / trae |
| GET | `/v1/pet/package.zip?target=` | 下载指定目标的插件包；包内地址按请求 Host 生成，`install.py` 换电脑后会自动重探 |
| POST | `/v1/pet/package/install` | 安装到本机：`{target,voice}`；Trae 写技能、VPet 改 settings.json、其余写 `~/.voiceforge/adapters` |
| GET | `/v1/pet/tools` | CC Switch 16 个 AI 工具 + 常见桌宠的接入矩阵 |
| POST | `/v1/pet/event` | 通用宠物事件：台词 + 可选音频 |
| POST | `/v1/pet/hook/{tool}` | Hook/notify 入口，接受原始事件 JSON 并播放 |
| GET | `/ui` | 可视化声音调试台 |

最小合成示例：

```powershell
curl.exe -X POST http://127.0.0.1:8765/v1/audio/speech `
  -H "Content-Type: application/json" `
  -d '{\"input\":\"[joy]早上好！[laugh]今天也要一起加油。\",\"voice\":\"桌宠助理-晓晓\",\"response_format\":\"wav\"}' `
  --output reply.wav
```

常用响应头：

- `X-Voiceforge-Backend`：实际后端
- `X-Voiceforge-Emotion`：检测/指定情绪
- `X-Voiceforge-Segments`：分句数
- `X-Voiceforge-Words`：词级时间戳数量
- `X-Voiceforge-Note`：降级、变声器、后处理说明
- `X-Voiceforge-Convert-Mode`：`/convert` 的实际模式（`reference` 表示参考音色重合成）
- `X-Voiceforge-Transcript`：参考模式下的识别文本（URL 编码）

流式事件字段、协议细节和全部路由见 [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) 与 `GET /` 的 JSON 帮助。

## 接入桌宠与 AI 宠物

| 宠物 / 客户端 | 推荐接法 |
|---|---|
| Trae 宠物（悬浮球 / TRAE Pets） | 安装 VoiceForge 宠物语音技能：助手每轮回复后调用本机 TTS 并播放（宠物本身只有语音输入，没有语音输出开关） |
| VPet | `voiceforge install --plugin vpet --apply`，或接入页点「安装宠物语音插件」 |
| AIRI、Amica、SillyTavern、my-neuro | BaseUrl `http://127.0.0.1:8765/v1`，或下载 `?target=openai` 插件包 |
| 只支持 `GET /tts?text=` 的轻量桌宠 | `http://127.0.0.1:8765/tts?text=你好&format=wav`，或 `?target=generic` 插件包 |
| Coopanion | OpenAI TTS 或 cortico `POST /convert`，或 `?target=coopanion` 插件包 |

### 通用宠物语音插件包

所有目标共用一套生成逻辑，下载地址带 `target`：

```text
GET /v1/pet/package.zip?target=openai     # AIRI / Amica / SillyTavern / my-neuro …
GET /v1/pet/package.zip?target=vpet
GET /v1/pet/package.zip?target=generic    # ChatWaifu / AI-vtuber / 脚本
GET /v1/pet/package.zip?target=coopanion
GET /v1/pet/package.zip?target=my-neuro
GET /v1/pet/package.zip?target=trae       # 等同于 /v1/pet/trae/plugin.zip
```

包里有 `voiceforge-pet.json`（这台电脑的 TTS 地址、密钥、默认音色、请求体模板）、`speak.py`（直连 `/v1/audio/speech` 并播放）、`install.py` 和 `README.md`。**换一台电脑后先运行 `python install.py`**：它会探测那台电脑的 VoiceForge 地址、必要时后台拉起服务、写回 `config.json`、打开对应接入方式的默认播放并试播一句，不需要手改地址。

仓库里的 [packages/](packages/README.md) 是同一份生成结果（占位地址 `127.0.0.1:8765`），可以直接从 GitHub 取用；本机生成的包带真实地址。

Trae 官方宠物目前只提供「语音输入」，没有语音输出设置，也没有可填的 TTS 地址。VoiceForge 通过 Trae 技能（Skill）给助手接上声音：

- `POST /v1/pet/trae/install`：把技能装进本机 `~/.trae-cn/skills/voiceforge-pet`，同时写入本机 TTS 地址、默认音色并打开服务端默认播放；
- `GET /v1/pet/trae/plugin.zip`：下载技能包，换一台电脑后上传到 Trae（设置 → 技能与命令 → 导入），首次运行会自动探测该电脑的 VoiceForge 地址；
- 技能内的 `resources/speak.py` 直接请求 `/v1/audio/speech` 并在本机播放，不依赖服务端音频设备。

Trae 的完整接入与验证步骤（装插件、配置 `~/.voiceforge/config.json` 里的 TTS 地址、`played=true` 校验与失败对照）见 [docs/TRAE-TTS.md](docs/TRAE-TTS.md)。各目标的粘贴位置、自动配置细节与边界见 [docs/PETS.md](docs/PETS.md#7-通用宠物语音插件包)。配置样例见 [adapters/trae-pet.json](adapters/trae-pet.json)，也可以访问 `/v1/pet/adapters/trae` 动态生成。

### CC Switch 与多工具宠物

CC Switch 本身是供应商切换器，没有统一宠物 API；它管理的 16 个 AI 工具各自有 Hook、notify、插件或 MCP。Voiceforge 提供统一事件桥：

- `POST /v1/pet/hook/{tool}`：接收 Claude Code / Codex 等工具的原始事件 JSON，自动识别 `done`、`notification`、`error` 等事件；
- `POST /v1/pet/event`：给插件、MCP、脚本用的标准入口；
- `GET /v1/pet/tools`：返回工具矩阵与每个工具的接入方式；
- `voiceforge hook <tool>`：命令行桥接，读 stdin/参数并转发。

完整矩阵、各工具配置片段和事件字段见 [docs/PETS.md](docs/PETS.md)。

卡片底部的「开启服务端默认播放」只影响服务端：打开后，该接入方式收到的事件在未传 `play` 时会在服务端播放，状态保存在 `data/pet_speech.json`（`GET/POST /v1/pet/speech`）。它不会让 Trae 宠物本身获得语音能力——Trae 需要点同一张卡片里的「安装宠物语音技能」。详细步骤见 [docs/RUNBOOK.md](docs/RUNBOOK.md#trae-宠物语音技能)。

## 配置

主配置 `voiceforge.json`，常用项：

```json
{
  "server": {"host": "127.0.0.1", "port": 8765, "token": ""},
  "backend": {
    "chain": ["gptsovits", "edge", "mock"],
    "gptsovits_url": "http://127.0.0.1:5000",
    "rvc_url": "http://127.0.0.1:9881"
  },
  "speech": {
    "persona": "xiaoxiao",
    "emotion_strength": 0.65,
    "oral": 0.38,
    "voice_changer": "crisp"
  },
  "asr": {
    "enabled": true,
    "auto_start": true,
    "url": "http://127.0.0.1:9883"
  }
}
```

`asr.enabled` 是语音识别的总开关：设为 `true` 后，`voiceforge serve` 会把它和 GPT-SoVITS / RVC 一起在后台拉起（`auto_start: false` 则只允许手动启动）。

优先级：

```text
请求参数 > 音色档案 params > voiceforge.json > 代码默认值
```

## 项目结构

```text
voiceforge/
  server.py          HTTP API、OpenAI/通用协议兼容、流式、静态页面
  pets.py            AI 宠物接入清单（Trae / VPet / 通用）
  petpack.py         通用宠物语音插件包（openai/vpet/my-neuro/coopanion/generic/trae）
  traeplugin.py      Trae 宠物语音技能（SKILL.md + speak.py + 自动配置）
  petbridge.py       通用宠物事件桥（hook 归一、台词、播放）
  web/               声音调试台（/ui，无构建、无外部依赖）
  backends/          合成引擎与降级
    engine.py        分句、合成、变声、后处理、时间戳
    gptsovits.py     GPT-SoVITS
    rvc.py           RVC
    edge.py          Edge TTS + 14 个中文音色
    mock.py          提示音兜底
  emotion.py         17 种情绪、别名、副语言标记
  speech.py          文本清理、分句、韵律、11 种语气、口语填充
  compat.py          SSML / 表单 / 字段归一
  voicefx.py         12 种变声器预设
  fx.py              pedalboard 变调/混响/限幅
  humanize.py        ffmpeg EQ / 压缩 / 响度
  murmur.py          自言自语/吐槽
  store.py           音色档案存储
  services.py        推理引擎进程管理
  asr.py             语音识别代理
  cli.py             命令行
tests/               单元测试、HTTP 测试与文档检查（164 项）；tests/fixtures 放真实录音样例
adapters/            AIRI / my-neuro / Coopanion / Trae 接入示例
packages/            生成好的宠物语音插件包（Trae 技能包、OpenAI 兼容包；地址为占位值）
docs/                架构、运行说明、需求对照、测试记录、宠物接入
data/install/        插件安装模板（模型与生成音频不入库）
tools/asr_server.py  本地 SenseVoice 桥接
```

## 文档

| 文档 | 内容 |
|---|---|
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | 架构图、请求生命周期、流式协议、模块职责、扩展点 |
| [docs/RUNBOOK.md](docs/RUNBOOK.md) | 安装、启动、验证、引擎管理、调试台、故障排查 |
| [docs/REQUIREMENTS.md](docs/REQUIREMENTS.md) | 需求对照表：需求 → 实现 → 验证 |
| [docs/PETS.md](docs/PETS.md) | CC Switch/多工具宠物接入、事件归一、各工具配置片段、通用插件包 |
| [docs/TRAE-TTS.md](docs/TRAE-TTS.md) | Trae 宠物接入：装插件、配置 TTS 地址、验证语音输出与排障 |
| [docs/UI.md](docs/UI.md) | 声音调试台导览：五个标签页截图与功能说明 |
| [docs/TEST-REPORT.md](docs/TEST-REPORT.md) | 自动化测试、真实接口、浏览器验证与 CI 记录 |

## 数据与模型

仓库只包含代码、文档和接入模板，不包含：

- `data/asr/modelscope/` 下的 SenseVoice 模型
- `data/voices/` 下的 `.pth` / `.index` 音色模型
- `data/work/` 下的试听音频和日志

首次使用 GPT-SoVITS / RVC / ASR 时，按 `voiceforge doctor` 的提示准备本地引擎，或只用 Edge TTS 快速体验。

## 常见问题

**没有声音 / 返回 503？**

运行 `voiceforge doctor`，确认 `edge: true` 或本地引擎端口正常；Edge TTS 需要联网。

**声音发闷、有重低音？**

使用 `voiceforge changer crisp`；它会切掉 90Hz 以下、轻削 300Hz 浑浊并抬 3.6kHz 存在感。

**切换变声器后还是旧声音？**

关闭桌宠的 TTS 缓存；VPet 可用 `voiceforge install --plugin vpet --apply` 自动关闭。

**桌宠装了插件还是不出声？**

先跑 `py -3 "$env:USERPROFILE\.voiceforge\speak.py" --status`，`reachable: true` 说明地址通；再念一句看返回的 `played`。常见原因（token、端口、本机没有播放器、系统音量）与处理方式见 [docs/TRAE-TTS.md](docs/TRAE-TTS.md#56-常见失败对照)。

**流式有文字但没有时间戳？**

Edge 后端返回精确 `WordBoundary`；GPT-SoVITS/RVC 没有词级时间戳时，服务会按文本长度估算。

## License

[MIT](LICENSE)
