"""ASR 引导：装完插件后告诉用户怎么让桌宠「听见」，并负责真正把识别服务拉起来。

ASR 桥接服务是项目里的 tools/asr_server.py，跑在装了 funasr 的推理环境里
（默认复用 GPT-SoVITS 的 venv），监听 9883；voiceforge 再把 /v1/audio/transcriptions
代理到它，桌宠只需要认 8765 一个地址。
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request

from .config import AppConfig
from .services import ServiceManager, tcp_ok

DEFAULT_URL = "http://127.0.0.1:9883"


def _engine(cfg: AppConfig):
    return cfg.engines.get("asr")


def python_for(cfg: AppConfig) -> str:
    """ASR 跑在哪个解释器里：优先 engines.asr.python，其次 GPT-SoVITS 那个 venv。"""
    engine = _engine(cfg)
    if engine and engine.python:
        return engine.python
    gsv = cfg.engines.get("gptsovits")
    return gsv.python if gsv else ""


def status(cfg: AppConfig) -> dict:
    engine = _engine(cfg)
    url = cfg.asr.url or DEFAULT_URL
    reachable = tcp_ok(url, 0.9)
    return {
        "enabled": bool(cfg.asr.enabled),
        "url": url,
        "reachable": reachable,
        "model": cfg.asr.model,
        "language": cfg.asr.language,
        "python": python_for(cfg),
        "script": "tools/asr_server.py",
        "state": "running" if reachable else ("enabled" if cfg.asr.enabled else "off"),
    }


def guide(cfg: AppConfig) -> list[str]:
    """安装完成后打印的引导文本。"""
    info = status(cfg)
    if info["reachable"]:
        return [f"ASR 已在线：{info['url']}（{info['model']}），桌宠的语音输入可以直接用。"]

    lines = [
        "ASR 还没启用：桌宠目前只能「说」，还不会「听」。",
        "一键启用：py -3.14 -m voiceforge asr enable --yes",
        f"  它会用 {info['python'] or '当前 Python'} 拉起本地 SenseVoice 识别服务（{info['url']}，首次会下载模型）",
        "只想手动跑：py -3.14 -m voiceforge asr enable --no-start（写入配置，下次 serve 时自启）",
    ]
    if info["python"] and "venv" not in info["python"].replace("\\", "/"):
        lines.append("注意：当前解释器可能没装 funasr，可先用 engines.asr.python 指到装了 funasr 的环境。")
    return lines


def enable(cfg: AppConfig, config_path: str, *, start: bool = True, timeout: float = 240.0) -> dict:
    """写入 asr 配置并（可选）立刻拉起识别服务。"""
    engine = _engine(cfg)
    if engine is None:
        from .config import EngineConfig

        engine = EngineConfig(dir=".", scripts=["tools/asr_server.py"], port=9883)
        cfg.engines["asr"] = engine
    if not engine.python:
        engine.python = python_for(cfg)
    engine.enabled = True
    engine.autostart = True
    cfg.asr.enabled = True
    if not cfg.asr.url:
        cfg.asr.url = DEFAULT_URL
    cfg.save(config_path)

    result = {"config": config_path, "enabled": True, "url": cfg.asr.url, "started": None}
    if not start:
        result["message"] = "已写入配置，下次 voiceforge serve 时会自动启动 ASR"
        return result

    manager = ServiceManager(cfg)
    started = manager.start(["asr"], wait=False, force=True)
    result["started"] = started
    ok = False
    import time

    deadline = time.monotonic() + max(1.0, timeout)
    while time.monotonic() < deadline:
        if tcp_ok(cfg.asr.url, 0.8):
            ok = True
            break
        proc = manager.procs.get("asr")
        if proc is not None and proc.poll() is not None:
            break
        time.sleep(1.0)
    result["reachable"] = ok
    if ok:
        result["message"] = f"ASR 已启动：{cfg.asr.url}（首次请求会加载模型，稍等几秒）"
    else:
        tail = manager._log_tail("asr")
        result["message"] = "ASR 没起来，检查日志 data/work/engine-logs/asr.log" + (f"；末尾：{tail}" if tail else "")
    return result


def disable(cfg: AppConfig, config_path: str) -> dict:
    engine = _engine(cfg)
    if engine is not None:
        engine.enabled = False
    cfg.asr.enabled = False
    cfg.save(config_path)
    stopped = ServiceManager(cfg).stop(["asr"], force=True)
    return {"enabled": False, "stopped": stopped}


def proxy_transcribe(cfg: AppConfig, audio: bytes, filename: str, language: str = "") -> dict:
    """把一段音频转给 ASR 服务，返回 {text}；服务不可用时抛 RuntimeError。"""
    url = (cfg.asr.url or DEFAULT_URL).rstrip("/") + "/v1/audio/transcriptions"
    language = language or cfg.asr.language or "auto"
    boundary = "----voiceforgeasr7f3a"
    parts: list[bytes] = []
    parts.append(
        (
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"language\"\r\n\r\n{language}\r\n"
        ).encode("utf-8")
    )
    parts.append(
        (
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{filename}\"\r\n"
            "Content-Type: application/octet-stream\r\n\r\n"
        ).encode("utf-8")
        + audio
        + b"\r\n"
    )
    parts.append(f"--{boundary}--\r\n".encode("utf-8"))
    body = b"".join(parts)
    request = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=cfg.asr.timeout) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:300]
        if exc.code == 503:
            raise RuntimeError(f"ASR 正在加载模型或暂不可用，稍后重试（{detail}）") from exc
        raise RuntimeError(f"ASR 返回 {exc.code}：{detail}") from exc
    except OSError as exc:
        raise RuntimeError(
            f"连不上 ASR 服务 {cfg.asr.url}：检查引擎状态，或运行 py -3.14 -m voiceforge asr enable --yes"
        ) from exc
    if not isinstance(payload, dict) or "text" not in payload:
        raise RuntimeError(f"ASR 返回格式不对：{payload}")
    return payload
