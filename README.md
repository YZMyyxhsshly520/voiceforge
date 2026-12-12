# Voiceforge

给桌宠用的本地语音服务：OpenAI 兼容 TTS、情绪标记、逐句流式、词级时间戳、变声器和自言自语。

[![tests](https://github.com/YZMyyxhsshly520/voiceforge/actions/workflows/tests.yml/badge.svg)](https://github.com/YZMyyxhsshly520/voiceforge/actions/workflows/tests.yml)
[![license](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![python](https://img.shields.io/badge/python-3.10%2B-3776AB.svg)](https://www.python.org/)

## 特性

- OpenAI 兼容接口：`POST /v1/audio/speech`，可直接接入 VPet、AIRI、my-neuro 等桌宠/语音前端。
- 多后端链路：`GPT-SoVITS → RVC → Edge TTS → mock`，任意后端不可用时自动降级。
- 情绪控制：17 种情绪可内嵌切换：`[joy] [sad] [soft] [excited] [shy] [angry] [surprise] [fear] [disgust] [proud] [confused] [sleepy] [tsundere] [love] [panic] [cold] [neutral]`，支持中文标记（`[开心]`、`[傲娇]`、`[困倦]`…）。
- 情绪参数：每种情绪自带语速、音量、停顿、音高倍率，`emotion_strength` 控制偏离平静的程度；`GET /v1/emotions` 可直接读取。
- 角色语气：`xiaoxiao / companion / lively / calm / cool / cute / energetic / gentle / tsundere / narrator / sleepy` 共 11 种预设。
- 副语言标记：`[laugh] [sigh] [breath] [cough] [tsk] [hum] [cry] [yawn] [gasp] [sniff] [scream] [hmph]`。
- 情绪强度：`emotion_strength` 控制语速、音高、停顿偏离平静的程度。
- 聊天感：`oral` 控制「嗯、那个、诶」和笑声等口语填充。
- 低延迟流式：按句合成、首句快速起播；NDJSON 事件带 `words[{text,start,end}]`，可直接做字幕/口型同步。
- 变声器：`off / crisp / cute / deep / chipmunk / robot / radio / alien / whisper / child / ethereal / elder`。
- 自言自语/吐槽：`/v1/pet/murmur` 提供 12 类事件的内置台词。
- 音色档案：支持 GPT-SoVITS/RVC 模型、参考音频、Edge 内置音色和社区音色包。
- 可视化调试台：打开 `/ui` 即可试听调参、上传参考音频克隆音色、做 RVC 音色转换和本地语音识别。
- AI 宠物接入：`/v1/pet/manifest` 和 `/v1/pet/adapters` 给出 Trae 宠物、VPet、通用桌宠的一页式接入清单。
- 纯本地运行：除 Edge TTS 外不依赖云服务；Edge 只作为离线引擎不可用时的拟人兜底。

## 架构

```mermaid
flowchart LR
    C[Trae 宠物 / VPet / AIRI / my-neuro] -->|OpenAI TTS / HTTP| S[HTTP API<br/>voiceforge/server.py]
    U[声音调试台<br/>/ui] -->|同源 API| S
    S --> P[文本处理<br/>emotion.py + speech.py]
    P --> E[SynthEngine<br/>backends/engine.py]
    E --> G[GPT-SoVITS]
    E --> R[RVC]
    E --> D[Edge TTS]
    E --> M[mock]
    G --> V[变声器 voicefx.py]
    R --> V
    D --> V
    M --> V
    V --> F[后处理<br/>fx.py + humanize.py]
    F --> S
    S -->|wav / mp3 / NDJSON| C
```

更完整的数据流、配置优先级和扩展点见 [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)。

## 快速开始

### 1. 环境要求

- Python 3.10+（开发和验证使用 3.14）
- ffmpeg（用于 mp3/wav 转换、响度归一；没有时 Edge 的 mp3 无法转 wav）
- 可选：GPT-SoVITS、RVC、FunASR，分别用于音色克隆、音色转换和语音识别

### 2. 安装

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

### 3. 启动

```powershell
python -m voiceforge serve
# 或安装后：
voiceforge serve
```

默认监听 `http://127.0.0.1:8765`，OpenAI 兼容前缀是 `/v1`，声音调试台是 `http://127.0.0.1:8765/ui`。

```powershell
voiceforge doctor     # 检查后端端口、ffmpeg、Edge 可用性
voiceforge voices     # 查看音色档案
```

浏览器直接打开 `http://127.0.0.1:8765` 会自动跳到调试台；脚本和桌宠访问 `/` 仍然拿到 JSON 帮助。

### 4. 运行测试

```powershell
python -m unittest discover -s tests -v
```

测试默认使用 mock 后端，不依赖网络和模型权重。

## 命令行

| 命令 | 用途 |
|---|---|
| `voiceforge init` | 写一份默认 `voiceforge.json` |
| `voiceforge serve` | 启动 HTTP 服务，并按配置自动拉起推理引擎 |
| `voiceforge doctor` | 自检后端端口、ffmpeg、Edge 和检索源 |
| `voiceforge voices` | 列出音色档案 |
| `voiceforge say "你好"` | 试听一句，默认逐句流式打印耗时 |
| `voiceforge say "你好" -o out.wav` | 输出整段 wav |
| `voiceforge plan "你好"` | 只预览分句、停顿、语速、情绪，不合成 |
| `voiceforge changer` | 查看变声器预设和当前值 |
| `voiceforge changer robot` | 切换默认音色的变声器 |
| `voiceforge murmur tease --speak` | 生成一条吐槽并合成 |
| `voiceforge install --plugin vpet` | 生成 VPet 接入配置；加 `--apply` 直接改插件设置 |
| `voiceforge services status` | 查看 GPT-SoVITS/RVC/ASR 进程 |
| `voiceforge asr status` | 查看本地 SenseVoice 状态 |
| `voiceforge clone "角色名"` | 检索并自动建立音色档案 |
| `voiceforge import ...` | 手动导入模型/参考音频 |
| `voiceforge export ...` | 导出可分享的音色包 |

## HTTP API

### 基本合成

```powershell
curl.exe -X POST http://127.0.0.1:8765/v1/audio/speech `
  -H "Content-Type: application/json" `
  -d '{\"input\":\"[joy]早上好！[laugh]今天也要一起加油。\",\"voice\":\"桌宠助理-晓晓\",\"response_format\":\"wav\",\"emotion_strength\":0.65,\"oral\":0.38,\"voice_changer\":\"crisp\"}' `
  --output reply.wav
```

响应头包含：

- `X-Voiceforge-Backend`：实际使用的后端
- `X-Voiceforge-Emotion`：检测/指定的情绪
- `X-Voiceforge-Segments`：分句数量
- `X-Voiceforge-Words`：词级时间戳数量
- `X-Voiceforge-Note`：变声器、后处理、降级等说明

### 流式 + 文本语音同步

```json
{
  "input": "第一句。第二句！",
  "voice": "桌宠助理-晓晓",
  "stream": true,
  "stream_format": "ndjson"
}
```

每行一个 JSON 事件：

```json
{
  "index": 0,
  "text": "第一句。",
  "emotion": "neutral",
  "tags": [],
  "pause": 0.26,
  "speed": 1.03,
  "words": [{"text": "第一", "start": 0.17, "end": 0.72}],
  "audio": "<base64 wav>",
  "elapsed": 2.62
}
```

`stream_format=pcm` 时返回裸 16-bit PCM，响应头带采样率和声道数；需要字幕/口型同步时优先用 `ndjson`。

### 其他接口

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/health` | 服务、后端、引擎状态 |
| GET | `/ui` | 可视化声音调试台 |
| GET | `/v1/pet/manifest` | AI 宠物接入清单（TTS/STT/克隆/转换地址） |
| GET | `/v1/pet/adapters` | 接入方式：trae / openai / vpet / generic / coopanion |
| GET | `/v1/personas` | 角色语气预设 |
| GET | `/v1/emotions` | 情绪参数（语速/音量/停顿/音高） |
| GET | `/v1/edge-voices` | Edge 中文音色列表 |
| GET | `/v1/voice-changers` | 变声器预设列表 |
| POST | `/v1/audio/plan` | 只返回分句/停顿/语速/情绪计划 |
| POST | `/v1/pet/murmur` | 自言自语/吐槽，可带 `speak: true` |
| POST | `/v1/audio/transcriptions` | OpenAI 兼容 ASR（需启用本地 SenseVoice） |

## 兼容其他桌宠

除了 OpenAI 协议，服务还内置了桌宠圈常见的几种接口，同一个端口即可切换：

| 协议 / 客户端 | 接口 |
|---|---|
| OpenAI TTS（VPet、AIRI、SillyTavern 等） | `POST /v1/audio/speech` |
| GPT-SoVITS / Edge TTS / 通用 `text=` 客户端 | `GET/POST /tts`、`/api/tts`、`/v1/tts` |
| Azure Speech | `POST /cognitiveservices/v1`（SSML） |
| ElevenLabs | `POST /v1/text-to-speech/{voice_id}`、`/stream` |
| 音色列表 | `GET /voice`、`/voices`、`/api/voices`、`/v1/audio/voices` |

通用接口同时接受 JSON、`application/x-www-form-urlencoded`、`multipart/form-data` 和 URL 查询参数，字段名会自动归一：

| 用途 | 可用字段 |
|---|---|
| 文本 | `text`、`input`、`message`、`content`、`prompt`、`ssml` |
| 音色 | `voice`、`voice_id`、`speaker`、`speaker_id` |
| 格式 | `format`、`response_format`、`media_type`、`audio_format`、`output_format` |
| 语速 | `speed`、`rate`、`speed_ratio`、`time_scale`（支持 `+10%`） |
| 音高 | `pitch`、`pitch_shift`（支持 `+2Hz`、`+2st`） |
| 音量 | `volume`、`gain`、`loudness`（支持 `+2dB`） |

示例：

```powershell
# GET，最简单
curl.exe "http://127.0.0.1:8765/tts?text=你好呀&voice=zh-CN-XiaoxiaoNeural&format=wav" --output hello.wav

# POST 表单，兼容 Edge TTS / ChatWaifu 风格
curl.exe -X POST http://127.0.0.1:8765/api/tts `
  -H "Content-Type: application/x-www-form-urlencoded" `
  --data-urlencode "text=你好呀" --data-urlencode "speaker=alloy" --data-urlencode "media_type=mp3" `
  --output hello.mp3

# Azure SSML
curl.exe -X POST http://127.0.0.1:8765/cognitiveservices/v1 `
  -H "Content-Type: application/ssml+xml" `
  -H "X-Microsoft-OutputFormat: riff-24khz-16bit-mono-pcm" `
  --data-binary "@ssml.xml" --output azure.wav

# ElevenLabs 风格
curl.exe -X POST http://127.0.0.1:8765/v1/text-to-speech/alloy `
  -H "Content-Type: application/json" `
  -d '{\"text\":\"你好呀\"}' --output eleven.mp3
```

`ref_audio_path` 会尝试匹配已有的音色档案；匹配不到时使用默认音色，不会让请求失败。所有接口都带 CORS 头，浏览器里的桌宠前端可以直接调用。

## 声音调试台

启动服务后打开 `http://127.0.0.1:8765/ui`，页面和服务同源，不需要另起前端或配 CORS。四个标签页对应四项调试：

| 标签页 | 能做什么 | 调用接口 |
|---|---|---|
| 合成调试 | 改文本、音色、语气、情绪、语速、音高、音量、变声器并即时试听，显示实际后端与词级时间戳数量 | `POST /v1/audio/speech` |
| 音色克隆 | 上传 3–10 秒参考音频建音色档案（可同时上传 RVC 的 `.pth`/`.index`），或按角色名检索后建档 | `POST /v1/voices/import/upload`、`GET /v1/voices/search`、`POST /v1/voices/clone` |
| 音色转换 | 上传源音频，选目标音色和 pitch/索引占比/清辅音保护，直接播放结果 | `POST /convert` |
| 语音识别 | 上传音频转文字，一键把识别结果送回合成的文本框 | `POST /v1/audio/transcriptions` |

如果服务端设了 `server.token`，在页面顶部的「访问 token」里填一次即可（保存在浏览器本地）。识别和 RVC 转换需要对应引擎在线：

```powershell
voiceforge asr enable --yes          # 拉起本地 SenseVoice（9883）
voiceforge services start --name rvc # 拉起 RVC（9881）
```

## 接入 AI 宠物（含 Trae）

访问 `GET /v1/pet/manifest` 可以拿到机器可读的一页式清单，访问 `GET /v1/pet/adapters` 能看到按可用性排序的接入方式。

### Trae 宠物

Trae 的桌面宠物（悬浮球 / TRAE Pets）目前没有公开的「自定义 TTS 输出接口」。按你能改到的位置，从高到低有三种接法：

| 方式 | 适用 | 填什么 |
|---|---|---|
| 自定义 TTS 地址 | 宠物或插件设置里能填 TTS/STT 地址 | BaseUrl `http://127.0.0.1:8765/v1`，ApiKey `voiceforge`，Voice 留空用默认音色 |
| TRAE Work + Skill / Hooks | 宠物由 Skill、Hooks 或本地工具驱动 | 在 Skill 里请求 `POST http://127.0.0.1:8765/v1/audio/speech`，把返回音频交给播放器 |
| 语音输入 | 想让宠物「听见」 | STT 地址 `http://127.0.0.1:8765/v1/audio/transcriptions`（需先启用 ASR） |

Skill / Hooks 里最小的一步调用：

```powershell
Invoke-RestMethod -Method Post http://127.0.0.1:8765/v1/audio/speech `
  -ContentType application/json `
  -Body '{"input":"[joy]主人回来啦！[laugh]今天想先做哪件事？","voice":"桌宠助理-晓晓"}' `
  -OutFile reply.wav
```

想让宠物边说话边做口型，改用 `stream=true&stream_format=ndjson`，按每个事件的 `words[{text,start,end}]` 驱动动画。页面里的「接入 AI 宠物」标签会把这些配置、curl 示例和接口地址直接列出来，可一键复制。

### 其他宠物

| 宠物 | 建议接法 |
|---|---|
| VPet | `voiceforge install --plugin vpet --apply`，或手动填 OpenAI 四项 |
| AIRI / my-neuro / SillyTavern | BaseUrl `http://127.0.0.1:8765/v1` |
| 只支持 `GET /tts?text=` 的轻量桌宠 | `http://127.0.0.1:8765/tts?text=你好&format=wav` |
| Coopanion | OpenAI TTS，或 cortico 的 `POST /convert` |

## 情绪与变声器

### 情绪标记

```text
[joy]今天真开心！[laugh]不过…[sad]想到要分别，还是有点舍不得。
```

标记只影响其后的文本，直到下一个情绪标记。`[laugh]` 会念出「哈哈」，`[breath]` 会变成停顿；`[gasp]`、`[sniff]`、`[scream]`、`[hmph]` 会念出对应的感叹词。中文标记同样可用，例如 `[开心]`、`[傲娇]`、`[困倦]`、`[心动]`。

每种情绪都带一组可调参数，`emotion_strength ∈ [0, 1.5]` 控制这些偏离平静的程度（0 接近平铺，1 为完整情绪）：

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

`GET /v1/emotions` 返回同一份参数，调试页选中情绪后会直接显示；请求里的 `emotion` 可以指定整段基准情绪，文本里的标记仍然优先。

### 语气预设

| 预设 | 听感 |
|---|---|
| `xiaoxiao` | 自然灵动（Edge 晓晓默认） |
| `companion` | 温柔陪伴 |
| `lively` | 活泼元气 |
| `calm` | 平静治愈 |
| `cool` | 清冷克制 |
| `cute` | 软萌可爱 |
| `energetic` | 元气满满 |
| `gentle` | 温柔治愈 |
| `tsundere` | 傲娇别扭 |
| `narrator` | 叙事旁白 |
| `sleepy` | 睡前低语 |

```powershell
voiceforge say "晚安，做个好梦。" --persona sleepy --emotion soft
```

### 变声器

| 预设 | 听感 |
|---|---|
| `off` | 原声 |
| `crisp` | 清晰清脆，默认 |
| `cute` | 可爱，轻微升调 |
| `deep` | 低沉，不轰头 |
| `chipmunk` | 花栗鼠 |
| `robot` | 机器人 |
| `radio` | 电台/对讲机 |
| `alien` | 外星人 |
| `whisper` | 耳语 |
| `child` | 童声，升调但保留齿音控制 |
| `ethereal` | 空灵，轻合唱 + 较多混响 |
| `elder` | 长者，略降调、补胸腔厚度 |

```powershell
voiceforge changer crisp
voiceforge changer cute
voiceforge changer off
```

请求级也可以直接传 `voice_changer`；切换默认音色后，服务端每次请求都会重新读取音色档案，不需要重启。

## VPet 接入

### 方式一：自动写入

```powershell
voiceforge serve
voiceforge install --plugin vpet --apply
```

脚本会写入 VPetTTS 的 `settings.json`（默认在 `Documents\VPetLLM\TTS\settings.json`），并关闭缓存和方括号过滤，让情绪标记和变声器立即生效。

### 方式二：手动填写

| 字段 | 值 |
|---|---|
| Provider | `OpenAI` |
| ApiKey | `voiceforge` |
| BaseUrl | `http://127.0.0.1:8765/v1` |
| Model | `voiceforge` |
| Voice | `桌宠助理-晓晓` |
| Format | `mp3` |

另外建议：

- `Speed` 保持 `1.0`，语速由服务端控制，避免叠加。
- `EnableCache` 设为 `false`，否则切换变声器后可能播到旧缓存。
- `TextFilter` 的 `SquareBracket`/`AngleBracket` 设为 `false`，让 `[joy]`、`[laugh]` 传到服务端。

## 配置

主配置是 `voiceforge.json`，常用项：

```json
{
  "server": {"host": "127.0.0.1", "port": 8765, "token": ""},
  "backend": {
    "chain": ["gptsovits", "rvc", "edge", "mock"],
    "gptsovits_url": "http://127.0.0.1:5000",
    "rvc_url": "http://127.0.0.1:9881"
  },
  "speech": {
    "persona": "xiaoxiao",
    "emotion_strength": 0.65,
    "oral": 0.38,
    "voice_changer": "crisp",
    "reverb_mix": 0.006
  }
}
```

配置优先级：

```text
请求参数 > 音色档案 params > voiceforge.json > 代码默认值
```

## 项目结构

```text
voiceforge/
  server.py          HTTP API、OpenAI 兼容层、流式响应
  backends/          后端链路与降级
    engine.py        分句、合成、变声、后处理、时间戳
    gptsovits.py     GPT-SoVITS
    rvc.py           RVC
    edge.py          Edge TTS + WordBoundary
    mock.py          无声提示音兜底
  emotion.py         情绪标记、情绪样式、情绪强度
  pets.py            AI 宠物接入清单（Trae / VPet / 通用桌宠）
  web/               声音调试台静态页面（/ui，无构建、无外部依赖）
    index.html
    app.js           试听、克隆、转换、识别、接入指引
    style.css
  compat.py          GPT-SoVITS / Azure / ElevenLabs / 表单字段归一
  speech.py          文本清理、分句、韵律计划、口语填充、时间线估算
  voicefx.py         变声器预设
  fx.py              pedalboard 变调/混响/限幅
  humanize.py        ffmpeg 去低频、轻压缩、响度归一
  murmur.py          自言自语/吐槽
  presets.py         内置音色档案
  store.py           音色档案存储
  services.py        推理引擎进程管理
  cli.py             命令行
tests/               单元测试与 HTTP 测试
adapters/            AIRI / my-neuro / Coopanion 接入示例
data/install/        插件安装模板（模型和生成音频不入库）
tools/asr_server.py  本地 SenseVoice ASR 桥接
```

## 数据与模型

仓库只包含代码和接入模板，不包含：

- `data/asr/modelscope/` 下的 SenseVoice 模型
- `data/voices/` 下的 `.pth` / `.index` 音色模型
- `data/work/` 下的试听音频和日志

首次使用 GPT-SoVITS/RVC/ASR 时请按 `voiceforge doctor` 的提示准备本地引擎，或只用 Edge TTS 快速体验。

## 常见问题

**没有声音 / 返回 503？**

运行 `voiceforge doctor`，确认 `edge: true` 或本地引擎端口正常；Edge TTS 需要联网。

**声音发闷、有重低音？**

使用 `voiceforge changer crisp`；它会切掉 90Hz 以下、轻削 300Hz 浑浊并抬 3.6kHz 存在感。

**切换变声器后还是旧声音？**

关闭 VPet 的 `EnableCache`，或运行 `voiceforge install --plugin vpet --apply` 自动关闭。

**流式有文字但没有时间戳？**

Edge 后端会返回精确 `WordBoundary`；GPT-SoVITS/RVC 没有词级时间戳时，服务会按文本长度估算。

## License

[MIT](LICENSE)
