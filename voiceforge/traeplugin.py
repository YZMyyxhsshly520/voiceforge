"""Trae 宠物语音技能：把一个可安装的技能包交给 Trae，让助手直接调用本机 TTS 地址。

Trae 官方宠物目前只有语音输入，没有语音输出开关，也没有可填的 TTS 地址。
因此这里生成一个 Trae Skill（SKILL.md + resources/speak.py + config.json）：

1. `install()` 把技能装到 `~/.trae-cn/skills/voiceforge-pet`，并同步一份到
   `~/.voiceforge/`，技能里的 speak.py 直接请求 `/v1/audio/speech` 并在本机播放；
2. `zip_bytes()` 生成同内容的 zip，换电脑后在 Trae 的「技能与命令 → 导入」上传；
3. config.json 记录安装时这台电脑的 TTS 地址、api_key 和默认音色；换机后
   `speak.py --install` 会重新探测本机服务地址，不需要手改。
"""

from __future__ import annotations

import io
import json
import os
import zipfile
from datetime import datetime
from pathlib import Path

from . import __version__
from .config import AppConfig

SKILL_NAME = "voiceforge-pet"
SKILL_TITLE = "VoiceForge 宠物语音"
STABLE_DIR = ".voiceforge"
DEFAULT_BASE = "http://127.0.0.1:8765"


def home_dir(home: str | Path | None = None) -> Path:
    if home:
        return Path(home).expanduser()
    return Path(os.environ.get("USERPROFILE") or Path.home()).expanduser()


def skills_root(home: str | Path | None = None) -> Path:
    """Trae 全局技能目录：Windows 在 %USERPROFILE%/.trae-cn/skills。"""
    return home_dir(home) / ".trae-cn" / "skills"


def skill_dir(home: str | Path | None = None) -> Path:
    return skills_root(home) / SKILL_NAME


def runtime_dir(home: str | Path | None = None) -> Path:
    """技能运行目录：路径稳定，SKILL.md 里统一引用这里的 speak.py。"""
    return home_dir(home) / STABLE_DIR


def config_payload(
    base_url: str,
    api_key: str = "",
    voice: str = "",
    project_dir: str = "",
    profile: str = "trae",
) -> dict:
    """安装时写进 config.json 的真实 TTS 地址与合成参数。"""
    return {
        "base_url": (base_url or DEFAULT_BASE).rstrip("/"),
        "api_key": api_key or "",
        "voice": voice or "",
        "format": "wav",
        "emotion_strength": 0.65,
        "oral": 0.38,
        "voice_changer": "crisp",
        "skill": SKILL_NAME,
        "profile": profile or "trae",
        "version": __version__,
        # 服务没跑时 speak.py 用这个目录执行 python -m voiceforge serve
        "project_dir": project_dir or "",
        "created_at": datetime.now().isoformat(timespec="seconds"),
    }


def skill_markdown() -> str:
    """SKILL.md：告诉 Trae 助手什么时候说话、调用哪个脚本、失败怎么处理。"""
    return f"""---
name: {SKILL_NAME}
description: 用本机 VoiceForge 让 Trae 助手/桌面宠物开口说话。当用户要求语音播报、念出回复、让宠物说话，或每轮回复结束时需要语音陪伴时使用。
---

# {SKILL_TITLE}

## 适用场景

- 用户说「念念」「说给我听」「开语音」「让宠物说话」；
- 每轮面向用户的最终回复结束时（技能启用后默认执行）。

## 指令

1. 先检查运行环境：`python "$env:USERPROFILE\\.voiceforge\\speak.py" --status`。
   如果提示文件不存在，把本技能目录下的 `resources/speak.py` 复制到
   `$env:USERPROFILE\\.voiceforge\\speak.py`，再重试。
2. 服务没就绪时执行 `python "$env:USERPROFILE\\.voiceforge\\speak.py" --install`。
   它会探测本机 VoiceForge、必要时后台启动服务、把 TTS 地址写进
   `$env:USERPROFILE\\.voiceforge\\config.json`，并打开 trae 的服务端默认播放。
3. 把要念的内容压成 1~2 句口语（去掉代码块、表格、路径、密钥和 Markdown 符号），执行：
   `python "$env:USERPROFILE\\.voiceforge\\speak.py" "主人，这轮改动已经完成啦"`
4. 需要指定音色时加 `--voice "音色id"`；情绪/副语言标记可直接写进文本，
   例如 `[joy]`、`[sigh]`、`[laugh]`。
5. 语音失败不要影响正常回复，只补一句「语音通道暂不可用」；同一轮不要重试超过 1 次。
6. 不要朗读文件路径、token、长代码或整段 diff。

## 配置

`%USERPROFILE%\\.voiceforge\\config.json` 由安装流程自动生成，记录本机 TTS 地址
（`base_url`）、`api_key`、默认音色和合成参数；换电脑后重新执行 `--install`
即可自动匹配新电脑的 VoiceForge 地址。

## 示例

- 回复结束：`python "$env:USERPROFILE\\.voiceforge\\speak.py" "搞定啦，测试全部通过。"`
- 带情绪：`python "$env:USERPROFILE\\.voiceforge\\speak.py" "[joy]欢迎回来，今天想先做什么？"`
"""


# speak.py 会原样写到技能目录和 ~/.voiceforge/，只依赖标准库。
SPEAK_SOURCE = r'''#!/usr/bin/env python3
"""VoiceForge 宠物语音：把文字发给本机 VoiceForge 的 TTS 地址并播放。

    python speak.py "主人回来啦"
    python speak.py --install      # 自动探测/启动服务，写入 config.json
    python speak.py --status       # 只检查服务是否可达
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
CONFIG_PATH = HERE / "config.json"


def load_config() -> dict:
    data = {}
    try:
        loaded = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        if isinstance(loaded, dict):
            data = loaded
    except (OSError, json.JSONDecodeError):
        pass
    data.setdefault("base_url", os.environ.get("VOICEFORGE_URL") or "http://127.0.0.1:8765")
    data.setdefault("api_key", os.environ.get("VOICEFORGE_TOKEN") or "")
    data.setdefault("voice", "")
    data.setdefault("format", "wav")
    data.setdefault("emotion_strength", 0.65)
    data.setdefault("oral", 0.38)
    data.setdefault("voice_changer", "crisp")
    data.setdefault("project_dir", "")
    # 安装时写进来的目标桌宠；决定 --install 打开哪个接入方式的默认播放
    data.setdefault("profile", "trae")
    return data


def save_config(config: dict) -> None:
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    CONFIG_PATH.write_text(
        json.dumps(config, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def _request(url: str, *, method: str = "GET", payload: dict | None = None,
             timeout: float = 60.0, key: str = ""):
    data = None
    headers = {"Accept": "application/json, audio/wav"}
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    if key:
        headers["Authorization"] = "Bearer " + key
    request = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.status, response.headers.get("Content-Type", ""), response.read()


def health(base: str, timeout: float = 1.5) -> dict | None:
    try:
        _status, _ctype, body = _request(base.rstrip("/") + "/health", timeout=timeout)
        payload = json.loads(body.decode("utf-8"))
        return payload if payload.get("ok") else None
    except Exception:
        return None


def candidates(config: dict) -> list[str]:
    items = [config.get("base_url") or "", os.environ.get("VOICEFORGE_URL") or ""]
    items.append("http://127.0.0.1:8765")
    items.extend("http://127.0.0.1:%d" % port for port in range(8766, 8780))
    seen = []
    for item in items:
        item = (item or "").strip().rstrip("/")
        if item and item not in seen:
            seen.append(item)
    return seen


def discover(config: dict) -> str:
    primary = (config.get("base_url") or "").strip().rstrip("/")
    # 配置里的地址优先，给它更长的等待：/health 会顺带探测引擎，偶尔超过 1 秒
    if primary and health(primary, timeout=5.0):
        return primary
    for base in candidates(config):
        if base == primary:
            continue
        if health(base, timeout=1.2):
            return base
    return ""


def start_service(config: dict | None = None) -> str:
    log_dir = Path.home() / ".voiceforge"
    log_dir.mkdir(parents=True, exist_ok=True)
    log_path = log_dir / "plugin-server.log"
    project_dir = (config or {}).get("project_dir") or ""
    cwd = project_dir if project_dir and Path(project_dir).is_dir() else None
    commands = [
        [sys.executable, "-m", "voiceforge", "serve"],
        ["py", "-3.14", "-m", "voiceforge", "serve"],
        ["py", "-3", "-m", "voiceforge", "serve"],
        ["voiceforge", "serve"],
    ]
    flags = 0
    if os.name == "nt":
        flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(
            subprocess, "CREATE_NEW_PROCESS_GROUP", 0
        )
    for command in commands:
        try:
            with open(log_path, "ab") as log:
                subprocess.Popen(
                    command,
                    cwd=cwd,
                    stdin=subprocess.DEVNULL,
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    creationflags=flags,
                    close_fds=True,
                )
        except OSError:
            continue
        for _ in range(40):
            time.sleep(0.5)
            found = discover({"base_url": ""})
            if found:
                return found
    return ""


def enable_default_play(base: str, key: str, profile: str = "trae") -> bool:
    try:
        _request(
            base + "/v1/pet/speech",
            method="POST",
            payload={"adapter": profile, "enabled": True, "preview": False},
            key=key,
        )
        return True
    except Exception:
        return False


def pick_voice(base: str, key: str) -> str:
    try:
        _status, _ctype, body = _request(base + "/v1/voices", key=key)
        items = json.loads(body.decode("utf-8")).get("data") or []
        if items:
            return str(items[0].get("id") or "")
    except Exception:
        pass
    return ""


def install(preview: bool = True) -> dict:
    config = load_config()
    base = discover(config)
    started = False
    if not base:
        base = start_service(config)
        started = bool(base)
    if not base:
        return {
            "ok": False,
            "message": "没找到 VoiceForge 服务；先运行 voiceforge serve，或在 config.json 里写 base_url",
        }
    config["base_url"] = base
    if not config.get("voice"):
        config["voice"] = pick_voice(base, config["api_key"])
    save_config(config)
    enabled = enable_default_play(base, config["api_key"], config.get("profile") or "trae")
    result = {
        "ok": True,
        "base_url": base,
        "voice": config.get("voice") or "",
        "started": started,
        "speech_enabled": enabled,
        "config": str(CONFIG_PATH),
    }
    if preview:
        try:
            result["preview"] = speak("你好，宠物语音已经接好啦。", config=config)
        except Exception as exc:
            result["preview_error"] = str(exc)
    return result


def play_audio(data: bytes, content_type: str = "") -> tuple[bool, str]:
    suffix = "wav"
    if "mpeg" in content_type or "mp3" in content_type:
        suffix = "mp3"
    path = Path(tempfile.gettempdir()) / ("voiceforge-skill-%s.%s" % (uuid.uuid4().hex, suffix))
    path.write_bytes(data)
    if os.name == "nt" and suffix == "wav":
        try:
            import winsound

            winsound.PlaySound(str(path), winsound.SND_FILENAME | winsound.SND_ASYNC)
            return True, str(path)
        except Exception:
            pass
    ffplay = shutil.which("ffplay")
    if ffplay:
        try:
            subprocess.Popen(
                [ffplay, "-nodisp", "-autoexit", "-loglevel", "quiet", str(path)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            return True, str(path)
        except OSError:
            pass
    return False, str(path)


def speak(text: str, *, config: dict | None = None, voice: str = "") -> dict:
    text = (text or "").strip()
    if not text:
        raise ValueError("要念的文字是空的")
    config = config or load_config()
    base = config["base_url"].rstrip("/")
    body = {
        "model": "voiceforge",
        "input": text,
        "voice": voice or config.get("voice") or "",
        "response_format": config.get("format") or "wav",
        "emotion_strength": config.get("emotion_strength", 0.65),
        "oral": config.get("oral", 0.38),
        "voice_changer": config.get("voice_changer", "crisp"),
    }
    if not body["voice"]:
        body.pop("voice")
    _status, ctype, data = _request(
        base + "/v1/audio/speech",
        method="POST",
        payload=body,
        timeout=120.0,
        key=config.get("api_key") or "",
    )
    if not data:
        raise RuntimeError("TTS 返回了空音频")
    played, path = play_audio(data, ctype)
    return {"ok": True, "base_url": base, "bytes": len(data), "played": played, "file": path}


def main(argv: list[str]) -> int:
    args = list(argv[1:])
    voice = ""
    if "--voice" in args:
        index = args.index("--voice")
        voice = args[index + 1] if index + 1 < len(args) else ""
        del args[index:index + 2]
    if "--install" in args:
        result = install(preview="--no-preview" not in args)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result.get("ok") else 1
    if "--status" in args:
        config = load_config()
        base = discover(config)
        print(json.dumps(
            {"base_url": base or config["base_url"], "reachable": bool(base),
             "voice": config.get("voice") or ""},
            ensure_ascii=False, indent=2,
        ))
        return 0 if base else 1
    text = " ".join(item for item in args if not item.startswith("--"))
    if not text and not sys.stdin.isatty():
        text = sys.stdin.read()
    if not text.strip():
        print(__doc__)
        return 2
    print(json.dumps(speak(text, voice=voice), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
'''


def readme_markdown() -> str:
    return f"""# {SKILL_TITLE}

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
"""


def files(
    base_url: str,
    api_key: str = "",
    voice: str = "",
    project_dir: str = "",
) -> dict[str, str]:
    """技能包的全部文本文件；路径相对技能根目录。"""
    config = json.dumps(
        config_payload(base_url, api_key, voice, project_dir), ensure_ascii=False, indent=2
    ) + "\n"
    return {
        "SKILL.md": skill_markdown(),
        "resources/speak.py": SPEAK_SOURCE,
        "resources/config.json": config,
        "README.md": readme_markdown(),
    }


def zip_bytes(
    base_url: str,
    api_key: str = "",
    voice: str = "",
    project_dir: str = "",
) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in files(base_url, api_key, voice, project_dir).items():
            archive.writestr(name, content)
    return buffer.getvalue()


def install(
    cfg: AppConfig,
    base_url: str,
    voice: str = "",
    *,
    home: str | Path | None = None,
) -> dict:
    """把技能写到本机 Trae 全局技能目录，并在 ~/.voiceforge 放一份稳定入口。"""
    api_key = cfg.server.token or "voiceforge"
    project_dir = str(Path(__file__).resolve().parents[1])
    payload = config_payload(base_url, api_key, voice, project_dir)
    target = skill_dir(home)
    stable = runtime_dir(home)
    written = []
    for root in (target, stable):
        root.mkdir(parents=True, exist_ok=True)
    # 技能目录保留完整结构，供 Trae 扫描和再次打包
    for name, content in files(base_url, api_key, voice, project_dir).items():
        path = target / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        written.append(str(path))
    # ~/.voiceforge 只放运行入口，SKILL.md 统一引用这个稳定路径
    speak_path = stable / "speak.py"
    speak_path.write_text(SPEAK_SOURCE, encoding="utf-8")
    config_path = stable / "config.json"
    config_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    written.extend([str(speak_path), str(config_path)])
    return {
        "ok": True,
        "name": SKILL_NAME,
        "path": str(target),
        "speak": str(speak_path),
        "config": str(config_path),
        "base_url": payload["base_url"],
        "voice": payload["voice"],
        "files": written,
        "hint": "重启 Trae 或在 设置 → 技能与命令 中确认技能已启用",
    }
