"""通用宠物语音插件包：目标归一、包内容、自动匹配本机 TTS 地址与安装落盘。"""

from __future__ import annotations

import importlib.util
import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from voiceforge import petpack
from voiceforge.config import AppConfig


def load_speak(path: Path):
    spec = importlib.util.spec_from_file_location("voiceforge_petpack_speak", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


class TargetTest(unittest.TestCase):
    def test_aliases_collapse_to_installable_targets(self) -> None:
        self.assertEqual(petpack.normalize("AIRI"), "openai")
        self.assertEqual(petpack.normalize("chatwaifu"), "generic")
        self.assertEqual(petpack.normalize("vpet"), "vpet")
        self.assertEqual(petpack.normalize("trae"), "trae")
        with self.assertRaises(ValueError) as ctx:
            petpack.normalize("nope")
        self.assertIn("openai", str(ctx.exception))

    def test_speech_adapter_maps_products_to_switches(self) -> None:
        self.assertEqual(petpack.speech_adapter("airi"), "openai")
        self.assertEqual(petpack.speech_adapter("my-neuro"), "openai")
        self.assertEqual(petpack.speech_adapter("vpet"), "vpet")
        self.assertEqual(petpack.speech_adapter("coopanion"), "coopanion")

    def test_packages_list_carries_urls(self) -> None:
        items = petpack.packages("http://127.0.0.1:8799", "secret", "晓晓")
        self.assertEqual([item["target"] for item in items], list(petpack.TARGET_IDS))
        openai = items[0]
        self.assertEqual(openai["api_base"], "http://127.0.0.1:8799/v1")
        self.assertTrue(openai["download_url"].endswith("/v1/pet/package.zip?target=openai"))
        self.assertTrue(openai["install_url"].endswith("/v1/pet/package/install"))


class PackageFilesTest(unittest.TestCase):
    def test_openai_package_has_installer_and_config(self) -> None:
        files = petpack.package_files("openai", "http://127.0.0.1:8799", "secret", "晓晓")
        self.assertEqual(
            sorted(files),
            ["README.md", "config.json", "install.py", "speak.py", "voiceforge-pet.json"],
        )
        pet = json.loads(files["voiceforge-pet.json"])
        self.assertEqual(pet["api_base"], "http://127.0.0.1:8799/v1")
        self.assertEqual(pet["api_key"], "secret")
        self.assertEqual(pet["voice"], "晓晓")
        config = json.loads(files["config.json"])
        self.assertEqual(config["profile"], "openai")
        self.assertIn('TARGET = "openai"', files["install.py"])
        self.assertIn("install.py", files["README.md"])

    def test_vpet_and_coopanion_extra_fields(self) -> None:
        vpet = json.loads(petpack.package_files("vpet", "http://127.0.0.1:8799")["voiceforge-pet.json"])
        self.assertEqual(vpet["vpet_settings"]["OpenAI"]["BaseUrl"], "http://127.0.0.1:8799/v1")
        coop = json.loads(petpack.package_files("coopanion", "http://127.0.0.1:8799")["voiceforge-pet.json"])
        self.assertTrue(coop["convert_url"].endswith("/convert"))

    def test_trae_package_is_skill_bundle(self) -> None:
        files = petpack.package_files("trae", "http://127.0.0.1:8799")
        self.assertIn("SKILL.md", files)
        self.assertIn("resources/speak.py", files)

    def test_zip_has_target_installer(self) -> None:
        data = petpack.zip_bytes("generic", "http://127.0.0.1:8799")
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            names = archive.namelist()
        self.assertIn("install.py", names)
        self.assertIn("voiceforge-pet.json", names)


class InstallTest(unittest.TestCase):
    def test_install_writes_adapter_dir_and_machine_config(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            cfg = AppConfig(data_dir=str(Path(tmp) / "data"))
            cfg.server.token = "secret"
            result = petpack.install(cfg, "generic", "http://127.0.0.1:8799", "晓晓", home=home)
            root = home / ".voiceforge" / "adapters" / "generic"
            self.assertEqual(Path(result["dir"]), root)
            self.assertTrue((root / "speak.py").is_file())
            saved = json.loads((root / "config.json").read_text(encoding="utf-8"))
            self.assertEqual(saved["base_url"], "http://127.0.0.1:8799")
            self.assertEqual(saved["profile"], "generic")
            machine = json.loads(Path(result["machine_config"]).read_text(encoding="utf-8"))
            self.assertEqual(machine["api_key"], "secret")

    def test_installed_speak_install_enables_own_adapter(self) -> None:
        """下载插件的那台电脑跑 install 时，用本机地址并打开自己的播放开关。"""
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            cfg = AppConfig(data_dir=str(Path(tmp) / "data"))
            result = petpack.install(cfg, "generic", "http://127.0.0.1:8799", "", home=home)
            module = load_speak(Path(result["speak"]))
            calls = []

            def fake_request(url, *, method="GET", payload=None, timeout=60.0, key=""):
                calls.append({"url": url, "method": method, "payload": payload})
                if url.endswith("/health"):
                    return 200, "application/json", b'{"ok": true}'
                if url.endswith("/v1/voices"):
                    return 200, "application/json", b'{"data": [{"id": "xiaoxiao"}]}'
                return 200, "application/json", b"{}"

            with mock.patch.object(module, "_request", side_effect=fake_request):
                installed = module.install(preview=False)

            self.assertTrue(installed["ok"])
            toggles = [call for call in calls if call["url"].endswith("/v1/pet/speech")]
            self.assertEqual(toggles[0]["payload"]["adapter"], "generic")
            saved = json.loads(
                (home / ".voiceforge" / "adapters" / "generic" / "config.json").read_text(encoding="utf-8")
            )
            self.assertEqual(saved["base_url"], "http://127.0.0.1:8799")
            self.assertEqual(saved["voice"], "xiaoxiao")


if __name__ == "__main__":
    unittest.main()
