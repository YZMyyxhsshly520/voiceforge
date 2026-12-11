"""voiceforge —— 给桌面宠物用的本地音色服务。

把「RVC 变声」和「GPT-SoVITS 声音克隆」两种能力包在一个本机 HTTP 服务里，
对外提供 OpenAI 兼容的 /v1/audio/speech，于是 my-neuro、AIRI 这类支持
自定义 TTS 地址的桌宠都能直接接入；同时提供「输入角色名 → 建音色档案」的
检索与导入流程。
"""

__version__ = "0.1.0"
