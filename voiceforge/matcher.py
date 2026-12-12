"""名称匹配：给音色检索、上传文件自动匹配 RVC 权重共用。"""

from __future__ import annotations

import re
import unicodedata
from difflib import SequenceMatcher
from pathlib import Path

from .models import VoiceProfile


def normalize(text: str) -> str:
    """统一大小写并去掉标点、空格和下划线，保留中英文/日文假名。"""
    value = unicodedata.normalize("NFKC", str(text or "")).lower()
    return re.sub(r"[\W_]+", "", value)


def _forms(query: str) -> list[str]:
    raw = str(query or "").strip()
    forms = {normalize(raw)}
    if "." in raw:
        forms.add(normalize(Path(raw).stem))
    return [item for item in forms if item]


def score(query: str, text: str) -> float:
    """0–1 的相似度；完全一致为 1，包含关系约 0.85 以上。"""
    left = normalize(query)
    right = normalize(text)
    if not left or not right:
        return 0.0
    if left == right:
        return 1.0
    if left in right:
        return min(1.0, 0.85 + 0.15 * min(1.0, len(right) / 20.0))
    if right in left:
        return min(1.0, 0.8 + 0.2 * len(right) / max(1, len(left)))
    return round(min(0.49, SequenceMatcher(None, left, right).ratio() * 0.6), 3)


def _best(query: str, texts: list[str]) -> float:
    forms = _forms(query)
    best = 0.0
    for form in forms:
        for text in texts:
            if normalize(text):
                best = max(best, score(form, text))
    return round(best, 3)


def rank(query: str, items: list, texts_fn) -> list:
    """按相似度排序，保留全部条目（检索源自身会再做过滤）。"""
    return sorted(items, key=lambda item: _best(query, list(texts_fn(item))), reverse=True)


def rank_profiles(profiles: list[VoiceProfile], query: str, limit: int = 5) -> list[dict]:
    """给上传文件自动匹配已有音色；只返回达到最低分的候选。"""
    scored = []
    for profile in profiles:
        value = _best(query, [profile.id, *profile.texts])
        if value < 0.3:
            continue
        if profile.has_model():
            value = min(1.0, value + 0.04)
        scored.append(
            {
                "id": profile.id,
                "name": profile.name,
                "kind": profile.kind,
                "score": round(value, 3),
                "has_rvc": profile.has_model(),
                "has_reference": profile.has_reference(),
                "ready": profile.has_model() or profile.has_reference(),
            }
        )
    scored.sort(key=lambda item: (-item["score"], not item["has_rvc"], item["name"]))
    return scored[:limit]
