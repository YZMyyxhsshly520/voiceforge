"""变声器预设测试。"""

from __future__ import annotations

import http.client
import json
import tempfile
import threading
import unittest
from pathlib import Path

from voiceforge import audio, voicefx
from voiceforge.backends.engine import SynthEngine
from voiceforge.config import AppConfig
from voiceforge.models import VoiceProfile
from voiceforge.server import serve


class VoiceFxTest(unittest.TestCase):
    def test_presets_listed(self) -> None:
        ids = {item["id"] for item in voicefx.names()}
        self.assertIn("off", ids)
        self.assertIn("crisp", ids)
        self.assertIn("cute", ids)
        self.assertIn("robot", ids)
        self.assertIn("radio", ids)
        self.assertIn("child", ids)
        self.assertIn("ethereal", ids)
        self.assertIn("elder", ids)

    def test_off_returns_none(self) -> None:
        changed, _note = voicefx.apply(audio.tone_wav_bytes(0.5), "off")
        self.assertIsNone(changed)

    def test_presets_keep_valid_wav(self) -> None:
        if not voicefx.available():
            self.skipTest("没有 pedalboard")
        source = audio.tone_wav_bytes(0.6, 24000)
        for name in ("crisp", "cute", "deep", "robot", "radio", "child", "ethereal", "elder"):
            changed, note = voicefx.apply(source, name)
            self.assertIsNotNone(changed, f"{name}: {note}")
            self.assertTrue(changed.startswith(b"RIFF"))
            self.assertGreater(audio.wav_info(changed)["duration"], 0.4)

    def test_unknown_is_off(self) -> None:
        self.assertEqual(voicefx.normalize("nope"), "off")


class ProfileChangerTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg = AppConfig(data_dir=str(Path(self.tmp.name) / "data"))
        self.engine = SynthEngine(self.cfg)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_profile_param_overrides_config(self) -> None:
        profile = VoiceProfile(id="edge", name="edge", kind="edge", params={"voice_changer": "robot"})
        cfg, _params, _emotion, _chunks = self.engine._request_context("你好", profile, None, None)
        self.assertEqual(cfg.voice_changer, "robot")

    def test_request_option_wins(self) -> None:
        profile = VoiceProfile(id="edge", name="edge", kind="edge", params={"voice_changer": "robot"})
        cfg, _params, _emotion, _chunks = self.engine._request_context(
            "你好", profile, None, {"voice_changer": "cute"}
        )
        self.assertEqual(cfg.voice_changer, "cute")


class VoiceChangerHttpTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg = AppConfig(data_dir=str(Path(self.tmp.name) / "data"))
        self.cfg.backend.chain = ["mock"]
        self.httpd = serve(self.cfg, host="127.0.0.1", port=0)
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=5)
        self.tmp.cleanup()

    def test_list_presets(self) -> None:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.request("GET", "/v1/voice-changers")
        response = conn.getresponse()
        payload = json.loads(response.read())
        conn.close()
        self.assertEqual(response.status, 200)
        self.assertTrue(any(item["id"] == "robot" for item in payload["data"]))


if __name__ == "__main__":
    unittest.main()
