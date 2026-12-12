# Trae 宠物语音接入与验证

面向 Trae 桌面宠物 / TRAE Pets：怎么装插件、TTS 地址到底配在哪、装完怎么确认真的出声。

## 0. 先说结论

Trae 官方宠物目前只有「语音输入」，设置里**没有 TTS 地址输入框，也没有语音输出开关**。所以：

- 不走「在 Trae 设置里填一个 TTS 地址」这条路，因为它不存在；
- VoiceForge 生成一个 **Trae 技能（Skill）**，助手在回复结束时调用技能里的 `speak.py`；
- `speak.py` 读取同目录的 `config.json`，向其中的 **TTS 地址**（默认 `http://127.0.0.1:8765`）POST `/v1/audio/speech`，把音频取回本机播放。

因此「配置 TTS 地址」这件事发生在 **`~/.voiceforge/config.json`**（以及技能目录里的副本），而不是 Trae 的设置页。本文第 3 节讲怎么改，第 5 节讲怎么验证。

> 其余支持自定义 TTS 地址的客户端（AIRI、Amica、SillyTavern、VPetTTS 等）不适用本文，见 [PETS.md](PETS.md)。

## 1. 前提

| 项 | 要求 |
|---|---|
| 系统 | Windows / macOS / Linux |
| Python | 3.10+（技能脚本只用标准库） |
| VoiceForge | 已安装可运行：`voiceforge serve` 或 `python -m voiceforge serve` |
| 默认地址 | `http://127.0.0.1:8765`（端口在 `voiceforge.json` 的 `server.port` 改） |
| 音频播放 | Windows 用系统 `winsound`；没有时自动找 `ffplay`（ffmpeg 自带） |

先确认服务本身可用：

```powershell
curl.exe http://127.0.0.1:8765/health
```

返回 `{"ok": true, ...}` 且有 `version` 字段即可。旧版服务没有新接口时，重启 `voiceforge serve`。

## 2. 安装宠物语音插件

三种方式等价，选一种。

### 2.1 调试页按钮（推荐）

1. 打开 `http://127.0.0.1:8765/ui`；
2. 切到「接入 AI 宠物」；
3. 在 Trae 卡片点 **安装宠物语音插件**。

按钮会调用 `POST /v1/pet/trae/install`，成功后提示技能安装目录。

### 2.2 HTTP 接口

```powershell
curl.exe -X POST http://127.0.0.1:8765/v1/pet/trae/install `
  -H "Content-Type: application/json" -d '{\"voice\":\"\"}'
```

`voice` 留空就用服务端默认音色。

### 2.3 命令行

```powershell
voiceforge install --plugin trae --apply
```

### 安装后落盘位置

| 路径 | 说明 |
|---|---|
| `~/.trae-cn/skills/voiceforge-pet/SKILL.md` | 技能说明：何时说话、怎么调用 |
| `~/.trae-cn/skills/voiceforge-pet/resources/speak.py` | 直连 TTS 并播放的脚本 |
| `~/.trae-cn/skills/voiceforge-pet/resources/config.json` | 安装时写入的 TTS 地址、密钥、音色 |
| `~/.voiceforge/speak.py` | 稳定入口，`SKILL.md` 统一引用这个路径 |
| `~/.voiceforge/config.json` | 稳定入口的配置，换电脑后由 `--install` 改写 |

装完重启 Trae，或在 设置 → 技能与命令 里确认 `voiceforge-pet` 已出现并启用。

## 3. 配置 TTS 地址

### 3.1 配置文件字段

`~/.voiceforge/config.json`：

```json
{
  "base_url": "http://127.0.0.1:8765",
  "api_key": "<你的 token，未设置则填 voiceforge>",
  "voice": "",
  "format": "wav",
  "emotion_strength": 0.65,
  "oral": 0.38,
  "voice_changer": "crisp",
  "profile": "trae",
  "project_dir": "",
  "created_at": "2026-01-01T00:00:00"
}
```

| 字段 | 作用 |
|---|---|
| `base_url` | **TTS 地址**，服务根地址，不带 `/v1`；脚本会拼成 `/v1/audio/speech` |
| `api_key` | 服务端设了 `server.token` 时必填；未设置时默认 `voiceforge` |
| `voice` | 默认音色 id；留空则请求里不带 `voice`，由服务端选默认音色 |
| `format` | 返回音频格式，默认 `wav`；改成 `mp3` 需要本机有 `ffplay` 播放 |
| `emotion_strength` / `oral` / `voice_changer` | 情绪强度、口语化程度、变声器预设 |
| `profile` | 该包对应的接入方式，决定 `--install` 打开哪个服务端播放开关；Trae 为 `trae` |
| `project_dir` | 服务没跑时用于 `python -m voiceforge serve` 的工作目录，可留空 |

### 3.2 三种改法

**① 重新自动探测（推荐）**——换端口、换电脑、服务重启后都用它：

```powershell
py -3 "$env:USERPROFILE\.voiceforge\speak.py" --install
```

它会：读 `config.json` → 探 `/health` → 按 `8765`、`8766…8779` 逐个试 → 必要时后台拉起
`python -m voiceforge serve` → 把可用地址写回 `config.json` → 打开 `trae` 的服务端默认播放 → 试播一句。

**② 手动改地址**——服务在局域网另一台机器，或用了反向代理：

```powershell
# 编辑 %USERPROFILE%\.voiceforge\config.json，把 base_url 改成：
#   "base_url": "http://192.168.1.20:8765"
```

改完执行 `--status` 验证可达（见 5.2）。远端访问务必在服务端设置 `server.token`，并把同一个值填进 `api_key`。

**③ 环境变量覆盖**——不想改文件时：

```powershell
$env:VOICEFORGE_URL = "http://192.168.1.20:8765"
$env:VOICEFORGE_TOKEN = "<你的 token>"
py -3 "$env:USERPROFILE\.voiceforge\speak.py" "环境变量测试"
```

优先级：`config.json` 里的值优先；文件里为空时才用环境变量。

### 3.3 服务端要配套的设置

| 场景 | 服务端 | 客户端 |
|---|---|---|
| 只在本机 | `server.host=127.0.0.1`，`token` 可空 | `base_url=http://127.0.0.1:8765` |
| 局域网共享 | `server.host=0.0.0.0`，必须设 `server.token` | 填内网 IP，`api_key` 填同一个 token |
| 公网 | 不建议直接暴露；用反向代理 + HTTPS + 强 token | 填代理域名 |

## 4. 下载插件包（换电脑 / 分发）

「下载插件包」按钮对应：

```text
GET http://127.0.0.1:8765/v1/pet/package.zip?target=trae
```

与旧的 `GET /v1/pet/trae/plugin.zip` 内容相同（SKILL.md + resources/speak.py + config.json + README.md），
只是文件名不同。仓库里也放了一份生成结果：[packages/voiceforge-pet-skill](../packages/voiceforge-pet-skill)（地址为占位值 `127.0.0.1:8765`）。

换电脑的步骤：

1. 下载 zip 或在 GitHub 取 [packages/voiceforge-pet-skill](../packages/voiceforge-pet-skill)；
2. 在 Trae 里 设置 → 技能与命令 → 创建 → 导入，上传 zip；
3. 把 `resources/speak.py` 复制到 `~/.voiceforge/speak.py`（技能里也写了这一步）；
4. 运行一次自动配置：

```powershell
py -3 "$env:USERPROFILE\.voiceforge\speak.py" --install
```

5. 重启 Trae，让技能在下一轮回复时生效。

包里的地址只是占位值；`--install` 会重新探测**运行它的那台电脑**，所以不用手改。

## 5. 验证语音输出

按顺序做，每步都有明确的预期结果。

### 5.1 服务在线

```powershell
curl.exe http://127.0.0.1:8765/health
```

预期：HTTP 200，`ok=true`，有 `version`、`backends`、`engines`。

### 5.2 地址探测

```powershell
py -3 "$env:USERPROFILE\.voiceforge\speak.py" --status
```

预期：

```json
{
  "base_url": "http://127.0.0.1:8765",
  "reachable": true,
  "voice": "桌宠助理-晓晓"
}
```

`reachable=false` 说明这串地址都不通，先解决服务启动或端口问题。

### 5.3 直接念一句（关键验证）

```powershell
py -3 "$env:USERPROFILE\.voiceforge\speak.py" "主人，语音通道已经接好啦。"
```

预期：

```json
{
  "ok": true,
  "base_url": "http://127.0.0.1:8765",
  "bytes": 165966,
  "played": true,
  "file": "...\\voiceforge-skill-xxxx.wav"
}
```

判定标准：

| 字段 | 含义 | 不达标时 |
|---|---|---|
| `ok=true` | 请求与合成成功 | 看报错：401 检查 `api_key`，连接失败检查 `base_url` |
| `bytes > 0` | 真的拿到了音频 | 后端引擎不可用时检查 `/health` 的 `backends` |
| `played=true` | 本机播放器已接手 | `false` 时见 5.6 第 4 条；音频文件仍会落盘，可手动播放 |
| `file` | 落盘路径 | 打不开说明临时目录权限或磁盘问题 |

### 5.4 音色与参数

```powershell
# 看有哪些音色，取 id
curl.exe http://127.0.0.1:8765/v1/voices

# 指定音色 + 情绪标记
py -3 "$env:USERPROFILE\.voiceforge\speak.py" "[joy]欢迎回来，今天想先做什么？" --voice "<音色id>"
```

标记 `[joy]`、`[sigh]`、`[laugh]` 由 VoiceForge 解析；如果听起来没变化，检查是否被别的程序过滤了方括号。

### 5.5 让 Trae 助手念

技能启用后：

1. 在 Trae 里直接说「念念这句话：今天也要加油」；
2. 或正常对话，让助手在**最终回复结束时**触发技能。

预期：先出现正常文字回复，随后本机播放一句 1–2 秒的语音；失败时助手会补一句「语音通道暂不可用」，不影响文字回复。

> 技能按「每轮最多重试 1 次」设计，不会因为 TTS 失败卡住对话。

### 5.6 常见失败对照

| 现象 | 原因 | 处理 |
|---|---|---|
| 提示 `speak.py` 不存在 | 技能装了但没放稳定入口 | 把技能目录的 `resources/speak.py` 复制到 `~/.voiceforge/speak.py` |
| `reachable=false`、`ok=false` | 服务没启动 / 端口不对 | `voiceforge serve`；或改 `config.json` 的 `base_url`；或跑 `--install` 自动探测 |
| `401` / 缺少 token | 服务端设了 `server.token` | `config.json` 的 `api_key` 填同一个 token |
| `played=false` 但有 `file` | 本机没有 `winsound`（非 Windows）也没有 `ffplay` | 安装 ffmpeg（提供 `ffplay`），或拿 `file` 手动播放 |
| 完全没声音但 `played=true` | 系统输出设备静音 / 音量 0 / 默认设备不对 | 检查系统音量与默认播放设备 |
| 声音是提示音不是人声 | 后端链路退化到 mock | 看 `/health` 的 `backends`，装好 Edge TTS 或 GPT-SoVITS |
| 助手根本不调用技能 | 技能未启用 / 未重启 Trae | 设置 → 技能与命令 确认启用，重启 Trae |
| 局域网另一台机器听不到 | 播放发生在服务端机器 | 把 `base_url` 指向服务那台机器，并确认那台机器有音频设备 |

### 5.7 验收清单

- [ ] `GET /health` 返回 `ok=true`
- [ ] `speak.py --status` 的 `reachable=true`
- [ ] `speak.py "测试"` 返回 `played=true` 且本机听到声音
- [ ] `config.json` 的 `base_url`、`api_key`、`voice` 与预期一致
- [ ] Trae 里触发一次对话，回复后有声
- [ ] 换一台电脑后重跑 `--install`，无需手改地址

## 6. 边界与隐私

**能力边界**

- 不改动 Trae 本体，不依赖未公开接口；技能只在助手可调用脚本的前提下生效。
- 只负责「出声」，不控制宠物动画、动作、口型；需要口型时用 `/v1/audio/speech?stream=1&stream_format=ndjson` 返回的 `words[]` 自行驱动。
- 播放发生在**运行 VoiceForge 的那台电脑**；服务在远端时，声音也从远端出。

**隐私**

- `config.json` 与技能目录可能包含 `api_key`（`server.token`）和本机路径，**不要提交到公开仓库**；本文示例全部用占位值。
- 仓库里的插件包只写占位地址 `http://127.0.0.1:8765` 和默认 token `voiceforge`。
- 朗读文本可能在临时目录留下 wav 文件（`voiceforge-skill-*.wav`），需要时自行清理。
- 服务默认只监听 `127.0.0.1`；开 `0.0.0.0` 时一定配 token，且不要把 8765 直接映射到公网。

## 7. 相关文档

- 插件包目标与自动配置细节：[PETS.md](PETS.md#7-通用宠物语音插件包)
- 安装、启动与排障：[RUNBOOK.md](RUNBOOK.md)
- 接口与模块边界：[ARCHITECTURE.md](ARCHITECTURE.md)
