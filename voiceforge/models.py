"""数据模型：音色档案、搜索结果候选。"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


# 音色档案里那些可调参数的默认值；沿用 RVC 插件的语义
DEFAULT_PARAMS: dict[str, Any] = {
    "pitch": 0,          # 变调半音，男声→女声一般 +12
    "index_rate": 0.75,  # 检索索引占比
    "protect": 0.33,     # 保护清辅音
    "speed": 1.0,        # 语速
}

# 档案目录里允许出现的文件键
FILE_KEYS = ("model_pth", "model_index", "ref_audio")


@dataclass
class VoiceProfile:
    """一个可用的音色。目录结构：<voices>/<id>/{meta.json, voice.pth, voice.index, ref.wav}"""

    id: str
    name: str
    character: str = ""
    aliases: list[str] = field(default_factory=list)
    cv: str = ""
    # rvc = 有 .pth 权重；sovits/reference = 用参考音频做零样本；mock = 只验证链路
    kind: str = "mock"
    license: str = "unknown"
    consent: bool = False
    source: dict[str, Any] = field(default_factory=dict)
    files: dict[str, str] = field(default_factory=dict)
    params: dict[str, Any] = field(default_factory=dict)
    sha256: dict[str, str] = field(default_factory=dict)
    notes: str = ""
    created_at: str = ""
    updated_at: str = ""
    # 运行期字段，不写进 meta.json
    dir: str = ""

    def __post_init__(self) -> None:
        merged = dict(DEFAULT_PARAMS)
        merged.update(self.params or {})
        self.params = merged

    @property
    def texts(self) -> list[str]:
        """参与名称匹配的所有文本。"""
        return [t for t in [self.name, self.character, self.cv, *self.aliases] if t]

    def file_path(self, key: str) -> Path | None:
        name = self.files.get(key)
        if not name or not self.dir:
            return None
        return Path(self.dir) / name

    def has_model(self) -> bool:
        return bool(self.files.get("model_pth"))

    def has_reference(self) -> bool:
        return bool(self.files.get("ref_audio"))

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "character": self.character,
            "aliases": list(self.aliases),
            "cv": self.cv,
            "kind": self.kind,
            "license": self.license,
            "consent": self.consent,
            "source": dict(self.source),
            "files": dict(self.files),
            "params": dict(self.params),
            "sha256": dict(self.sha256),
            "notes": self.notes,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any], directory: str = "") -> "VoiceProfile":
        return cls(
            id=str(raw.get("id", "")),
            name=str(raw.get("name", "")),
            character=str(raw.get("character", "")),
            aliases=list(raw.get("aliases") or []),
            cv=str(raw.get("cv", "")),
            kind=str(raw.get("kind", "mock")),
            license=str(raw.get("license", "unknown")),
            consent=bool(raw.get("consent", False)),
            source=dict(raw.get("source") or {}),
            files=dict(raw.get("files") or {}),
            params=dict(raw.get("params") or {}),
            sha256=dict(raw.get("sha256") or {}),
            notes=str(raw.get("notes", "")),
            created_at=str(raw.get("created_at", "")),
            updated_at=str(raw.get("updated_at", "")),
            dir=directory,
        )


@dataclass
class Candidate:
    """检索到的候选音源，还没落盘。"""

    provider: str          # huggingface / github / web / manual
    title: str
    url: str
    detail: str = ""
    files: list[dict[str, str]] = field(default_factory=list)  # [{name, url, kind}]
    score: float = 0.0

    @property
    def texts(self) -> list[str]:
        return [t for t in [self.title, self.detail] if t]

    def to_dict(self) -> dict[str, Any]:
        return {
            "provider": self.provider,
            "title": self.title,
            "url": self.url,
            "detail": self.detail,
            "files": list(self.files),
            "score": round(self.score, 4),
        }
