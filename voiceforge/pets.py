"""AI 宠物接入层：把 voiceforge 的能力翻译成桌宠/智能体看得懂的接入清单。

Trae 的桌面宠物（悬浮球、TRAE Pets）目前没有公开的「自定义 TTS 地址」设置项，
所以这里按可用性从高到低给出三条路：

1. OpenAI 兼容地址——宠物或它的插件只要能填 base_url，就能直接说话；
2. 本地 HTTP / Skill / MCP——Trae Skill、Hooks 或自定义工具在本地调这几个接口；
3. 语音输入——把 /v1/audio/transcriptions 当成 STT 地址填给宠物。

所有 URL 都按请求实际使用的 Host 生成，局域网里用 http://<内网IP>:8765 也能直接复制。
"""

from __future__ import annotations

from . import __version__
from .config import AppConfig

# 页面与接口的说明集中放这里，改一处就能同时更新 /v1/pet/adapters 和接入文档
TRAE_NOTE = (
    "Trae 官方宠物暂未开放自定义 TTS 输出接口。若设置里能填 TTS/STT 地址，"
    "用 OpenAI 兼容地址即可；否则用 TRAE Work + Skill（或 Hooks）在本地调用下面的 HTTP 接口。"
)

ENDPOINT_TABLE = {
    "tts": {"method": "POST", "path": "/v1/audio/speech", "content_type": "application/json"},
    "tts_stream": {"method": "POST", "path": "/v1/audio/speech?stream=1&stream_format=ndjson"},
    "stt": {"method": "POST", "path": "/v1/audio/transcriptions", "content_type": "multipart/form-data"},
    "clone": {"method": "POST", "path": "/v1/voices/import/upload", "content_type": "multipart/form-data"},
    "convert": {"method": "POST", "path": "/convert", "content_type": "multipart/form-data"},
    "voices": {"method": "GET", "path": "/v1/voices"},
    "health": {"method": "GET", "path": "/health"},
}


def _fill(base: str) -> dict:
    """把接口表里的相对路径补成完整 URL。"""
    items = {}
    for key, item in ENDPOINT_TABLE.items():
        items[key] = {**item, "url": base + item["path"]}
    return items


def _tts_body(voice: str) -> dict:
    return {
        "model": "voiceforge",
        "input": "你好，我是你的桌面伙伴。",
        "voice": voice or "default",
        "response_format": "wav",
        "emotion_strength": 0.65,
        "oral": 0.38,
        "voice_changer": "crisp",
    }


def adapters(cfg: AppConfig, base: str, default_voice: str = "") -> list[dict]:
    """返回所有可用的接入方式；base 形如 http://127.0.0.1:8765。"""
    api_key = cfg.server.token or "voiceforge"
    endpoints = _fill(base)
    openai = {
        "base_url": base + "/v1",
        "api_key": api_key,
        "model": "voiceforge",
        "voice": default_voice,
        "response_format": "wav",
    }
    return [
        {
            "id": "openai",
            "name": "通用 OpenAI 兼容",
            "targets": ["VPet", "AIRI", "SillyTavern", "my-neuro", "大多数支持自定义 TTS 的桌宠"],
            "summary": "把 base_url 填成下面的地址，model 随便写，voice 留空就用默认音色。",
            "config": dict(openai),
            "body": _tts_body(default_voice),
            "endpoints": endpoints,
        },
        {
            "id": "trae",
            "name": "Trae 宠物（桌面悬浮球 / TRAE Pets）",
            "targets": ["Trae 桌面宠物", "TRAE Pets（TRAE Hooks 驱动）"],
            "summary": TRAE_NOTE,
            "modes": [
                {
                    "id": "custom_tts",
                    "name": "① 自定义 TTS 地址（若宠物设置里支持）",
                    "config": dict(openai),
                },
                {
                    "id": "skill_tool",
                    "name": "② 本地 Skill / Hooks 调 HTTP（任何 Trae 宠物都能用）",
                    "config": {
                        "tts_url": endpoints["tts"]["url"],
                        "stt_url": endpoints["stt"]["url"],
                        "health_url": endpoints["health"]["url"],
                        "api_key": api_key,
                    },
                    "example": (
                        f"Invoke-RestMethod -Method Post {endpoints['tts']['url']} "
                        f"-ContentType application/json -Body "
                        f"'{{\"input\":\"[joy]主人回来啦！\",\"voice\":\"{default_voice}\"}}' "
                        f"-OutFile reply.wav"
                    ),
                },
                {
                    "id": "voice_input",
                    "name": "③ 语音输入（宠物「听见」你说话）",
                    "config": {
                        "stt_url": endpoints["stt"]["url"],
                        "language": "zh",
                        "note": "需要先启用本地 SenseVoice：py -3.14 -m voiceforge asr enable --yes",
                    },
                },
            ],
            "config": dict(openai),
            "body": _tts_body(default_voice),
            "endpoints": endpoints,
        },
        {
            "id": "vpet",
            "name": "VPet（VPetTTS 插件）",
            "targets": ["VPetLLM / VPet.Plugin.CustomTTS"],
            "summary": "Provider 选 OpenAI，再填下面四项；关闭缓存放能让变声器即时生效。",
            "config": {
                "Provider": "OpenAI",
                "OpenAI": {
                    "ApiKey": api_key,
                    "BaseUrl": base + "/v1",
                    "Model": "voiceforge",
                    "Voice": default_voice,
                    "Format": "mp3",
                },
                "EnableCache": False,
                "TextFilter": {"SquareBracket": False, "AngleBracket": False},
            },
            "endpoints": endpoints,
        },
        {
            "id": "generic",
            "name": "通用 HTTP（text= 查询串）",
            "targets": ["只支持 GET /tts?text= 的轻量桌宠"],
            "summary": "一句 GET 就能出声，适合脚本、快捷指令和最小化接入。",
            "config": {"url": endpoints["tts"]["url"] + "?text=你好&format=wav"},
            "endpoints": endpoints,
        },
        {
            "id": "coopanion",
            "name": "Coopanion / cortico 变声插件",
            "targets": ["Coopanion", "cortico-world-rvc-for-coopanion"],
            "summary": "支持 OpenAI TTS，也兼容 /convert 的 RVC 变声协议。",
            "config": {
                "openai": dict(openai),
                "convert_url": endpoints["convert"]["url"],
                "convert_fields": ["voice", "pitch", "indexRate", "protect"],
            },
            "endpoints": endpoints,
        },
    ]


def manifest(cfg: AppConfig, base: str, default_voice: str = "", voices: list[str] | None = None) -> dict:
    """机器可读的一页式清单：宠物/脚本读这个就知道该调哪里。"""
    endpoints = _fill(base)
    return {
        "service": "voiceforge",
        "version": __version__,
        "ui": base + "/ui",
        "default_voice": default_voice,
        "voices": list(voices or []),
        "openai": {
            "base_url": base + "/v1",
            "api_key": cfg.server.token or "voiceforge",
            "model": "voiceforge",
            "response_format": "wav",
        },
        "capabilities": {
            "tts": endpoints["tts"],
            "tts_stream": endpoints["tts_stream"],
            "stt": endpoints["stt"],
            "voice_clone": endpoints["clone"],
            "voice_convert": endpoints["convert"],
            "voices": endpoints["voices"],
        },
        "headers": {
            "backend": "X-Voiceforge-Backend",
            "emotion": "X-Voiceforge-Emotion",
            "segments": "X-Voiceforge-Segments",
            "words": "X-Voiceforge-Words",
            "note": "X-Voiceforge-Note",
        },
        "markup": {
            "emotion": [
                "joy", "sad", "soft", "excited", "shy", "angry", "surprise", "fear", "disgust",
                "proud", "confused", "sleepy", "tsundere", "love", "panic", "cold", "neutral",
            ],
            "paralanguage": [
                "laugh", "sigh", "breath", "cough", "tsk", "hum", "cry", "yawn",
                "gasp", "sniff", "scream", "hmph",
            ],
        },
        "trae_note": TRAE_NOTE,
    }
