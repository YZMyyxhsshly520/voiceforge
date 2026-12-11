"""mock 后端：生成提示音。

存在的意义是让整条链路（HTTP → 音色解析 → 合成 → 返回音频）在没有任何
模型、没有 torch、没有显卡的机器上也能跑通，桌宠那边可以先接上验证配置。
"""

from __future__ import annotations

from .. import audio
from ..config import AppConfig
from ..models import VoiceProfile
from .base import Backend, SynthResult


class MockBackend(Backend):
    name = "mock"

    def __init__(self, cfg: AppConfig) -> None:
        self.cfg = cfg

    def synthesize(self, text: str, profile: VoiceProfile, params: dict) -> SynthResult:
        seconds = audio.estimate_speech_seconds(text)
        rate = self.cfg.backend.mock_sample_rate
        return SynthResult(
            audio=audio.tone_wav_bytes(seconds, rate),
            format="wav",
            backend="mock",
            notes=["mock 后端输出的是提示音，只用于验证链路；接入真实引擎后会自动切换"],
            sample_rate=rate,
        )
