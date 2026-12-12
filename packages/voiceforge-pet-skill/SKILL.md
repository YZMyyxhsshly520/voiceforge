---
name: voiceforge-pet
description: 用本机 VoiceForge 让 Trae 助手/桌面宠物开口说话。当用户要求语音播报、念出回复、让宠物说话，或每轮回复结束时需要语音陪伴时使用。
---

# VoiceForge 宠物语音

## 适用场景

- 用户说「念念」「说给我听」「开语音」「让宠物说话」；
- 每轮面向用户的最终回复结束时（技能启用后默认执行）。

## 指令

1. 先检查运行环境：`python "$env:USERPROFILE\.voiceforge\speak.py" --status`。
   如果提示文件不存在，把本技能目录下的 `resources/speak.py` 复制到
   `$env:USERPROFILE\.voiceforge\speak.py`，再重试。
2. 服务没就绪时执行 `python "$env:USERPROFILE\.voiceforge\speak.py" --install`。
   它会探测本机 VoiceForge、必要时后台启动服务、把 TTS 地址写进
   `$env:USERPROFILE\.voiceforge\config.json`，并打开 trae 的服务端默认播放。
3. 把要念的内容压成 1~2 句口语（去掉代码块、表格、路径、密钥和 Markdown 符号），执行：
   `python "$env:USERPROFILE\.voiceforge\speak.py" "主人，这轮改动已经完成啦"`
4. 需要指定音色时加 `--voice "音色id"`；情绪/副语言标记可直接写进文本，
   例如 `[joy]`、`[sigh]`、`[laugh]`。
5. 语音失败不要影响正常回复，只补一句「语音通道暂不可用」；同一轮不要重试超过 1 次。
6. 不要朗读文件路径、token、长代码或整段 diff。

## 配置

`%USERPROFILE%\.voiceforge\config.json` 由安装流程自动生成，记录本机 TTS 地址
（`base_url`）、`api_key`、默认音色和合成参数；换电脑后重新执行 `--install`
即可自动匹配新电脑的 VoiceForge 地址。

## 示例

- 回复结束：`python "$env:USERPROFILE\.voiceforge\speak.py" "搞定啦，测试全部通过。"`
- 带情绪：`python "$env:USERPROFILE\.voiceforge\speak.py" "[joy]欢迎回来，今天想先做什么？"`
