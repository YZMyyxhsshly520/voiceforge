# VoiceForge 宠物语音

这是 VoiceForge 生成的 Trae 技能包，用来让助手在每轮回复后调用本机 TTS 说话。

## 安装

- 本机：`POST /v1/pet/trae/install`，或运行 `voiceforge install --plugin trae --apply`；
- 换电脑：在 Trae 的 设置 → 技能与命令 → 创建 → 导入，上传本目录打包的 zip；
- 首次使用：`python resources/speak.py --install`，自动探测这台电脑的 VoiceForge 地址。

## 文件

| 文件 | 说明 |
|---|---|
| `SKILL.md` | 技能说明与调用规则 |
| `resources/speak.py` | 直接请求 `/v1/audio/speech` 并在本机播放 |
| `resources/config.json` | 安装时写入的 TTS 地址、api_key、默认音色 |

健康检查：`GET /health`；音色列表：`GET /v1/voices`。
