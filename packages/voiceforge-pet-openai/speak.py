#!/usr/bin/env python3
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
