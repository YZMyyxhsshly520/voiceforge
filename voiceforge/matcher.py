"""名称匹配：把「用户输入的角色名」和候选标题对上号。

规则参考了 RVC 插件里 match.ts 的思路——不维护任何名单，只靠
「规范化 + 分词 + 包含关系 + 编辑距离」打分，所以新角色名、日文名、
中英混写都能用。
"""

from __future__ import annotations

import re
import unicodedata
from difflib import SequenceMatcher
from typing import Callable, Iterable, TypeVar

TOKEN_SPLIT = re.compile(r"[^\w]+", re.UNICODE)


def normalize(text: str) -> str:
    """只保留字母与数字，统一小写、全角转半角。"""
    raw = unicodedata.normalize("NFKC", str(text or "")).lower()
    return "".join(ch for ch in raw if ch.isalnum())


def tokens(text: str) -> list[str]:
    raw = unicodedata.normalize("NFKC", str(text or "")).lower()
    return [t for t in TOKEN_SPLIT.split(raw) if t]


def score(query: str, text: str) -> float:
    """0..1，越大越像。"""
    q, t = normalize(query), normalize(text)
    if not q or not t:
        return 0.0
    if q == t:
        return 1.0
    best = 0.0
    if t.startswith(q) or q.startswith(t):
        best = 0.9
    elif q in t or t in q:
        best = 0.85
    q_tokens = tokens(query)
    if q_tokens and all(tok in t for tok in q_tokens):
        best = max(best, 0.8)
    elif q_tokens:
        hits = sum(1 for tok in q_tokens if tok in t)
        best = max(best, 0.6 * hits / len(q_tokens))
    best = max(best, 0.5 * SequenceMatcher(None, q, t).ratio())
    return round(best, 4)


T = TypeVar("T")


def rank(query: str, items: Iterable[T], texts: Callable[[T], list[str]]) -> list[T]:
    """按候选自带的多个文本（标题/描述/别名）取最高分排序。"""
    scored: list[tuple[float, T]] = []
    for item in items:
        item_score = max((score(query, t) for t in texts(item)), default=0.0)
        scored.append((item_score, item))
    scored.sort(key=lambda pair: pair[0], reverse=True)
    return [item for _, item in scored]


def best_score(query: str, items: Iterable[T], texts: Callable[[T], list[str]]) -> float:
    return max((max((score(query, t) for t in texts(item)), default=0.0) for item in items), default=0.0)
