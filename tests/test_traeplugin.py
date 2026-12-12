"""Trae 宠物语音技能：技能包内容、安装落盘与 speak.py 直连 TTS。"""

from __future__ import annotations

import importlib.util
import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from voiceforge import traeplugin
from voiceforge.config import AppConfig


class SkillBundleTest(unittest.TestCase):
    def test_files_include_skill_script_and_config(self) -> None:
        files = traeplugin.files("http://127.0.0.1:8799", "secret", "晓晓")
        self.assertEqual(
            sorted(files),
            ["README.md", "SKILL.md", "resources/config.json", "resources/speak.py"],
        )
        self.assertIn("voiceforge-pet", files["SKILL.md"])
        self.assertIn("speak.py", files["SKILL.md"])
        config = json.loads(files["resources/config.json"])
        self.assertEqual(config["base_url"], "http://127.0.0.1:8799")
        self.assertEqual(config["api_key"], "secret")
        self.assertEqual(config["voice"], "晓晓")

    def test_zip_has_skill_at_root(self) -> None:
        data = traeplugin.zip_bytes("http://127.0.0.1:8799", "voiceforge", "")
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            names = archive.namelist()
        self.assertIn("SKILL.md", names)
        self.assertIn("resources/speak.py", names)
        self.assertIn("resources/config.json", names)

    def test_install_writes_skill_and_stable_entry(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            cfg = AppConfig(data_dir=str(Path(tmp) / "data"))
            cfg.server.token = "secret"
            result = traeplugin.install(cfg, "http://127.0.0.1:8799", "晓晓", home=home)
            target = home / ".trae-cn" / "skills" / "voiceforge-pet"
            self.assertEqual(Path(result["path"]), target)
            self.assertTrue((target / "SKILL.md").is_file())
            self.assertTrue((target / "resources" / "speak.py").is_file())
            stable = home / ".voiceforge"
            self.assertTrue((stable / "speak.py").is_file())
            saved = json.loads((stable / "config.json").read_text(encoding="utf-8"))
            self.assertEqual(saved["base_url"], "http://127.0.0.1:8799")
            self.assertEqual(saved["api_key"], "secret")
            self.assertEqual(saved["voice"], "晓晓")


class SpeakScriptTest(unittest.TestCase):
    def _load(self, path: Path):
        spec = importlib.util.spec_from_file_location("voiceforge_speak_test", path)
        module = importlib.util.module_from_spec(spec)
        assert spec.loader is not None
        spec.loader.exec_module(module)
        return module

    def test_speak_posts_to_tts_and_plays_locally(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            cfg = AppConfig(data_dir=str(Path(tmp) / "data"))
            result = traeplugin.install(cfg, "http://127.0.0.1:8799", "晓晓", home=home)
            module = self._load(Path(result["speak"]))
            calls = []

            def fake_request(url, *, method="GET", payload=None, timeout=60.0, key=""):
                calls.append({"url": url, "method": method, "payload": payload, "key": key})
                return 200, "audio/wav", b"RIFF" + b"\0" * 64

            with mock.patch.object(module, "_request", side_effect=fake_request), mock.patch.object(
                module, "play_audio", return_value=(True, "reply.wav")
            ):
                spoken = module.speak("[joy]主人回来啦")

            self.assertTrue(spoken["ok"])
            self.assertTrue(spoken["played"])
            self.assertEqual(calls[0]["url"], "http://127.0.0.1:8799/v1/audio/speech")
            self.assertEqual(calls[0]["payload"]["input"], "[joy]主人回来啦")
            self.assertEqual(calls[0]["payload"]["voice"], "晓晓")

    def test_discover_uses_reachable_config_address(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            cfg = AppConfig(data_dir=str(Path(tmp) / "data"))
            result = traeplugin.install(cfg, "http://127.0.0.1:8799", "", home=home)
            module = self._load(Path(result["speak"]))
            with mock.patch.object(module, "health", side_effect=lambda base, timeout=1.5: {"ok": True} if base.endswith(":8799") else None):
                self.assertEqual(module.discover(module.load_config()), "http://127.0.0.1:8799")


if __name__ == "__main__":
    unittest.main()
