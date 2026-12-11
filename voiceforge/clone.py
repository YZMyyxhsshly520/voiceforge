"""「输入角色名 → 自动找音色 → 建档案」。

顺序：先找社区公开发布的 RVC 权重（HuggingFace 为主），找不到再按配置
决定是否退到「公开参考音频 + 零样本克隆」。这里只负责编排，校验与落盘
全部复用 importer，保证无论哪条来源进来的档案结构一致。
"""

from __future__ import annotations

from . import catalog, importer, matcher, samples
from .config import AppConfig
from .models import Candidate, VoiceProfile
from .store import VoiceError, VoiceStore


def search(query: str, cfg: AppConfig) -> list[Candidate]:
    candidates = catalog.search(query, cfg.catalog)
    for candidate in candidates:
        candidate.score = max((matcher.score(query, text) for text in candidate.texts), default=0.0)
    return candidates


def _pick_file(candidate: Candidate, cfg: AppConfig, kind: str) -> str:
    if not candidate.files:
        candidate = catalog.huggingface_files(candidate, cfg.catalog)
    for item in candidate.files:
        if item.get("kind") == kind:
            return str(item.get("url", ""))
    return ""


def clone(
    store: VoiceStore,
    query: str,
    cfg: AppConfig,
    *,
    accept_rights: bool = False,
    candidate_index: int = 0,
    allow_reference_fallback: bool = True,
) -> dict:
    """返回 {profile, candidate, tried}。找不到可用权重时给出下一步建议。"""
    query = query.strip()
    if not query:
        raise VoiceError("请输入角色名")
    if not accept_rights:
        raise VoiceError("需要先确认授权（accept_rights=true）：克隆角色音色仅限个人使用，公开传播请取得权利人许可")

    candidates = search(query, cfg)
    tried: list[str] = []
    for candidate in candidates[max(candidate_index, 0):]:
        tried.append(candidate.title)
        model_url = _pick_file(candidate, cfg, "model")
        if not model_url:
            continue
        index_url = _pick_file(candidate, cfg, "index")
        reference_url = _pick_file(candidate, cfg, "reference")
        spec = importer.ImportSpec(
            name=query,
            character=query,
            model=model_url,
            index=index_url,
            reference=reference_url,
            provider=candidate.provider,
            source_url=candidate.url,
            license="unknown",
            consent=True,
            notes=f"自动检索自 {candidate.provider}：{candidate.title}",
        )
        profile = importer.build(store, spec, cfg)
        _link_aliases(profile, candidate)
        store.save(profile)
        return {"profile": profile, "candidate": candidate, "tried": tried}

    if allow_reference_fallback:
        for candidate in samples.search_reference_audio(query, cfg):
            try:
                spec = importer.ImportSpec(
                    name=query,
                    character=query,
                    reference=candidate.url,
                    provider="web",
                    source_url=candidate.url,
                    license="unknown",
                    consent=True,
                    kind="reference",
                    notes=f"公开参考音频零样本：{candidate.title}",
                )
                profile = importer.build(store, spec, cfg)
                return {"profile": profile, "candidate": candidate, "tried": tried}
            except VoiceError:
                continue

    hint = (
        f"没有找到可直接使用的「{query}」权重。可以：① 手动导入 .pth/.index（voiceforge import）；"
        "② 给一段干净人声走零样本（--reference）；③ 在检索结果里换一个候选（--candidate N）。"
    )
    raise VoiceError(hint)


def _link_aliases(profile: VoiceProfile, candidate: Candidate) -> None:
    """把候选标题里的仓库名留作别名，方便下次用仓库名也能找到。"""
    alias = candidate.title.split("/")[-1]
    if alias and alias != profile.name and alias not in profile.aliases:
        profile.aliases.append(alias)
