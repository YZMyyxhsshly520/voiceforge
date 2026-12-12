# 测试记录

记录时间：2026-12-12（Asia/Shanghai）
测试对象：ASR 随主服务自动启动、克隆页简化与 RVC 权重自动复用、音色转换的参考音频模式（含真实录音 m4a）

## 1. 测试环境

| 项 | 值 |
|---|---|
| 操作系统 | Windows（PowerShell 5） |
| 本地 Python | 3.14 |
| CI 环境 | GitHub Actions `windows-latest` + Python 3.12 |
| 音频依赖 | ffmpeg 可用、pedalboard 可用 |
| 本地引擎 | GPT-SoVITS（5000）、RVC（9881）、SenseVoice ASR（9883） |
| 测试数据 | 临时数据目录 + mock 后端；E2E 使用 `data/voices` 与 `data/work` 现有样例；真实录音 `tests/fixtures/recorder.m4a`（1,185,787 字节，系统录音机导出） |

## 2. 自动化测试

执行命令：

```powershell
python -m unittest discover -s tests -v
```

本次结果：

```text
Ran 136 tests in 45.782s

OK
```

按测试文件分布：

| 测试文件 | 用例数 | 覆盖内容 | 结果 |
|---|---:|---|---|
| `tests/test_http.py` | 38 | 健康检查、模型/音色、OpenAI 合成、兼容 `/tts`、Azure、ElevenLabs、ASR/转换错误、参考音色转换、音色匹配与权重复用、`/ui` 静态页、宠物接入清单、插件包清单/下载/安装、情绪目录、宠物事件与 Hook、情绪参数计划 | 通过 |
| `tests/test_core.py` | 14 | 配置、音色档案、导入校验、音频工具 | 通过 |
| `tests/test_emotion_chat.py` | 14 | 情绪标记、17 种情绪、中文别名、副语言、强度、口语填充、自言自语 | 通过 |
| `tests/test_stream.py` | 13 | 逐句流式、NDJSON、PCM、快速起播、Edge 默认音色、Edge 音色列表 | 通过 |
| `tests/test_asr_presets.py` | 13 | ASR 引导、ASR 随服务自动启动配置、内置预设、Edge 档案 | 通过 |
| `tests/test_services.py` | 11 | 引擎状态、端口探测、VPet 配置、Trae 适配包 | 通过 |
| `tests/test_speech.py` | 11 | 清理、分句、停顿、韵律、口语化、情绪参数覆盖、wav 润色 | 通过 |
| `tests/test_petpack.py` | 9 | 目标别名归一、包内容、VPet/Coopanion 专属字段、Trae 技能复用、安装落盘、`speak.py --install` 自动匹配本机地址 | 通过 |
| `tests/test_petbridge.py` | 9 | Hook 事件归一、Claude transcript 兜底、通知正文、台词截断、工具 id | 通过 |
| `tests/test_voicefx.py` | 7 | 12 种变声器列表、wav 有效性、档案/请求参数优先级 | 通过 |
| `tests/test_compat.py` | 5 | SSML、语速/音高/音量、格式别名 | 通过 |
| `tests/test_traeplugin.py` | 5 | Trae 技能包内容、安装落盘、`speak.py` 直连 TTS 与地址探测 | 通过 |
| `tests/test_clone_recorder.py` | 11 | 真实录音 m4a 校验、名称留空推导、文件名匹配、RVC 权重 `.pth`+`.index` 复用、参考音色转换、ASR 自启并发与失败隔离 | 通过 |
| `tests/test_docs.py` | 4 | 必需文档存在、Markdown 内部链接、README 文档索引、Mermaid/代码围栏 | 通过 |
| **合计** | **164** | | **全部通过** |

## 3. 真实接口验证（本地服务 8765）

验证方式：启动 `voiceforge serve`，通过 HTTP 实际请求；RVC/ASR 引擎在线后执行转换与识别。

| 编号 | 场景 | 请求 | 实际结果 | 结论 |
|---|---|---|---|---|
| E1 | 健康检查 | `GET /health` | 200；音色 5 个；链路 `gptsovits → edge → mock`（RVC 按需加入）；RVC/ASR 为 `running` | 通过 |
| E2 | 情绪目录 | `GET /v1/emotions` | 200；17 种情绪；`default=neutral` | 通过 |
| E3 | 语气目录 | `GET /v1/personas` | 200；11 种预设 | 通过 |
| E4 | Edge 音色 | `GET /v1/edge-voices` | 200；14 个中文音色 | 通过 |
| E5 | 变声器目录 | `GET /v1/voice-changers` | 200；12 种预设 | 通过 |
| E6 | 新情绪合成 | `POST /v1/audio/speech`，文本 `[傲娇]才、才不是特意等你呢！[hmph]`，音色 `zh-CN-XiaoyiNeural`，语气 `cute`，情绪 `tsundere`，变声器 `child` | 200；返回 RIFF wav；`X-Voiceforge-Backend: edge`；`X-Voiceforge-Emotion: tsundere`；2 句；10 个词级时间戳 | 通过 |
| E7 | 调试页面 | `GET /ui` | 200；页面包含「Voiceforge 声音调试台」 | 通过 |
| E8 | RVC 音色转换 | `POST /convert`，源音频 `data/work/demo_emotion_switch.wav`，目标音色「初音未来」 | 200；829,484 字节 wav；`X-Voiceforge-Backend: rvc` | 通过 |
| E9 | 本地语音识别 | `POST /v1/audio/transcriptions`，同一段音频，`language=zh` | 200；识别文本「早上好，哈哈，今天也要一起加油。不过想到要分别还是有点舍不得。😊」 | 通过 |
| E10 | 参考音频克隆 | `POST /v1/voices/import/upload`，参考音频 `ref-huihui.wav`，`consent=true` | 201；档案 `kind=reference`、`ready=true` | 通过 |
| E11 | 清理测试档案 | `DELETE /v1/voices/文档验证音色` | 200；`deleted` 返回档案名，档案已移除 | 通过 |
| E12 | 工具矩阵 | `GET /v1/pet/tools` | 200；20 个工具/桌宠；`cc_switch_tools=16`；包含 claude-code、codex、opencode、workbuddy、trae、vpet | 通过 |
| E13 | 通用宠物事件 | `POST /v1/pet/event`，`{tool:"codex",event:"done",play:false}` | 200；事件 `done`；台词「完成，厉害吧？」；后端 `edge`；94,542 字节；`played=false` | 通过 |
| E14 | Claude Stop Hook | `POST /v1/pet/hook/claude-code?play=0`，`{"hook_event_name":"Stop"}` | 200；事件 `done`；95,694 字节；未阻塞宿主 | 通过 |
| E15 | Notification Hook | 同一入口，`{"hook_event_name":"Notification","message":"需要你确认权限"}` | 200；事件 `notification`；台词「[surprise]需要你确认权限」；96,846 字节 | 通过 |
| E16 | 错误事件 | `POST /v1/pet/hook/opencode?event=error&play=0` | 200；事件 `error`；情绪 `sad`；台词「有点不对，快来看一下。」 | 通过 |
| E17 | 情绪参数覆盖 | `POST /v1/audio/plan`，`emotion_params.joy={speed:1.2,gain:1.05,pitch:1.0}`，`speed=1.0`、`prosody=false` | 200；计划中的 `speed=1.2`、`gain=1.05`、`pitch=1.0` | 通过 |
| E18 | ASR 随主服务启动 | 不带 `--no-engines` 直接 `voiceforge serve`，启动后查 `GET /health` | `engines.asr.state=running`、`asr.reachable=true`；启动日志中 ASR 在 GPT-SoVITS 仍在 `starting` 时已 `running`（每引擎独立线程） | 通过 |
| E19 | 参考音色转换 | `POST /convert`，源音频为 Edge 合成 wav，目标音色「桌宠助理-慧慧」（只有参考音频） | 200；201,238 字节 wav；`X-Voiceforge-Convert-Mode: reference`；`X-Voiceforge-Transcript` 解码为「今天天气真好，我们出去走走吧。😊」；`X-Voiceforge-Backend: edge` | 通过 |
| E20 | 音色匹配 | `GET /v1/voices/match?q=初音未来.wav` | 200；命中「初音未来」，`score=1.0`、`has_rvc=true`、`ready=true` | 通过 |
| E21 | 真实录音识别 | `POST /v1/audio/transcriptions`，`tests/fixtures/recorder.m4a`，`language=zh` | 200；返回「呃，你好你好…你好。😔」；说明 m4a 可直接送 ASR | 通过 |
| E22 | 真实录音克隆 | `POST /v1/voices/import/upload`，`reference=recorder.m4a`，`consent=true` | 201；`kind=reference`、`files.ref_audio=ref.m4a`、`ready=true`；录音可直接建档 | 通过 |
| E23 | 真实录音参考转换 | `POST /convert`，`file=recorder.m4a`，`voice=录音机测试音色`（只有参考音频） | 200；1,211,056 字节 wav；`X-Voiceforge-Convert-Mode: reference`、`X-Voiceforge-Backend: edge` | 通过 |
| E24 | 清理测试档案 | `DELETE /v1/voices/录音机测试音色` | 200；`deleted` 返回档案名 | 通过 |
| E25 | 服务端默认播放按键 | 打开 `/ui` → 「接入 AI 宠物」→ 点 VPet 卡片「开启服务端默认播放」 | 6 张卡片均有按钮；按钮变为「服务端默认播放已开启（点击关闭）」；示例语音播放；`GET /v1/pet/speech` 返回 `{"vpet": true}` | 通过 |
| E26 | 播放失败兜底 | `POST /v1/pet/speech` 且模拟本机播放失败 | 200；`played=false`；返回 `audio_base64`；页面改用浏览器播放 | 通过 |
| E27 | ASR 状态自查 | `GET /v1/asr` | 200；`enabled`、`reachable`、`guide`、日志路径与启用命令齐全；未启用时识别接口 hint 指向启用命令 | 通过 |
| E28 | 旧进程缺新接口 | 对旧服务请求 `GET /v1/pet/speech` | 404；hint 提示「重启 voiceforge serve」；`/health` 的 `version` 可判断版本 | 通过 |
| E29 | Trae 宠物语音技能 | `POST /v1/pet/trae/install`；`GET /v1/pet/trae/plugin.zip` | 200；技能写入 `~/.trae-cn/skills/voiceforge-pet`；`config.json` 的 `base_url` 为请求 Host；`trae` 默认播放开关打开；zip 内含 `SKILL.md`、`resources/speak.py`、`resources/config.json` | 通过 |
| E30 | 通用宠物语音插件包 | `GET /v1/pet/packages`；`GET /v1/pet/package.zip?target=generic`；`POST /v1/pet/package/install` | 200；6 个目标（openai/vpet/my-neuro/coopanion/generic/trae）；zip 内含 `voiceforge-pet.json`、`config.json`、`speak.py`、`install.py`；`config.json` 的 `profile=generic`、`base_url` 为请求 Host；安装后 `generic` 默认播放开关打开；未知 target 返回 400 并列出可选值 | 通过 |

## 4. 浏览器验证

| 场景 | 结果 |
|---|---|
| 打开 `/ui` | 标题、五个标签页、状态栏正常；状态栏显示后端链路、音色数、ffmpeg、Edge、ASR |
| 合成调试 | 点击「合成试听」后出现播放器（4 秒音频），元数据含后端/音色/情绪/分句/词级时间戳 |
| 音色克隆 | 默认只有拖拽区 +「音色名称（可选）」+「高级选项」折叠块；拖拽区、名称框正常显示，折叠块默认收起、点击可展开角色描述/预设/参考文本/手动 RVC |
| 音色转换 | 目标音色下拉含「桌宠助理-慧慧 · 参考音频」；选中后出现提示「该音色没有 RVC 权重，将自动走「语音识别 → 参考音色合成」」；「初音未来 · RVC」显示 RVC 模式 |
| 语音识别 | 音频文件、语言选择、开始识别按钮完整 |
| 接入 AI 宠物 | 6 张适配卡；OpenAI / Trae / VPet / 通用 HTTP / Coopanion 卡都有「安装宠物语音插件」「下载插件包」，点击 OpenAI 卡安装后提示「已安装到 ~/.voiceforge/adapters/openai」；CC Switch 卡展示 Hook/notify、插件/MCP、OpenAI 三种模式与示例地址 |
| 新情绪参数 | 选中 `tsundere` 后显示「语速 ×1.03 · 音量 ×1.03 · 停顿 ×0.94 · 音高 +0.35」 |
| 情绪滑块 | 选中 `tsundere` 后四个滑块启用；语速拖到 1.25 后出现「已微调」；点「试听此情绪」返回 200，播放器时长 4.228 秒，显示后端 edge/情绪 tsundere |
| 音色克隆可视化 | 拖拽区、5 个角色预设、RVC 开关正常；勾选 RVC 后出现 `.pth`/`.index` 字段；音色列表含试听/合成/删除（预设与 RVC 现已收进「高级选项」） |
| 新情绪合成 | 选中 `tsundere` 合成成功，元数据 `情绪：tsundere`，音频可播放 |

## 5. CI 记录

| 项 | 值 |
|---|---|
| 工作流 | `.github/workflows/tests.yml` |
| 运行记录 | [Actions · tests](https://github.com/YZMyyxhsshly520/voiceforge/actions/workflows/tests.yml)（每次推送自动跑） |
| 本地验证 | `python -m unittest discover -s tests -v` → 164 项通过 |
| 结果 | success |

CI 安装 ffmpeg 与 `requirements.txt` 后执行 `python -m unittest discover -s tests -v`，不依赖模型权重和外部网络。

## 6. 已知限制

- Trae 宠物没有公开的自定义 TTS 输出接口，只能通过 OpenAI 兼容地址、Skill/Hooks 或 STT 接入；不把平台不存在的插件 API 当作已支持。
- 通用插件包覆盖的是协议族（OpenAI 兼容 / 本地 HTTP / 客户端脚本），不是逐个桌宠的安装器；个别桌宠版本改了设置页字段时，以 `voiceforge-pet.json` 里的标准四件套对照官方文档填写。
- CC Switch 没有统一的宠物 API，多工具接入依赖各工具自己的 Hook、notify、插件或 MCP；矩阵里用 `conditional` 标注，具体字段以工具当前版本为准。
- Hook 播放发生在服务所在机器；服务在远端时用 `audio=1` 取回音频，不能依赖 `play=true`。
- RVC 转换和 ASR 不在 CI 中执行：CI 没有本地权重与 SenseVoice 模型，二者由真实接口验证覆盖。
- 参考音色转换依赖 ASR：先转写再用目标音色重新合成，只还原「说什么」，不保留原始语速、停顿和情绪；ASR 离线时 `/convert` 返回 503 并给出启动方法。
- Edge TTS 依赖网络，网络不稳定时会降级到 `mock`；响应头 `X-Voiceforge-Note` 会说明原因。
- 当前没有接入代码覆盖率统计工具，测试以行为覆盖为主。

## 7. 复现步骤

```powershell
# 1. 自动化测试
python -m unittest discover -s tests -v

# 2. 启动服务（asr.enabled=true 时 ASR、RVC、GPT-SoVITS 会在后台各自启动）
voiceforge serve

# 3. 打开调试台
start http://127.0.0.1:8765/ui

# 4. 命令行快速验证
voiceforge say "[傲娇]才不是特意等你呢。[hmph]" --persona cute --emotion tsundere

# 5. 宠物 Hook（不播放）
'{"hook_event_name":"Stop"}' | voiceforge hook claude-code --no-play

# 6. 真实录音端到端（需 ASR 在线）
python -m unittest tests.test_clone_recorder -v
curl.exe -X POST http://127.0.0.1:8765/v1/audio/transcriptions -F "file=@tests/fixtures/recorder.m4a" -F "language=zh"
```
