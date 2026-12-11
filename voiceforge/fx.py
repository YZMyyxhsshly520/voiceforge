"""音频后处理：用 Spotify 的 pedalboard 给干声加「角色感」。

链路里的位置是「引擎直出 → fx → 句级音量 → 拼接 → ffmpeg 响度归一」。
这里只做四件小事：

1. 轻微变调（PitchShift），让音色更贴角色，也能每句随机漂移一点；
2. 一点点混响（Reverb），避免声音贴脸、发干；
3. 轻压缩 + 限幅，防止变调后削波；
4. 失败就安静跳过，绝不拖垮主链路。

pedalboard / numpy 没装时 `available()` 为 False，调用方会直接跳过。
"""

from __future__ import annotations

import io
import random
import wave

from .config import SpeechConfig

try:  # pedalboard 在 Python 3.14 已有 wheel；老环境可能装不上
    from pedalboard import Compressor, Limiter, Pedalboard, PitchShift, Reverb

    _HAS_PEDALBOARD = True
except Exception:  # noqa: BLE001 导入失败只影响后处理
    _HAS_PEDALBOARD = False

try:
    import numpy as np

    _HAS_NUMPY = True
except Exception:  # noqa: BLE001
    _HAS_NUMPY = False


def available() -> bool:
    return _HAS_PEDALBOARD and _HAS_NUMPY


def _decode(data: bytes):
    """wav bytes → (float32 数组 [channels, frames], 采样率, 声道数)。"""
    try:
        with wave.open(io.BytesIO(data), "rb") as handle:
            params = handle.getparams()
            raw = handle.readframes(handle.getnframes())
    except (wave.Error, EOFError):
        return None
    if params.sampwidth != 2 or not raw:
        return None
    samples = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
    channels = max(1, params.nchannels)
    frames = len(samples) // channels
    if frames <= 0:
        return None
    samples = samples[: frames * channels].reshape(frames, channels).T
    return samples, params.framerate, channels


def _encode(samples, sample_rate: int, channels: int) -> bytes:
    pcm = np.clip(samples, -1.0, 1.0)
    if channels == 1:
        pcm = pcm[0]
    else:
        pcm = pcm.T
    pcm = (pcm * 32767.0).astype("<i2")
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as handle:
        handle.setnchannels(channels)
        handle.setsampwidth(2)
        handle.setframerate(sample_rate)
        handle.writeframes(pcm.tobytes())
    return buffer.getvalue()


def apply(data: bytes, cfg: SpeechConfig, *, jitter: bool = False, extra_pitch: float = 0.0) -> tuple[bytes | None, str]:
    """返回（处理后的 wav, 说明）；跳过或失败时第一项为 None。"""
    if not cfg.fx:
        return None, "音频后处理已关闭"
    if not available():
        return None, "未安装 pedalboard/numpy，跳过变调与混响"

    decoded = _decode(data)
    if decoded is None:
        return None, "不是 16-bit PCM wav，跳过后处理"
    samples, sample_rate, channels = decoded

    semitones = float(cfg.pitch_shift) + float(extra_pitch or 0.0)
    if jitter and cfg.fx_jitter > 0:
        semitones += random.uniform(-cfg.fx_jitter, cfg.fx_jitter)

    effects = []
    if abs(semitones) >= 0.01:
        effects.append(PitchShift(semitones=round(semitones, 3)))
    if cfg.reverb_mix > 0:
        effects.append(
            Reverb(
                room_size=0.20,
                damping=0.72,
                wet_level=min(0.35, max(0.0, float(cfg.reverb_mix))),
                dry_level=1.0,
                width=0.7,
            )
        )
    # humanize 已经做过压缩；这里只在无人声润色时补一次轻压缩，避免二次压缩压平动态。
    if not cfg.humanize:
        effects.append(
            Compressor(threshold_db=-18.0, ratio=2.0, attack_ms=8.0, release_ms=180.0)
        )
    effects.append(
        Limiter(threshold_db=-1.0, release_ms=80.0)
    )

    try:
        board = Pedalboard(effects)
        processed = board(samples, sample_rate)
    except Exception as exc:  # noqa: BLE001 后处理失败不影响原音频
        return None, f"后处理失败，已跳过：{exc}"

    note = "音频后处理："
    parts = []
    if abs(semitones) >= 0.01:
        parts.append(f"变调 {semitones:+.2f} 半音")
    if cfg.reverb_mix > 0:
        parts.append(f"混响 {cfg.reverb_mix:.0%}")
    parts.append("轻压缩 + 限幅" if not cfg.humanize else "限幅")
    note += "、".join(parts)
    return _encode(processed, sample_rate, channels), note
