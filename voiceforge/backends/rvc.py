"""RVC 变声后端：直接复用 cortico-world-rvc-for-coopanion 的常驻接口。

那个插件在本机 `127.0.0.1:9881` 暴露 `POST /convert`（multipart），
字段与语义见它的 server.ts：voice / pitch / indexRate / protect /
separator / format / save / chunk。我们不重复实现推理，只当客户端，
这样 RVC 那边升级模型、换显卡档都能直接受益。
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request

from ..config import AppConfig
from ..models import VoiceProfile
from ..multipart import encode_form
from .base import Backend, BackendUnavailable, SynthResult


class RvcBackend(Backend):
    name = "rvc"

    def __init__(self, cfg: AppConfig) -> None:
        self.cfg = cfg

    def available(self) -> bool:
        return bool(self.cfg.backend.rvc_url)

    def convert(self, wav: bytes, profile: VoiceProfile, params: dict) -> SynthResult:
        backend = self.cfg.backend
        # RVC 只认它权重目录里的文件名：建档时把 .pth 同步成 <档案 id>.pth
        voice = str(params.get("rvc_voice") or profile.id or profile.name)
        fields = {
            "voice": voice,
            "pitch": str(int(params.get("pitch", 0))),
            "indexRate": f"{float(params.get('index_rate', 0.75))}",
            "protect": f"{float(params.get('protect', 0.33))}",
            "separator": "off",
            "format": "wav",
            "save": "0",
            "chunk": "1",
        }
        body, content_type = encode_form(fields, [("file", "input.wav", wav)])
        headers = {"Content-Type": content_type}
        if backend.rvc_token:
            headers["Authorization"] = f"Bearer {backend.rvc_token}"
        request = urllib.request.Request(
            backend.rvc_url.rstrip("/") + "/convert",
            data=body,
            headers=headers,
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=backend.rvc_timeout) as response:
                audio = response.read()
        except urllib.error.HTTPError as exc:
            detail = exc.read()[:300].decode("utf-8", "replace")
            try:
                detail = str(json.loads(detail).get("error") or detail)
            except (json.JSONDecodeError, AttributeError):
                pass
            raise BackendUnavailable(f"RVC 返回 {exc.code}：{detail}") from exc
        except (urllib.error.URLError, TimeoutError) as exc:
            raise BackendUnavailable(f"连不上 RVC 接口（{backend.rvc_url}）：{exc}") from exc
        if not audio:
            raise BackendUnavailable("RVC 返回了空音频")
        return SynthResult(audio=audio, format="wav", backend="rvc", sample_rate=40000)
