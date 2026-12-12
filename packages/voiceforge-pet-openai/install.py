#!/usr/bin/env python3
"""一键接入：把语音插件装到本机并用这台电脑的 TTS 地址自动配置。

    python install.py

做的事：复制到 ~/.voiceforge/adapters/openai/ → 探测本机 VoiceForge（没跑就后台拉起）
→ 写回 config.json → 打开 openai 的默认播放 → 试播一句。
"""

from __future__ import annotations

import importlib.util
import json
import shutil
from pathlib import Path

TARGET = "openai"
HERE = Path(__file__).resolve().parent
STABLE = Path.home() / ".voiceforge" / "adapters" / TARGET


def main() -> int:
    STABLE.mkdir(parents=True, exist_ok=True)
    for name in ("speak.py", "config.json", "voiceforge-pet.json", "README.md"):
        source = HERE / name
        if source.is_file():
            shutil.copyfile(source, STABLE / name)
    spec = importlib.util.spec_from_file_location("voiceforge_pet_speak", STABLE / "speak.py")
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    result = module.install(preview=True)
    result["installed_to"] = str(STABLE)
    result["target"] = TARGET
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
