"""音频小工具：格式探测、摘要、生成提示音、可选转码。

这里刻意只用标准库：服务要能在没装 ffmpeg / torch 的机器上先跑起来。
"""

from __future__ import annotations

import array
import hashlib
import io
import shutil
import struct
import subprocess
import sys
import tempfile
import wave
from pathlib import Path

AUDIO_EXTS = (".wav", ".mp3", ".flac", ".ogg", ".m4a", ".aac", ".opus", ".silk")
MODEL_EXTS = (".pth", ".pt", ".ckpt")


def is_audio_name(name: str) -> bool:
    return Path(name).suffix.lower() in AUDIO_EXTS


def is_model_name(name: str) -> bool:
    return Path(name).suffix.lower() in MODEL_EXTS


def is_index_name(name: str) -> bool:
    return Path(name).suffix.lower() == ".index"


def sha256_file(path: str | Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def probe_audio(path: str | Path) -> dict:
    """尽量给出采样率/声道/时长；非 wav 只按扩展名给个格式名。"""
    file = Path(path)
    size = file.stat().st_size
    info: dict = {"format": file.suffix.lower().lstrip("."), "bytes": size}
    if file.suffix.lower() != ".wav":
        return info
    try:
        with wave.open(str(file), "rb") as handle:
            frames = handle.getnframes()
            rate = handle.getframerate()
            info.update(
                channels=handle.getnchannels(),
                sample_rate=rate,
                duration=round(frames / rate, 3) if rate else 0.0,
            )
    except wave.Error:
        # 有些「wav」其实是别的封装，探测失败不算致命
        info["format"] = "wav?"
    return info


def read_wav_bytes(data: bytes) -> dict:
    """对内存里的 wav 做同样的探测，供上传接口用。"""
    try:
        with wave.open(io.BytesIO(data), "rb") as handle:
            rate = handle.getframerate()
            return {
                "format": "wav",
                "channels": handle.getnchannels(),
                "sample_rate": rate,
                "duration": round(handle.getnframes() / rate, 3) if rate else 0.0,
                "bytes": len(data),
            }
    except (wave.Error, EOFError):
        return {"format": "unknown", "bytes": len(data)}


def tone_wav_bytes(seconds: float, sample_rate: int = 22050, freq: float = 440.0) -> bytes:
    """生成一段提示音，用来在没有真实引擎时验证整条链路。"""
    seconds = max(0.15, min(seconds, 30.0))
    frames = int(seconds * sample_rate)
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(sample_rate)
        samples = bytearray()
        period = max(1, int(sample_rate / freq))
        for i in range(frames):
            # 简单的方波包络，避免刺耳又足够让人听出「有声」
            value = 8000 if (i % period) < (period // 2) else -8000
            fade = min(1.0, i / (sample_rate * 0.05), (frames - i) / (sample_rate * 0.05))
            samples += struct.pack("<h", int(value * fade))
        handle.writeframes(bytes(samples))
    return buffer.getvalue()


def estimate_speech_seconds(text: str) -> float:
    """按字数粗估时长，让 mock 输出和文本长度成正相关。"""
    chars = len([c for c in text if not c.isspace()])
    return max(0.4, min(chars / 5.0, 20.0))


def ffmpeg_available() -> bool:
    return shutil.which("ffmpeg") is not None


def wav_info(data: bytes) -> dict:
    """读取内存里 wav 的采样参数；不是 wav 返回空字典。"""
    try:
        with wave.open(io.BytesIO(data), "rb") as handle:
            return {
                "channels": handle.getnchannels(),
                "sampwidth": handle.getsampwidth(),
                "sample_rate": handle.getframerate(),
                "frames": handle.getnframes(),
                "duration": handle.getnframes() / handle.getframerate() if handle.getframerate() else 0.0,
            }
    except (wave.Error, EOFError):
        return {}


def wav_to_pcm(data: bytes) -> tuple[bytes, int, int] | None:
    """把 16-bit wav 拆成裸 PCM，供流式播放拼包。

    返回（pcm, sample_rate, channels）；格式不匹配返回 None。
    流式接口一次只发一种采样率，桌宠端拿到响应头即可直接喂给音频设备。
    """
    info = wav_info(data)
    if not info or info.get("sampwidth") != 2:
        return None
    try:
        with wave.open(io.BytesIO(data), "rb") as handle:
            pcm = handle.readframes(handle.getnframes())
    except (wave.Error, EOFError):
        return None
    return pcm, int(info["sample_rate"]), int(info["channels"])


def _samples_from_wav(data: bytes) -> tuple[wave._wave_params, array.array]:
    with wave.open(io.BytesIO(data), "rb") as handle:
        params = handle.getparams()
        raw = handle.readframes(handle.getnframes())
    samples = array.array("h")
    samples.frombytes(raw)
    if sys.byteorder == "big":
        samples.byteswap()
    return params, samples


def _wav_from_samples(params: wave._wave_params, samples: array.array) -> bytes:
    if sys.byteorder == "big":
        samples = array.array("h", samples)
        samples.byteswap()
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as handle:
        handle.setnchannels(params.nchannels)
        handle.setsampwidth(params.sampwidth)
        handle.setframerate(params.framerate)
        handle.writeframes(samples.tobytes())
    return buffer.getvalue()


def scale_wav(data: bytes, gain: float) -> bytes:
    """按倍率调整 16-bit PCM 音量；用于句级情绪的音量微调。"""
    if abs(gain - 1.0) < 1e-3:
        return data
    info = wav_info(data)
    if not info or info.get("sampwidth") != 2:
        return data
    try:
        params, samples = _samples_from_wav(data)
    except (wave.Error, EOFError, ValueError):
        return data
    for index, sample in enumerate(samples):
        samples[index] = max(-32768, min(32767, int(sample * gain)))
    return _wav_from_samples(params, samples)


def trim_wav_silence(data: bytes, ratio: float = 0.004, pad_ms: int = 25) -> bytes:
    """裁掉每句首尾的静音，避免和后面插入的句间停顿叠成「大喘气」。

    只处理 16-bit PCM；其它格式原样返回，交给 ffmpeg 那条路。
    """
    info = wav_info(data)
    if not info or info.get("sampwidth") != 2 or not info.get("frames"):
        return data
    try:
        params, samples = _samples_from_wav(data)
    except (wave.Error, EOFError, ValueError):
        return data
    channels = max(1, params.nchannels)
    total_frames = len(samples) // channels
    if total_frames <= 0:
        return data

    peak = max((abs(sample) for sample in samples), default=0)
    if peak <= 0:
        return data
    limit = max(120, int(peak * ratio))

    first = 0
    while first < total_frames and max(abs(samples[first * channels + c]) for c in range(channels)) <= limit:
        first += 1
    last = total_frames
    while last > first and max(abs(samples[(last - 1) * channels + c]) for c in range(channels)) <= limit:
        last -= 1
    if first >= last:
        return data

    pad = max(0, int(params.framerate * pad_ms / 1000))
    start = max(0, first - pad) * channels
    end = min(total_frames, last + pad) * channels
    return _wav_from_samples(params, samples[start:end])


def _fade_pcm(samples: array.array, channels: int, sample_rate: int, ms: int = 6) -> array.array:
    frames = len(samples) // channels
    count = min(frames, max(1, int(sample_rate * ms / 1000)))
    for index in range(count):
        gain = index / count
        for channel in range(channels):
            samples[index * channels + channel] = int(samples[index * channels + channel] * gain)
            tail = (frames - 1 - index) * channels + channel
            samples[tail] = int(samples[tail] * gain)
    return samples


def join_wav(parts: list[bytes], pauses: list[float]) -> bytes | None:
    """把多句 wav 按顺序拼起来，句间插入静音。

    采样率不一致时用 ffmpeg 重采样；没有 ffmpeg 或格式不是 16-bit PCM
    时返回 None，让上层决定是否降级。
    """
    if not parts:
        return None
    pauses = list(pauses) + [0.0] * max(0, len(parts) - len(pauses))
    infos = [wav_info(part) for part in parts]
    if any(not info or info.get("sampwidth") != 2 for info in infos):
        return None
    channels = max(info["channels"] for info in infos)
    rate = max(info["sample_rate"] for info in infos)
    if any(info["channels"] != channels for info in infos):
        return None

    prepared: list[array.array] = []
    for part, info in zip(parts, infos):
        data = part
        if info["sample_rate"] != rate:
            data = resample_wav(data, rate) or part
            info = wav_info(data)
            if not info or info["sample_rate"] != rate:
                return None
        try:
            params, samples = _samples_from_wav(data)
        except (wave.Error, EOFError, ValueError):
            return None
        prepared.append(_fade_pcm(samples, channels, rate))

    total_frames = sum(len(samples) // channels for samples in prepared)
    total_frames += sum(max(0, int(rate * pause)) for pause in pauses[: len(prepared) - 1])
    merged = array.array("h", [0]) * (total_frames * channels)
    offset = 0
    for index, samples in enumerate(prepared):
        merged[offset: offset + len(samples)] = samples
        offset += len(samples)
        if index < len(prepared) - 1:
            silence = max(0, int(rate * pauses[index])) * channels
            offset += silence

    params = wave._wave_params(channels, 2, rate, total_frames, "NONE", "not compressed")
    return _wav_from_samples(params, merged)


def resample_wav(data: bytes, sample_rate: int) -> bytes | None:
    """用 ffmpeg 重采样成指定采样率，输出仍是 16-bit wav。"""
    if not ffmpeg_available():
        return None
    with tempfile.TemporaryDirectory(prefix="voiceforge-rs-") as tmp:
        target = Path(tmp) / "resampled.wav"
        proc = subprocess.run(
            [
                "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
                "-f", "wav", "-i", "pipe:0",
                "-ar", str(int(sample_rate)), "-acodec", "pcm_s16le",
                str(target),
            ],
            input=data,
            capture_output=True,
            check=False,
        )
        if proc.returncode != 0 or not target.exists() or target.stat().st_size == 0:
            return None
        return target.read_bytes()


def transcode(data: bytes, src_format: str, dst_format: str) -> bytes | None:
    """用系统 ffmpeg 转码；没有 ffmpeg 就返回 None，由调用方决定怎么退化。"""
    if src_format == dst_format:
        return data
    if not ffmpeg_available():
        return None
    proc = subprocess.run(
        [
            "ffmpeg", "-hide_banner", "-loglevel", "error",
            "-f", src_format, "-i", "pipe:0",
            "-f", dst_format, "pipe:1",
        ],
        input=data,
        capture_output=True,
        check=False,
    )
    if proc.returncode != 0 or not proc.stdout:
        return None
    return proc.stdout
