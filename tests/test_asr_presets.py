"""ASR 引导与预设音色测试：不起真实模型，只验证配置流转与失败提示。"""

from __future__ import annotations

import json
import socket
import tempfile
import unittest
from pathlib import Path

from voiceforge import asr, presets
from voiceforge.config import AppConfig, AsrConfig
from voiceforge.store import VoiceStore


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class AsrAutoStartTest(unittest.TestCase):
    def test_enabled_asr_starts_with_service(self) -> None:
        cfg = AppConfig(asr=AsrConfig(enabled=True))
        self.assertTrue(cfg.engines["asr"].enabled)
        self.assertTrue(cfg.engines["asr"].autostart)

    def test_auto_start_can_be_disabled(self) -> None:
        cfg = AppConfig(asr=AsrConfig(enabled=True, auto_start=False))
        self.assertTrue(cfg.engines["asr"].enabled)
        self.assertFalse(cfg.engines["asr"].autostart)


class PresetTest(unittest.TestCase):
    def test_miku_preset_shape(self) -> None:
        info = presets.describe("miku")
        self.assertEqual(info["title"], "初音未来")
        self.assertEqual(info["kind"], "rvc")
        self.assertIn("model.pth", info["files"])
        self.assertIn("model.index", info["files"])
        self.assertTrue(info["source_url"].startswith("https://"))

    def test_dafeiyu_preset_shape(self) -> None:
        info = presets.describe("dafeiyu")
        self.assertEqual(info["title"], "大肥鱼")
        self.assertEqual(info["kind"], "rvc")
        self.assertIn("model.pth", info["files"])
        self.assertIn("model.index", info["files"])
        self.assertEqual(info["params"]["persona"], "companion")
        self.assertEqual(info["license"], "MIT")

    def test_unknown_preset(self) -> None:
        with self.assertRaises(Exception):
            presets.describe("not-a-preset")

    def test_download_targets_under_work_dir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = AppConfig(data_dir=tmp)
            self.assertEqual(presets.download_files.__module__, "voiceforge.presets")
            self.assertEqual(cfg.work_dir.name, "work")


class AsrConfigTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.config_path = str(self.root / "voiceforge.json")
        self.cfg = AppConfig(data_dir=str(self.root / "data"))
        self.cfg.asr.url = f"http://127.0.0.1:{free_port()}"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_default_is_off(self) -> None:
        info = asr.status(self.cfg)
        self.assertFalse(info["enabled"])
        self.assertFalse(info["reachable"])
        self.assertEqual(info["state"], "off")
        self.assertTrue(any("asr enable" in line for line in asr.guide(self.cfg)))

    def test_enable_without_start_writes_config(self) -> None:
        result = asr.enable(self.cfg, self.config_path, start=False)
        self.assertTrue(result["enabled"])
        saved = json.loads(Path(self.config_path).read_text(encoding="utf-8"))
        self.assertTrue(saved["asr"]["enabled"])
        self.assertTrue(saved["engines"]["asr"]["enabled"])
        reloaded = AppConfig.load(self.config_path)
        self.assertTrue(reloaded.asr.enabled)
        self.assertTrue(reloaded.engines["asr"].enabled)

    def test_disable_writes_config(self) -> None:
        asr.enable(self.cfg, self.config_path, start=False)
        asr.disable(self.cfg, self.config_path)
        reloaded = AppConfig.load(self.config_path)
        self.assertFalse(reloaded.asr.enabled)
        self.assertFalse(reloaded.engines["asr"].enabled)

    def test_proxy_reports_unreachable(self) -> None:
        with self.assertRaises(RuntimeError) as ctx:
            asr.proxy_transcribe(self.cfg, b"RIFF0000", "a.wav")
        self.assertIn("ASR", str(ctx.exception))

    def test_python_inherits_from_gptsovits(self) -> None:
        self.cfg.engines["gptsovits"].python = "D:/x/python.exe"
        self.cfg.engines["asr"].python = ""
        self.assertEqual(asr.python_for(self.cfg), "D:/x/python.exe")


class PresetImportGuardTest(unittest.TestCase):
    def test_requires_consent(self) -> None:
        from voiceforge import installer

        with tempfile.TemporaryDirectory() as tmp:
            cfg = AppConfig(data_dir=tmp)
            result = installer._install_preset(cfg, "miku", consent=False)
            self.assertFalse(result["ok"])
            self.assertIn("授权", result["message"])
            self.assertEqual(VoiceStore(cfg.voices_dir).list(), [])

    def test_sync_rvc_weights(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = AppConfig(data_dir=str(root / "data"))
            store = VoiceStore(cfg.voices_dir)
            profile = store.create("测试音", kind="rvc", consent=True)
            model = Path(profile.dir) / "voice.pth"
            model.write_bytes(b"PK" + b"\0" * 4096)
            profile.files["model_pth"] = model.name
            store.save(profile)

            # 没配 RVC 目录就不同步
            self.assertFalse(presets.sync_rvc_weights(cfg, profile)["synced"])

            rvc_dir = root / "rvc"
            cfg.engines["rvc"].dir = str(rvc_dir)
            result = presets.sync_rvc_weights(cfg, profile)
            self.assertTrue(result["synced"])
            self.assertTrue((rvc_dir / "assets" / "weights" / f"{profile.id}.pth").exists())


if __name__ == "__main__":
    unittest.main()
