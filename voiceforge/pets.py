"""AI 宠物接入层：把 voiceforge 的能力翻译成桌宠/智能体看得懂的接入清单。

Trae 的桌面宠物（悬浮球、TRAE Pets）目前没有公开的「自定义 TTS 地址」设置项，
所以这里按可用性从高到低给出三条路：

1. OpenAI 兼容地址——宠物或它的插件只要能填 base_url，就能直接说话；
2. 本地 HTTP / Skill / MCP——Trae Skill、Hooks 或自定义工具在本地调这几个接口；
3. 语音输入——把 /v1/audio/transcriptions 当成 STT 地址填给宠物。

所有 URL 都按请求实际使用的 Host 生成，局域网里用 http://<内网IP>:8765 也能直接复制。
"""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path

from . import __version__, petpack, traeplugin
from .config import AppConfig

# 页面与接口的说明集中放这里，改一处就能同时更新 /v1/pet/adapters 和接入文档
TRAE_NOTE = (
    "Trae 官方宠物目前只有语音输入，没有语音输出开关或可填的 TTS 地址。"
    "点「安装宠物语音技能」后，助手每轮回复会调用本机 TTS 地址并在客户端播放。"
)

ENDPOINT_TABLE = {
    "tts": {"method": "POST", "path": "/v1/audio/speech", "content_type": "application/json"},
    "tts_stream": {"method": "POST", "path": "/v1/audio/speech?stream=1&stream_format=ndjson"},
    "stt": {"method": "POST", "path": "/v1/audio/transcriptions", "content_type": "multipart/form-data"},
    "clone": {"method": "POST", "path": "/v1/voices/import/upload", "content_type": "multipart/form-data"},
    "convert": {"method": "POST", "path": "/convert", "content_type": "multipart/form-data"},
    "voices": {"method": "GET", "path": "/v1/voices"},
    "health": {"method": "GET", "path": "/health"},
    "pet_tools": {"method": "GET", "path": "/v1/pet/tools"},
    "pet_event": {"method": "POST", "path": "/v1/pet/event", "content_type": "application/json"},
    "pet_hook": {"method": "POST", "path": "/v1/pet/hook/{tool}", "content_type": "application/json"},
}


def _fill(base: str) -> dict:
    """把接口表里的相对路径补成完整 URL。"""
    items = {}
    for key, item in ENDPOINT_TABLE.items():
        items[key] = {**item, "url": base + item["path"]}
    return items


# 「开启语音输出」开关：按接入方式落盘在 data/pet_speech.json，重启后保持
SPEECH_FILE = "pet_speech.json"
DEFAULT_SPEECH_TEXT = "你好，语音输出已经打开啦。"
# 接入方式 id 的唯一来源：参数校验、GET 全量状态、接入卡片注入都用它
ADAPTER_IDS = ("openai", "trae", "vpet", "cc-switch", "generic", "coopanion")

# hook 里的工具名 → 接入方式 id；没显式传 play 时，事件是否出声跟随该开关
CC_SWITCH_TOOLS = frozenset(
    {
        "claude-code", "codex", "claude-desktop", "gemini-cli", "grok-build", "opencode",
        "openclaw", "hermes-agent", "pi", "minimax-code", "kimi-code", "deepseek-harness",
        "oh-my-pi", "workbuddy", "antigravity", "github-copilot-cli",
    }
)


def speech_owner(tool: str) -> str:
    """把事件里的工具名归到某个接入方式，开关按接入方式统一生效。"""
    key = str(tool or "").strip().lower()
    if key == "trae":
        return "trae"
    if key == "vpet":
        return "vpet"
    if key == "coopanion":
        return "coopanion"
    if key in ("openai", "airi", "my-neuro", "sillytavern"):
        return "openai"
    if key in CC_SWITCH_TOOLS:
        return "cc-switch"
    return "generic"


_SPEECH_CACHE: dict[str, tuple[int, dict[str, bool]]] = {}
_SPEECH_LOCK = threading.Lock()


def _speech_path(cfg: AppConfig) -> Path:
    return Path(cfg.data_dir).expanduser() / SPEECH_FILE


def speech_switches(cfg: AppConfig) -> dict[str, bool]:
    """读开关；文件没变时复用缓存，Hook 高频调用不会反复读盘。"""
    path = _speech_path(cfg)
    try:
        stamp = path.stat().st_mtime_ns
    except OSError:
        return {}
    with _SPEECH_LOCK:
        cached = _SPEECH_CACHE.get(str(path))
        if cached and cached[0] == stamp:
            return dict(cached[1])
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    if not isinstance(raw, dict):
        return {}
    switches = {str(key): bool(value) for key, value in raw.items()}
    with _SPEECH_LOCK:
        _SPEECH_CACHE[str(path)] = (stamp, switches)
    return dict(switches)


def speech_all(cfg: AppConfig) -> dict[str, bool]:
    """所有接入方式的开关；未设置的一律 false，调用方不用再补默认值。"""
    switches = speech_switches(cfg)
    return {adapter: bool(switches.get(adapter, False)) for adapter in ADAPTER_IDS}


def speech_enabled(cfg: AppConfig, adapter: str) -> bool:
    return bool(speech_switches(cfg).get(adapter, False))


def set_speech(cfg: AppConfig, adapter: str, enabled: bool) -> dict[str, bool]:
    switches = speech_switches(cfg)
    switches[str(adapter)] = bool(enabled)
    path = _speech_path(cfg)
    path.parent.mkdir(parents=True, exist_ok=True)
    # 先写临时文件再替换，进程中断也不会留下半截 JSON
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(switches, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)
    result = {key: bool(switches.get(key, False)) for key in ADAPTER_IDS}
    with _SPEECH_LOCK:
        _SPEECH_CACHE[str(path)] = (path.stat().st_mtime_ns, switches)
    return result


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


def tool_matrix(base: str) -> list[dict]:
    """CC Switch 管理的 16 个 AI 工具 + 常见桌宠，各自怎么把事件变成声音。

    support 的含义：
      native     官方提供 hook / notify / 插件事件，可稳定接入；
      conditional 有 Hook、插件、MCP 或自定义命令，具体以该工具当前版本为准；
      generic    只支持 OpenAI TTS 或命令行包装。
    """
    hook = base + "/v1/pet/hook/"
    event = base + "/v1/pet/event"

    def item(tool, name, vendor, mode, support, how, snippet=""):
        return {
            "id": tool,
            "name": name,
            "vendor": vendor,
            "mode": mode,
            "support": support,
            "hook_url": hook + tool,
            "event_url": event,
            "how": how,
            "snippet": snippet,
        }

    return [
        item(
            "claude-code", "Claude Code", "Anthropic", "Hook", "native",
            "在 .claude/settings.json 的 Stop / Notification hooks 里 POST 事件；Stop 没有正文时服务会读 transcript。",
            "{\"hooks\":{\"Stop\":[{\"hooks\":[{\"type\":\"command\",\"command\":\"curl.exe -s -X POST \\\""
            + hook
            + "claude-code?play=1\\\" -H \\\"Content-Type: application/json\\\" --data-binary @-\"}]}]}}",
        ),
        item(
            "codex", "Codex", "OpenAI", "notify Hook", "native",
            "config.toml 的 notify 指向 curl 或 voiceforge hook；服务识别 agent-turn-complete。",
            "notify = [\"voiceforge\", \"hook\", \"codex\", \"--play\"]",
        ),
        item(
            "claude-desktop", "Claude Desktop", "Anthropic", "MCP / Skill", "conditional",
            "用 MCP 的 HTTP/shell 工具调用 /v1/pet/event，或把 voiceforge hook 包成 Skill。",
        ),
        item(
            "gemini-cli", "Gemini CLI", "Google", "Hook / 自定义命令", "conditional",
            "在 Hook 或包装脚本里把事件 POST 到 /v1/pet/hook/gemini-cli。",
        ),
        item(
            "grok-build", "Grok Build", "xAI", "自定义命令 / MCP", "conditional",
            "通过自定义命令或 MCP 工具调用 /v1/pet/event。",
        ),
        item(
            "opencode", "OpenCode", "OpenCode", "插件事件", "conditional",
            "在 session.idle / session.error 等插件事件里 fetch /v1/pet/event。",
            "await fetch(\"" + event + "\",{method:\"POST\",headers:{\"Content-Type\":\"application/json\"},"
            "body:JSON.stringify({tool:\"opencode\",event:\"done\"})})",
        ),
        item(
            "openclaw", "OpenClaw", "OpenClaw", "MCP / Skill", "conditional",
            "用 MCP 或 Skill 调 /v1/pet/event，事件名用 done / error / notification。",
        ),
        item(
            "hermes-agent", "Hermes Agent", "Nous", "MCP / Skill", "conditional",
            "在 Agent 完成或需要确认时调 /v1/pet/hook/hermes-agent。",
        ),
        item(
            "pi", "Pi", "Inflection", "自定义命令", "conditional",
            "包装 CLI 或 MCP 工具，把完成事件发给 /v1/pet/event。",
        ),
        item(
            "minimax-code", "MiniMax Code", "MiniMax", "MCP / Skill", "conditional",
            "用 MCP/Skill 调 /v1/pet/event。",
        ),
        item(
            "kimi-code", "Kimi Code", "Moonshot", "MCP / Skill", "conditional",
            "用 MCP/Skill 调 /v1/pet/event。",
        ),
        item(
            "deepseek-harness", "DeepSeek Harness", "DeepSeek", "MCP / 自定义命令", "conditional",
            "在任务完成/失败时调 /v1/pet/hook/deepseek-harness。",
        ),
        item(
            "oh-my-pi", "Oh My Pi", "Oh My Pi", "自定义命令", "conditional",
            "包装命令或 MCP 工具，把事件发给 /v1/pet/event。",
        ),
        item(
            "workbuddy", "WorkBuddy", "Tencent", "MCP / Skill", "conditional",
            "用 MCP/Skill 调 /v1/pet/event；WorkBuddy 的桌宠可直接播放返回音频。",
        ),
        item(
            "antigravity", "Antigravity", "Google", "自定义命令", "conditional",
            "在终端包装 agy 命令，把开始/结束事件发给 /v1/pet/event。",
        ),
        item(
            "github-copilot-cli", "GitHub Copilot CLI", "GitHub", "自定义命令", "conditional",
            "用 shell 包装或 MCP 工具调 /v1/pet/event。",
        ),
        item(
            "trae", "Trae 宠物", "ByteDance", "Skill / HTTP", "conditional",
            "Trae 宠物只支持语音输入；安装 VoiceForge 宠物语音技能后，助手每轮回复会调用本机 TTS 并在客户端播放。",
        ),
        item(
            "vpet", "VPet", "社区", "OpenAI TTS", "native",
            "VPetTTS 选 OpenAI，BaseUrl 填 " + base + "/v1。",
        ),
        item(
            "airi", "AIRI", "社区", "OpenAI TTS", "native",
            "OpenAI 兼容地址 " + base + "/v1。",
        ),
        item(
            "generic", "通用脚本 / 桌宠", "—", "HTTP / CLI", "native",
            "任何能发 HTTP 或执行命令的工具，都可以 POST /v1/pet/event 或运行 voiceforge hook。",
        ),
    ]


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
    items = [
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
                    "name": "① 其他支持 TTS 地址的客户端（Trae 宠物无此设置）",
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
            "plugin": {
                "name": traeplugin.SKILL_NAME,
                "install_url": base + "/v1/pet/trae/install",
                "download_url": base + "/v1/pet/trae/plugin.zip",
                "dir": str(traeplugin.skill_dir()),
                "speak": str(traeplugin.runtime_dir() / "speak.py"),
            },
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
            "id": "cc-switch",
            "name": "CC Switch 管理的 AI 工具（16 个）",
            "targets": [
                "Claude Code", "Codex", "Gemini CLI", "OpenCode", "OpenClaw",
                "Hermes Agent", "Kimi Code", "WorkBuddy", "GitHub Copilot CLI",
            ],
            "summary": (
                "CC Switch 本身是供应商切换器，没有宠物 API；这里统一接它管理的 AI 工具："
                "有 Hook/notify 的用 /v1/pet/hook/{tool}，插件/MCP 用 /v1/pet/event，"
                "只支持 TTS 的用 OpenAI 兼容地址。"
            ),
            "config": {
                "hook_url": endpoints["pet_hook"]["url"],
                "event_url": endpoints["pet_event"]["url"],
                "tools_url": endpoints["pet_tools"]["url"],
                "play": "在 URL 后加 ?play=1 让服务在本机直接播放",
                "tools": 20,
            },
            "modes": [
                {
                    "id": "hook",
                    "name": "① Hook / notify（Claude Code、Codex 等）",
                    "example": endpoints["pet_hook"]["url"].replace("{tool}", "claude-code") + "?play=1",
                    "config": {"tool": "claude-code", "event": "auto", "play": True},
                },
                {
                    "id": "event",
                    "name": "② 插件 / MCP / 自定义命令",
                    "example": f'curl.exe -X POST {endpoints["pet_event"]["url"]} '
                    '-H "Content-Type: application/json" '
                    '-d "{\\"tool\\":\\"opencode\\",\\"event\\":\\"done\\",\\"play\\":true}"',
                    "config": {"tool": "opencode", "event": "done", "text": "", "play": True},
                },
                {
                    "id": "openai",
                    "name": "③ 只支持 TTS 地址的工具",
                    "example": base + "/v1",
                    "config": dict(openai),
                },
            ],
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
    # 每个接入方式都带「开启语音输出」开关与试播文案，UI 和插件读同一个状态
    switches = speech_all(cfg)
    for item in items:
        item["speech"] = {
            "enabled": switches[item["id"]],
            "toggle_url": base + "/v1/pet/speech",
            "preview_text": DEFAULT_SPEECH_TEXT,
        }
    # 能装插件的接入方式都带上插件包描述：接入页据此显示「安装 / 下载」
    package_targets = {"openai": "openai", "vpet": "vpet", "generic": "generic", "coopanion": "coopanion"}
    for item in items:
        target = package_targets.get(item["id"])
        if target and not item.get("plugin"):
            item["plugin"] = petpack.describe(target, base)
    return items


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
            "pet_event": endpoints["pet_event"],
            "pet_hook": endpoints["pet_hook"],
            "pet_tools": endpoints["pet_tools"],
        },
        "pet_tools": base + "/v1/pet/tools",
        "pet_packages": {
            "list": base + "/v1/pet/packages",
            "install": base + "/v1/pet/package/install",
            "download": base + "/v1/pet/package.zip?target=openai",
            "targets": list(petpack.TARGET_IDS),
            "note": "包内 install.py 在下载它的电脑上自动探测本机 TTS 地址、必要时拉起服务并试播",
        },
        "trae_plugin": {
            "install": base + "/v1/pet/trae/install",
            "download": base + "/v1/pet/trae/plugin.zip",
            "skill": traeplugin.SKILL_NAME,
            "note": "Trae 宠物没有语音输出设置；安装技能后由助手在客户端调用本机 TTS 播放",
        },
        "speech_output": {
            "toggle_url": base + "/v1/pet/speech",
            "enabled": sorted(adapter for adapter, value in speech_all(cfg).items() if value),
            "note": "GET 查开关，POST {adapter, enabled} 切换；只控制服务端事件播放，不给桌宠安装语音能力",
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
