"""内置音色预设：安装插件时自动下载并建档，省得用户自己找权重。

目前只有一个「初音未来」预设，走 RVC v2 权重（.pth + .index）。权重来自公开的
社区训练模型，只做本地演示用；公开传播前请自行确认授权。
"""

from __future__ import annotations

import shutil
from pathlib import Path

from . import audio, catalog, importer
from .catalog import CatalogError
from .config import AppConfig
from .models import VoiceProfile
from .store import VoiceError, VoiceStore

PRESETS: dict[str, dict] = {
    "xiaoxiao": {
        "title": "桌宠助理-晓晓（Edge TTS）",
        "name": "桌宠助理-晓晓",
        "character": "晓晓",
        "aliases": ["晓晓", "xiaoxiao", "edge-xiaoxiao", "XiaoxiaoNeural", "zh-CN-XiaoxiaoNeural"],
        "cv": "Microsoft Edge TTS · 晓晓（zh-CN-XiaoxiaoNeural）",
        "license": "Microsoft Edge TTS 服务条款",
        "kind": "edge",
        "files": [],
        "params": {
            "edge_voice": "zh-CN-XiaoxiaoNeural",
            "edge_pitch": 0,
            "persona": "xiaoxiao",
            "speed": 1.03,
            "volume": 1.0,
            "pitch_shift": 0.0,
            "fx_jitter": 0.03,
            "reverb_mix": 0.006,
            "humanize": True,
            "emotion": "auto",
            "emotion_strength": 0.65,
            "voice_changer": "crisp",
        },
        "notes": (
            "内置的 Edge 晓晓音色：无需下载权重，装上 edge-tts 即可使用。"
            "默认「自然灵动」语气：语速 +3%、音高 0Hz、停顿略收紧、0.8% 轻混响。"
        ),
    },
    "miku": {
        "title": "初音未来",
        "name": "初音未来",
        "character": "Hatsune Miku",
        "aliases": ["miku", "初音ミク", "初音"],
        "cv": "Crypton Future Media（社区 RVC v2 模型）",
        "license": "community-rvc-model",
        "kind": "rvc",
        "repo": "binant/Hatsune_Miku__RVC_v2_",
        "base": "https://hf-mirror.com/binant/Hatsune_Miku__RVC_v2_/resolve/main/",
        "source_url": "https://hf-mirror.com/binant/Hatsune_Miku__RVC_v2_",
        "files": [("model", "model.pth"), ("index", "model.index")],
        "notes": (
            "安装插件时从 hf-mirror 下载的初音未来 RVC v2 权重（.pth + .index）。"
            "换声需要底声 TTS：voiceforge 会优先用 GPT-SoVITS 的参考音色合成底声。"
        ),
    },
    "dafeiyu": {
        "title": "大肥鱼",
        "name": "大肥鱼",
        "character": "星落落大肥鱼",
        "aliases": ["dafeiyu", "daifeiyu", "小肥鱼", "星落落大肥鱼", "大肥鱼"],
        "cv": "YukiKaze1337/DaFeiYu_rvc_v2_40k（MIT）",
        "license": "MIT",
        "kind": "rvc",
        "repo": "YukiKaze1337/DaFeiYu_rvc_v2_40k",
        "source_url": "https://github.com/wocwang/cortico-world-rvc-for-coopanion",
        "files": [("model", "model.pth"), ("index", "model.index")],
        # 先走 cortico 插件的自有 ModelScope 仓库，再退 hf-mirror / 官方 HF。
        "asset_sources": {
            "model.pth": [
                "https://www.modelscope.cn/models/wocwang/rvc-for-coopanion/resolve/master/voices/xll.pth",
                "https://hf-mirror.com/YukiKaze1337/DaFeiYu_rvc_v2_40k/resolve/main/dafeiyu.pth",
                "https://huggingface.co/YukiKaze1337/DaFeiYu_rvc_v2_40k/resolve/main/dafeiyu.pth",
            ],
            "model.index": [
                "https://www.modelscope.cn/models/wocwang/rvc-for-coopanion/resolve/master/voices/xll.index",
                "https://hf-mirror.com/YukiKaze1337/DaFeiYu_rvc_v2_40k/resolve/main/added_IVF1314_Flat_nprobe_1_dafeiyu_v2.index",
                "https://huggingface.co/YukiKaze1337/DaFeiYu_rvc_v2_40k/resolve/main/added_IVF1314_Flat_nprobe_1_dafeiyu_v2.index",
            ],
        },
        "sha256": {
            "model.pth": "eaa043e9329fa7a6c9002ccff4efe7667d42ab8187eb5f9297c5f2b2628c9935",
            "model.index": "01da84f7efd48f713835e6dfc87f9ee865cd0e223f8bc40eb35b15696b0058a7",
        },
        "params": {
            "pitch": 0,
            "index_rate": 0.3,
            "protect": 0.33,
            "speed": 1.0,
            "volume": 1.0,
            "persona": "companion",
            "temperature": 0.92,
        },
        "notes": (
            "来自 wocwang/cortico-world-rvc-for-coopanion 内置的「星落落大肥鱼」"
            "RVC v2 40k 模型（MIT，YukiKaze1337/DaFeiYu_rvc_v2_40k）。"
            "权重经 ModelScope / hf-mirror 下载并校验 SHA-256；换声底声由 GPT-SoVITS 参考音色提供。"
        ),
    },
}


def preset_names() -> list[str]:
    return sorted(PRESETS)


def ensure_edge_profile(store: VoiceStore, cfg: AppConfig) -> VoiceProfile:
    """确保档案库里有内置的 Edge 晓晓音色，并返回它。

    这是「插件默认语音」：不依赖 GPT-SoVITS/RVC，装好 edge-tts 就能出声。
    已存在时保留用户手改过的参数，不覆盖。
    """
    wanted = cfg.backend.edge_voice or "zh-CN-XiaoxiaoNeural"
    for profile in store.list():
        if profile.kind == "edge" or profile.params.get("edge_voice") == wanted:
            return profile
    item = PRESETS["xiaoxiao"]
    return store.create(
        name=item["name"],
        character=item["character"],
        aliases=list(item["aliases"]),
        cv=item["cv"],
        kind="edge",
        license=item["license"],
        consent=True,
        source={"provider": "edge-tts", "voice": wanted},
        params=dict(item["params"], edge_voice=wanted),
        notes=item["notes"],
    )


def describe(key: str) -> dict:
    item = PRESETS.get(key)
    if item is None:
        raise VoiceError(f"没有这个预设：{key}（可选：{', '.join(preset_names())}）")
    return {
        "key": key,
        "title": item["title"],
        "kind": item["kind"],
        "repo": item.get("repo", ""),
        "files": [name for _field, name in item.get("files") or []],
        "source_url": item.get("source_url", ""),
        "license": item["license"],
        "params": dict(item.get("params") or {}),
    }


def download_files(key: str, cfg: AppConfig) -> dict[str, str]:
    """把预设需要的权重下载到 data/work/preset-<key>/，已下载的跳过。"""
    item = PRESETS.get(key)
    if item is None:
        raise VoiceError(f"没有这个预设：{key}（可选：{', '.join(preset_names())}）")
    workdir = cfg.work_dir / f"preset-{key}"
    workdir.mkdir(parents=True, exist_ok=True)
    paths: dict[str, str] = {}
    for field_name, filename in item["files"]:
        dest: Path = workdir / filename
        expected = (item.get("sha256") or {}).get(filename, "")
        if dest.exists() and dest.stat().st_size > 0:
            if not expected or audio.sha256_file(dest) == expected:
                paths[field_name] = str(dest)
                continue
            dest.unlink()
        sources = (item.get("asset_sources") or {}).get(filename) or [item.get("base", "") + filename]
        errors: list[str] = []
        for url in sources:
            if not url:
                continue
            try:
                catalog.download(url, dest, cfg.catalog)
                if expected and audio.sha256_file(dest) != expected:
                    errors.append(f"{url} 哈希不一致")
                    dest.unlink(missing_ok=True)
                    continue
                break
            except CatalogError as exc:
                errors.append(str(exc))
        else:
            raise CatalogError(f"下载 {filename} 失败：{'; '.join(errors[-3:])}")
        paths[field_name] = str(dest)
    return paths


def sync_rvc_weights(cfg: AppConfig, profile: VoiceProfile) -> dict:
    """把档案里的 .pth/.index 放进 RVC 的权重目录，RVC 只认这里的文件名。"""
    engine = cfg.engines.get("rvc")
    if not profile.has_model():
        return {"synced": False, "reason": "这个音色没有 .pth 权重"}
    if engine is None or not engine.dir:
        return {"synced": False, "reason": "没有配置 engines.rvc.dir"}
    source = profile.file_path("model_pth")
    if source is None or not source.exists():
        return {"synced": False, "reason": "档案里的权重文件不见了"}
    weights = Path(engine.dir) / "assets" / "weights"
    weights.mkdir(parents=True, exist_ok=True)
    target = weights / f"{profile.id}.pth"
    if not target.exists() or target.stat().st_size != source.stat().st_size:
        shutil.copyfile(source, target)
    result = {"synced": True, "path": str(target)}
    index = profile.file_path("model_index")
    if index is not None and index.exists():
        index_target = weights / f"{profile.id}.index"
        if not index_target.exists() or index_target.stat().st_size != index.stat().st_size:
            shutil.copyfile(index, index_target)
        result["index"] = str(index_target)
    return result


def import_preset(store: VoiceStore, key: str, cfg: AppConfig, *, consent: bool) -> tuple[VoiceProfile, bool]:
    """下载并建档；返回（档案, 是否新建）。已存在的同源档案直接复用。"""
    item = PRESETS[key]
    if key == "xiaoxiao":
        existed = any(
            p.kind == "edge" or p.params.get("edge_voice") == (cfg.backend.edge_voice or "zh-CN-XiaoxiaoNeural")
            for p in store.list()
        )
        return ensure_edge_profile(store, cfg), not existed
    paths = download_files(key, cfg)
    spec = importer.ImportSpec(
        name=item["name"],
        character=item["character"],
        aliases=list(item["aliases"]),
        cv=item["cv"],
        license=item["license"],
        consent=consent,
        source_url=item["source_url"],
        provider=f"preset:{key}",
        notes=item["notes"],
        params=dict(item.get("params") or {}),
        model=paths.get("model", ""),
        index=paths.get("index", ""),
        kind=item["kind"],
    )
    try:
        return importer.build(store, spec, cfg), True
    except VoiceError as exc:
        if "相同权重已存在" in str(exc):
            from . import audio

            digest = audio.sha256_file(Path(paths["model"]))
            for profile in store.list():
                if profile.sha256.get("model_pth") == digest:
                    return profile, False
        raise
