"""通用宠物语音插件包：一份代码适配大多数桌宠、智能体与语音客户端。

桌宠的 TTS 接入方式不统一，但绝大多数落在三个协议族里：

1. OpenAI 兼容（AIRI、Amica、SillyTavern、Open-LLM-VTuber、VPetTTS、my-neuro…）——
   填 base_url / api_key / model / voice 就能说话；
2. 本地 HTTP（ChatWaifu、AI-vtuber、Edge TTS 客户端）——直接 GET /tts?text=…；
3. 客户端技能 / 脚本（Trae 宠物、任何能执行命令的桌宠）——用自带 speak.py
   请求 /v1/audio/speech 并在本机播放。

所以这里按协议族生成插件包，而不是给某个产品定制：

- `voiceforge-pet.json`：这台电脑的 TTS 地址、密钥、默认音色与粘贴位置；
- `speak.py`：标准库直连 `/v1/audio/speech` 并播放，`--install` 会重新探测本机地址；
- `install.py`：在**下载插件的那台电脑**上运行一次，自动探测/拉起本机 VoiceForge、
  写回 config.json、打开对应接入方式的服务端默认播放，并试播一句；
- `README.md`：该目标具体填哪几项。

Trae 目标复用 traeplugin 的 Skill 包（SKILL.md + resources/speak.py），保持兼容。
"""

from __future__ import annotations

import io
import json
import os
import zipfile
from datetime import datetime
from pathlib import Path

from . import __version__, traeplugin
from .config import AppConfig

DEFAULT_BASE = "http://127.0.0.1:8765"
STABLE_DIR = ".voiceforge"

TARGET_IDS = ("openai", "vpet", "my-neuro", "coopanion", "generic", "trae")

# 同一个协议族的不同产品名，统一落到一个可安装目标上
ALIASES = {
    "airi": "openai",
    "amica": "openai",
    "sillytavern": "openai",
    "open-llm-vtuber": "openai",
    "open_llm_vtuber": "openai",
    "chatwaifu": "generic",
    "ai-vtuber": "generic",
    "cc-switch": "generic",
    "skill": "trae",
    "trae-pet": "trae",
}

TARGETS: dict[str, dict] = {
    "openai": {
        "title": "OpenAI 兼容 TTS 客户端",
        "family": "openai",
        "adapter": "openai",
        "targets": ["AIRI", "Amica", "SillyTavern", "Open-LLM-VTuber", "my-neuro", "其他能填 TTS 地址的桌宠"],
        "how": "TTS 服务商选「OpenAI 兼容 / 自定义 TTS」，Base URL 填 api_base，API Key 填 api_key，Voice 填 voice。",
    },
    "vpet": {
        "title": "VPet（VPetLLM / VPetTTS）",
        "family": "openai",
        "adapter": "vpet",
        "targets": ["VPet", "VPetLLM", "VPet.Plugin.CustomTTS"],
        "how": "Provider 选 OpenAI，再填 vpet_settings 里的 ApiKey/BaseUrl/Model/Voice；关缓存、关括号过滤才能让情绪标记与变声器即时生效。",
    },
    "my-neuro": {
        "title": "my-neuro（云配置 → 云端 TTS）",
        "family": "openai",
        "adapter": "openai",
        "targets": ["my-neuro", "my-neuro 云配置面板"],
        "how": "在 my-neuro 的云端配置里把 TTS 服务商选成 OpenAI 兼容，Base URL 填 api_base。",
    },
    "coopanion": {
        "title": "Coopanion / cortico 变声插件",
        "family": "hybrid",
        "adapter": "coopanion",
        "targets": ["Coopanion", "cortico-world-rvc-for-coopanion"],
        "how": "优先用 OpenAI 兼容 TTS（api_base）；只支持 cortico 协议时用 convert_url 的 multipart /convert。",
    },
    "generic": {
        "title": "通用 HTTP 桌宠 / 脚本",
        "family": "http",
        "adapter": "generic",
        "targets": ["ChatWaifu", "AI-vtuber", "只支持 GET /tts?text= 的轻量桌宠", "快捷指令 / 自动化脚本"],
        "how": "直接 GET get_tts_url；需要 JSON、流式或词级时间戳时用 tts_url。",
    },
    "trae": {
        "title": "Trae 宠物语音技能",
        "family": "skill",
        "adapter": "trae",
        "targets": ["Trae 桌面宠物", "TRAE Pets"],
        "how": "Trae 宠物没有 TTS 地址设置；导入技能后由助手在每轮回复结束时调用 speak.py 播放。",
    },
}


def home_dir(home: str | Path | None = None) -> Path:
    if home:
        return Path(home).expanduser()
    return Path(os.environ.get("USERPROFILE") or Path.home()).expanduser()


def adapters_root(home: str | Path | None = None) -> Path:
    return home_dir(home) / STABLE_DIR / "adapters"


def adapter_dir(target: str, home: str | Path | None = None) -> Path:
    return adapters_root(home) / normalize(target)


def normalize(target: str) -> str:
    """把产品名/别名收敛成可安装目标；不认识就报错并列出可选值。"""
    key = str(target or "").strip().lower()
    key = ALIASES.get(key, key)
    if key not in TARGETS:
        raise ValueError(f"不认识的插件目标：{target or '（空）'}，可选：{', '.join(TARGET_IDS)}")
    return key


def speech_adapter(target: str) -> str:
    """目标对应的「服务端默认播放」开关 id。"""
    return str(TARGETS[normalize(target)]["adapter"])


def adapter_config(target: str, base_url: str, api_key: str = "", voice: str = "") -> dict:
    """机器可读的接入配置：宠物、脚本和页面都读这一份。"""
    name = normalize(target)
    root = (base_url or DEFAULT_BASE).rstrip("/")
    config = {
        "target": name,
        "title": TARGETS[name]["title"],
        "family": TARGETS[name]["family"],
        "targets": list(TARGETS[name]["targets"]),
        "how": TARGETS[name]["how"],
        "api_base": root + "/v1",
        "tts_url": root + "/v1/audio/speech",
        "tts_stream_url": root + "/v1/audio/speech?stream=1&stream_format=ndjson",
        "get_tts_url": root + "/tts?text=你好&format=wav",
        "stt_url": root + "/v1/audio/transcriptions",
        "voices_url": root + "/v1/voices",
        "health_url": root + "/health",
        "pet_event_url": root + "/v1/pet/event",
        "pet_hook_url": root + "/v1/pet/hook/{tool}",
        "speech_toggle_url": root + "/v1/pet/speech",
        "api_key": api_key or "voiceforge",
        "model": "voiceforge",
        "voice": voice or "",
        "response_format": "wav",
        "body_template": {
            "model": "voiceforge",
            "input": "[joy]主人回来啦",
            "voice": voice or "",
            "response_format": "wav",
        },
        "markup": {
            "emotion": [
                "joy", "sad", "soft", "excited", "shy", "angry", "surprise", "fear", "disgust",
                "proud", "confused", "sleepy", "tsundere", "love", "panic", "cold", "neutral",
            ],
            "paralanguage": ["laugh", "sigh", "breath", "cough", "hum", "gasp", "sniff", "hmph"],
        },
        "version": __version__,
        "created_at": datetime.now().isoformat(timespec="seconds"),
    }
    if name == "vpet":
        config["vpet_settings"] = {
            "Provider": "OpenAI",
            "OpenAI": {
                "ApiKey": config["api_key"],
                "BaseUrl": root + "/v1",
                "Model": "voiceforge",
                "Voice": voice or "",
                "Format": "mp3",
            },
            "EnableCache": False,
            "TextFilter": {"SquareBracket": False, "AngleBracket": False},
        }
    if name == "coopanion":
        config["convert_url"] = root + "/convert"
        config["convert_fields"] = ["voice", "pitch", "indexRate", "protect"]
    return config


def describe(target: str, base: str) -> dict:
    """给接入页/清单用的条目，带下载与安装地址。"""
    name = normalize(target)
    root = base.rstrip("/")
    return {
        "target": name,
        "title": TARGETS[name]["title"],
        "family": TARGETS[name]["family"],
        "targets": list(TARGETS[name]["targets"]),
        "how": TARGETS[name]["how"],
        "install_url": root + "/v1/pet/package/install",
        "download_url": root + "/v1/pet/package.zip?target=" + name,
        "dir": str(adapter_dir(name)),
        "speak": str(adapter_dir(name) / "speak.py"),
        "label": "安装宠物语音插件",
    }


def packages(base: str, api_key: str = "", voice: str = "") -> list[dict]:
    root = base.rstrip("/")
    items = []
    for name in TARGET_IDS:
        item = describe(name, root)
        item["api_base"] = root + "/v1"
        item["api_key"] = api_key or "voiceforge"
        item["model"] = "voiceforge"
        item["voice"] = voice or ""
        items.append(item)
    return items


INSTALL_SOURCE = '''#!/usr/bin/env python3
"""一键接入：把语音插件装到本机并用这台电脑的 TTS 地址自动配置。

    python install.py

做的事：复制到 ~/.voiceforge/adapters/{target}/ → 探测本机 VoiceForge（没跑就后台拉起）
→ 写回 config.json → 打开 {target} 的默认播放 → 试播一句。
"""

from __future__ import annotations

import importlib.util
import json
import shutil
from pathlib import Path

TARGET = "{target}"
HERE = Path(__file__).resolve().parent
STABLE = Path.home() / ".voiceforge" / "adapters" / TARGET


def main() -> int:
    STABLE.mkdir(parents=True, exist_ok=True)
    for name in ("speak.py", "config.json", "voiceforge-pet.json", "README.md"):
        source = HERE / name
        if source.is_file():
            shutil.copyfile(source, STABLE / name)
    spec = importlib.util.spec_from_file_location("voiceforge_pet_speak", STABLE / "speak.py")
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    result = module.install(preview=True)
    result["installed_to"] = str(STABLE)
    result["target"] = TARGET
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
'''


def readme_markdown(target: str, base_url: str, voice: str = "") -> str:
    name = normalize(target)
    meta = TARGETS[name]
    targets = "、".join(meta["targets"])
    root = (base_url or DEFAULT_BASE).rstrip("/")
    return f"""# {meta['title']} · VoiceForge 语音插件

适用：{targets}

## 三步接入

1. 在这台电脑上运行一次 `python install.py`（或 `python speak.py --install`）。
   它会探测本机 VoiceForge 的 TTS 地址，没跑就后台拉起服务，写回 `config.json`，
   打开 `{name}` 的默认播放并试播一句；换电脑后重跑一次即可，不需要手改地址。
2. 按下面这一行把配置填进桌宠：
   > {meta['how']}
3. 想单独说一句：`python speak.py "主人，我回来啦"`（可加 `--voice 音色id`）。

## 本包写好的配置

| 字段 | 值 |
|---|---|
| API Base | `{root}/v1` |
| 语音合成 | `{root}/v1/audio/speech` |
| 通用 GET | `{root}/tts?text=你好` |
| 语音识别 | `{root}/v1/audio/transcriptions` |
| 音色列表 | `{root}/v1/voices` |
| 默认音色 | `{voice or '（服务端默认）'}` |
| 模型名 | `voiceforge` |

`voiceforge-pet.json` 里有完整字段（含 api_key、请求体模板、情绪标记），
桌宠或插件可以直接读它，不必手工抄。

## 文件

| 文件 | 说明 |
|---|---|
| `install.py` | 换电脑后的一键安装：自动匹配本机 TTS 地址并试播 |
| `speak.py` | 请求 `/v1/audio/speech` 并在本机播放；`--status` 自检 |
| `voiceforge-pet.json` | 机器可读的接入配置 |
| `config.json` | speak.py 使用的地址、密钥、音色（install 会自动改写） |

## 边界

- 播放发生在**运行 VoiceForge 的那台电脑**；服务在远端时请把 `api_base` 改成内网地址并设置 `server.token`。
- 插件只负责「让桌宠出声」，不控制桌宠动画、口型或动作。
- 文本里的 `[joy]`、`[laugh]` 等标记由 VoiceForge 解析；桌宠如果会过滤方括号，记得关掉过滤。
"""


def package_files(
    target: str,
    base_url: str,
    api_key: str = "",
    voice: str = "",
    project_dir: str = "",
) -> dict[str, str]:
    """插件包的全部文本文件；键是压缩包内相对路径。"""
    name = normalize(target)
    if name == "trae":
        # Trae 用技能包（SKILL.md + resources/speak.py + config.json）
        return traeplugin.files(base_url, api_key, voice, project_dir)
    config = json.dumps(
        traeplugin.config_payload(base_url, api_key, voice, project_dir, profile=name),
        ensure_ascii=False,
        indent=2,
    ) + "\n"
    pet = json.dumps(adapter_config(name, base_url, api_key, voice), ensure_ascii=False, indent=2) + "\n"
    return {
        "voiceforge-pet.json": pet,
        "config.json": config,
        "speak.py": traeplugin.SPEAK_SOURCE,
        "install.py": INSTALL_SOURCE.format(target=name),
        "README.md": readme_markdown(name, base_url, voice),
    }


def zip_bytes(
    target: str,
    base_url: str,
    api_key: str = "",
    voice: str = "",
    project_dir: str = "",
) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for filename, content in package_files(target, base_url, api_key, voice, project_dir).items():
            archive.writestr(filename, content)
    return buffer.getvalue()


def install(
    cfg: AppConfig,
    target: str,
    base_url: str,
    voice: str = "",
    *,
    home: str | Path | None = None,
) -> dict:
    """把插件落到本机：Trae 写技能目录，VPet 改 settings.json，其余写 ~/.voiceforge/adapters。"""
    name = normalize(target)
    api_key = cfg.server.token or "voiceforge"
    project_dir = str(Path(__file__).resolve().parents[1])
    if name == "trae":
        return traeplugin.install(cfg, base_url, voice, home=home)
    root = adapter_dir(name, home)
    root.mkdir(parents=True, exist_ok=True)
    written = []
    for filename, content in package_files(name, base_url, api_key, voice, project_dir).items():
        path = root / filename
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        written.append(str(path))
    result: dict = {
        "ok": True,
        "target": name,
        "title": TARGETS[name]["title"],
        "dir": str(root),
        "speak": str(root / "speak.py"),
        "config": str(root / "config.json"),
        "base_url": (base_url or DEFAULT_BASE).rstrip("/"),
        "voice": voice,
        "files": written,
        "hint": f"桌宠里按 {TARGETS[name]['how']} 填；换电脑后在该目录运行 python install.py",
    }
    # data/install/<target>.json 与 installer 的插件配置保持一致，便于排查
    install_dir = Path(cfg.data_dir).expanduser() / "install"
    install_dir.mkdir(parents=True, exist_ok=True)
    machine = install_dir / f"{name}.json"
    machine.write_text(
        json.dumps(adapter_config(name, base_url, api_key, voice), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    result["machine_config"] = str(machine)
    if name == "vpet":
        # 懒导入：installer 反过来依赖本模块，放在函数里避免循环导入
        from . import installer

        result["vpet"] = installer.patch_vpet_settings(cfg, voice)
        result["ok"] = bool(result["vpet"].get("ok")) or result["ok"]
    return result
