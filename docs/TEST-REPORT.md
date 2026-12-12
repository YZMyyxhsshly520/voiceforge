# 测试记录

记录时间：2026-12-12（Asia/Shanghai）
测试对象：Voiceforge `c9ebe9b` 之后的文档与新增音色/情绪调整

## 1. 测试环境

| 项 | 值 |
|---|---|
| 操作系统 | Windows（PowerShell 5） |
| 本地 Python | 3.14 |
| CI 环境 | GitHub Actions `windows-latest` + Python 3.12 |
| 音频依赖 | ffmpeg 可用、pedalboard 可用 |
| 本地引擎 | GPT-SoVITS（5000）、RVC（9881）、SenseVoice ASR（9883） |
| 测试数据 | 临时数据目录 + mock 后端；E2E 使用 `data/voices` 与 `data/work` 现有样例 |

## 2. 自动化测试

执行命令：

```powershell
python -m unittest discover -s tests -v
```

本次结果：

```text
Ran 110 tests in 36.921s

OK
```

按测试文件分布：

| 测试文件 | 用例数 | 覆盖内容 | 结果 |
|---|---:|---|---|
| `tests/test_http.py` | 21 | 健康检查、模型/音色、OpenAI 合成、兼容 `/tts`、Azure、ElevenLabs、ASR/转换错误、`/ui` 静态页、宠物接入清单、情绪目录 | 通过 |
| `tests/test_core.py` | 14 | 配置、音色档案、导入校验、音频工具 | 通过 |
| `tests/test_emotion_chat.py` | 14 | 情绪标记、17 种情绪、中文别名、副语言、强度、口语填充、自言自语 | 通过 |
| `tests/test_stream.py` | 13 | 逐句流式、NDJSON、PCM、快速起播、Edge 默认音色、Edge 音色列表 | 通过 |
| `tests/test_asr_presets.py` | 11 | ASR 引导、内置预设、Edge 档案 | 通过 |
| `tests/test_services.py` | 11 | 引擎状态、端口探测、VPet 配置、Trae 适配包 | 通过 |
| `tests/test_speech.py` | 10 | 清理、分句、停顿、韵律、口语化、wav 润色 | 通过 |
| `tests/test_voicefx.py` | 7 | 12 种变声器列表、wav 有效性、档案/请求参数优先级 | 通过 |
| `tests/test_compat.py` | 5 | SSML、语速/音高/音量、格式别名 | 通过 |
| `tests/test_docs.py` | 4 | 必需文档存在、Markdown 内部链接、README 文档索引、Mermaid/代码围栏 | 通过 |
| **合计** | **110** | | **全部通过** |

## 3. 真实接口验证（本地服务 8765）

验证方式：启动 `voiceforge serve`，通过 HTTP 实际请求；RVC/ASR 引擎在线后执行转换与识别。

| 编号 | 场景 | 请求 | 实际结果 | 结论 |
|---|---|---|---|---|
| E1 | 健康检查 | `GET /health` | 200；音色 5 个；链路 `gptsovits → rvc → edge → mock`；RVC/ASR 为 `running` | 通过 |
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

## 4. 浏览器验证

| 场景 | 结果 |
|---|---|
| 打开 `/ui` | 标题、五个标签页、状态栏正常；状态栏显示后端链路、音色数、ffmpeg、Edge、ASR |
| 合成调试 | 点击「合成试听」后出现播放器（4 秒音频），元数据含后端/音色/情绪/分句/词级时间戳 |
| 音色克隆 | 显示音色名称、参考音频、授权勾选；高级 RVC 权重可展开 |
| 音色转换 | 目标音色下拉包含「初音未来 · rvc」，pitch/索引占比/清辅音保护字段完整 |
| 语音识别 | 音频文件、语言选择、开始识别按钮完整 |
| 接入 AI 宠物 | 5 张适配卡；Trae 卡含「自定义 TTS」「Skill/Hooks」「语音输入」三种方式 |
| 新情绪参数 | 选中 `tsundere` 后显示「语速 ×1.03 · 音量 ×1.03 · 停顿 ×0.94 · 音高 +0.35」 |
| 新情绪合成 | 选中 `tsundere` 合成成功，元数据 `情绪：tsundere`，音频可播放 |

## 5. CI 记录

| 项 | 值 |
|---|---|
| 工作流 | `.github/workflows/tests.yml` |
| 运行 | [48951724020](https://github.com/YZMyyxhsshly520/voiceforge/actions/runs/48951724020) |
| 提交 | `c9ebe9b` |
| 结果 | success |

CI 安装 ffmpeg 与 `requirements.txt` 后执行 `python -m unittest discover -s tests -v`，不依赖模型权重和外部网络。

## 6. 已知限制

- Trae 宠物没有公开的自定义 TTS 输出接口，只能通过 OpenAI 兼容地址、Skill/Hooks 或 STT 接入；不把平台不存在的插件 API 当作已支持。
- RVC 转换和 ASR 不在 CI 中执行：CI 没有本地权重与 SenseVoice 模型，二者由真实接口验证覆盖。
- Edge TTS 依赖网络，网络不稳定时会降级到 `mock`；响应头 `X-Voiceforge-Note` 会说明原因。
- 当前没有接入代码覆盖率统计工具，测试以行为覆盖为主。

## 7. 复现步骤

```powershell
# 1. 自动化测试
python -m unittest discover -s tests -v

# 2. 启动服务与引擎
voiceforge serve
voiceforge services start --name rvc
voiceforge asr enable --yes

# 3. 打开调试台
start http://127.0.0.1:8765/ui

# 4. 命令行快速验证
voiceforge say "[傲娇]才不是特意等你呢。[hmph]" --persona cute --emotion tsundere
```
