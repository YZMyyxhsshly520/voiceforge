"""通用宠物事件桥：各家 hook 载荷归一、台词生成与 transcript 兜底。"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from voiceforge import petbridge, pets
from voiceforge.config import AppConfig


class ComposeTest(unittest.TestCase):
    def test_claude_stop_reads_transcript(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            transcript = Path(tmp) / "session.jsonl"
            rows = [
                {"type": "user", "message": {"content": "帮我改一下"}},
                {
                    "type": "assistant",
                    "message": {"content": [{"type": "text", "text": "改好了，测试也通过了。"}]},
                },
            ]
            transcript.write_text("\n".join(json.dumps(row, ensure_ascii=False) for row in rows), encoding="utf-8")
            payload = {"hook_event_name": "Stop", "transcript_path": str(transcript)}
            result = petbridge.compose("claude-code", payload)
        self.assertEqual(result["event"], "done")
        self.assertIn("改好了", result["text"])
        self.assertTrue(result["text"].startswith("[joy]"))
        self.assertEqual(result["emotion"], "joy")

    def test_codex_turn_complete_uses_short_line(self) -> None:
        payload = {"type": "agent-turn-complete", "last-assistant-message": "x" * 500}
        result = petbridge.compose("codex", payload)
        self.assertEqual(result["event"], "done")
        self.assertTrue(result["text"].startswith("["))
        self.assertEqual(result["emotion"], "joy")
        self.assertLessEqual(len(result["text"]), 60)

    def test_notification_uses_message(self) -> None:
        payload = {"hook_event_name": "Notification", "message": "需要你确认权限"}
        result = petbridge.compose("claude-code", payload)
        self.assertEqual(result["event"], "notification")
        self.assertEqual(result["text"], "[surprise]需要你确认权限")

    def test_explicit_event_and_text_override(self) -> None:
        result = petbridge.compose("opencode", {}, event="error", text="构建失败了")
        self.assertEqual(result["event"], "error")
        self.assertEqual(result["text"], "[sad]构建失败了")

    def test_unknown_payload_falls_back_to_idle(self) -> None:
        result = petbridge.compose("generic", {})
        self.assertEqual(result["event"], "idle")
        self.assertTrue(result["text"])

    def test_tool_id_normalization(self) -> None:
        self.assertEqual(petbridge.tool_id("Claude Code"), "claude-code")
        self.assertEqual(petbridge.tool_id("claude_code"), "claude-code")
        self.assertEqual(petbridge.tool_id(""), "generic")

    def test_text_is_truncated(self) -> None:
        result = petbridge.compose("codex", {}, event="done", text="很长的句子。" * 40)
        self.assertLessEqual(len(result["text"]), petbridge.MAX_TEXT + 8)


class SpeechSwitchTest(unittest.TestCase):
    """语音输出开关：工具名归属与接入方式 id 必须和对外清单一致。"""

    def test_speech_owner_mapping(self) -> None:
        self.assertEqual(pets.speech_owner("trae"), "trae")
        self.assertEqual(pets.speech_owner("vpet"), "vpet")
        self.assertEqual(pets.speech_owner("coopanion"), "coopanion")
        for tool in ("openai", "airi", "my-neuro", "sillytavern"):
            self.assertEqual(pets.speech_owner(tool), "openai")
        for tool in pets.CC_SWITCH_TOOLS:
            self.assertEqual(pets.speech_owner(tool), "cc-switch")
        self.assertEqual(pets.speech_owner("something-else"), "generic")
        self.assertEqual(pets.speech_owner(""), "generic")

    def test_adapter_ids_and_tool_matrix_stay_in_sync(self) -> None:
        base = "http://127.0.0.1:1"
        with tempfile.TemporaryDirectory() as tmp:
            cfg = AppConfig(data_dir=tmp)
            adapters = pets.adapters(cfg, base, "")
            self.assertEqual({item["id"] for item in adapters}, set(pets.ADAPTER_IDS))
            self.assertTrue(all(item["speech"]["enabled"] is False for item in adapters))
        matrix = {item["id"] for item in pets.tool_matrix(base)}
        self.assertTrue(pets.CC_SWITCH_TOOLS <= matrix)


if __name__ == "__main__":
    unittest.main()
