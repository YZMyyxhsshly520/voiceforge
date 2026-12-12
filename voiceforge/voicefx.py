"""变声器预设：把「RVC + 实时变声器」社区里最常见的几种玩法做成可选项。

调研到的可复用思路：

- w-okada/voice-changer：实时变声的参数面板（音高、音色、滤波、机器人感），
  这里取它的「音高 + 滤波 + 失真/合唱」组合，不引入它的实时音频服务。
- Voicemod（Steam）：面向玩家的预设化变声（可爱、低沉、机器人、电台、外星人），
  这里把预设名和听感对齐。
- Seed-VC / OpenVoice：强调低延迟和音色转换；真正的音色克隆仍走现有 RVC 后端，
  本模块只负责不依赖模型的 DSP 变声，保证没训练模型也能玩。

所有预设都跑在 pedalboard 上；没装 pedalboard 时安静跳过。
"""

from __future__ import annotations

from .config import SpeechConfig
from .fx import _decode, _encode, available

try:  # 只在本模块内部使用，导入失败由 available() 兜底
    from pedalboard import (
        Bitcrush,
        Chorus,
        Distortion,
        HighShelfFilter,
        HighpassFilter,
        Limiter,
        LowShelfFilter,
        LowpassFilter,
        NoiseGate,
        PeakFilter,
        Pedalboard,
        Phaser,
        PitchShift,
        Reverb,
    )
except Exception:  # noqa: BLE001
    pass

# 预设参数刻意做得克制：桌宠语音首先是「听得清」，其次才是「像某个角色」。
PRESETS: dict[str, dict] = {
    "off": {
        "label": "原声",
        "desc": "不改变音色，保留 Edge 晓晓的原始听感。",
    },
    "crisp": {
        "label": "清晰清脆",
        "desc": "切掉 90Hz 以下隆隆声，轻削 300Hz 浑浊，抬 3.6kHz 存在感，留一点空气感。",
        "clarity": True,
        "mud": (300.0, -1.8, 1.0),
        "presence": (3600.0, 1.5, 0.9),
        "deess": (6500.0, -0.8, 2.0),
        "reverb": 0.008,
    },
    "cute": {
        "label": "可爱",
        "desc": "音高 +1.6 半音、提亮高频、轻微空气感，去掉低频闷感。",
        "pitch": 1.6,
        "high_shelf": (4200.0, 2.0),
        "presence": (3800.0, 2.6, 0.9),
        "reverb": 0.025,
    },
    "deep": {
        "label": "低沉",
        "desc": "音高 -1.8 半音、保留胸腔厚度，但切掉 100Hz 以下和 280Hz 浑浊，声音不轰头。",
        "pitch": -1.8,
        "highpass": 100.0,
        "low_shelf": (200.0, -1.0),
        "mud": (280.0, -3.5, 1.0),
        "presence": (3200.0, 2.0, 0.9),
        "reverb": 0.015,
    },
    "chipmunk": {
        "label": "花栗鼠",
        "desc": "音高 +5 半音，夸张卡通高音，但保留齿音控制，不刺耳。",
        "pitch": 5.0,
        "highpass": 200.0,
        "presence": (4000.0, 1.2, 1.0),
        "reverb": 0.0,
    },
    "robot": {
        "label": "机器人",
        "desc": "轻微降调 + 轻合唱 + 轻失真，机械感保留但不再糊成一片。",
        "pitch": -0.5,
        "chorus": (0.8, 0.18, 0.22, 8.0, 0.08),
        "distortion": 3.5,
        "highpass": 280.0,
        "lowpass": 6500.0,
        "reverb": 0.015,
    },
    "radio": {
        "label": "电台",
        "desc": "300–5000Hz 窄带 + 轻失真 + 噪声门，像清晰的对讲机。",
        "highpass": 300.0,
        "lowpass": 5000.0,
        "distortion": 3.5,
        "noise_gate": (-45.0, 2.0),
        "reverb": 0.0,
    },
    "alien": {
        "label": "外星人",
        "desc": "降调 + 少量移相/合唱，保留清晰度，不做重混响。",
        "pitch": -1.0,
        "phaser": (0.6, 0.55, 0.35, 600.0, 0.12),
        "chorus": (1.2, 0.22, 0.22, 9.0, 0.1),
        "reverb": 0.03,
    },
    "whisper": {
        "label": "耳语",
        "desc": "切低频、保留 300–10000Hz、轻混响，像贴耳说话但不闷。",
        "highpass": 300.0,
        "lowpass": 10000.0,
        "gain_db": -0.5,
        "reverb": 0.06,
    },
    "child": {
        "label": "童声",
        "desc": "音高 +3.2 半音、抬高频、切掉低频，像小孩子说话但不刺耳。",
        "pitch": 3.2,
        "highpass": 180.0,
        "high_shelf": (4600.0, 1.6),
        "presence": (3900.0, 2.0, 0.9),
        "deess": (6800.0, -1.2, 2.0),
        "reverb": 0.012,
    },
    "ethereal": {
        "label": "空灵",
        "desc": "轻升调 + 轻合唱 + 较多混响，像耳边回响的角色独白。",
        "pitch": 0.8,
        "highpass": 140.0,
        "chorus": (0.6, 0.16, 0.18, 10.0, 0.06),
        "reverb": 0.12,
    },
    "elder": {
        "label": "长者",
        "desc": "音高 -1.2 半音、补一点胸腔厚度、收一点高频，稳重不糊。",
        "pitch": -1.2,
        "highpass": 85.0,
        "low_shelf": (180.0, 1.2),
        "mud": (320.0, -2.2, 1.0),
        "high_shelf": (5200.0, -1.4),
        "presence": (3000.0, 1.2, 0.9),
        "reverb": 0.02,
    },
}


def names() -> list[dict]:
    return [
        {"id": key, "label": value["label"], "description": value["desc"]}
        for key, value in PRESETS.items()
    ]


def normalize(name: str | None) -> str:
    key = str(name or "off").strip().lower()
    return key if key in PRESETS else "off"


def _build(preset: dict):
    effects = []
    pitch = float(preset.get("pitch", 0.0))
    if abs(pitch) > 0.01:
        effects.append(PitchShift(semitones=pitch))
    # 清晰度三件套：切低频隆隆声 → 削 300Hz 浑浊 → 抬 3.5kHz 存在感。
    clarity = preset.get("clarity", True)
    if clarity:
        effects.append(HighpassFilter(cutoff_frequency_hz=float(preset.get("highpass", 90.0))))
    elif preset.get("highpass"):
        effects.append(HighpassFilter(cutoff_frequency_hz=float(preset["highpass"])))
    if preset.get("lowpass"):
        effects.append(LowpassFilter(cutoff_frequency_hz=float(preset["lowpass"])))
    if preset.get("high_shelf"):
        cutoff, gain = preset["high_shelf"]
        effects.append(HighShelfFilter(cutoff_frequency_hz=float(cutoff), gain_db=float(gain), q=0.7))
    if preset.get("low_shelf"):
        cutoff, gain = preset["low_shelf"]
        effects.append(LowShelfFilter(cutoff_frequency_hz=float(cutoff), gain_db=float(gain), q=0.7))
    if clarity:
        mud_cutoff, mud_gain, mud_q = preset.get("mud", (300.0, -2.5, 1.0))
        effects.append(PeakFilter(cutoff_frequency_hz=float(mud_cutoff), gain_db=float(mud_gain), q=float(mud_q)))
        presence = preset.get("presence", (3500.0, 2.5, 0.9))
        effects.append(
            PeakFilter(cutoff_frequency_hz=float(presence[0]), gain_db=float(presence[1]), q=float(presence[2]))
        )
        deess = preset.get("deess", (6500.0, -1.0, 2.0))
        if deess[1]:
            effects.append(
                PeakFilter(cutoff_frequency_hz=float(deess[0]), gain_db=float(deess[1]), q=float(deess[2]))
            )
    if preset.get("distortion"):
        effects.append(Distortion(drive_db=float(preset["distortion"])))
    if preset.get("bitcrush"):
        effects.append(Bitcrush(bit_depth=float(preset["bitcrush"])))
    if preset.get("chorus"):
        rate, depth, mix, delay, feedback = preset["chorus"]
        effects.append(
            Chorus(
                rate_hz=float(rate),
                depth=float(depth),
                mix=float(mix),
                centre_delay_ms=float(delay),
                feedback=float(feedback),
            )
        )
    if preset.get("phaser"):
        rate, depth, mix, centre, feedback = preset["phaser"]
        effects.append(
            Phaser(
                rate_hz=float(rate),
                depth=float(depth),
                mix=float(mix),
                centre_frequency_hz=float(centre),
                feedback=float(feedback),
            )
        )
    if preset.get("reverb"):
        wet = float(preset["reverb"])
        if wet > 0:
            effects.append(
                Reverb(room_size=0.16, damping=0.8, wet_level=wet, dry_level=1.0, width=0.5)
            )
    if preset.get("noise_gate"):
        threshold, ratio = preset["noise_gate"]
        effects.append(NoiseGate(threshold_db=float(threshold), ratio=float(ratio), attack_ms=2.0, release_ms=120.0))
    if preset.get("gain_db"):
        from pedalboard import Gain

        effects.append(Gain(gain_db=float(preset["gain_db"])))
    # 压缩交给 humanize 统一做，这里只兜峰值，避免把人声压平、失去灵动。
    effects.append(Limiter(threshold_db=-1.0, release_ms=80.0))
    return Pedalboard(effects)


def apply(data: bytes, name: str, cfg: SpeechConfig | None = None) -> tuple[bytes | None, str]:
    """返回（变声后的 wav, 说明）；关闭/未安装/失败时第一项为 None。"""
    key = normalize(name)
    if key == "off":
        return None, "变声器：原声"
    if not available():
        return None, "未安装 pedalboard，跳过变声器"
    decoded = _decode(data)
    if decoded is None:
        return None, "不是 16-bit PCM wav，跳过变声器"
    samples, sample_rate, channels = decoded
    preset = PRESETS[key]
    try:
        processed = _build(preset)(samples, sample_rate)
    except Exception as exc:  # noqa: BLE001 单个预设失败不影响主链路
        return None, f"变声器 {key} 失败，已跳过：{exc}"
    note = f"变声器：{preset['label']}（{key}）"
    return _encode(processed, sample_rate, channels), note
