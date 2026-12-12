"""流式合成、快速起播与音频后处理的测试。"""

from __future__ import annotations

import base64
import http.client
import json
import tempfile
import threading
import unittest
from pathlib import Path

from voiceforge import audio, fx, speech
from voiceforge.backends.edge import EdgeTtsBackend
from voiceforge.backends.engine import SynthEngine
from voiceforge.config import AppConfig, SpeechConfig
from voiceforge.models import VoiceProfile
from voiceforge.presets import ensure_edge_profile
from voiceforge.server import serve
from voiceforge.store import VoiceStore


class FastStartTest(unittest.TestCase):
    def test_first_sentence_splits_at_comma(self) -> None:
        text = "今天天气真的非常不错，我们出去走走吧。"
        cfg = SpeechConfig(pause_jitter=0.0, fast_start=True, first_chars=8)
        chunks = speech.plan(text, cfg)
        self.assertGreaterEqual(len(chunks), 2)
        self.assertLess(len(chunks[0].text), len(text))
        self.assertTrue(chunks[0].text.endswith("，"))
        self.assertTrue(chunks[-1].text.endswith("。"))

    def test_fast_start_can_be_disabled(self) -> None:
        text = "今天天气真的非常不错，我们出去走走吧。"
        cfg = SpeechConfig(pause_jitter=0.0, fast_start=False)
        self.assertEqual(len(speech.plan(text, cfg)), 1)


class FxTest(unittest.TestCase):
    def test_apply_keeps_valid_wav(self) -> None:
        if not fx.available():
            self.skipTest("没有 pedalboard/numpy")
        data = audio.tone_wav_bytes(1.0, 24000)
        processed, note = fx.apply(data, SpeechConfig(pitch_shift=1.0, reverb_mix=0.02), jitter=True)
        self.assertIsNotNone(processed, note)
        self.assertTrue(processed.startswith(b"RIFF"))
        info = audio.wav_info(processed)
        self.assertEqual(info["sample_rate"], 24000)
        self.assertGreater(info["duration"], 0.8)

    def test_disabled_returns_none(self) -> None:
        processed, _note = fx.apply(audio.tone_wav_bytes(0.5), SpeechConfig(fx=False))
        self.assertIsNone(processed)


class StreamEngineTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg = AppConfig(data_dir=str(Path(self.tmp.name) / "data"))
        self.cfg.backend.chain = ["mock"]
        self.engine = SynthEngine(self.cfg)
        self.profile = VoiceProfile(id="mock", name="mock", kind="mock")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_stream_yields_each_sentence(self) -> None:
        chunks = list(self.engine.synthesize_stream("第一句。第二句！", self.profile))
        self.assertGreaterEqual(len(chunks), 2)
        for index, chunk in enumerate(chunks):
            self.assertTrue(chunk.audio.startswith(b"RIFF"))
            self.assertEqual(chunk.index, index)
            self.assertEqual(chunk.backend, "mock")
            self.assertGreaterEqual(chunk.elapsed, 0.0)
        self.assertEqual(chunks[-1].pause, 0.0)


class EdgeDefaultVoiceTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg = AppConfig(data_dir=str(Path(self.tmp.name) / "data"))
        self.store = VoiceStore(self.cfg.voices_dir)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_ensure_edge_profile_is_idempotent(self) -> None:
        first = ensure_edge_profile(self.store, self.cfg)
        second = ensure_edge_profile(self.store, self.cfg)
        self.assertEqual(first.id, second.id)
        self.assertEqual(first.kind, "edge")
        self.assertEqual(first.params["edge_voice"], "zh-CN-XiaoxiaoNeural")
        self.assertEqual(first.params["persona"], "xiaoxiao")

    def test_default_voice_prefers_edge(self) -> None:
        edge = ensure_edge_profile(self.store, self.cfg)
        self.store.create(name="其他音色", kind="mock")
        from voiceforge.server import App

        app = App(self.cfg)
        self.assertEqual(app.resolve_voice(None).id, edge.id)

    def test_xiaoxiao_prosody(self) -> None:
        backend = EdgeTtsBackend(self.cfg)
        rate, pitch = backend._prosody(
            {"speed": 1.02, "emotion": "neutral", "persona": "xiaoxiao", "edge_pitch": 1}
        )
        self.assertEqual(rate, "+2%")
        self.assertEqual(pitch, "+1Hz")

    def test_xiaoxiao_persona_tuning(self) -> None:
        cfg = speech.with_persona(SpeechConfig(), "xiaoxiao")
        self.assertEqual(cfg.persona, "xiaoxiao")
        self.assertAlmostEqual(cfg.speed, 1.03)
        self.assertAlmostEqual(cfg.pause_scale, 0.95)


class StreamHttpTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg = AppConfig(data_dir=str(Path(self.tmp.name) / "data"))
        self.cfg.backend.chain = ["mock"]
        self.cfg.backend.gptsovits_url = "http://127.0.0.1:1"
        self.cfg.backend.rvc_url = "http://127.0.0.1:1"
        self.httpd = serve(self.cfg, host="127.0.0.1", port=0)
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=5)
        self.tmp.cleanup()

    def request(self, payload: dict):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20)
        conn.request("POST", "/v1/audio/speech", body=body, headers={"Content-Type": "application/json"})
        response = conn.getresponse()
        data = response.read()
        headers = {k.lower(): v for k, v in response.getheaders()}
        status = response.status
        conn.close()
        return status, headers, data

    def test_ndjson_stream(self) -> None:
        status, headers, data = self.request(
            {"input": "第一句。第二句！", "stream": True, "stream_format": "ndjson"}
        )
        self.assertEqual(status, 200)
        self.assertIn("chunked", headers.get("transfer-encoding", ""))
        self.assertIn("x-ndjson", headers.get("content-type", ""))
        events = [json.loads(line) for line in data.decode("utf-8").splitlines() if line.strip()]
        self.assertGreaterEqual(len(events), 2)
        for item in events:
            for key in ("index", "text", "audio", "pause", "speed", "gain", "emotion", "elapsed"):
                self.assertIn(key, item)
            self.assertTrue(base64.b64decode(item["audio"]).startswith(b"RIFF"))

    def test_pcm_stream(self) -> None:
        status, headers, data = self.request(
            {"input": "第一句。第二句！", "stream": True, "response_format": "pcm"}
        )
        self.assertEqual(status, 200)
        self.assertEqual(headers.get("content-type"), "audio/pcm")
        self.assertGreater(int(headers.get("x-voiceforge-sample-rate", "0")), 0)
        self.assertGreater(len(data), 0)
        self.assertEqual(len(data) % 2, 0)
        # 两句话之间应该有静音，所以裸 PCM 一定比单句长
        self.assertGreater(len(data), int(headers["x-voiceforge-sample-rate"]) * 2)

    def test_non_stream_pcm(self) -> None:
        status, headers, data = self.request({"input": "你好", "response_format": "pcm"})
        self.assertEqual(status, 200)
        self.assertEqual(headers.get("content-type"), "audio/pcm")
        self.assertGreater(len(data), 0)
        self.assertEqual(len(data) % 2, 0)

    def test_edge_voices_listing(self) -> None:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.request("GET", "/v1/edge-voices")
        response = conn.getresponse()
        payload = json.loads(response.read())
        conn.close()
        self.assertEqual(response.status, 200)
        self.assertTrue(any(item["id"].startswith("zh-CN") for item in payload["data"]))
        ids = {item["id"] for item in payload["data"]}
        self.assertGreaterEqual(len(ids), 14)
        self.assertIn("zh-HK-HiuMaanNeural", ids)
        self.assertIn("zh-TW-HsiaoYuNeural", ids)


if __name__ == "__main__":
    unittest.main()
