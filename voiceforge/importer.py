"""建音色档案——本项目最核心的一块。

统一入口是 `build()`：不管你给的是本地路径、http(s) 链接、还是别人导出的
zip 音色包，都会走同一套校验 → 落盘 → 记来源（sha256 + 出处 + 许可 + 授权）
的流程，产出一个后续所有桌宠都能复用的音色档案。

校验强度对齐现有 RVC 插件：`.pth` 必须是 torch 存档（zip 的 PK 头或老式
pickle 的 0x80 头）且 ≥1 MB；`.index` 必须是 faiss 索引（Iw/Ix 头）且 ≥64 KB。
"""

from __future__ import annotations

import json
import shutil
import tempfile
import unicodedata
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

from . import audio, catalog
from .config import AppConfig
from .models import VoiceProfile
from .store import VoiceError, VoiceStore

PTH_MIN_BYTES = 1 << 20
INDEX_MIN_BYTES = 64 << 10
BUNDLE_META = "meta.json"

# 允许通过 HTTP/CLI 进来的字段
SPEC_FIELDS = (
    "name", "character", "aliases", "cv", "license", "consent", "source_url",
    "provider", "notes", "params", "model", "index", "reference", "ref_text",
    "ref_lang", "kind",
)


@dataclass
class ImportSpec:
    name: str
    character: str = ""
    aliases: list[str] = field(default_factory=list)
    cv: str = ""
    license: str = "unknown"
    consent: bool = False
    source_url: str = ""
    provider: str = "manual"
    notes: str = ""
    params: dict = field(default_factory=dict)
    model: str = ""
    index: str = ""
    reference: str = ""
    ref_text: str = ""
    ref_lang: str = "zh"
    kind: str = ""
    # 内部标志：复用已有档案的权重时允许同源 .pth 重复建档，不开放给 HTTP 字段
    allow_duplicate: bool = False

    @classmethod
    def from_dict(cls, raw: dict) -> "ImportSpec":
        aliases = raw.get("aliases") or []
        if isinstance(aliases, str):
            aliases = [a for a in (p.strip() for p in aliases.replace("，", ",").split(",")) if a]
        return cls(
            name=str(raw.get("name", "")).strip(),
            character=str(raw.get("character", "")).strip(),
            aliases=[str(a) for a in aliases],
            cv=str(raw.get("cv", "")).strip(),
            license=str(raw.get("license", "unknown")).strip() or "unknown",
            consent=bool(raw.get("consent", False)),
            source_url=str(raw.get("source_url", "")).strip(),
            provider=str(raw.get("provider", "manual")).strip() or "manual",
            notes=str(raw.get("notes", "")),
            params=dict(raw.get("params") or {}),
            model=str(raw.get("model", "")).strip(),
            index=str(raw.get("index", "")).strip(),
            reference=str(raw.get("reference", "")).strip(),
            ref_text=str(raw.get("ref_text", "")),
            ref_lang=str(raw.get("ref_lang", "zh") or "zh"),
            kind=str(raw.get("kind", "")).strip(),
        )


# ---------- 校验 ----------

def _head(path: Path, size: int = 4) -> bytes:
    with open(path, "rb") as handle:
        return handle.read(size)


def check_model_file(path: Path) -> None:
    size = path.stat().st_size
    if size < PTH_MIN_BYTES:
        raise VoiceError(f"{path.name} 只有 {size} 字节，不像训练好的权重（至少 1 MB）")
    head = _head(path, 2)
    if not (head == b"PK" or head[:1] == b"\x80"):
        raise VoiceError(f"{path.name} 文件头不是 torch 存档（应为 zip 或 pickle）")


def check_index_file(path: Path) -> None:
    size = path.stat().st_size
    if size < INDEX_MIN_BYTES:
        raise VoiceError(f"{path.name} 只有 {size} 字节，不像 faiss 索引（至少 64 KB）")
    head = _head(path, 2)
    if not (head[:1] == b"I" and head[1:2] in (b"w", b"x")):
        raise VoiceError(f"{path.name} 文件头不是 faiss 索引")


def check_reference_file(path: Path) -> dict:
    if not audio.is_audio_name(path.name):
        raise VoiceError(f"参考音频格式不支持：{path.name}")
    info = audio.probe_audio(path)
    duration = info.get("duration")
    if duration is not None and duration < 0.5:
        raise VoiceError(f"参考音频只有 {duration} 秒，太短了（建议 3–10 秒干净人声）")
    return info


def _localize(src: str, workdir: Path, cfg: AppConfig) -> Path:
    """把「本地路径 / http(s) 链接」统一成本地文件。"""
    if not src:
        raise VoiceError("缺少文件来源")
    if src.startswith(("http://", "https://")):
        name = src.split("?", 1)[0].rstrip("/").split("/")[-1] or "download.bin"
        return catalog.download(src, workdir / name, cfg.catalog)
    path = Path(src).expanduser()
    if not path.exists():
        raise VoiceError(f"文件不存在：{src}")
    if not path.is_file():
        raise VoiceError(f"不是文件：{src}")
    return path


def _safe_filename(name: str, fallback: str) -> str:
    base = Path(name.replace("\\", "/")).name.strip()
    base = unicodedata.normalize("NFKC", base)
    if not base or base.startswith("."):
        return fallback
    return base[:96]


# ---------- 建档 ----------

def build(store: VoiceStore, spec: ImportSpec, cfg: AppConfig) -> VoiceProfile:
    if not spec.name.strip():
        raise VoiceError("音色名不能为空")

    workdir = cfg.work_dir
    workdir.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(dir=workdir, prefix="import-") as tmp:
        tmpdir = Path(tmp)
        model = _localize(spec.model, tmpdir, cfg) if spec.model else None
        index = _localize(spec.index, tmpdir, cfg) if spec.index else None
        reference = _localize(spec.reference, tmpdir, cfg) if spec.reference else None

        if model:
            check_model_file(model)
        if index:
            check_index_file(index)
            if not model:
                raise VoiceError("只给了 .index 没有 .pth：索引无法单独使用")
        ref_info = check_reference_file(reference) if reference else {}

        kind = spec.kind or ("rvc" if model else "reference" if reference else "mock")
        if kind == "rvc" and not model:
            raise VoiceError("kind=rvc 但没有提供 .pth 模型")
        if kind == "reference" and not reference:
            raise VoiceError("kind=reference 但没有提供参考音频")
        if kind != "mock" and not spec.consent:
            raise VoiceError(
                "需要先确认你拥有该声音的使用权（consent=true）："
                "克隆他人声音用于公开传播可能侵犯声音权益"
            )

        # 同一个权重不重复建档，避免档案库里出现一堆同源音色
        if model and not spec.allow_duplicate:
            digest = audio.sha256_file(model)
            for existing in store.list():
                if existing.sha256.get("model_pth") == digest:
                    raise VoiceError(f"相同权重已存在：{existing.id}（{existing.name}）")

        profile = store.create(
            spec.name,
            character=spec.character,
            aliases=spec.aliases,
            cv=spec.cv,
            kind=kind,
            license=spec.license,
            consent=spec.consent,
            source={
                "provider": spec.provider,
                "url": spec.source_url,
                "ref_info": ref_info,
            },
            params=dict(spec.params),
            notes=spec.notes,
        )

        if model:
            store.put_file(profile, "model_pth", model, "voice" + model.suffix.lower())
            profile.sha256["model_pth"] = audio.sha256_file(model)
        if index:
            store.put_file(profile, "model_index", index, "voice.index")
            profile.sha256["model_index"] = audio.sha256_file(index)
        if reference:
            store.put_file(profile, "ref_audio", reference, "ref" + reference.suffix.lower())
            profile.sha256["ref_audio"] = audio.sha256_file(reference)
            profile.files["ref_text"] = spec.ref_text
            profile.files["ref_lang"] = spec.ref_lang

        return store.save(profile)


def update(store: VoiceStore, ref: str, patch: dict) -> VoiceProfile:
    """改描述信息与参数；不动权重文件。"""
    profile = store.get(ref)
    for key in ("character", "aliases", "cv", "license", "notes"):
        if key in patch:
            setattr(profile, key, patch[key])
    if "consent" in patch:
        profile.consent = bool(patch["consent"])
    if isinstance(patch.get("params"), dict):
        profile.params.update(patch["params"])
        profile.__post_init__()  # 补默认值
    return store.save(profile)


# ---------- 打包 / 解包 ----------

def export_bundle(store: VoiceStore, ref: str, dest: str | Path) -> Path:
    profile = store.get(ref)
    target = Path(dest)
    if target.is_dir():
        target = target / f"{profile.id}.zip"
    target.parent.mkdir(parents=True, exist_ok=True)
    meta = profile.to_dict()
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as bundle:
        bundle.writestr(BUNDLE_META, json.dumps(meta, ensure_ascii=False, indent=2))
        for name in profile.files.values():
            path = Path(profile.dir) / name
            if path.is_file():
                bundle.write(path, f"files/{name}")
    return target


def import_bundle(store: VoiceStore, bundle_path: str | Path, cfg: AppConfig) -> VoiceProfile:
    source = Path(bundle_path)
    if not source.is_file():
        raise VoiceError(f"找不到音色包：{source}")
    with tempfile.TemporaryDirectory(dir=cfg.work_dir if Path(cfg.work_dir).exists() else None, prefix="bundle-") as tmp:
        tmpdir = Path(tmp)
        with zipfile.ZipFile(source) as bundle:
            for member in bundle.namelist():
                if member.startswith(("/", "\\")) or ".." in Path(member).parts:
                    raise VoiceError(f"音色包里有非法路径：{member}")
            bundle.extractall(tmpdir)
        meta_path = tmpdir / BUNDLE_META
        if not meta_path.exists():
            raise VoiceError("音色包里缺少 meta.json")
        meta = json.loads(meta_path.read_text(encoding="utf-8"))

        files_dir = tmpdir / "files"
        spec = ImportSpec.from_dict(
            {
                **{k: meta.get(k, "") for k in ("name", "character", "aliases", "cv", "license", "notes")},
                "consent": bool(meta.get("consent", False)),
                "source_url": (meta.get("source") or {}).get("url", ""),
                "provider": (meta.get("source") or {}).get("provider", "bundle"),
                "params": meta.get("params") or {},
                "ref_text": (meta.get("files") or {}).get("ref_text", ""),
                "ref_lang": (meta.get("files") or {}).get("ref_lang", "zh"),
                "model": str(files_dir / meta["files"]["model_pth"]) if (meta.get("files") or {}).get("model_pth") else "",
                "index": str(files_dir / meta["files"]["model_index"]) if (meta.get("files") or {}).get("model_index") else "",
                "reference": str(files_dir / meta["files"]["ref_audio"]) if (meta.get("files") or {}).get("ref_audio") else "",
            }
        )
        # 名字可能重复，加个后缀避免和原档案撞名
        if store.find(spec.name):
            spec.name = f"{spec.name}-副本"
        return build(store, spec, cfg)


def import_folder(store: VoiceStore, folder: str | Path, cfg: AppConfig, name: str = "") -> VoiceProfile:
    """从目录里自动认领文件：最大的 .pth 当权重，同名 .index 配对，最短的音频当参考。"""
    root = Path(folder)
    if not root.is_dir():
        raise VoiceError(f"不是目录：{folder}")
    models = sorted(root.rglob("*.pth"), key=lambda p: p.stat().st_size, reverse=True)
    if not models:
        raise VoiceError("目录里没有 .pth 权重文件")
    model = models[0]
    index = model.with_suffix(".index")
    audios = sorted(
        (p for p in root.rglob("*") if p.is_file() and audio.is_audio_name(p.name)),
        key=lambda p: p.stat().st_size,
    )
    spec = ImportSpec(
        name=name or model.stem,
        model=str(model),
        index=str(index) if index.exists() else "",
        reference=str(audios[0]) if audios else "",
        provider="manual",
        consent=True,
        notes="由 import_folder 自动识别",
    )
    return build(store, spec, cfg)


def describe_recipe() -> str:
    """给 CLI/接口用的一句话说明，避免用户猜要传什么。"""
    return (
        "音色档案 = 一个目录：meta.json + voice.pth（可选 voice.index）+ ref.wav。"
        "三种最小组合：① 只要声音像某角色 → 传 .pth(+.index)；"
        "② 只有一段干净人声 → 传参考音频走零样本；"
        "③ 别人给的音色包 → 直接导入 zip。"
    )
