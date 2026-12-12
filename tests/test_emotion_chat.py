"""情绪标记、口语填充、自言自语和词级时间戳的测试。"""

from __future__ import annotations

import base64
import http.client
import json
import tempfile
import threading
import unittest
from pathlib import Path

from voiceforge import audio, emotion, murmur, speech
from voiceforge.backends.engine import SynthEngine
from voiceforge.config import AppConfig, SpeechConfig
from voiceforge.models import VoiceProfile
from voiceforge.server import serve


class MarkupTest(unittest.TestCase):
    def test_emotion_switches_and_paralinguistics(self) -> None:
        segments = emotion.parse_markup("[joy]第一句。[laugh][sad]第二句。")
        self.assertEqual(segments[0].emotion, "joy")
        self.assertEqual(segments[0].text, "第一句。")
        laugh = [item for item in segments if "laugh" in item.tags]
        self.assertTrue(laugh)
        self.assertEqual(laugh[0].text, "哈哈")
        self.assertEqual(segments[-1].emotion, "sad")

    def test_unknown_tag_is_kept(self) -> None:
        segments = emotion.parse_markup("[官网](http://example.com) 你好")
        self.assertIn("[官网]", segments[0].text)

    def test_strength_changes_prosody(self) -> None:
        base = SpeechConfig(pause_jitter=0.0, speed_jitter=0.0)
        weak = speech.plan_segments(
            [emotion.Segment("今天真开心！", "joy", ["joy"], 0.0)], base
        )[0]
        strong = speech.plan_segments(
            [emotion.Segment("今天真开心！", "joy", ["joy"], 1.0)], base
        )[0]
        self.assertAlmostEqual(weak.pitch, 0.0)
        self.assertGreater(strong.pitch, 0.0)
        self.assertGreater(strong.speed, weak.speed)

    def test_prepare_request_keeps_markdown_text(self) -> None:
        cfg = SpeechConfig(pause_jitter=0.0, oral=0.0)
        prepared, segments = speech.prepare_request("[joy]**你好**，[laugh]今天不错。", cfg)
        self.assertIn("你好", prepared)
        self.assertNotIn("**", prepared)
        self.assertTrue(any("laugh" in item.tags for item in segments))

    def test_new_emotions_and_chinese_aliases(self) -> None:
        segments = emotion.parse_markup("[惊讶]真的吗？[傲娇]才不是呢。[困倦]好想睡。")
        self.assertEqual(segments[0].emotion, "surprise")
        self.assertEqual(segments[1].emotion, "tsundere")
        self.assertEqual(segments[2].emotion, "sleepy")

    def test_new_paralinguistic_tags(self) -> None:
        segments = emotion.parse_markup("[gasp]吓我一跳。[hmph]不理你了。[sniff]好吧。")
        words = [item.text for item in segments]
        self.assertIn("啊…", words)
        self.assertIn("哼", words)
        self.assertIn("唔…", words)
        self.assertEqual(segments[0].emotion, "surprise")

    def test_emotion_styles_and_personas_are_complete(self) -> None:
        for key, style in emotion.EMOTION_STYLES.items():
            for field in ("label", "speed", "gain", "pause", "pitch"):
                self.assertIn(field, style, f"{key} 缺少 {field}")
        for key in ("cute", "energetic", "gentle", "tsundere", "narrator", "sleepy"):
            self.assertIn(key, speech.PERSONAS)
        tuned = speech.with_persona(SpeechConfig(), "cute")
        self.assertEqual(tuned.persona, "cute")
        self.assertGreater(tuned.speed, 1.0)


class ChattyTest(unittest.TestCase):
    def test_oral_fillers_are_deterministic(self) -> None:
        cfg = SpeechConfig(oral=1.0)
        text = "今天天气不错。我们出去走走吧。顺便买点吃的。晚上早点回来。"
        first = speech.conversationalize(text, cfg)
        second = speech.conversationalize(text, cfg)
        self.assertEqual(first, second)
        self.assertNotEqual(first, text)
        self.assertTrue(any(word in first for word in ("嗯", "诶", "那个", "唔", "其实", "[laugh]", "[chuckle]")))

    def test_oral_zero_keeps_text(self) -> None:
        cfg = SpeechConfig(oral=0.0)
        text = "今天天气不错，我们出去走走吧。"
        self.assertEqual(speech.conversationalize(text, cfg), text)


class MurmurTest(unittest.TestCase):
    def test_seed_is_reproducible_and_repeats_avoided(self) -> None:
        first = murmur.murmur("tease", seed=1)
        second = murmur.murmur("tease", seed=1)
        self.assertEqual(first["text"], second["text"])
        self.assertTrue(first["tags"])
        # 不带 seed 时连续调用不应该复读同一句
        lines = [murmur.murmur("tease")["text"] for _ in range(4)]
        self.assertGreater(len(set(lines)), 1)

    def test_unknown_event_falls_back(self) -> None:
        data = murmur.murmur("not-an-event", seed=3)
        self.assertIn(data["event"], murmur.EVENTS)
        self.assertTrue(data["text"])


class TimingTest(unittest.TestCase):
    def test_estimate_covers_duration(self) -> None:
        timings = speech.estimate_timings("你好，世界！voiceforge", 2.0)
        self.assertTrue(timings)
        self.assertGreaterEqual(timings[0]["start"], 0.0)
        self.assertLessEqual(timings[-1]["end"], 2.0)
        for previous, current in zip(timings, timings[1:]):
            self.assertLessEqual(previous["end"], current["start"] + 1e-6)


class StreamMarkupTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg = AppConfig(data_dir=str(Path(self.tmp.name) / "data"))
        self.cfg.backend.chain = ["mock"]
        self.cfg.speech.oral = 0.0
        self.engine = SynthEngine(self.cfg)
        self.profile = VoiceProfile(id="mock", name="mock", kind="mock")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_stream_keeps_emotion_and_words(self) -> None:
        chunks = list(self.engine.synthesize_stream("[joy]开心！[sad]难过。", self.profile))
        self.assertGreaterEqual(len(chunks), 2)
        self.assertEqual(chunks[0].emotion, "joy")
        self.assertEqual(chunks[-1].emotion, "sad")
        self.assertTrue(chunks[0].word_timings)
        self.assertTrue(chunks[0].tags)


class MurmurHttpTest(unittest.TestCase):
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

    def test_murmur_list_and_speak(self) -> None:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20)
        conn.request("GET", "/v1/pet/murmur")
        response = conn.getresponse()
        events = json.loads(response.read())["data"]
        conn.close()
        self.assertTrue(any(item["event"] == "tease" for item in events))

        body = json.dumps({"event": "tease", "speak": True, "seed": 5}, ensure_ascii=False).encode()
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20)
        conn.request("POST", "/v1/pet/murmur", body=body, headers={"Content-Type": "application/json"})
        response = conn.getresponse()
        data = json.loads(response.read())["data"]
        conn.close()
        self.assertEqual(response.status, 200)
        self.assertTrue(data["text"])
        self.assertTrue(base64.b64decode(data["audio"]).startswith(b"RIFF"))
        self.assertEqual(data["backend"], "mock")


if __name__ == "__main__":
    unittest.main()
