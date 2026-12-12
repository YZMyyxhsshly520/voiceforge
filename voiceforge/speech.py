"""把模型回复变成「适合念出来」的文本。

思路对齐 proj-airi / moeru-ai/airi 的两块实现：
- `core-agent/voice/output/speech-transformation`：先去掉 markdown、代码、
  链接、公式和舞台提示，再把符号读成口语；
- `pipelines-audio/processors/tts-chunker`：按标点切成短句，避免一次把
  很长一段话丢给引擎，导致语气平、停顿假。

这里用标准库实现，不依赖前端生态；输出的 `SpeechChunk` 自带停顿时长，
由 engine 合成为多段音频后拼起来。
"""

from __future__ import annotations

import random
import re
from dataclasses import dataclass, field, replace

from .config import SpeechConfig
from .emotion import EMOTION_STYLES, Segment, parse_markup, strength_value

# 角色语气预设。值直接覆盖 SpeechConfig 上的同名字段，
# 最后再叠加音色档案/请求里的显式参数。
PERSONAS: dict[str, dict] = {
    "xiaoxiao": {
        "label": "自然灵动（Edge 晓晓）",
        "speed": 1.03,
        "pause_scale": 0.95,
        "comma_pause": 0.12,
        "sentence_pause": 0.26,
        "paragraph_pause": 0.46,
        "temperature": 0.94,
        "fragment_interval": 0.20,
        "speed_jitter": 0.05,
    },
    "companion": {
        "label": "温柔陪伴",
        "speed": 0.96,
        "pause_scale": 1.15,
        "comma_pause": 0.16,
        "sentence_pause": 0.34,
        "paragraph_pause": 0.65,
        "temperature": 0.92,
        "fragment_interval": 0.26,
        "speed_jitter": 0.03,
    },
    "lively": {
        "label": "活泼元气",
        "speed": 1.04,
        "pause_scale": 0.90,
        "comma_pause": 0.11,
        "sentence_pause": 0.24,
        "paragraph_pause": 0.45,
        "temperature": 0.96,
        "fragment_interval": 0.20,
        "speed_jitter": 0.035,
    },
    "calm": {
        "label": "平静治愈",
        "speed": 0.94,
        "pause_scale": 1.22,
        "comma_pause": 0.18,
        "sentence_pause": 0.38,
        "paragraph_pause": 0.70,
        "temperature": 0.86,
        "fragment_interval": 0.30,
        "speed_jitter": 0.02,
    },
    "cool": {
        "label": "清冷克制",
        "speed": 0.99,
        "pause_scale": 1.0,
        "comma_pause": 0.13,
        "sentence_pause": 0.28,
        "paragraph_pause": 0.52,
        "temperature": 0.84,
        "fragment_interval": 0.22,
        "speed_jitter": 0.02,
    },
    "cute": {
        "label": "软萌可爱",
        "speed": 1.05,
        "pause_scale": 0.92,
        "comma_pause": 0.10,
        "sentence_pause": 0.22,
        "paragraph_pause": 0.42,
        "temperature": 0.96,
        "fragment_interval": 0.18,
        "speed_jitter": 0.045,
    },
    "energetic": {
        "label": "元气满满",
        "speed": 1.07,
        "pause_scale": 0.88,
        "comma_pause": 0.10,
        "sentence_pause": 0.22,
        "paragraph_pause": 0.40,
        "temperature": 0.97,
        "fragment_interval": 0.18,
        "speed_jitter": 0.05,
    },
    "gentle": {
        "label": "温柔治愈",
        "speed": 0.93,
        "pause_scale": 1.2,
        "comma_pause": 0.18,
        "sentence_pause": 0.36,
        "paragraph_pause": 0.66,
        "temperature": 0.9,
        "fragment_interval": 0.28,
        "speed_jitter": 0.025,
    },
    "tsundere": {
        "label": "傲娇别扭",
        "speed": 1.01,
        "pause_scale": 1.0,
        "comma_pause": 0.12,
        "sentence_pause": 0.26,
        "paragraph_pause": 0.48,
        "temperature": 0.93,
        "fragment_interval": 0.2,
        "speed_jitter": 0.04,
    },
    "narrator": {
        "label": "叙事旁白",
        "speed": 0.97,
        "pause_scale": 1.08,
        "comma_pause": 0.16,
        "sentence_pause": 0.32,
        "paragraph_pause": 0.6,
        "temperature": 0.88,
        "fragment_interval": 0.26,
        "speed_jitter": 0.02,
    },
    "sleepy": {
        "label": "睡前低语",
        "speed": 0.9,
        "pause_scale": 1.28,
        "comma_pause": 0.2,
        "sentence_pause": 0.4,
        "paragraph_pause": 0.75,
        "temperature": 0.86,
        "fragment_interval": 0.32,
        "speed_jitter": 0.02,
    },
}

# 情绪样式来自 emotion 模块：Chatterbox 的「夸张度」映射成 emotion_strength，
# IndexTTS 的「情绪 + 时长」映射成每个情绪自己的语速/停顿/音高。
EMOTIONS = EMOTION_STYLES

_EMOTION_WORDS: dict[str, tuple[str, ...]] = {
    "joy": ("笑", "开心", "高兴", "太好了", "喜欢", "哈哈", "laugh", "happy", "giggle", "smile"),
    "sad": ("叹气", "叹息", "唉", "难过", "伤心", "哭", "sigh", "sad", "cry"),
    "soft": ("小声", "轻声", "悄悄", "低语", "耳语", "whisper", "soft"),
    "excited": ("兴奋", "激动", "哇", "太棒了", "冲呀", "excited", "wow"),
    "shy": ("害羞", "脸红", "不好意思", "shy"),
    "surprise": ("惊讶", "吃惊", "震惊", "没想到", "真的吗", "surprise", "surprised"),
    "fear": ("害怕", "恐惧", "吓", "担心", "afraid", "scared"),
    "disgust": ("嫌弃", "厌恶", "恶心", "disgust"),
    "proud": ("得意", "骄傲", "厉害吧", "proud", "smug"),
    "confused": ("疑惑", "困惑", "不解", "confused", "puzzled"),
    "sleepy": ("困", "困倦", "疲惫", "睡觉", "sleepy", "tired"),
    "tsundere": ("傲娇", "才不是", "哼", "tsundere"),
    "love": ("心动", "喜欢你", "爱你", "love"),
    "panic": ("慌张", "慌乱", "紧张", "怎么办", "panic"),
    "cold": ("冷淡", "冷漠", "随便", "cold"),
}


def persona_presets() -> list[dict]:
    return [{"key": key, **value} for key, value in PERSONAS.items()]


def with_persona(cfg: SpeechConfig, name: str | None) -> SpeechConfig:
    """把角色语气预设叠加到配置上；未知名字保持原样。"""
    key = str(name or "").strip().lower()
    item = PERSONAS.get(key)
    if item is None:
        return cfg
    values = {k: v for k, v in item.items() if k != "label"}
    return replace(cfg, persona=key, **values)


def detect_emotion(text: str) -> str:
    """从回复里的舞台提示/语气词判断一个整体情绪，用于整句韵律修正。"""
    lowered = str(text or "").lower()
    for emotion, words in _EMOTION_WORDS.items():
        if any(word in lowered for word in words):
            return emotion
    return "neutral"

# ---------- 不发音的结构 ----------

_FENCE = re.compile(r"```.*?```", re.S)
_INLINE_CODE = re.compile(r"`([^`]+)`")
_IMAGE = re.compile(r"!\[([^\]]*)\]\([^)]*\)")
_LINK = re.compile(r"\[([^\]]+)\]\([^)]*\)")
_WIKI = re.compile(r"\[\[(?:[^\]|]*\|)?([^\]]+)\]\]")
_HTML = re.compile(r"<[^>\n]+>")
_HEADING = re.compile(r"^\s{0,3}#{1,6}\s*", re.M)
_LIST = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+", re.M)
_BLOCKQUOTE = re.compile(r"^\s*>\s?", re.M)
_EMPHASIS = re.compile(r"(\*\*|__|\*|_|~~)(.+?)\1", re.S)
_LATEX = re.compile(r"\$[^$]+\$|\\\([^)]*\\\)|\\\[[^\]]*\\\]")

# ---------- 舞台提示 / 括号动作 ----------

# 单个星号包起来的动作，如 *笑*；不能和 markdown 的 **强调** 抢边界。
_STAR_STAGE = re.compile(r"(?<!\*)\*([^*\n]{1,24}?)\*(?!\*)")
# 括号类动作，如 （叹气）、[sigh]、<breath>。
_BRACKET_STAGE = re.compile(r"[（(\[<【]([^）)\]>】\n]{1,24}?)[）)\]>】]")
_STAGE_WORDS = (
    "笑", "轻笑", "大笑", "苦笑", "微笑", "叹气", "叹息", "深呼吸", "吸气",
    "呼气", "呼吸", "轻声", "小声", "悄悄", "低语", "耳语", "喃喃", "哽咽", "哭", "沉默", "停顿",
    "laugh", "sigh", "breath", "giggle", "whisper", "cry", "smile", "pause",
)
_STAGE_TRIM = re.compile(r"[\s,，。.!！?？:：;；~～\-]")

# ---------- 符号口语化 ----------

_UNITS = (
    ("km", "公里"), ("cm", "厘米"), ("mm", "毫米"), ("kg", "公斤"),
    ("ml", "毫升"), ("GB", "吉字节"), ("MB", "兆字节"), ("KB", "千字节"),
)
_UNIT = re.compile(r"(?<![A-Za-z])(" + "|".join(u for u, _ in _UNITS) + r")(?![A-Za-z])")
_DATE = re.compile(r"(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})")
_TIME = re.compile(r"(?<!\d)(\d{1,2}):(\d{2})(?!\d)")
_RANGE = re.compile(r"(?<=\d)\s*[~～至]\s*(?=\d)")
_DASH_RANGE = re.compile(r"(?<=\d)\s*-\s*(?=\d)")
_PERCENT = re.compile(r"(\d+(?:\.\d+)?)\s*%")
_CELSIUS = re.compile(r"(\d+(?:\.\d+)?)\s*(?:℃|°C)")
_SOFT_SYMBOLS = {
    "&": "和",
    "＋": "加",
    "+": "加",
    "＝": "等于",
    "=": "等于",
    "×": "乘",
    "÷": "除以",
    "→": "到",
    "←": "从",
}

_SENTENCE_ENDS = "。！？!?"
_SOFT_ENDS = "，,、；;：:"
_CLOSERS = "”’」』）)】]》"


def _is_stage_direction(inner: str) -> bool:
    cleaned = _STAGE_TRIM.sub("", inner).lower()
    if not cleaned or len(cleaned) > 10:
        return False
    for word in _STAGE_WORDS:
        if cleaned == word:
            return True
        if cleaned.startswith(word) and len(cleaned) <= len(word) + 3:
            return True
        if cleaned.endswith(word) and len(cleaned) <= len(word) + 3:
            return True
    return False


def strip_stage_directions(text: str) -> str:
    """把 *笑*、（叹气）、<breath> 换成停顿，而不是念出「笑」这个字。"""

    def repl(match: re.Match[str]) -> str:
        return "…" if _is_stage_direction(match.group(1)) else match.group(0)

    text = _STAR_STAGE.sub(repl, text)
    return _BRACKET_STAGE.sub(repl, text)


def strip_markup(text: str) -> str:
    """去掉对听感无帮助的 markdown / 代码 / 链接外壳，保留可读文字。"""
    text = _FENCE.sub("", text)
    text = _IMAGE.sub(lambda m: m.group(1) or "", text)
    text = _LINK.sub(lambda m: m.group(1), text)
    text = _WIKI.sub(lambda m: m.group(1), text)
    text = _LATEX.sub("", text)
    text = _INLINE_CODE.sub(lambda m: m.group(1), text)
    text = _HTML.sub("", text)
    text = _HEADING.sub("", text)
    text = _LIST.sub("", text)
    text = _BLOCKQUOTE.sub("", text)
    text = _EMPHASIS.sub(lambda m: m.group(2), text)
    return text


def normalize_symbols(text: str) -> str:
    """把常见符号、单位、日期改写成中文口语，减少引擎「读符号」的机械感。"""
    text = _DATE.sub(lambda m: f"{m.group(1)}年{int(m.group(2))}月{int(m.group(3))}日", text)
    text = _TIME.sub(lambda m: f"{int(m.group(1))}点{int(m.group(2))}分", text)
    text = _PERCENT.sub(lambda m: f"百分之{m.group(1)}", text)
    text = _CELSIUS.sub(lambda m: f"{m.group(1)}摄氏度", text)
    text = _RANGE.sub("到", text)
    text = _DASH_RANGE.sub("到", text)
    text = _UNIT.sub(lambda m: dict(_UNITS).get(m.group(1), m.group(1)), text)
    for src, dst in _SOFT_SYMBOLS.items():
        text = text.replace(src, dst)
    text = text.replace("...", "…").replace("。。。", "。")
    text = re.sub(r"[ \t]{2,}", " ", text)
    text = re.sub(r"…{2,}", "…", text)
    return text


def _cleanup(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    text = re.sub(r"[ \t]{2,}", " ", text)
    return text.strip()


def ensure_terminal(text: str) -> str:
    """没有句末标点时补一个，让引擎有明确的收尾语气。"""
    if not text:
        return text
    if text[-1] in _SENTENCE_ENDS + "…":
        return text
    ascii_ratio = sum(1 for c in text if ord(c) < 128) / max(1, len(text))
    return text + ("." if ascii_ratio > 0.6 else "。")


def prepare_text(text: str, cfg: SpeechConfig) -> str:
    text = str(text or "")
    # 先认舞台提示再删 markdown：否则 *笑* 会先被当成强调语法拆掉。
    if cfg.strip_stage_directions:
        text = strip_stage_directions(text)
    if cfg.strip_markup:
        text = strip_markup(text)
    if cfg.normalize:
        text = normalize_symbols(text)
    return ensure_terminal(_cleanup(text))


# ---------- 分句 ----------


@dataclass
class SpeechChunk:
    text: str
    # 念完这一句后留多久空白；最后一句为 0
    pause: float = 0.0
    # 这一句的语速/音量微调，来源是句型 + 情绪 + 角色语气
    speed: float = 1.0
    gain: float = 1.0
    emotion: str = "neutral"
    # 情绪标记：[joy]/[laugh] 等，前端可以拿去做表情/动作
    tags: list[str] = field(default_factory=list)
    # 情绪带来的音高偏移（半音），由 pedalboard 在非 Edge 引擎上执行
    pitch: float = 0.0
    # 情绪强度（Chatterbox exaggeration 的对应物）
    strength: float = 0.7


def _split_long(text: str, max_chars: int, min_chars: int) -> list[str]:
    """把超长句在逗号/空格处拆开；宁可多一段，也不要一次喂太长。"""
    out: list[str] = []
    rest = text
    while len(rest) > max_chars:
        window = rest[: max_chars + 1]
        cut = -1
        for index in range(len(window) - 1, min_chars - 1, -1):
            if window[index] in _SOFT_ENDS:
                cut = index + 1
                break
        if cut < 0:
            space = window.rfind(" ")
            cut = space + 1 if space >= min_chars else max_chars
        out.append(rest[:cut].strip())
        rest = rest[cut:].lstrip()
    if rest:
        out.append(rest.strip())
    return [part for part in out if part]


def split_sentences(text: str, max_chars: int = 42, min_chars: int = 5) -> list[str]:
    """按中英文句末标点切句，太短的碎片并到相邻句。"""
    chunks: list[str] = []
    for part in re.split(r"(?<=[。！？!?])", text):
        part = part.strip()
        if part:
            chunks.extend(_split_long(part, max_chars, min_chars))

    # 句末引号/括号被切到下一句开头时，挪回上一句
    merged: list[str] = []
    for part in chunks:
        if merged and part and part[0] in _CLOSERS:
            merged[-1] += part[0]
            part = part[1:].lstrip()
        if part:
            merged.append(part)

    # 极短碎片（「嗯。」）并到下一句，避免引擎为两个字单独跑一次
    out: list[str] = []
    index = 0
    while index < len(merged):
        current = merged[index]
        # 只有「没有句末标点的碎片」才并句；「嗯。」这种完整短句保留独立语气。
        while (
            len(current) < min_chars
            and not current.endswith(tuple(_SENTENCE_ENDS + "…"))
            and index + 1 < len(merged)
        ):
            index += 1
            current += merged[index]
        out.append(current)
        index += 1
    return out


def _number(value, fallback: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return fallback
    return float(value)


def _sentence_style(
    text: str,
    cfg: SpeechConfig,
    emotion: str,
    strength: float = 0.7,
) -> tuple[float, float, float, float]:
    """返回（语速倍率, 音量倍率, 停顿倍率, 音高半音）。

    疑问句稍微快一点、音量抬一点；省略号放慢并多留白；
    很短的句子放慢，避免「嗯。」像机器报点；太长的句子略加速，防止拖沓。
    情绪强度控制偏离 1.0 的幅度：0 接近平铺，1 为完整情绪。
    """
    item = dict(EMOTIONS.get(emotion, EMOTIONS["neutral"]))
    strength = strength_value(strength)

    def mix(value: float) -> float:
        return 1.0 + (float(value) - 1.0) * strength

    speed = mix(item["speed"])
    gain = mix(item["gain"])
    pause = mix(item["pause"])
    pitch = float(item.get("pitch", 0.0)) * strength

    if cfg.prosody:
        stripped = text.rstrip()
        if stripped.endswith(("？", "?")):
            speed *= 1.02
            gain += 0.01
        elif stripped.endswith(("！", "!")):
            speed *= 1.03
            gain += 0.02
        elif stripped.endswith("…"):
            speed *= 0.92
            gain -= 0.02
            pause += 0.08
        plain = len(re.sub(r"[^\w\u4e00-\u9fff]", "", stripped))
        if plain <= 5:
            speed *= 0.97
            pause += 0.04
        elif plain >= 30:
            speed *= 1.03
    # 每句 ±2.5% 的语速漂移：Edge 也会因此少一点「逐字念稿」的机械感。
    if cfg.speed_jitter > 0:
        spread = min(0.08, float(cfg.speed_jitter) * 0.5)
        speed *= random.uniform(1.0 - spread, 1.0 + spread)
    # 调试页的可视化微调是绝对值，不再被 emotion_strength 缩放
    custom = (cfg.emotion_params or {}).get(emotion)
    if isinstance(custom, dict):
        speed = _number(custom.get("speed"), speed)
        gain = _number(custom.get("gain"), gain)
        pause = _number(custom.get("pause"), pause)
        pitch = _number(custom.get("pitch"), pitch)
    return (
        max(0.80, min(1.25, speed)),
        max(0.88, min(1.12, gain)),
        pause,
        max(-2.4, min(2.4, pitch)),
    )


def _pause_for(text: str, cfg: SpeechConfig, pause_mult: float = 1.0) -> float:
    if text.endswith(("。", "！", "？", "!", "?", "…")):
        base = cfg.sentence_pause
    elif text.endswith(("；", ";")):
        base = cfg.sentence_pause * 0.75
    elif text.endswith(("，", ",", "、", "：", ":")):
        base = cfg.comma_pause
    else:
        base = cfg.comma_pause * 0.6
    jitter = random.uniform(1.0 - cfg.pause_jitter, 1.0 + cfg.pause_jitter)
    return max(0.0, base * cfg.pause_scale * pause_mult * jitter)


def _fast_start_split(chunk: SpeechChunk, first_chars: int, cfg: SpeechConfig) -> list[SpeechChunk]:
    """把第一句在靠前的逗号处切成两段，让桌宠不用等整句合成完才出声。

    只在软标点处切，避免把英文单词/中文词组切坏；切不出就原样返回。
    """
    text = chunk.text
    if len(text) <= first_chars:
        return [chunk]
    window_end = min(len(text) - 2, max(first_chars, int(first_chars * 1.8)))
    cut = -1
    for index in range(window_end, first_chars - 1, -1):
        if text[index] in _SOFT_ENDS or text[index] == " ":
            cut = index + 1
            break
    if cut <= 0:
        return [chunk]
    head, tail = text[:cut].strip(), text[cut:].lstrip()
    if len(tail) < 2:
        return [chunk]
    pause = max(0.0, cfg.comma_pause * cfg.pause_scale * random.uniform(1 - cfg.pause_jitter, 1 + cfg.pause_jitter))
    return [
        replace(chunk, text=head, pause=pause),
        replace(chunk, text=tail, pause=chunk.pause),
    ]


# ChatTTS 风格的口语填充：少量「嗯/那个/诶」和笑声，让对话不像念稿。
_FILLERS = ("嗯，", "诶，", "那个，", "唔…", "其实吧，", "怎么说呢，")
_LAUGHS = ("[chuckle]", "[laugh]", "[giggle]")


def conversationalize(text: str, cfg: SpeechConfig) -> str:
    """按 oral 强度插入口语填充和笑声标记；用文本做种子，保证同一句稳定。"""
    oral = max(0.0, min(1.0, float(cfg.oral or 0.0)))
    raw = str(text or "")
    if oral <= 0 or len(raw) < 8:
        return raw
    rng = random.Random(f"{raw}|{oral:.2f}")
    parts = [part for part in re.split(r"(?<=[。！？!?])", raw) if part.strip()]
    out: list[str] = []
    for index, part in enumerate(parts):
        part = part.strip()
        if not part:
            continue
        starts_with_tag = part.startswith(("[", "<"))
        if index > 0 and not starts_with_tag and len(part) >= 4 and rng.random() < oral * 0.35:
            part = rng.choice(_FILLERS) + part
        if "[" not in part and part.endswith(("。", "！", "!")) and rng.random() < oral * 0.12:
            part += rng.choice(_LAUGHS)
        if len(part) >= 24 and "，" in part and rng.random() < oral * 0.25:
            part = part.replace("，", "[breath]，", 1)
        out.append(part)
    return "".join(out)


def prepare_request(
    text: str,
    cfg: SpeechConfig,
    emotion: str | None = None,
) -> tuple[str, list[Segment]]:
    """一次请求的完整文本处理：口语化 → 解析内嵌标记 → 逐段清理。"""
    raw = conversationalize(str(text or ""), cfg)
    default = str(emotion or detect_emotion(raw) or "neutral").strip().lower()
    if default not in EMOTIONS:
        default = "neutral"
    segments = parse_markup(raw, default, strength=cfg.emotion_strength)
    cleaned: list[Segment] = []
    for segment in segments:
        value = prepare_text(segment.text, cfg)
        if value:
            cleaned.append(Segment(value, segment.emotion, list(segment.tags), segment.strength))
    if not cleaned:
        cleaned = [Segment(prepare_text(raw, cfg) or raw.strip(), default, [], cfg.emotion_strength)]
    prepared = "\n".join(segment.text for segment in cleaned)
    return prepared, cleaned


def plan_segments(segments: list[Segment], cfg: SpeechConfig) -> list[SpeechChunk]:
    """把带情绪的段落切成句子，并给每句算好停顿、语速、音高。"""
    chunks: list[SpeechChunk] = []
    for segment in segments:
        for paragraph in re.split(r"\n+", segment.text):
            paragraph = paragraph.strip()
            if not paragraph:
                continue
            parts = split_sentences(paragraph, cfg.max_chars, cfg.min_chars)
            for index, part in enumerate(parts):
                speed, gain, pause_mult, pitch = _sentence_style(
                    part, cfg, segment.emotion, segment.strength
                )
                pause = _pause_for(part, cfg, pause_mult)
                if index == len(parts) - 1:
                    pause = max(pause, cfg.paragraph_pause * cfg.pause_scale * pause_mult)
                chunks.append(
                    SpeechChunk(
                        part,
                        pause,
                        speed,
                        gain,
                        segment.emotion,
                        list(segment.tags),
                        pitch,
                        segment.strength,
                    )
                )
    if cfg.fast_start and chunks:
        chunks = _fast_start_split(chunks[0], max(4, cfg.first_chars), cfg) + chunks[1:]
    if chunks:
        chunks[-1].pause = 0.0
    return chunks


def estimate_timings(text: str, duration: float) -> list[dict]:
    """没有词级时间戳的引擎（GPT-SoVITS/RVC）用文本长度估算，供口型同步。"""
    if duration <= 0:
        return []
    tokens = re.findall(r"[\u4e00-\u9fff]|[A-Za-z]+(?:'[A-Za-z]+)?|\d+(?:\.\d+)?", str(text or ""))
    if not tokens:
        return []
    weights = []
    for token in tokens:
        if re.match(r"[\u4e00-\u9fff]", token):
            weights.append(1.0)
        elif token.isdigit() or re.match(r"\d", token):
            weights.append(len(token) * 0.6)
        else:
            weights.append(max(1.0, len(token) * 0.45))
    total = sum(weights) or 1.0
    start_at = duration * 0.03
    usable = max(0.0, duration * 0.94)
    timings: list[dict] = []
    cursor = start_at
    for token, weight in zip(tokens, weights):
        span = usable * weight / total
        timings.append({"text": token, "start": round(cursor, 3), "end": round(cursor + span, 3)})
        cursor += span
    return timings


def plan(text: str, cfg: SpeechConfig, emotion: str | None = None) -> list[SpeechChunk]:
    """兼容旧调用：把一段已清理文本按单一情绪切成句子。"""
    value = str(emotion or detect_emotion(text) or "neutral").strip().lower()
    if value not in EMOTIONS:
        value = "neutral"
    return plan_segments([Segment(str(text or ""), value, [], cfg.emotion_strength)], cfg)


def sampling_params(
    cfg: SpeechConfig,
    profile_params: dict | None = None,
    *,
    index: int = 0,
    count: int = 1,
) -> dict:
    """把全局人声参数、音色档案覆盖项和逐句微随机合并成引擎参数。"""
    params = dict(profile_params or {})
    params.setdefault("temperature", cfg.temperature)
    params.setdefault("top_p", cfg.top_p)
    params.setdefault("top_k", cfg.top_k)
    params.setdefault("repetition_penalty", cfg.repetition_penalty)
    params.setdefault("fragment_interval", cfg.fragment_interval)
    params.setdefault("text_split_method", cfg.text_split_method)
    params.setdefault("speed", cfg.speed)
    params.setdefault("emotion_strength", cfg.emotion_strength)
    params.setdefault("oral", cfg.oral)
    if cfg.sample_steps:
        params.setdefault("sample_steps", cfg.sample_steps)

    if count > 1:
        speed = float(params.get("speed", 1.0))
        params["speed"] = max(0.5, min(2.0, speed * random.uniform(1 - cfg.speed_jitter, 1 + cfg.speed_jitter)))
        temperature = float(params.get("temperature", cfg.temperature))
        params["temperature"] = max(0.4, min(1.3, temperature + random.uniform(-0.05, 0.05)))
        params["seed"] = random.randint(0, 2**31 - 1)
    else:
        params.setdefault("seed", -1)
    return params
