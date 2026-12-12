"""口语化文本、分句停顿与音频拼接的单元测试。"""

from __future__ import annotations

import unittest

from voiceforge import audio, humanize, speech
from voiceforge.config import SpeechConfig


class SpeechTextTest(unittest.TestCase):
    def test_strip_markup_and_stage_directions(self) -> None:
        cfg = SpeechConfig(pause_jitter=0.0)
        text = "**你好**，*笑* 今天 50%[官网](http://example.com) `voiceforge`"
        out = speech.prepare_text(text, cfg)
        self.assertIn("你好", out)
        self.assertIn("…", out)          # 动作变成停顿，而不是念出「笑」
        self.assertNotIn("*", out)
        self.assertIn("百分之50", out)
        self.assertIn("官网", out)
        self.assertNotIn("http", out)
        self.assertIn("voiceforge", out)  # 行内代码按 AIRI 的做法当文字读

    def test_normalize_units_and_dates(self) -> None:
        cfg = SpeechConfig()
        out = speech.prepare_text("2026-12-11 气温 30℃，走了 5km。", cfg)
        self.assertIn("2026年12月11日", out)
        self.assertIn("30摄氏度", out)
        self.assertIn("5公里", out)

    def test_split_keeps_short_sentences(self) -> None:
        chunks = speech.split_sentences("第一句。第二句！第三句？", max_chars=42, min_chars=5)
        self.assertEqual(chunks, ["第一句。", "第二句！", "第三句？"])

    def test_plan_pauses(self) -> None:
        cfg = SpeechConfig(pause_jitter=0.0, paragraph_pause=0.6)
        chunks = speech.plan("第一句。\n\n第二句！第三句？", cfg)
        self.assertEqual(len(chunks), 3)
        self.assertGreaterEqual(chunks[0].pause, 0.6)
        self.assertEqual(chunks[-1].pause, 0.0)

    def test_persona_and_emotion(self) -> None:
        cfg = speech.with_persona(SpeechConfig(pause_jitter=0.0), "companion")
        self.assertEqual(cfg.persona, "companion")
        self.assertGreater(cfg.pause_scale, 1.0)
        self.assertLess(cfg.speed, 1.0)
        self.assertEqual(speech.detect_emotion("（小声）我有点困了"), "soft")
        self.assertEqual(speech.detect_emotion("太好了，哈哈"), "joy")
        self.assertNotIn("小声", speech.prepare_text("（小声）我有点困了", SpeechConfig()))

    def test_plan_marks_question_and_ellipsis(self) -> None:
        cfg = SpeechConfig(pause_jitter=0.0, prosody=True, persona="companion")
        chunks = speech.plan("真的吗？\n好吧…", cfg, emotion="neutral")
        self.assertEqual(len(chunks), 2)
        self.assertGreater(chunks[0].speed, chunks[1].speed)
        self.assertEqual(chunks[0].emotion, "neutral")
        self.assertGreaterEqual(chunks[0].gain, 1.0)

    def test_emotion_params_override_prosody(self) -> None:
        cfg = SpeechConfig(
            pause_jitter=0.0,
            prosody=False,
            speed_jitter=0.0,
            emotion_params={"joy": {"speed": 1.2, "gain": 1.05, "pause": 1.15, "pitch": 1.0}},
        )
        chunk = speech.plan("今天天气不错呀", cfg, emotion="joy")[0]
        self.assertAlmostEqual(chunk.speed, 1.2, places=2)
        self.assertAlmostEqual(chunk.gain, 1.05, places=2)
        self.assertAlmostEqual(chunk.pitch, 1.0, places=2)

    def test_sampling_params_vary_between_chunks(self) -> None:
        cfg = SpeechConfig(temperature=0.9, top_p=0.9, top_k=15, speed_jitter=0.03)
        params = speech.sampling_params(cfg, {"speed": 1.0}, index=0, count=3)
        for key in ("temperature", "top_p", "top_k", "speed", "seed", "fragment_interval"):
            self.assertIn(key, params)
        self.assertGreaterEqual(params["speed"], 0.5)
        self.assertLessEqual(params["speed"], 2.0)


class WavHumanizeTest(unittest.TestCase):
    def test_trim_and_join(self) -> None:
        a = audio.tone_wav_bytes(0.5, 22050)
        b = audio.tone_wav_bytes(0.5, 22050)
        joined = audio.join_wav([a, b], [0.2])
        self.assertIsNotNone(joined)
        info = audio.wav_info(joined)
        self.assertEqual(info["sample_rate"], 22050)
        self.assertGreater(info["duration"], 0.9)

    def test_join_rejects_non_wav(self) -> None:
        self.assertIsNone(audio.join_wav([b"not wav"], [0.1]))

    @unittest.skipUnless(audio.ffmpeg_available(), "需要系统 ffmpeg")
    def test_polish_returns_valid_wav(self) -> None:
        data = audio.tone_wav_bytes(1.0, 32000)
        polished, note = humanize.polish(data, SpeechConfig())
        self.assertIsNotNone(polished)
        self.assertTrue(polished.startswith(b"RIFF"))
        info = audio.wav_info(polished)
        self.assertEqual(info["sample_rate"], 32000)
        self.assertAlmostEqual(info["duration"], 1.0, places=1)
        self.assertIn("润色", note)


if __name__ == "__main__":
    unittest.main()
