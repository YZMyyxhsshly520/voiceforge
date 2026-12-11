"""音色档案库：目录即数据库，一个音色一个文件夹。"""

from __future__ import annotations

import json
import re
import shutil
import unicodedata
from pathlib import Path

from .matcher import normalize
from .models import VoiceProfile, now_iso

META_NAME = "meta.json"


class VoiceError(Exception):
    """带用户可读中文信息的业务错误。"""


def make_id(name: str) -> str:
    """把角色名变成目录名：保留中英文数字，其余字符折成连字符。"""
    raw = unicodedata.normalize("NFKC", str(name or "")).strip().lower()
    slug = "".join(ch if ch.isalnum() else "-" for ch in raw)
    slug = re.sub(r"-+", "-", slug).strip("-")
    return (slug or "voice")[:64]


class VoiceStore:
    def __init__(self, root: str | Path) -> None:
        self.root = Path(root).expanduser().resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    # ---------- 查询 ----------

    def list(self) -> list[VoiceProfile]:
        profiles: list[VoiceProfile] = []
        for child in sorted(self.root.iterdir()):
            if not child.is_dir():
                continue
            meta = child / META_NAME
            if not meta.exists():
                continue
            try:
                raw = json.loads(meta.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                continue
            profiles.append(VoiceProfile.from_dict(raw, directory=str(child)))
        profiles.sort(key=lambda p: p.updated_at or p.created_at, reverse=True)
        return profiles

    def get(self, ref: str) -> VoiceProfile:
        """支持按 id、名称、别名、角色名取。"""
        ref = str(ref or "").strip()
        if not ref:
            raise VoiceError("缺少音色引用")
        exact = self.root / ref
        if exact.is_dir() and (exact / META_NAME).exists():
            raw = json.loads((exact / META_NAME).read_text(encoding="utf-8"))
            return VoiceProfile.from_dict(raw, directory=str(exact))
        target = normalize(ref)
        for profile in self.list():
            if target and target in {normalize(t) for t in profile.texts}:
                return profile
        raise VoiceError(f"找不到音色：{ref}")

    def find(self, ref: str) -> VoiceProfile | None:
        try:
            return self.get(ref)
        except VoiceError:
            return None

    # ---------- 写入 ----------

    def create(self, name: str, **fields) -> VoiceProfile:
        base = make_id(name)
        voice_id, index = base, 2
        while (self.root / voice_id).exists():
            voice_id, index = f"{base}-{index}", index + 1
        directory = self.root / voice_id
        directory.mkdir(parents=True)
        stamp = now_iso()
        profile = VoiceProfile(id=voice_id, name=name, created_at=stamp, updated_at=stamp, dir=str(directory), **fields)
        self.save(profile)
        return profile

    def save(self, profile: VoiceProfile) -> VoiceProfile:
        if not profile.dir:
            raise VoiceError("音色档案缺少目录")
        directory = Path(profile.dir)
        directory.mkdir(parents=True, exist_ok=True)
        profile.updated_at = now_iso()
        tmp = directory / (META_NAME + ".tmp")
        tmp.write_text(
            json.dumps(profile.to_dict(), ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        tmp.replace(directory / META_NAME)
        return profile

    def delete(self, ref: str) -> str:
        profile = self.get(ref)
        shutil.rmtree(profile.dir, ignore_errors=True)
        return profile.id

    # ---------- 目录内文件 ----------

    def put_file(self, profile: VoiceProfile, key: str, source: Path, target_name: str) -> Path:
        target = Path(profile.dir) / target_name
        shutil.copyfile(source, target)
        profile.files[key] = target_name
        return target
