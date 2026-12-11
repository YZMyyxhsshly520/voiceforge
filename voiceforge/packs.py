"""社区音色包目录：只登记来源和用法，不自动下载。

GitHub 上真正的「音色包」大多是两类：
- 训练/推理工具仓库，权重散落在 Releases、HuggingFace 或网盘里；
- 社区整理的模型合集（例如 so-vits / RVC 模型索引）。

这里给桌宠用户一个可发现的入口：`GET /v1/voice-packs` 或
`voiceforge packs [关键词]`，带关键词时会顺带检索 HuggingFace 和 GitHub。
下载、校验、建档仍然走 `voiceforge import` / `clone`，避免把未授权权重
直接拉进档案库。
"""

from __future__ import annotations

from . import catalog
from .config import AppConfig

SOURCES: list[dict] = [
    {
        "id": "rvc-community",
        "name": "RVC 社区：训练与推理工具",
        "provider": "github",
        "url": "https://github.com/RVC-Project/Retrieval-based-Voice-Conversion-WebUI",
        "tags": ["rvc", "voice", "weights"],
        "note": "RVC 官方 WebUI；社区权重通常放在 Releases、HuggingFace 或整合包里，下载 .pth/.index 后用 voiceforge import 建档。",
    },
    {
        "id": "gpt-sovits",
        "name": "GPT-SoVITS：1 分钟声音克隆",
        "provider": "github",
        "url": "https://github.com/RVC-Boss/GPT-SoVITS",
        "tags": ["gpt-sovits", "tts", "clone"],
        "note": "少样本 TTS；有参考音频就能零样本，训练后的权重可放进 voiceforge 的 RVC/GPT-SoVITS 链路。",
    },
    {
        "id": "so-vits-models",
        "name": "so-vits-svc 模型合集",
        "provider": "github",
        "url": "https://github.com/sekift/so-vits-models",
        "tags": ["so-vits", "models", "collection"],
        "note": "社区整理的 so-vits-svc / TTS 模型索引，适合按角色名继续检索。",
    },
    {
        "id": "cortico-dafeiyu",
        "name": "Cortico World：大肥鱼 RVC 音色",
        "provider": "github",
        "url": "https://github.com/wocwang/cortico-world-rvc-for-coopanion",
        "tags": ["rvc", "dafeiyu", "大肥鱼", "companion", "voice"],
        "note": "内置「星落落大肥鱼」RVC v2 40k 模型（MIT）；voiceforge 已内置 dafeiyu 预设，可用 voiceforge install --preset dafeiyu 一键建档。",
    },
    {
        "id": "multi-model-rvc",
        "name": "Multi-Model RVC Inference",
        "provider": "github",
        "url": "https://github.com/ArkanDash/Multi-Model-RVC-Inference",
        "tags": ["rvc", "inference", "huggingface"],
        "note": "支持从 HuggingFace 拉多个 RVC 模型；可以用它的模型列表反查角色音色包。",
    },
    {
        "id": "hf-rvc",
        "name": "HuggingFace：RVC 音色包检索",
        "provider": "huggingface",
        "url": "https://huggingface.co/models?search=rvc",
        "tags": ["rvc", "huggingface"],
        "note": "按角色名或 rvc 搜索；voiceforge clone 会自动优先走 HuggingFace。",
    },
    {
        "id": "hf-gpt-sovits",
        "name": "HuggingFace：GPT-SoVITS 模型检索",
        "provider": "huggingface",
        "url": "https://huggingface.co/models?search=gpt-sovits",
        "tags": ["gpt-sovits", "huggingface"],
        "note": "适合找带参考音频的零样本音色，或训练好的 SoVITS 权重。",
    },
]


def list_packs(query: str = "") -> list[dict]:
    keyword = (query or "").strip().lower()
    if not keyword:
        return [dict(item) for item in SOURCES]
    result = []
    for item in SOURCES:
        haystack = " ".join([item["name"], item["note"], *item["tags"]]).lower()
        if keyword in haystack:
            result.append(dict(item))
    return result


def search_packs(query: str, cfg: AppConfig) -> list[dict]:
    """先返回内置来源，再按关键词追加 GitHub/HuggingFace 的实时结果。"""
    items = list_packs(query)
    if not (query or "").strip():
        return items
    seen = {item["url"] for item in items}
    for candidate in catalog.search(query, cfg.catalog)[:8]:
        if candidate.url in seen:
            continue
        seen.add(candidate.url)
        items.append(
            {
                "id": candidate.title,
                "name": candidate.title,
                "provider": candidate.provider,
                "url": candidate.url,
                "tags": ["live"],
                "note": candidate.detail,
            }
        )
    return items
