"""兼容层单元测试：SSML、语速/音高/音量与格式别名。"""

from __future__ import annotations

import unittest

from voiceforge import compat


class CompatTest(unittest.TestCase):
    def test_ssml_text_voice_and_prosody(self) -> None:
        ssml = (
            '<speak version="1.0" xml:lang="zh-CN">'
            '<voice name="zh-CN-XiaoxiaoNeural">'
            '<prosody rate="+10%" pitch="+2Hz" volume="+2dB">你好，世界。</prosody>'
            "</voice></speak>"
        )
        result = compat.parse_ssml(ssml)
        self.assertEqual(result.text, "你好，世界。")
        self.assertEqual(result.voice, "zh-CN-XiaoxiaoNeural")
        self.assertAlmostEqual(result.speed, 1.1)
        self.assertEqual(result.edge_pitch, 2)
        self.assertAlmostEqual(result.volume, 10 ** (2 / 20), places=4)

    def test_ssml_break_and_semitones(self) -> None:
        ssml = '<speak><prosody pitch="+2st">第一句<break time="500ms"/>第二句</prosody></speak>'
        result = compat.parse_ssml(ssml)
        self.assertIn("第一句", result.text)
        self.assertIn("第二句", result.text)
        self.assertAlmostEqual(result.pitch_shift, 2.0)

    def test_speed_aliases(self) -> None:
        self.assertEqual(compat.parse_speed("+10%"), 1.1)
        self.assertEqual(compat.parse_speed("-5%"), 0.95)
        self.assertEqual(compat.parse_speed("slow"), 0.85)
        self.assertEqual(compat.parse_speed(1.2), 1.2)
        self.assertIsNone(compat.parse_speed("noise"))

    def test_pitch_and_volume(self) -> None:
        self.assertEqual(compat.parse_pitch("+3Hz"), (None, 3))
        self.assertEqual(compat.parse_pitch("2st"), (2.0, None))
        self.assertEqual(compat.parse_pitch("high"), (3.0, None))
        self.assertAlmostEqual(compat.parse_volume("+6dB"), 10 ** (6 / 20), places=4)
        self.assertEqual(compat.parse_volume("loud"), 1.3)

    def test_format_and_edge_voice(self) -> None:
        self.assertEqual(compat.normalize_format("audio/mpeg"), "mp3")
        self.assertEqual(compat.normalize_format("raw"), "pcm")
        self.assertEqual(compat.normalize_format("xyz"), None)
        self.assertTrue(compat.is_edge_voice("zh-CN-XiaoxiaoNeural"))
        self.assertFalse(compat.is_edge_voice("alloy"))
        self.assertEqual(compat.azure_format("riff-24khz-16bit-mono-pcm"), "wav")
        self.assertEqual(compat.azure_format("audio-24khz-48kbitrate-mono-mp3"), "mp3")


if __name__ == "__main__":
    unittest.main()
