# 运行说明

本文是 Voiceforge 的安装、启动、验证和运维手册。命令默认在项目根目录（`voiceforge.json` 所在目录）执行，终端为 PowerShell。

## 1. 环境要求

| 项目 | 要求 | 说明 |
|---|---|---|
| 操作系统 | Windows 10/11、Linux、macOS | 文档命令以 Windows PowerShell 为例 |
| Python | 3.10+ | 开发与验证使用 3.14 |
| ffmpeg | 建议安装 | mp3/wav 转码、响度归一；缺失时部分润色会跳过 |
| 网络 | 仅 Edge TTS 需要 | 本地引擎齐全时可完全离线 |
| 可选引擎 | GPT-SoVITS、RVC、FunASR | 分别用于克隆、转换、语音识别 |

检查 Python 与 ffmpeg：

```powershell
py -3.14 --version
ffmpeg -version
```

## 2. 安装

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

只使用 Edge TTS 时，安装 `edge-tts` 即可；变声器与后处理需要 `pedalboard`、`numpy`。

## 3. 启动与停止

```powershell
# 默认：监听 127.0.0.1:8765，并在后台尝试拉起 GPT-SoVITS / RVC / ASR
voiceforge serve

# 只启动 HTTP 服务，不拉起推理引擎
voiceforge serve --no-engines

# 指定地址、端口和访问 token
voiceforge serve --host 0.0.0.0 --port 8765 --token my-secret
```

- 配置文件默认是当前目录的 `voiceforge.json`，不存在时自动生成。
- 数据目录默认是当前目录下的 `data/`（音色档案在 `data/voices/`，临时文件在 `data/work/`）。
- `asr.enabled: true` 时 ASR 也会随服务自动启动；设 `"auto_start": false` 则只允许手动启动。
- 各引擎分别在自己的线程里启动，ASR 不会排在 GPT-SoVITS 模型加载后面。
- 停止服务：在终端按 `Ctrl+C`；后台进程可用 `voiceforge services stop` 结束本项目拉起的引擎。
- 首次运行建议先执行 `voiceforge doctor` 和 `voiceforge init`。

## 4. 启动后验证

| 检查项 | 地址/命令 | 期望 |
|---|---|---|
| 健康检查 | `http://127.0.0.1:8765/health` | `ok: true`，返回后端链路和引擎状态 |
| 声音调试台 | `http://127.0.0.1:8765/ui` | 五个标签页正常显示 |
| 接口清单 | `http://127.0.0.1:8765/v1/pet/manifest` | 返回 TTS/STT/克隆/转换地址 |
| 工具矩阵 | `http://127.0.0.1:8765/v1/pet/tools` | 16 个 CC Switch 工具 + 常见桌宠的接入方式 |
| 插件包清单 | `http://127.0.0.1:8765/v1/pet/packages` | 6 个目标：openai / vpet / my-neuro / coopanion / generic / trae |
| 语音通道自检 | `py -3 "$env:USERPROFILE\.voiceforge\speak.py" --status` | 装过插件后 `reachable: true`（Trae 宠物） |
| 命令行自检 | `voiceforge doctor` | 打印引擎、ffmpeg、Edge、检索源状态 |
| 单元测试 | `python -m unittest discover -s tests -v` | 全部通过（当前 164 项） |

最小合成请求：

```powershell
curl.exe -X POST http://127.0.0.1:8765/v1/audio/speech `
  -H "Content-Type: application/json" `
  -d '{\"input\":\"[joy]你好呀\",\"voice\":\"桌宠助理-晓晓\",\"response_format\":\"wav\"}' `
  --output hello.wav
```

响应头 `X-Voiceforge-Backend` 表示实际使用的后端；`mock` 说明所有真实引擎都不可用，返回的是提示音。

## 5. 推理引擎

| 引擎 | 默认端口 | 启动方式 | 用途 |
|---|---|---|---|
| GPT-SoVITS | 5000 | `voiceforge services start --name gptsovits` | 参考音频零样本合成 |
| RVC | 9881 | `voiceforge services start --name rvc` | 音色转换 |
| SenseVoice ASR | 9883 | `voiceforge asr enable --yes`，之后随 `voiceforge serve` 自动启动 | 语音识别、参考音色转换 |

常用命令：

```powershell
voiceforge services status
voiceforge services start
voiceforge services stop
voiceforge asr status
voiceforge asr enable --yes
voiceforge asr disable
```

也可以直接调 HTTP：

```powershell
curl.exe -X POST http://127.0.0.1:8765/v1/engines/start `
  -H "Content-Type: application/json" -d '{\"names\":[\"rvc\",\"asr\"],\"wait\":true}'
```

引擎缺失不影响服务启动：合成会按 `gptsovits → edge → mock` 依次降级，响应头 `X-Voiceforge-Note` 会写明原因。RVC 默认不参与合成链，需要时把 `rvc` 加进 `backend.chain`。

## 6. 声音调试台

打开 `http://127.0.0.1:8765/ui`，五个功能区（每页截图与逐项说明见 [UI.md](UI.md)）：

1. **合成调试**：文本、音色、语气、情绪、语速、音高、音量、情绪强度、口语填充、变声器；选中情绪后可拖动语速/音量/停顿/音高四个滑块，点「试听此情绪」单独试听，参数随请求发送。
2. **音色克隆**：拖拽或点击上传 3–10 秒参考音频即可，名称留空会自动用文件名；页面用 `/v1/voices/match` 提示本地已存在的同名 RVC 权重并自动复用。角色描述、5 个预设、参考文本和手动 `.pth`/`.index` 收在「高级选项」里。
3. **音色转换**：上传源音频，选目标音色；有 RVC 权重直接换声，只有参考音频时页面会提示将走「语音识别 → 参考音色合成」，转换完成后显示实际模式和识别文本。
4. **语音识别**：上传音频转文字，可一键送回合成调试；面板顶部显示 ASR 在线状态，失败时给出启用命令与日志路径。
5. **接入 AI 宠物**：查看 Trae、VPet、通用桌宠的配置和接口地址，可一键复制；OpenAI / Trae / VPet / 通用 / Coopanion 卡片可安装与下载宠物语音插件（Trae 装技能，其余写 `~/.voiceforge/adapters`），每张卡片底部还有「开启服务端默认播放」。

服务端设置 `server.token` 后，在页面顶部填入 token 即可；token 保存在浏览器 localStorage，不会写进 URL。

## 7. 接入桌宠 / AI 宠物

### Trae 宠物

Trae 官方宠物目前只支持「语音输入」，没有语音输出开关，也没有可填的自定义 TTS 地址。要让助手/宠物开口，需要安装 VoiceForge 的 Trae 技能：

1. 打开 `http://127.0.0.1:8765/ui`，切到「接入 AI 宠物」，在 Trae 卡片点「安装宠物语音插件」；或手动执行 `voiceforge install --plugin trae --apply`；
2. 安装会写入 `~/.trae-cn/skills/voiceforge-pet`，并把本机 TTS 地址（`http://127.0.0.1:8765`）、默认音色写进技能配置，同时打开 `trae` 的服务端默认播放；
3. 重启 Trae（或在 设置 → 技能与命令 中确认技能已出现），之后助手每轮回复结束会调用 `resources/speak.py`，直接请求 `/v1/audio/speech` 并在本机播放；
4. 换一台电脑时，下载 `http://127.0.0.1:8765/v1/pet/trae/plugin.zip` 后上传到 Trae；首次使用运行一次 `python "<技能目录>/resources/speak.py" --install`，会自动探测该电脑的 VoiceForge 地址。

需要语音输入时，把 STT 地址 `http://127.0.0.1:8765/v1/audio/transcriptions` 填给 Trae 的语音输入（需先启用 ASR）。

配置样例见 `adapters/trae-pet.json`，也可以访问 `/v1/pet/adapters/trae` 让服务动态生成。

TTS 地址各字段的含义、验证语音输出的分步检查与失败对照，见 [TRAE-TTS.md](TRAE-TTS.md)。

### 其他桌宠

一条命令装到本机，并把本机 TTS 地址写进插件包：

```powershell
# 安装到本机（可选目标：vpet / airi / openai / my-neuro / coopanion / generic / trae）
voiceforge install --plugin vpet --apply
voiceforge install --plugin openai --apply
voiceforge install --plugin generic --apply

# 只导出插件包目录，拿去别的电脑分发
voiceforge package --target openai --out packages/voiceforge-pet-openai
```

装完的位置：

| 目标 | 落地 |
|---|---|
| `trae` | `~/.trae-cn/skills/voiceforge-pet` |
| `vpet` | 改 `Documents/VPetLLM/TTS/settings.json`，另存 `~/.voiceforge/adapters/vpet` |
| 其余 | `~/.voiceforge/adapters/<target>/`（`speak.py` + `config.json` + `voiceforge-pet.json` + `install.py`） |

换电脑后，在插件目录运行 `python install.py`：自动探测那台电脑的 VoiceForge 地址、必要时拉起服务、写回 `config.json` 并试播一句。

完整清单：`GET /v1/pet/packages` 和 `GET /v1/pet/adapters`（openai / trae / cc-switch / vpet / generic / coopanion）。

### CC Switch 管理的多工具

CC Switch 没有统一宠物 API，服务通过各工具自己的 Hook/插件/MCP 接入：

```powershell
# 查看 16 个工具 + 常见桌宠的接入矩阵
curl.exe http://127.0.0.1:8765/v1/pet/tools

# Claude Code / Codex 等 Hook：原始 JSON 进，语音出
echo '{\"hook_event_name\":\"Stop\"}' | voiceforge hook claude-code

# 自定义事件
curl.exe -X POST http://127.0.0.1:8765/v1/pet/event `
  -H "Content-Type: application/json" `
  -d '{\"tool\":\"opencode\",\"event\":\"done\",\"play\":true}'
```

`/v1/pet/hook/{tool}` 默认播放，测试时加 `?play=0`；服务在远端时用 `audio=true` 取回 base64 音频。各工具配置片段见 [PETS.md](PETS.md)。

### Trae 宠物语音技能

Trae 宠物自己不会说话（官方只提供语音输入）。VoiceForge 通过一个 Trae 技能给助手接上 TTS：

```powershell
# 安装到本机，并写入本机 TTS 地址、默认音色、打开 trae 默认播放
curl.exe -X POST http://127.0.0.1:8765/v1/pet/trae/install

# 只下载技能包，拿到别的电脑上通过 设置 → 技能与命令 → 导入 上传
curl.exe -o voiceforge-pet.zip http://127.0.0.1:8765/v1/pet/trae/plugin.zip
```

安装后的目录结构：

```text
~/.trae-cn/skills/voiceforge-pet/
├── SKILL.md                 # 何时说话、怎么调 speak.py
├── resources/speak.py       # 直接请求 /v1/audio/speech 并在本机播放
└── resources/config.json    # 安装时写入的 base_url / api_key / voice
```

技能里的 `config.json` 记录的是安装时这台电脑的 TTS 地址；换电脑后重新执行 `speak.py --install` 会自动重新探测，不需要手改地址。

### 开启服务端默认播放（按键）

这个按键只控制服务端，不会让桌宠本身获得语音能力：

1. 打开 `http://127.0.0.1:8765/ui`，切到「接入 AI 宠物」；
2. 点卡片底部的「开启服务端默认播放」，服务会立即合成并播放一句示例，确认该接入方式能出声；试播失败时开关不会打开，接口返回失败原因；服务端放不出声时接口会附 `audio_base64`，页面自动改用浏览器播放；
3. 之后该接入方式收到的事件不传 `play` 时默认在服务端播放；再点一次关闭，恢复默认静默。

Trae 宠物要真正出声，请使用上一节的「安装宠物语音插件」，由技能在客户端播报回复。

`play` 的优先级：请求显式传参 > 该接入方式的服务端播放开关 > 接口默认值（event 静默、hook 播放）。

开关状态保存在 `data/pet_speech.json`，重启服务后保持。命令行等价写法：

```powershell
# 查看各接入方式的开关
curl.exe http://127.0.0.1:8765/v1/pet/speech

# 开启 VPet 的服务端默认播放；preview=false 表示不试播
curl.exe -X POST http://127.0.0.1:8765/v1/pet/speech `
  -H "Content-Type: application/json" `
  -d '{\"adapter\":\"vpet\",\"enabled\":true,\"preview\":false}'
```

`adapter` 可选：`openai`、`trae`、`vpet`、`cc-switch`、`generic`、`coopanion`。

### 接口返回 404/501（没有这个接口）

升级后旧进程不会自动加载新接口，`/v1/pet/speech` 这类新路由会报 404/501：

```powershell
curl.exe http://127.0.0.1:8765/health          # 看 version 是否最新
Get-NetTCPConnection -LocalPort 8765 -State Listen | Select-Object OwningProcess
Stop-Process -Id <上面查到的进程号>
voiceforge serve
```

服务端对未知路由统一返回 404，并在 hint 里提示重启；旧版服务上调试页会把按钮显示为「当前服务版本不含语音输出接口」。
## 8. 常用运维
```powershell
voiceforge voices                 # 列出音色
voiceforge say "你好"             # 逐句流式试听
voiceforge say "你好" -o out.wav  # 输出整段 wav
voiceforge plan "你好？"          # 只预览分句/停顿/语速/情绪
voiceforge changer                # 查看变声器
voiceforge changer child          # 切换默认变声器
voiceforge clone "角色名" --yes-rights
voiceforge import --name 角色 --reference ref.wav --yes-rights
voiceforge export 角色 -o role.zip
voiceforge hook codex --event done   # AI 工具 Hook 桥接
```

配置优先级：

```text
请求参数 > 音色档案 params > voiceforge.json > 代码默认值
```

日志与临时文件：

- `data/work/server.log`：后台启动的 HTTP 服务日志。
- `data/work/engine-logs/`：GPT-SoVITS / RVC / ASR 引擎日志。
- `data/work/uploads/`：调试台上传的临时文件。

## 9. 故障排查

| 现象 | 排查 |
|---|---|
| 请求返回 503 | `voiceforge doctor`；确认对应引擎端口；Edge 需要联网 |
| 全是提示音（backend=mock） | 看 `X-Voiceforge-Note`；先确认 `edge: true` 或本地引擎已启动 |
| 页面打不开 | 确认服务已启动、端口未被占用、防火墙允许本机访问 |
| 浏览器请求 401 | 服务端设了 token，在页面顶部填写，或请求加 `Authorization: Bearer <token>` |
| 识别失败 | `voiceforge asr enable --yes`；首次会下载 SenseVoice 模型；`/health` 里 `asr.reachable` 应为 `true` |
| 转换失败 | `voiceforge services start --name rvc`；确认目标音色有 `.pth`，或该音色带参考音频（会自动走识别 + 参考音色合成） |
| 参考音色转换返回 503 | ASR 未启动：看 `/health` 的 `engines.asr`，必要时 `POST /v1/engines/start {"names":["asr"]}` |
| 切换变声器不生效 | 关闭桌宠的 TTS 缓存（VPet 用 `--apply` 会自动关闭） |
| Hook 接了但没声音 | 确认 Hook URL 带 `?play=1`；看响应里的 `played`；远端服务用 `audio=true` 取音频 |
| 声音发闷 | 使用 `crisp` 变声器；确认 ffmpeg 可用 |
| 端口被占用 | `voiceforge serve --port 8766`，或结束占用进程 |

## 10. 清理

```powershell
voiceforge services stop
voiceforge asr disable
voiceforge delete 角色名 --yes
```

删除音色只会删 `data/voices/<id>/`；模型、参考音频和生成音频均不进入 Git 仓库。
