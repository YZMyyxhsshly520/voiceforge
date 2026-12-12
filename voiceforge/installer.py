"""安装插件：把 voiceforge 和两个推理引擎装成桌宠开箱可用的形态。

一次 install 做三件事：
1. 确认 voiceforge 服务在跑（没跑就后台拉起一份，引擎由它自启，这样进程归属清楚）；
2. 等 GPT-SoVITS(5000) / RVC(9881) 端口就绪，并把每一步结果打出来；
3. 按目标桌宠生成一份现成的接入配置（data/install/<插件>.json）；
   VPet 的 TTS 插件还能直接改它自己的 settings.json（--apply）。
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import urllib.request
from datetime import datetime
from pathlib import Path

from . import asr
from . import petpack
from .config import AppConfig
from .services import PROJECT_ROOT, tcp_ok, wait_port

PLUGINS = ("vpet", "airi", "openai", "my-neuro", "coopanion", "generic", "trae")

PLUGIN_TITLES = {
    "vpet": "VPet（创意工坊插件 VPetTTS / VPet.Plugin.CustomTTS）",
    "airi": "AIRI（OpenAI 兼容 TTS）",
    "openai": "通用 OpenAI 兼容 TTS（AIRI / Amica / SillyTavern 等）",
    "my-neuro": "my-neuro（云端配置 → 云端 TTS）",
    "coopanion": "Coopanion（OpenAI TTS 或 cortico /convert 兼容）",
    "generic": "通用 HTTP 桌宠（ChatWaifu / AI-vtuber / 脚本）",
    "trae": "Trae 宠物（桌面悬浮球 / TRAE Pets）",
}


def base_url(cfg: AppConfig) -> str:
    return f"http://{cfg.server.host}:{cfg.server.port}"


def api_base(cfg: AppConfig) -> str:
    return base_url(cfg) + "/v1"


def first_voice(cfg: AppConfig) -> str:
    from .store import VoiceStore

    profiles = VoiceStore(cfg.voices_dir).list()
    # 内置 Edge 晓晓优先，作为插件默认语音；找不到再退回最近更新的音色。
    for profile in profiles:
        if profile.kind == "edge" or profile.params.get("edge_voice"):
            return profile.id
    return profiles[0].id if profiles else ""


def adapter_pack(cfg: AppConfig, plugin: str, voice: str = "") -> dict:
    """给某个桌宠插件准备的开箱配置（地址一律写实际监听地址）。"""
    voice = voice or first_voice(cfg)
    common = {
        "base_url": api_base(cfg),
        "api_key": cfg.server.token or "voiceforge",
        "model": "voiceforge",
        "voice": voice,
        "response_format": "wav",
        "_生成时间": datetime.now().isoformat(timespec="seconds"),
        "_引擎": {
            "gptsovits": cfg.backend.gptsovits_url,
            "rvc": cfg.backend.rvc_url,
        },
    }
    if plugin == "vpet":
        return {
            "_说明": "VPetTTS 插件设置：Provider=OpenAI，把下面四项填进 TTS 设置页即可。",
            "Provider": "OpenAI",
            "OpenAI": {
                "ApiKey": common["api_key"],
                "BaseUrl": common["base_url"],
                "Model": common["model"],
                "Voice": voice,
                "Format": "mp3",
            },
            "_设置文件": str(vpet_settings_path()),
            "_人声": "默认 Edge 晓晓 + xiaoxiao 语气：语速 +3%、音高 0Hz、停顿略收紧、0.6% 轻混响。",
            "_变声器": "默认 crisp（清晰清脆）；voiceforge changer <preset> 可即时切换，可选 off/crisp/cute/deep/chipmunk/robot/radio/alien/whisper/child/ethereal/elder。",
            "_文本过滤": "SquareBracket/AngleBracket 关闭，才能让 [joy]/[laugh] 等标记传到 voiceforge；EnableCache 关闭，变声器切换才会立即生效。",
        }
    if plugin == "coopanion":
        return {
            "_说明": "Coopanion 优先用 OpenAI 兼容地址；走 cortico 协议时用 convert_bridge。",
            "A_openai_tts": dict(common),
            "B_convert_bridge": {
                "method": "POST",
                "url": base_url(cfg) + "/convert",
                "content_type": "multipart/form-data",
                "file_field": "file",
                "fields": ["voice", "pitch", "indexRate", "protect", "separator", "format"],
            },
        }
    if plugin == "trae":
        from .pets import adapters

        item = next(adapter for adapter in adapters(cfg, base_url(cfg), voice) if adapter["id"] == "trae")
        return {**item, "_生成时间": common["_生成时间"], "_调试页": base_url(cfg) + "/ui"}
    return dict(common)


def write_adapter_pack(cfg: AppConfig, plugin: str, voice: str = "") -> Path:
    out_dir = Path(cfg.data_dir).expanduser().resolve() / "install"
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{plugin}.json"
    path.write_text(
        json.dumps(adapter_pack(cfg, plugin, voice), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return path


# ---------- VPet 插件设置 ----------

def vpet_settings_path() -> Path:
    home = Path(os.environ.get("USERPROFILE") or Path.home())
    return home / "Documents" / "VPetLLM" / "TTS" / "settings.json"


def patch_vpet_settings(cfg: AppConfig, voice: str = "", path: Path | None = None) -> dict:
    """改 VPetTTS 的 OpenAI 段；改之前留一份 .bak，改完回读校验。"""
    target = path or vpet_settings_path()
    if not target.is_file():
        return {"ok": False, "path": str(target), "message": "没找到 VPet 的 TTS 设置文件，先启动一次 VPet 生成它"}
    raw = json.loads(target.read_text(encoding="utf-8"))
    backup = target.with_suffix(".json.bak")
    backup.write_bytes(target.read_bytes())
    section = raw.setdefault("OpenAI", {})
    desired = {
        "ApiKey": cfg.server.token or "voiceforge",
        "BaseUrl": api_base(cfg),
        "Model": "voiceforge",
        "Voice": voice or first_voice(cfg),
        "Format": section.get("Format") or "mp3",
    }
    changed = {k: v for k, v in desired.items() if section.get(k) != v}
    section.update(desired)
    # VPet 自带的 Speed 会和服务端的语速叠加；固定 1.0，避免把晓晓放快得失真。
    if float(raw.get("Speed", 1.0) or 1.0) != 1.0:
        changed["Speed"] = 1.0
        raw["Speed"] = 1.0
    raw["Provider"] = "OpenAI"
    raw["Enable"] = True
    # 变声器/情绪参数变化后缓存会播旧声音，关掉缓存保证即时生效。
    if raw.get("EnableCache", True):
        changed["EnableCache"] = False
        raw["EnableCache"] = False
    # 方括号/尖括号是 voiceforge 的情绪标记，不能被 VPet 提前过滤。
    filters = raw.setdefault("TextFilter", {})
    for key in ("SquareBracket", "AngleBracket"):
        if filters.get(key) is not False:
            changed[key] = False
            filters[key] = False
    target.write_text(json.dumps(raw, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    saved = json.loads(target.read_text(encoding="utf-8"))
    ok = saved.get("OpenAI", {}).get("BaseUrl") == desired["BaseUrl"]
    return {
        "ok": ok,
        "path": str(target),
        "backup": str(backup),
        "changed": changed,
        "message": "已写入" if changed else "本来就是这套配置，无需改动",
    }


# ---------- 服务拉起 ----------

def http_get(url: str, timeout: float = 5.0) -> dict | None:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8"))
    except Exception:  # noqa: BLE001 探测失败就是没起来，不需要细分
        return None


def ensure_server(cfg: AppConfig, config_path: str, *, timeout: float = 30.0) -> dict:
    """voiceforge 没在跑就在后台拉起一份（引擎由它的后台线程自启）。"""
    url = base_url(cfg)
    if tcp_ok(url, 1.0):
        return {"state": "running", "url": url, "message": "voiceforge 已在运行，直接复用"}
    log_dir = Path(cfg.data_dir).expanduser().resolve() / "work"
    log_dir.mkdir(parents=True, exist_ok=True)
    log_path = log_dir / "server.log"
    cmd = [sys.executable, "-m", "voiceforge", "serve", "--config", str(config_path)]
    env = os.environ.copy()
    env["PYTHONUNBUFFERED"] = "1"
    env.setdefault("PYTHONIOENCODING", "utf-8")
    flags = 0
    if os.name == "nt":
        flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    handle = open(log_path, "ab")
    try:
        try:
            subprocess.Popen(
                cmd,
                cwd=str(PROJECT_ROOT),
                stdin=subprocess.DEVNULL,
                stdout=handle,
                stderr=subprocess.STDOUT,
                env=env,
                creationflags=flags | getattr(subprocess, "CREATE_BREAKAWAY_FROM_JOB", 0x01000000),
                close_fds=True,
            )
        except OSError:
            # 当前进程被放在不允许 breakaway 的作业里时，只能普通后台启动
            subprocess.Popen(
                cmd,
                cwd=str(PROJECT_ROOT),
                stdin=subprocess.DEVNULL,
                stdout=handle,
                stderr=subprocess.STDOUT,
                env=env,
                creationflags=flags,
                close_fds=True,
            )
    finally:
        handle.close()
    ok = wait_port(url, timeout)
    return {
        "state": "running" if ok else "failed",
        "url": url,
        "log": str(log_path),
        "message": "已后台启动 voiceforge" if ok else f"启动超时，看日志 {log_path}",
    }


def install(
    cfg: AppConfig,
    config_path: str,
    *,
    plugin: str = "vpet",
    apply: bool = False,
    wait_engines: float = 20.0,
    voice: str = "",
    preset: str | None = None,
    preset_consent: bool = False,
) -> dict:
    """完整安装流程：服务 → 引擎 → 插件配置 → ASR 引导 → 预设音色。"""
    # 先把内置的 Edge 晓晓建进档案库，插件默认就用它。
    from .presets import ensure_edge_profile
    from .store import VoiceStore

    edge_profile = ensure_edge_profile(VoiceStore(cfg.voices_dir), cfg)
    if not voice:
        voice = edge_profile.id

    server = ensure_server(cfg, config_path)
    engines: list[dict] = []
    health = http_get(base_url(cfg) + "/health", timeout=5.0)
    if health:
        engines = health.get("engines") or []
    # 引擎由 serve 的后台线程拉起，给它一点时间把状态刷成 running
    deadline = time.monotonic() + max(0.0, wait_engines)
    while time.monotonic() < deadline:
        if all(item.get("state") in ("running", "not_installed", "disabled") for item in engines):
            break
        time.sleep(1.0)
        health = http_get(base_url(cfg) + "/health", timeout=5.0) or health
        engines = health.get("engines") or engines

    adapter = write_adapter_pack(cfg, plugin, voice)
    # --apply：把语音插件真正装到本机——Trae 写技能目录，VPet 改 settings.json，
    # 其余目标写 ~/.voiceforge/adapters/<target>/ 并留下可直接运行的 speak.py
    package = None
    trae_plugin = None
    vpet = None
    if apply:
        package = petpack.install(cfg, plugin, base_url(cfg), voice)
        vpet = package.get("vpet")
        if plugin == "trae":
            trae_plugin = package
        from . import pets

        pets.set_speech(cfg, petpack.speech_adapter(plugin), True)

    # ④ ASR 引导：状态写进 data/install/asr.json，同时给出一键启用命令
    asr_info = asr.status(cfg)
    asr_lines = asr.guide(cfg)
    install_dir = Path(cfg.data_dir).expanduser().resolve() / "install"
    install_dir.mkdir(parents=True, exist_ok=True)
    (install_dir / "asr.json").write_text(
        json.dumps(
            {**asr_info, "enable": "py -3.14 -m voiceforge asr enable --yes"},
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )

    # ⑤ 预设音色：装完就把初音未来之类的音色建进档案库
    preset_result = None
    if preset:
        preset_result = _install_preset(cfg, preset, preset_consent)

    return {
        "server": server,
        "engines": engines,
        "adapter": str(adapter),
        "vpet": vpet,
        "trae_plugin": trae_plugin,
        "package": package,
        "asr": asr_info,
        "asr_guide": asr_lines,
        "preset": preset_result,
        "health": health,
    }


def _install_preset(cfg: AppConfig, preset: str, consent: bool) -> dict:
    from . import presets
    from .store import VoiceStore

    if not consent:
        return {"ok": False, "key": preset, "message": "导入预设音色要先确认授权：加 --yes-rights"}
    try:
        profile, created = presets.import_preset(VoiceStore(cfg.voices_dir), preset, cfg, consent=True)
    except Exception as exc:  # noqa: BLE001 下载/校验失败不该让安装整体失败
        return {"ok": False, "key": preset, "message": str(exc)}
    synced = presets.sync_rvc_weights(cfg, profile)
    return {
        "ok": True,
        "key": preset,
        "id": profile.id,
        "name": profile.name,
        "created": created,
        "rvc": synced,
    }
