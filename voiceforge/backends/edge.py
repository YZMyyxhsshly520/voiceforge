"""Edge TTS 后端：本地引擎都没就绪时的「拟人兜底」。

选它的原因很实际：
- 微软的神经音色中文非常自然，比提示音和多数小模型更像真人；
- `edge-tts` 是纯 Python 包，不需要显卡，装好即用；
- 它本身支持流式输出，和 voiceforge 的逐句流式接口能对上。

它不参与音色克隆：只有 GPT-SoVITS/RVC 都不可用时才会轮到它。音色用
`backend.edge_voice` 配置，也可以在每个音色档案的 params.edge_voice 里覆盖。
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import io
import subprocess
import tempfile
from pathlib import Path

from .. import audio
from ..config import AppConfig
from ..models import VoiceProfile
from .base import Backend, BackendUnavailable, SynthResult

try:
    import edge_tts

    _HAS_EDGE = True
except Exception:  # noqa: BLE001 没装就当作不可用
    _HAS_EDGE = False

# 常用的中文音色，方便 CLI/接口展示；实际用哪个由配置决定。
# 列表对齐 edge-tts 当前实际返回的中文音色（普通话 / 东北 / 陕西 / 粤语 / 台湾）。
EDGE_VOICES = [
    {"id": "zh-CN-XiaoxiaoNeural", "label": "晓晓 · 温柔女声"},
    {"id": "zh-CN-XiaoyiNeural", "label": "晓伊 · 活泼女声"},
    {"id": "zh-CN-YunxiNeural", "label": "云希 · 清朗男声"},
    {"id": "zh-CN-YunjianNeural", "label": "云健 · 沉稳男声"},
    {"id": "zh-CN-YunxiaNeural", "label": "云夏 · 少年音"},
    {"id": "zh-CN-YunyangNeural", "label": "云扬 · 专业男声"},
    {"id": "zh-CN-liaoning-XiaobeiNeural", "label": "晓北 · 东北女声"},
    {"id": "zh-CN-shaanxi-XiaoniNeural", "label": "晓妮 · 陕西女声"},
    {"id": "zh-HK-HiuGaaiNeural", "label": "曉佳 · 粤语女声"},
    {"id": "zh-HK-HiuMaanNeural", "label": "曉曼 · 粤语女声"},
    {"id": "zh-HK-WanLungNeural", "label": "雲龍 · 粤语男声"},
    {"id": "zh-TW-HsiaoChenNeural", "label": "曉臻 · 台湾女声"},
    {"id": "zh-TW-HsiaoYuNeural", "label": "曉雨 · 台湾女声"},
    {"id": "zh-TW-YunJheNeural", "label": "雲哲 · 台湾男声"},
]

# 情绪 → 音高偏移（Hz）。幅度刻意小，只做语气，不改变角色音色。
_EMOTION_PITCH = {
    "joy": 2,
    "excited": 4,
    "sad": -3,
    "soft": -2,
    "shy": 1,
    "angry": 1,
    "surprise": 3,
    "fear": 2,
    "disgust": -1,
    "proud": 2,
    "confused": 1,
    "sleepy": -3,
    "tsundere": 1,
    "love": 1,
    "panic": 3,
    "cold": -1,
    "neutral": 0,
}


def _run(coro):
    """在同步代码里跑协程；如果当前线程已有事件循环就丢到临时线程。"""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, coro).result()


class EdgeTtsBackend(Backend):
    name = "edge"

    def __init__(self, cfg: AppConfig) -> None:
        self.cfg = cfg

    def available(self) -> bool:
        return bool(_HAS_EDGE and self.cfg.backend.edge_enabled)

    def _voice(self, profile: VoiceProfile, params: dict) -> str:
        return str(
            params.get("edge_voice")
            or profile.params.get("edge_voice")
            or self.cfg.backend.edge_voice
            or "zh-CN-XiaoxiaoNeural"
        )

    def _prosody(self, params: dict) -> tuple[str, str]:
        """把语速/情绪换成 edge-tts 的 rate/pitch 参数。"""
        try:
            speed = float(params.get("speed", 1.0))
        except (TypeError, ValueError):
            speed = 1.0
        rate = int(round((max(0.5, min(2.0, speed)) - 1.0) * 100))
        rate = max(-50, min(100, rate))

        emotion = str(params.get("emotion") or "neutral").lower()
        try:
            strength = max(0.0, min(1.5, float(params.get("emotion_strength", 0.7))))
        except (TypeError, ValueError):
            strength = 0.7
        pitch = round(_EMOTION_PITCH.get(emotion, 0) * strength)
        if str(params.get("persona") or "") == "lively":
            pitch += 2
        elif str(params.get("persona") or "") == "calm":
            pitch -= 1
        try:
            pitch += int(params.get("edge_pitch", self.cfg.backend.edge_pitch))
        except (TypeError, ValueError):
            pass
        pitch = max(-12, min(12, pitch))
        return f"{rate:+d}%", f"{pitch:+d}Hz"

    async def _collect(self, text: str, voice: str, rate: str, pitch: str) -> tuple[bytes, list[dict]]:
        """收集音频，同时把 WordBoundary 转成词级时间戳（秒）。"""
        communicate = edge_tts.Communicate(text, voice, rate=rate, pitch=pitch)
        buffer = io.BytesIO()
        timings: list[dict] = []
        async for item in communicate.stream():
            kind = item.get("type")
            if kind == "audio" and item.get("data"):
                buffer.write(item["data"])
            elif kind == "WordBoundary" and item.get("text"):
                offset = float(item.get("offset") or 0) / 10_000_000
                duration = float(item.get("duration") or 0) / 10_000_000
                timings.append(
                    {
                        "text": str(item["text"]),
                        "start": round(offset, 3),
                        "end": round(offset + duration, 3),
                    }
                )
        return buffer.getvalue(), timings

    def _to_wav(self, data: bytes) -> tuple[bytes | None, int]:
        """edge 输出 mp3；用 ffmpeg 转成 24 kHz 单声道 wav 供后续处理。"""
        if not audio.ffmpeg_available():
            return None, 0
        with tempfile.TemporaryDirectory(prefix="voiceforge-edge-") as tmp:
            target = Path(tmp) / "edge.wav"
            proc = subprocess.run(
                [
                    "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
                    "-f", "mp3", "-i", "pipe:0",
                    "-ar", "24000", "-ac", "1", "-acodec", "pcm_s16le",
                    str(target),
                ],
                input=data,
                capture_output=True,
                check=False,
            )
            if proc.returncode != 0 or not target.exists() or target.stat().st_size == 0:
                return None, 0
            return target.read_bytes(), 24000

    def synthesize(self, text: str, profile: VoiceProfile, params: dict) -> SynthResult:
        if not self.available():
            raise BackendUnavailable("Edge TTS 未启用或未安装（pip install edge-tts）")
        voice = self._voice(profile, params)
        rate, pitch = self._prosody(params)
        try:
            mp3, timings = _run(self._collect(text, voice, rate, pitch))
        except Exception as exc:  # noqa: BLE001 网络/音色名错误都退到下一后端
            raise BackendUnavailable(f"Edge TTS 合成失败：{exc}") from exc
        if not mp3:
            raise BackendUnavailable("Edge TTS 返回了空音频")

        wav, sample_rate = self._to_wav(mp3)
        if wav is None:
            raise BackendUnavailable("Edge TTS 需要 ffmpeg 把 mp3 转成 wav")
        return SynthResult(
            audio=wav,
            format="wav",
            backend="edge",
            sample_rate=sample_rate,
            notes=[f"Edge TTS 音色 {voice}，语速 {rate}，音高 {pitch}"],
            word_timings=timings,
        )
