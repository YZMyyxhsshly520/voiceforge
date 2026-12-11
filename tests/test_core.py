"""核心逻辑测试：匹配、音频、multipart、建档、打包。"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from voiceforge import audio, importer, matcher
from voiceforge.config import AppConfig
from voiceforge.multipart import parse_form, encode_form
from voiceforge.store import VoiceError, VoiceStore


def make_cfg(root: Path) -> AppConfig:
    cfg = AppConfig(data_dir=str(root / "data"))
    cfg.backend.gptsovits_url = "http://127.0.0.1:1"
    cfg.backend.rvc_url = "http://127.0.0.1:1"
    return cfg


def write_pth(path: Path, tail: bytes = b"") -> Path:
    path.write_bytes(b"PK\x03\x04" + b"\0" * (1 << 20) + tail)
    return path


def write_index(path: Path) -> Path:
    path.write_bytes(b"IwFl" + b"\0" * 70000)
    return path


def write_wav(path: Path, seconds: float = 1.0) -> Path:
    path.write_bytes(audio.tone_wav_bytes(seconds))
    return path


class MatcherTest(unittest.TestCase):
    def test_exact_and_containment(self) -> None:
        self.assertEqual(matcher.score("初音未来", "初音未来"), 1.0)
        self.assertGreaterEqual(matcher.score("初音未来", "HatsuneMiku 初音未来 RVC"), 0.85)
        self.assertLess(matcher.score("初音未来", "雷电将军 RVC"), 0.5)

    def test_tokens_and_rank(self) -> None:
        items = ["Miku RVC model", "Genshin Raiden Shogun RVC", "Miku v2"]
        ranked = matcher.rank("miku", items, lambda text: [text])
        self.assertEqual(ranked[0], "Miku RVC model")
        self.assertEqual(ranked[-1], "Genshin Raiden Shogun RVC")

    def test_normalize_strips_punctuation(self) -> None:
        self.assertEqual(matcher.normalize("初音ミク・RVC_01"), "初音ミクrvc01")


class AudioTest(unittest.TestCase):
    def test_tone_wav_probe(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = write_wav(Path(tmp) / "a.wav", 1.0)
            info = audio.probe_audio(path)
            self.assertEqual(info["format"], "wav")
            self.assertAlmostEqual(info["duration"], 1.0, places=2)
            self.assertEqual(info["sample_rate"], 22050)


class MultipartTest(unittest.TestCase):
    def test_roundtrip(self) -> None:
        body, content_type = encode_form(
            {"voice": "初音未来", "pitch": "12"},
            [("model", "voice.pth", b"PK\x03\x04data"), ("reference", "ref.wav", b"RIFFxxxx")],
        )
        fields, files = parse_form(body, content_type)
        self.assertEqual(fields["voice"], "初音未来")
        self.assertEqual(fields["pitch"], "12")
        self.assertEqual(len(files), 2)
        self.assertEqual(files[0].filename, "voice.pth")
        self.assertEqual(files[1].data, b"RIFFxxxx")


class ImporterTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.cfg = make_cfg(self.root)
        self.store = VoiceStore(self.cfg.voices_dir)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_build_rvc_profile(self) -> None:
        pth = write_pth(self.root / "miku.pth")
        index = write_index(self.root / "miku.index")
        spec = importer.ImportSpec(
            name="初音未来", character="初音未来", aliases=["Miku"],
            model=str(pth), index=str(index), consent=True, license="personal",
        )
        profile = importer.build(self.store, spec, self.cfg)
        self.assertEqual(profile.kind, "rvc")
        self.assertTrue(profile.has_model())
        self.assertEqual(profile.files["model_pth"], "voice.pth")
        self.assertEqual(profile.files["model_index"], "voice.index")
        self.assertTrue((Path(profile.dir) / "meta.json").exists())
        self.assertEqual(len(profile.sha256["model_pth"]), 64)
        # 用别名也能取到
        self.assertEqual(self.store.get("Miku").id, profile.id)

    def test_consent_required(self) -> None:
        wav = write_wav(self.root / "ref.wav")
        spec = importer.ImportSpec(name="测试", reference=str(wav), consent=False)
        with self.assertRaises(VoiceError):
            importer.build(self.store, spec, self.cfg)

    def test_bad_model_rejected(self) -> None:
        fake = self.root / "fake.pth"
        fake.write_bytes(b"not a model")
        spec = importer.ImportSpec(name="假权重", model=str(fake), consent=True)
        with self.assertRaises(VoiceError):
            importer.build(self.store, spec, self.cfg)

    def test_duplicate_model_rejected(self) -> None:
        pth = write_pth(self.root / "dup.pth")
        spec = importer.ImportSpec(name="dup", model=str(pth), consent=True)
        importer.build(self.store, spec, self.cfg)
        with self.assertRaises(VoiceError):
            importer.build(self.store, importer.ImportSpec(name="dup2", model=str(pth), consent=True), self.cfg)

    def test_reference_only_profile(self) -> None:
        wav = write_wav(self.root / "ref.wav", 3.0)
        spec = importer.ImportSpec(
            name="参考音色", reference=str(wav), consent=True, ref_text="你好呀", ref_lang="zh",
        )
        profile = importer.build(self.store, spec, self.cfg)
        self.assertEqual(profile.kind, "reference")
        self.assertTrue(profile.has_reference())
        self.assertEqual(profile.files["ref_text"], "你好呀")

    def test_too_short_reference_rejected(self) -> None:
        wav = write_wav(self.root / "short.wav", 0.2)
        with self.assertRaises(VoiceError):
            importer.build(self.store, importer.ImportSpec(name="短", reference=str(wav), consent=True), self.cfg)

    def test_import_folder(self) -> None:
        folder = self.root / "bundle-in"
        folder.mkdir()
        write_pth(folder / "someone.pth")
        write_index(folder / "someone.index")
        write_wav(folder / "someone.wav", 2.0)
        profile = importer.import_folder(self.store, folder, self.cfg)
        self.assertEqual(profile.name, "someone")
        self.assertTrue(profile.has_model())
        self.assertTrue(profile.has_reference())

    def test_bundle_roundtrip(self) -> None:
        wav = write_wav(self.root / "ref.wav", 2.0)
        profile = importer.build(
            self.store,
            importer.ImportSpec(name="打包音色", reference=str(wav), consent=True, ref_text="测试"),
            self.cfg,
        )
        target = importer.export_bundle(self.store, profile.id, self.root / "out.zip")
        self.assertTrue(target.exists())
        restored = importer.import_bundle(self.store, target, self.cfg)
        self.assertNotEqual(restored.id, profile.id)
        self.assertTrue(restored.name.startswith("打包音色"))
        self.assertTrue(restored.has_reference())

    def test_update_params(self) -> None:
        wav = write_wav(self.root / "ref.wav", 2.0)
        profile = importer.build(
            self.store, importer.ImportSpec(name="调参", reference=str(wav), consent=True), self.cfg
        )
        updated = importer.update(self.store, profile.id, {"params": {"pitch": 12}})
        self.assertEqual(updated.params["pitch"], 12)
        self.assertEqual(updated.params["index_rate"], 0.75)


if __name__ == "__main__":
    unittest.main()
