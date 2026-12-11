"""人声润色：把引擎直出的干声做成更像真人说话的听感。

不做「变声」或「换音色」，只处理三件事：
1. 去掉低频轰鸣和高频毛刺，补一点 3 kHz 的清晰度；
2. 轻压缩 + EBU R128 响度归一，让桌宠音量稳定、不忽大忽小；
3. 首尾淡入淡出，句与句之间插入短停顿，避免机械的「一句一顿」。

全部走系统 ffmpeg；没有 ffmpeg 时原样返回，不影响主链路。
"""

from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path

from . import audio
from .config import SpeechConfig


def polish(data: bytes, cfg: SpeechConfig) -> tuple[bytes | None, str]:
    """返回（润色后的 wav, 说明）；失败时第一项为 None。"""
    if not cfg.humanize:
        return None, "人声润色已关闭"
    if not audio.ffmpeg_available():
        return None, "没有 ffmpeg，跳过人声润色"
    info = audio.wav_info(data)
    if not info:
        return None, "不是 wav，跳过人声润色"

    filters = [
        "highpass=f=70",
        "equalizer=f=180:t=q:w=1.0:g=0.8",
        "equalizer=f=3200:t=q:w=1.2:g=1.5",
        "acompressor=threshold=-17dB:ratio=2.2:attack=12:release=200:knee=2.5",
        f"loudnorm=I={cfg.loudness}:LRA=11:TP={cfg.true_peak}",
        "afade=t=in:st=0:d=0.012",
        "areverse",
        "afade=t=in:st=0:d=0.03",
        "areverse",
    ]
    if abs(cfg.volume - 1.0) > 1e-3:
        filters.insert(0, f"volume={max(0.0, cfg.volume)}")

    # 输出到临时文件而不是 stdout：wav 头需要可回填长度，管道输出会写成
    # 0xFFFFFFFF，很多播放器/解析器会把时长算成几十小时。
    with tempfile.TemporaryDirectory(prefix="voiceforge-fx-") as tmp:
        target = Path(tmp) / "polished.wav"
        command = [
            "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
            "-f", "wav", "-i", "pipe:0",
            "-af", ",".join(filters),
            "-ar", str(info["sample_rate"]),
            "-acodec", "pcm_s16le",
            str(target),
        ]
        proc = subprocess.run(command, input=data, capture_output=True, check=False)
        if proc.returncode != 0 or not target.exists() or target.stat().st_size == 0:
            detail = proc.stderr[:160].decode("utf-8", "replace")
            return None, f"ffmpeg 润色失败：{detail}"
        return target.read_bytes(), "人声润色：去低频 + 轻压缩 + 响度归一 + 淡入淡出"


def join(parts: list[tuple], cfg: SpeechConfig) -> tuple[bytes | None, str]:
    """把逐句音频拼成一条，句间插入停顿；先裁静音、再按句级情绪调音量。

    `parts` 每项是 `(wav, pause)` 或 `(wav, pause, gain)`，保留两元组兼容。
    """
    if not parts:
        return None, "没有可拼接的音频"
    if len(parts) == 1:
        item = parts[0]
        gain = float(item[2]) if len(item) > 2 else 1.0
        return audio.scale_wav(item[0], gain), ""
    audios = []
    pauses = []
    for item in parts:
        data, pause = item[0], item[1]
        gain = float(item[2]) if len(item) > 2 else 1.0
        if cfg.trim_silence:
            data = audio.trim_wav_silence(data)
        data = audio.scale_wav(data, gain)
        audios.append(data)
        pauses.append(max(0.0, float(pause)))
    merged = audio.join_wav(audios, pauses)
    if merged is None:
        return None, "音频拼接失败（采样格式不一致）"
    return merged, f"逐句合成 {len(parts)} 段，句间自然停顿"
