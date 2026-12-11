"""推理后端抽象：任何一个环节失败都不应该让服务整体挂掉。"""

from __future__ import annotations

from dataclasses import dataclass, field

from ..models import VoiceProfile


class BackendUnavailable(Exception):
    """后端连不上/没准备好，调用方可以退到下一个后端。"""


@dataclass
class SynthResult:
    audio: bytes
    format: str = "wav"
    backend: str = "mock"
    notes: list[str] = field(default_factory=list)
    # 真实引擎会返回声道/采样率，mock 也给，便于统一响应头
    sample_rate: int = 22050
    # 给桌宠/Live2D 的韵律元数据
    persona: str = "companion"
    emotion: str = "neutral"
    segments: int = 1
    # 词级时间戳（秒），用于字幕/口型同步；Edge 直接给，其他引擎按文本估算
    word_timings: list[dict] = field(default_factory=list)


@dataclass
class StreamChunk:
    """流式合成的一小段：一句音频 + 播放它需要的全部节奏信息。"""

    audio: bytes
    text: str
    index: int
    format: str = "wav"
    backend: str = "mock"
    sample_rate: int = 22050
    pause: float = 0.0
    speed: float = 1.0
    gain: float = 1.0
    emotion: str = "neutral"
    # 情绪标记（[joy]/[laugh]…），给桌宠做表情和动作
    tags: list[str] = field(default_factory=list)
    # 词级时间戳，前端可以按 elapsed + word.start 做字幕/口型
    word_timings: list[dict] = field(default_factory=list)
    # 从请求开始到这一句可播放的耗时，便于桌宠/面板观察首包延迟
    elapsed: float = 0.0
    notes: list[str] = field(default_factory=list)



class Backend:
    name = "base"

    def available(self) -> bool:
        return True

    def synthesize(self, text: str, profile: VoiceProfile, params: dict) -> SynthResult:
        raise NotImplementedError

    def convert(self, wav: bytes, profile: VoiceProfile, params: dict) -> SynthResult:
        raise NotImplementedError
