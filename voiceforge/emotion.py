"""情绪标记与情绪强度：把三个项目的「情绪控制」落到文本层。

参考但不依赖它们的模型：

- Chatterbox：情绪夸张度（exaggeration）——这里映射为 `emotion_strength`，
  0 接近平铺直叙，1 接近满强度；所有情绪参数都按这个系数向 1.0 收缩。
- IndexTTS：情绪 + 时长的显式控制——这里让每个情绪自带语速、停顿、音高，
  并且可以按句切换，而不是整段一个情绪。
- Orpheus TTS：文本内嵌标记——支持 `[joy]` / `<laugh>` 这类标记，
  标记只影响后面的文本，直到下一个情绪标记。

标记分两类：
1. 情绪标记：`[joy]` `[sad]` `[soft]` `[excited]` `[shy]` `[angry]` `[neutral]`
2. 副语言标记：`[laugh]` `[sigh]` `[breath]` `[cough]` `[tsk]` `[hum]`
   `[cry]` `[yawn]` `[surprise]` `[chuckle]` `[giggle]`

副语言标记会变成一小段可发音的感叹词（例如 `[laugh]` → “哈哈”），
这样 Edge / GPT-SoVITS / RVC 都能真的把它念出来，而不是被静默丢弃。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

# 情绪对整句的语速/音量/停顿/音高做小幅修正；pitch 的单位是半音。
EMOTION_STYLES: dict[str, dict] = {
    "joy": {"label": "开心", "speed": 1.03, "gain": 1.03, "pause": 0.95, "pitch": 0.45},
    "sad": {"label": "低落", "speed": 0.92, "gain": 0.97, "pause": 1.15, "pitch": -0.60},
    "soft": {"label": "轻声", "speed": 0.94, "gain": 0.96, "pause": 1.12, "pitch": -0.30},
    "excited": {"label": "兴奋", "speed": 1.06, "gain": 1.05, "pause": 0.90, "pitch": 0.80},
    "shy": {"label": "害羞", "speed": 0.95, "gain": 0.98, "pause": 1.08, "pitch": 0.25},
    "angry": {"label": "生气", "speed": 1.02, "gain": 1.06, "pause": 1.00, "pitch": 0.15},
    "neutral": {"label": "平静", "speed": 1.0, "gain": 1.0, "pause": 1.0, "pitch": 0.0},
}

# 标记别名：英文、中文、常见拼写都收进来。
TAG_ALIASES: dict[str, str] = {
    "joy": "joy", "happy": "joy", "cheerful": "joy", "smile": "joy", "开心": "joy", "高兴": "joy",
    "sad": "sad", "sorrow": "sad", "低落": "sad", "难过": "sad", "伤心": "sad",
    "soft": "soft", "gentle": "soft", "whisper": "soft", "轻声": "soft", "温柔": "soft",
    "excited": "excited", "wow": "excited", "兴奋": "excited", "激动": "excited",
    "shy": "shy", "害羞": "shy",
    "angry": "angry", "mad": "angry", "生气": "angry",
    "neutral": "neutral", "calm": "neutral", "平静": "neutral",
    # 副语言
    "laugh": "laugh", "laughter": "laugh", "哈哈": "laugh",
    "chuckle": "chuckle", "嘿嘿": "chuckle",
    "giggle": "giggle", "嘻嘻": "giggle",
    "sigh": "sigh", "叹气": "sigh", "唉": "sigh",
    "breath": "breath", "inhale": "breath", "exhale": "breath", "呼吸": "breath",
    "cough": "cough", "咳嗽": "cough",
    "tsk": "tsk", "啧": "tsk",
    "hum": "hum", "嗯": "hum",
    "cry": "cry", "sob": "cry", "哭": "cry",
    "yawn": "yawn", "哈欠": "yawn",
    "surprise": "surprise", "诶": "surprise",
}

# 副语言标记 →（实际念出来的词，带动情绪）。空字符串表示只留一个停顿。
NONVERBAL: dict[str, tuple[str, str]] = {
    "laugh": ("哈哈", "joy"),
    "chuckle": ("嘿嘿", "joy"),
    "giggle": ("嘻嘻", "joy"),
    "sigh": ("唉", "sad"),
    "breath": ("", "neutral"),
    "cough": ("咳咳", "neutral"),
    "tsk": ("啧", "neutral"),
    "hum": ("嗯", "neutral"),
    "cry": ("呜呜", "sad"),
    "yawn": ("哈啊…", "soft"),
    "surprise": ("诶？", "excited"),
}

_TAG_RE = re.compile(r"[\[<]([A-Za-z_\u4e00-\u9fff]{1,12})[\]>]")


@dataclass
class Segment:
    """一段同情绪文本；tags 里保留触发它的标记，方便前端做表情。"""

    text: str
    emotion: str = "neutral"
    tags: list[str] = field(default_factory=list)
    strength: float = 0.7


def normalize_emotion(value: str | None) -> str:
    key = str(value or "neutral").strip().lower()
    return TAG_ALIASES.get(key, "neutral") if TAG_ALIASES.get(key) in EMOTION_STYLES else "neutral"


def strength_value(value) -> float:
    try:
        return max(0.0, min(1.5, float(value)))
    except (TypeError, ValueError):
        return 0.7


def parse_markup(
    text: str,
    default_emotion: str = "neutral",
    *,
    strength: float = 0.7,
) -> list[Segment]:
    """把内嵌标记拆成 Segment 列表；未知标记原样保留（避免误删 markdown 链接）。"""
    current = normalize_emotion(default_emotion)
    strength = strength_value(strength)
    segments: list[Segment] = []
    buffer: list[str] = []
    current_tags: list[str] = [current] if current != "neutral" else []
    pos = 0

    def flush() -> None:
        chunk = "".join(buffer).strip()
        if chunk:
            segments.append(Segment(chunk, current, list(current_tags), strength))
        buffer.clear()

    for match in _TAG_RE.finditer(str(text or "")):
        buffer.append(text[pos:match.start()])
        raw = match.group(1).strip().lower()
        key = TAG_ALIASES.get(raw)
        if key in EMOTION_STYLES:
            flush()
            current = key
            current_tags = [key] if key != "neutral" else []
        elif key in NONVERBAL:
            flush()
            word, emotion = NONVERBAL[key]
            segment_emotion = emotion if emotion != "neutral" else current
            segments.append(Segment(word or "…", segment_emotion, [key], strength))
            current_tags = [current] if current != "neutral" else []
        else:
            # 不是已知标记：保留原文，交给 markdown 清理逻辑处理。
            buffer.append(match.group(0))
        pos = match.end()

    buffer.append(str(text or "")[pos:])
    flush()
    if not segments:
        segments.append(Segment(str(text or "").strip(), current, current_tags, strength))

    # 相邻且情绪/标记完全一致的小段合并，避免引擎为零碎文本多跑一次。
    merged: list[Segment] = []
    for segment in segments:
        if merged and merged[-1].emotion == segment.emotion and merged[-1].tags == segment.tags:
            merged[-1].text += segment.text
        else:
            merged.append(segment)
    return merged


def tag_list(text: str) -> list[str]:
    """只取标记名，用于日志/接口展示。"""
    return [key for key in (TAG_ALIASES.get(m.group(1).strip().lower()) for m in _TAG_RE.finditer(str(text or ""))) if key]
