# Desktop Pet Voiceforge

给桌宠用的本地语音服务：OpenAI 兼容 TTS、情绪标记、逐句流式、词级时间戳、变声器和自言自语。

[![tests](https://github.com/YZMyyxhsshly520/desktop-pet-voiceforge/actions/workflows/tests.yml/badge.svg)](https://github.com/YZMyyxhsshly520/desktop-pet-voiceforge/actions/workflows/tests.yml)
[![license](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![python](https://img.shields.io/badge/python-3.10%2B-3776AB.svg)](https://www.python.org/)

## 特性

- OpenAI 兼容接口：`POST /v1/audio/speech`，可直接接入 VPet、AIRI、my-neuro 等桌宠/语音前端。
- 多后端链路：`GPT-SoVITS → RVC → Edge TTS → mock`，任意后端不可用时自动降级。
- 情绪控制：`[joy] [sad] [soft] [excited] [shy] [angry] [neutral]` 可在文本中随时切换。
- 副语言标记：`[laugh] [sigh] [breath] [cough] [tsk] [hum] [cry] [yawn] [surprise]`。
- 情绪强度：`emotion_strength` 控制语速、音高、停顿偏离平静的程度。
- 聊天感：`oral` 控制「嗯、那个、诶」和笑声等口语填充。
- 低延迟流式：按句合成、首句快速起播；NDJSON 事件带 `words[{text,start,end}]`，可直接做字幕/口型同步。
- 变声器：`off / crisp / cute / deep / chipmunk / robot / radio / alien / whisper`。
- 自言自语/吐槽：`/v1/pet/murmur` 提供 12 类事件的内置台词。
- 音色档案：支持 GPT-SoVITS/RVC 模型、参考音频、Edge 内置音色和社区音色包。
- 纯本地运行：除 Edge TTS 外不依赖云服务；Edge 只作为离线引擎不可用时的拟人兜底。

## 架构

```mermaid
flowchart LR
    C[VPet / AIRI / my-neuro] -->|OpenAI TTS| S[HTTP API<br/>voiceforge/server.py]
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
git clone https://github.com/YZMyyxhsshly520/desktop-pet-voiceforge.git
cd desktop-pet-voiceforge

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

默认监听 `http://127.0.0.1:8765`，OpenAI 兼容前缀是 `/v1`。

```powershell
voiceforge doctor     # 检查后端端口、ffmpeg、Edge 可用性
voiceforge voices     # 查看音色档案
```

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
| GET | `/v1/personas` | 角色语气预设 |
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

## 情绪与变声器

### 情绪标记

```text
[joy]今天真开心！[laugh]不过…[sad]想到要分别，还是有点舍不得。
```

标记只影响其后的文本，直到下一个情绪标记。`[laugh]` 会念出「哈哈」，`[breath]` 会变成停顿。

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
