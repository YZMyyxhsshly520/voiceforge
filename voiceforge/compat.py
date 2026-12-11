"""桌宠协议兼容层：把各家 TTS 的字段/SSML 归一成 voiceforge 的参数。"""

from __future__ import annotations

import html
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass


@dataclass
class SsmlResult:
    text: str
    voice: str = ""
    speed: float | None = None
    pitch_shift: float | None = None
    edge_pitch: int | None = None
    volume: float | None = None


def is_edge_voice(value: str) -> bool:
    """zh-CN-XiaoxiaoNeural / en-US-AriaNeural 这类微软音色名。"""
    return bool(re.match(r"^[a-z]{2,3}-[A-Z]{2}-[A-Za-z0-9]+Neural$", value.strip()))


def _attr(markup: str, tag: str, name: str) -> str:
    pattern = rf"<(?:\w+:)?{tag}\b[^>]*\b{name}\s*=\s*[\"']([^\"']+)"
    match = re.search(pattern, markup, re.IGNORECASE)
    return match.group(1).strip() if match else ""


def _text_from_xml(markup: str) -> str:
    try:
        root = ET.fromstring(markup)
    except ET.ParseError:
        return ""
    for element in root.iter():
        element.tag = element.tag.rsplit("}", 1)[-1].lower()
    parts: list[str] = []

    def walk(node) -> None:
        if node.text:
            parts.append(node.text)
        for child in list(node):
            if child.tag == "break":
                parts.append("，")
            else:
                walk(child)
            if child.tail:
                parts.append(child.tail)

    walk(root)
    return "".join(parts)


def parse_ssml(markup: str) -> SsmlResult:
    """解析 Azure/SSML；解析失败时退化成去标签的纯文本。"""
    raw = (markup or "").strip()
    text = _text_from_xml(raw) if "<" in raw else raw
    if not text:
        text = re.sub(r"<[^>]+>", " ", raw)
    text = re.sub(r"\s+", " ", html.unescape(text)).strip()
    speed = parse_speed(_attr(raw, "prosody", "rate"))
    pitch_shift, edge_pitch = parse_pitch(_attr(raw, "prosody", "pitch"))
    volume = parse_volume(_attr(raw, "prosody", "volume"))
    return SsmlResult(
        text=text,
        voice=_attr(raw, "voice", "name"),
        speed=speed,
        pitch_shift=pitch_shift,
        edge_pitch=edge_pitch,
        volume=volume,
    )


def parse_speed(value) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return max(0.1, float(value))
    text = str(value).strip().lower()
    if not text:
        return None
    aliases = {"x-slow": 0.7, "slow": 0.85, "medium": 1.0, "fast": 1.2, "x-fast": 1.4}
    if text in aliases:
        return aliases[text]
    if text.endswith("%"):
        try:
            return max(0.1, 1.0 + float(text[:-1]) / 100.0)
        except ValueError:
            return None
    try:
        return max(0.1, float(text))
    except ValueError:
        return None


def parse_pitch(value) -> tuple[float | None, int | None]:
    """返回 (半音偏移, Edge Hz 偏移)。"""
    if value is None or isinstance(value, bool):
        return None, None
    if isinstance(value, (int, float)):
        return float(value), None
    text = str(value).strip().lower()
    if not text:
        return None, None
    aliases = {"x-low": -6.0, "low": -3.0, "medium": 0.0, "high": 3.0, "x-high": 6.0}
    if text in aliases:
        return aliases[text], None
    if text.endswith("hz"):
        try:
            return None, int(round(float(text[:-2])))
        except ValueError:
            return None, None
    if text.endswith(("st", "semitone", "semitones")):
        try:
            return float(text.rstrip("stminoe")), None
        except ValueError:
            return None, None
    if text.endswith("%"):
        try:
            return float(text[:-1]) / 100.0 * 12.0, None
        except ValueError:
            return None, None
    try:
        return float(text), None
    except ValueError:
        return None, None


def parse_volume(value) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return max(0.1, min(3.0, float(value)))
    text = str(value).strip().lower()
    if not text:
        return None
    aliases = {"silent": 0.1, "x-soft": 0.4, "soft": 0.7, "medium": 1.0, "loud": 1.3, "x-loud": 1.6}
    if text in aliases:
        return aliases[text]
    if text.endswith("db"):
        try:
            return max(0.1, min(3.0, 10 ** (float(text[:-2]) / 20.0)))
        except ValueError:
            return None
    if text.endswith("%"):
        try:
            return max(0.1, min(3.0, 1.0 + float(text[:-1]) / 100.0))
        except ValueError:
            return None
    try:
        return max(0.1, min(3.0, float(text)))
    except ValueError:
        return None


def normalize_format(value) -> str | None:
    if value is None:
        return None
    text = str(value).strip().lower().split(";")[0]
    mapping = {
        "mp3": "mp3",
        "mpeg": "mp3",
        "audio/mpeg": "mp3",
        "wav": "wav",
        "wave": "wav",
        "riff": "wav",
        "audio/wav": "wav",
        "ogg": "ogg",
        "opus": "ogg",
        "audio/ogg": "ogg",
        "flac": "flac",
        "audio/flac": "flac",
        "aac": "aac",
        "pcm": "pcm",
        "raw": "pcm",
        "s16le": "pcm",
    }
    return mapping.get(text)


def azure_format(value: str) -> str:
    text = (value or "").lower()
    if "mp3" in text:
        return "mp3"
    if "ogg" in text or "opus" in text:
        return "ogg"
    if "flac" in text:
        return "flac"
    if text.startswith("raw") or "pcm" in text and "riff" not in text:
        return "pcm"
    return "wav"
