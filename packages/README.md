# 宠物语音插件包（GitHub 版）

这里是从 VoiceForge 生成好的插件包源码，TTS 地址用占位值 `http://127.0.0.1:8765`。
安装时 `install.py` / `speak.py --install` 会重新探测**运行它的那台电脑**的 VoiceForge 地址，
所以从 GitHub 直接下载也不用改地址。

| 目录 | target | 适合的桌宠 / 客户端 | 入口 |
|---|---|---|---|
| [voiceforge-pet-skill/](voiceforge-pet-skill/README.md) | `trae` | Trae 桌面宠物 / TRAE Pets | Trae 设置 → 技能与命令 → 导入（压缩后上传） |
| [voiceforge-pet-openai/](voiceforge-pet-openai/README.md) | `openai` | AIRI、Amica、SillyTavern、Open-LLM-VTuber、my-neuro、VPetTTS | 桌宠里填 OpenAI 兼容四件套 |

其余目标（`vpet`、`my-neuro`、`coopanion`、`generic`）不单独入库，按需生成：

```powershell
py -3 -m voiceforge package --target vpet     --out packages/voiceforge-pet-vpet
py -3 -m voiceforge package --target generic  --out packages/voiceforge-pet-generic
```

服务在运行时也可以直接下载（地址会自动写成当前请求的 Host）：

```text
http://127.0.0.1:8765/v1/pet/package.zip?target=openai
http://127.0.0.1:8765/v1/pet/package.zip?target=trae
```

`GET /v1/pet/packages` 列出全部目标；`POST /v1/pet/package/install` 可直接装到本机。

## 安装步骤（换电脑同样是这三步）

1. 这台电脑装好 VoiceForge 并跑起来一次（`pip install -e .` 后 `voiceforge serve`）；
2. 在本目录执行：
   - Trae 技能：把 `voiceforge-pet-skill/resources/` 里的 `speak.py` 复制到 `%USERPROFILE%\.voiceforge\`，再运行 `py -3 "$env:USERPROFILE\.voiceforge\speak.py" --install`；
   - 其它目标：`cd voiceforge-pet-openai` 后 `python install.py`；
3. 按各目录 `README.md` 里那一行，把 `api_base` / `api_key` / `model` / `voice` 填进桌宠。

`install.py` 会：复制到 `~/.voiceforge/adapters/<target>/` → 探测本机 `/health` → 必要时后台拉起服务 →
把可用地址写回 `config.json` → 打开该接入方式的服务端默认播放并试播一句。

## 说明

- 仓库不入库 zip 与音频（`.gitignore` 忽略 `*.zip`、`*.wav`）；需要分发包时用上面的命令或 HTTP 接口现生成。
- 插件只负责出声，不控制桌宠动画、口型、动作。
- 服务跑在远端时，把地址改成内网 IP 并设置 `server.token`；播放发生在运行服务的那台电脑。
