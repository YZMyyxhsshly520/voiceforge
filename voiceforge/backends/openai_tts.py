"""OpenAI 兼容 TTS 后端：只当「底声」用。

RVC 变声需要先有一段正常说话的音频再换音色，所以当某个音色只有 .pth
权重时，用这里配置的云端/本地 TTS 先合成底声。留空则退回 mock。
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request

from ..config import AppConfig
from ..models import VoiceProfile
from .base import Backend, BackendUnavailable, SynthResult


class OpenAiTtsBackend(Backend):
    name = "openai"

    def __init__(self, cfg: AppConfig) -> None:
        self.cfg = cfg

    def available(self) -> bool:
        return bool(self.cfg.backend.base_tts_url)

    def synthesize(self, text: str, profile: VoiceProfile, params: dict) -> SynthResult:
        backend = self.cfg.backend
        if not backend.base_tts_url:
            raise BackendUnavailable("未配置 base_tts_url，无法生成底声")
        payload = {
            "model": backend.base_tts_model,
            "input": text,
            "voice": backend.base_tts_voice,
            "response_format": "wav",
            "speed": params.get("speed", 1.0),
        }
        request = urllib.request.Request(
            backend.base_tts_url.rstrip("/") + "/audio/speech",
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {backend.base_tts_key}",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=backend.gptsovits_timeout) as response:
                body = response.read()
        except urllib.error.HTTPError as exc:
            detail = exc.read()[:200].decode("utf-8", "replace")
            raise BackendUnavailable(f"底声 TTS 返回 {exc.code}：{detail}") from exc
        except (urllib.error.URLError, TimeoutError) as exc:
            raise BackendUnavailable(f"连不上底声 TTS：{exc}") from exc
        if not body:
            raise BackendUnavailable("底声 TTS 返回了空音频")
        return SynthResult(audio=body, format="wav", backend="openai", sample_rate=24000)
