"""HTTP 端到端测试：不依赖任何模型，用 mock 后端验证整条链路。"""

from __future__ import annotations

import http.client
import io
import json
import tempfile
import threading
import unittest
import urllib.parse
import zipfile
from pathlib import Path
from unittest import mock

from voiceforge import audio
from voiceforge.config import AppConfig
from voiceforge.server import serve


class HttpTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.cfg = AppConfig(data_dir=str(self.root / "data"))
        self.cfg.backend.gptsovits_url = "http://127.0.0.1:1"
        self.cfg.backend.rvc_url = "http://127.0.0.1:1"
        # 默认链路含联网的 Edge；这里只跑本地 mock，避免测试依赖外网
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

    def request(self, method: str, path: str, payload=None, headers=None, raw=None):
        body = raw
        hdrs = dict(headers or {})
        if payload is not None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            hdrs["Content-Type"] = "application/json"
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=15)
        conn.request(method, path, body=body, headers=hdrs)
        response = conn.getresponse()
        data = response.read()
        result = (response.status, {k.lower(): v for k, v in response.getheaders()}, data)
        conn.close()
        return result

    def test_health(self) -> None:
        status, _headers, data = self.request("GET", "/health")
        self.assertEqual(status, 200)
        payload = json.loads(data)
        self.assertTrue(payload["ok"])
        self.assertIn("version", payload)
        self.assertEqual(payload["voices"], 0)
        # 引擎状态要能在 /health 里看到，安装插件时靠它轮询
        names = [item["name"] for item in payload["engines"]]
        self.assertEqual(names[:2], ["gptsovits", "rvc"])
        self.assertIn("asr", names)

    def test_unknown_route_hints_restart(self) -> None:
        """旧进程没有新接口时，提示要重启/升级，而不是只给一个 404。"""
        status, _headers, data = self.request("GET", "/v1/pet/not-exist")
        self.assertEqual(status, 404)
        hint = json.loads(data)["error"]["hint"]
        self.assertIn("重启", hint)

    def test_engines_listing(self) -> None:
        status, _headers, data = self.request("GET", "/v1/engines")
        self.assertEqual(status, 200)
        names = [item["name"] for item in json.loads(data)["data"]]
        self.assertEqual(names[:2], ["gptsovits", "rvc"])
        self.assertIn("asr", names)

    def test_models(self) -> None:
        status, _headers, data = self.request("GET", "/v1/models")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(data)["data"][0]["id"], "voiceforge")

    def test_voice_packs_catalog(self) -> None:
        status, _headers, data = self.request("GET", "/v1/voice-packs")
        self.assertEqual(status, 200)
        items = json.loads(data)["data"]
        self.assertTrue(items)
        self.assertTrue(any(item["provider"] == "github" for item in items))

    def test_personas_and_plan(self) -> None:
        status, _headers, data = self.request("GET", "/v1/personas")
        self.assertEqual(status, 200)
        keys = [item["key"] for item in json.loads(data)["data"]]
        self.assertIn("companion", keys)
        for key in ("cute", "energetic", "gentle", "tsundere", "narrator", "sleepy"):
            self.assertIn(key, keys)

        status, _headers, data = self.request(
            "POST",
            "/v1/audio/plan",
            {"input": "你好呀？今天天气不错。", "persona": "companion"},
        )
        self.assertEqual(status, 200)
        plan = json.loads(data)["data"]
        self.assertEqual(plan["persona"], "companion")
        self.assertEqual(len(plan["segments"]), 2)
        for item in plan["segments"]:
            self.assertIn("pause", item)
            self.assertIn("speed", item)
            self.assertIn("gain", item)
            self.assertIn("emotion", item)

    def test_plan_accepts_emotion_params(self) -> None:
        status, _headers, data = self.request(
            "POST",
            "/v1/audio/plan",
            {
                "input": "今天天气不错呀",
                "emotion": "joy",
                "speed": 1.0,
                "prosody": False,
                "speed_jitter": 0,
                "emotion_params": {"joy": {"speed": 1.2, "gain": 1.05, "pitch": 1.0}},
            },
        )
        self.assertEqual(status, 200)
        segment = json.loads(data)["data"]["segments"][0]
        self.assertAlmostEqual(segment["speed"], 1.2, places=2)
        self.assertAlmostEqual(segment["gain"], 1.05, places=2)
        self.assertAlmostEqual(segment["pitch"], 1.0, places=2)

    def test_speech_without_any_voice(self) -> None:
        status, headers, data = self.request(
            "POST", "/v1/audio/speech", {"model": "x", "input": "你好", "voice": "alloy"}
        )
        self.assertEqual(status, 200)
        self.assertEqual(headers["content-type"], "audio/wav")
        self.assertTrue(data.startswith(b"RIFF"))
        self.assertEqual(headers["x-voiceforge-backend"], "mock")

    def test_emotions_listing(self) -> None:
        status, _headers, data = self.request("GET", "/v1/emotions")
        self.assertEqual(status, 200)
        payload = json.loads(data)
        styles = {item["id"]: item for item in payload["data"]}
        self.assertEqual(payload["default"], "neutral")
        for key in ("joy", "surprise", "fear", "proud", "sleepy", "tsundere", "panic", "cold"):
            self.assertIn(key, styles)
        for item in styles.values():
            for field in ("label", "speed", "gain", "pause", "pitch"):
                self.assertIn(field, item)

    def test_pet_tools_matrix(self) -> None:
        status, _headers, data = self.request("GET", "/v1/pet/tools")
        self.assertEqual(status, 200)
        payload = json.loads(data)
        self.assertEqual(payload["cc_switch_tools"], 16)
        ids = {item["id"] for item in payload["data"]}
        for tool in ("claude-code", "codex", "opencode", "workbuddy", "kimi-code", "trae", "vpet", "generic"):
            self.assertIn(tool, ids)
        claude = next(item for item in payload["data"] if item["id"] == "claude-code")
        self.assertTrue(claude["hook_url"].endswith("/v1/pet/hook/claude-code"))
        self.assertIn("hooks", claude["snippet"])

    def test_pet_event_and_hook(self) -> None:
        status, _headers, data = self.request(
            "POST",
            "/v1/pet/event",
            {"tool": "codex", "event": "done", "play": False},
        )
        self.assertEqual(status, 200)
        payload = json.loads(data)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["event"], "done")
        self.assertEqual(payload["backend"], "mock")
        self.assertGreater(payload["bytes"], 0)
        self.assertFalse(payload["played"])
        self.assertNotIn("audio_base64", payload)

        status, _headers, data = self.request(
            "POST",
            "/v1/pet/event",
            {"tool": "opencode", "event": "error", "play": False, "audio": True},
        )
        self.assertEqual(status, 200)
        self.assertIn("audio_base64", json.loads(data))

        status, _headers, data = self.request(
            "POST",
            "/v1/pet/hook/claude-code?play=0",
            raw=json.dumps({"hook_event_name": "Stop"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        self.assertEqual(status, 200)
        payload = json.loads(data)
        self.assertEqual(payload["event"], "done")
        self.assertFalse(payload["played"])

        status, _headers, data = self.request("GET", "/v1/pet/hook/opencode?event=error&play=0")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(data)["event"], "error")

    def test_pet_speech_toggle(self) -> None:
        """接入插件后一键开启语音输出：切换即试播，事件默认播放跟随开关。"""
        status, _headers, data = self.request("GET", "/v1/pet/speech")
        self.assertEqual(status, 200)
        switches = json.loads(data)["data"]
        self.assertEqual(
            set(switches), {"openai", "trae", "vpet", "cc-switch", "generic", "coopanion"}
        )
        self.assertFalse(any(switches.values()))

        with mock.patch("voiceforge.server.petbridge.play_bytes", return_value=True) as play:
            status, _headers, data = self.request(
                "POST", "/v1/pet/speech", {"adapter": "vpet", "enabled": True}
            )
            self.assertEqual(status, 200, data)
            payload = json.loads(data)
            self.assertTrue(payload["enabled"])
            self.assertTrue(payload["played"])
            self.assertGreater(payload["bytes"], 0)
            play.assert_called_once()

            # 没显式传 play 的事件也跟着开关出声
            status, _headers, data = self.request(
                "POST", "/v1/pet/event", {"tool": "vpet", "event": "done"}
            )
            self.assertEqual(status, 200)
            self.assertTrue(json.loads(data)["played"])

        status, _headers, data = self.request("GET", "/v1/pet/adapters")
        vpet = next(item for item in json.loads(data)["data"] if item["id"] == "vpet")
        self.assertTrue(vpet["speech"]["enabled"])

        status, _headers, _data = self.request(
            "POST", "/v1/pet/speech", {"adapter": "no-such", "enabled": True}
        )
        self.assertEqual(status, 404)

    def test_pet_speech_preview_failure_keeps_switch_off(self) -> None:
        """试播失败时不落盘，避免用户以为开关已经生效。"""
        from voiceforge.store import VoiceError

        with mock.patch("voiceforge.server.App.speak", side_effect=VoiceError("合成失败")):
            status, _headers, data = self.request(
                "POST", "/v1/pet/speech", {"adapter": "trae", "enabled": True}
            )
        self.assertEqual(status, 400, data)
        self.assertIn("未开启", json.loads(data)["error"]["message"])

        status, _headers, data = self.request("GET", "/v1/pet/speech")
        self.assertFalse(json.loads(data)["data"]["trae"])

    def test_pet_speech_returns_audio_when_system_play_fails(self) -> None:
        """服务端放不出声时带回归音频，页面可退回浏览器播放。"""
        with mock.patch("voiceforge.server.petbridge.play_bytes", return_value=False):
            status, _headers, data = self.request(
                "POST", "/v1/pet/speech", {"adapter": "openai", "enabled": True}
            )
        payload = json.loads(data)
        self.assertEqual(status, 200, data)
        self.assertFalse(payload["played"])
        self.assertTrue(payload.get("audio_base64"))

    def test_trae_plugin_download_bakes_request_host(self) -> None:
        """技能包里的 TTS 地址必须来自本次请求的 Host，下载到哪台电脑都能直接用。"""
        status, headers, data = self.request("GET", "/v1/pet/trae/plugin.zip")
        self.assertEqual(status, 200, data)
        self.assertIn("application/zip", headers["content-type"])
        self.assertIn("voiceforge-pet-skill.zip", headers["content-disposition"])
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            names = archive.namelist()
            config = json.loads(archive.read("resources/config.json").decode("utf-8"))
            skill = archive.read("SKILL.md").decode("utf-8")
        self.assertIn("SKILL.md", names)
        self.assertIn("resources/speak.py", names)
        self.assertEqual(config["base_url"], f"http://127.0.0.1:{self.port}")
        self.assertEqual(config["api_key"], "voiceforge")
        self.assertIn("speak.py", skill)

    def test_trae_plugin_install_enables_speech(self) -> None:
        with mock.patch(
            "voiceforge.traeplugin.install",
            return_value={"ok": True, "path": "C:/tmp/skills/voiceforge-pet", "base_url": "http://127.0.0.1:1"},
        ) as install:
            status, _headers, data = self.request("POST", "/v1/pet/trae/install", {})
        self.assertEqual(status, 200, data)
        payload = json.loads(data)
        self.assertTrue(payload["ok"])
        self.assertTrue(payload["switches"]["trae"])
        install.assert_called_once()

        status, _headers, data = self.request("GET", "/v1/pet/speech")
        self.assertTrue(json.loads(data)["data"]["trae"])

    def test_pet_packages_expose_all_targets(self) -> None:
        status, _headers, data = self.request("GET", "/v1/pet/packages")
        self.assertEqual(status, 200, data)
        payload = json.loads(data)
        self.assertEqual(
            [item["target"] for item in payload["data"]],
            ["openai", "vpet", "my-neuro", "coopanion", "generic", "trae"],
        )
        openai = payload["data"][0]
        self.assertEqual(openai["api_base"], f"http://127.0.0.1:{self.port}/v1")
        self.assertTrue(openai["download_url"].endswith("/v1/pet/package.zip?target=openai"))

    def test_pet_package_zip_writes_request_host(self) -> None:
        """插件包里的地址来自本次请求 Host；换电脑后 install.py 会重新探测。"""
        status, headers, data = self.request("GET", "/v1/pet/package.zip?target=generic")
        self.assertEqual(status, 200, data)
        self.assertIn("application/zip", headers["content-type"])
        self.assertIn("voiceforge-pet-generic.zip", headers["content-disposition"])
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            names = archive.namelist()
            pet = json.loads(archive.read("voiceforge-pet.json").decode("utf-8"))
            config = json.loads(archive.read("config.json").decode("utf-8"))
            installer = archive.read("install.py").decode("utf-8")
        self.assertIn("speak.py", names)
        self.assertIn("install.py", names)
        self.assertEqual(pet["api_base"], f"http://127.0.0.1:{self.port}/v1")
        self.assertEqual(config["profile"], "generic")
        self.assertIn('TARGET = "generic"', installer)

    def test_pet_package_install_rejects_unknown_target(self) -> None:
        status, _headers, data = self.request("POST", "/v1/pet/package/install", {"target": "nope"})
        self.assertEqual(status, 400)
        self.assertIn("openai", json.loads(data)["error"]["message"])

    def test_pet_package_install_enables_matching_switch(self) -> None:
        with mock.patch(
            "voiceforge.petpack.install",
            return_value={"ok": True, "target": "openai", "dir": "C:/tmp/adapters/openai"},
        ) as install:
            status, _headers, data = self.request(
                "POST", "/v1/pet/package/install", {"target": "airi"}
            )
        self.assertEqual(status, 200, data)
        payload = json.loads(data)
        self.assertTrue(payload["switches"]["openai"])
        install.assert_called_once()
        self.assertEqual(install.call_args[0][1], "openai")

        status, _headers, data = self.request("GET", "/v1/pet/speech")
        self.assertTrue(json.loads(data)["data"]["openai"])

    def test_asr_status_endpoint(self) -> None:
        """插件和页面靠 /v1/asr 判断「听」是否可用。"""
        status, _headers, data = self.request("GET", "/v1/asr")
        self.assertEqual(status, 200, data)
        payload = json.loads(data)
        self.assertIn("enabled", payload["data"])
        self.assertIn("reachable", payload["data"])
        self.assertTrue(payload["guide"])
        self.assertIn("enable_command", payload)
        self.assertIn("log", payload)

    def test_transcribe_without_asr_gives_actionable_hint(self) -> None:
        from voiceforge.multipart import encode_form

        body, content_type = encode_form({}, [("file", "a.wav", b"RIFF" + b"\0" * 100)])
        with mock.patch("voiceforge.server.proxy_transcribe", side_effect=RuntimeError("连不上 ASR")):
            status, _headers, data = self.request(
                "POST", "/v1/audio/transcriptions", raw=body, headers={"Content-Type": content_type}
            )
        self.assertEqual(status, 503, data)
        hint = json.loads(data)["error"]["hint"]
        self.assertIn("未启用", hint)

    def test_compat_tts_get(self) -> None:
        text = urllib.parse.quote("你好呀")
        status, headers, data = self.request("GET", f"/tts?text={text}&voice=alloy&format=wav")
        self.assertEqual(status, 200, data)
        self.assertEqual(headers["content-type"], "audio/wav")
        self.assertTrue(data.startswith(b"RIFF"))

    def test_compat_tts_form(self) -> None:
        body = urllib.parse.urlencode(
            {"text": "你好", "speaker": "alloy", "media_type": "wav", "rate": "+5%"}
        ).encode("utf-8")
        status, headers, data = self.request(
            "POST",
            "/api/tts",
            raw=body,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        self.assertEqual(status, 200, data)
        self.assertEqual(headers["content-type"], "audio/wav")
        self.assertTrue(data.startswith(b"RIFF"))

    def test_compat_voice_list(self) -> None:
        status, _headers, data = self.request("GET", "/voice")
        self.assertEqual(status, 200)
        payload = json.loads(data)
        self.assertTrue(payload["voices"])
        self.assertEqual(payload["voices"], payload["data"])
        self.assertTrue(payload["default"])

    def test_azure_ssml_compat(self) -> None:
        ssml = (
            '<speak version="1.0" xml:lang="zh-CN">'
            '<voice name="zh-CN-XiaoxiaoNeural">'
            '<prosody rate="+10%" pitch="+2Hz">你好，今天也要加油。</prosody>'
            "</voice></speak>"
        )
        status, headers, data = self.request(
            "POST",
            "/cognitiveservices/v1",
            raw=ssml.encode("utf-8"),
            headers={
                "Content-Type": "application/ssml+xml",
                "X-Microsoft-OutputFormat": "riff-24khz-16bit-mono-pcm",
            },
        )
        self.assertEqual(status, 200, data)
        self.assertEqual(headers["content-type"], "audio/wav")
        self.assertTrue(data.startswith(b"RIFF"))

    def test_elevenlabs_compat(self) -> None:
        status, headers, data = self.request(
            "POST", "/v1/text-to-speech/alloy", {"text": "你好"}
        )
        self.assertEqual(status, 200, data)
        self.assertIn(headers["content-type"], ("audio/wav", "audio/mpeg"))
        self.assertTrue(data)

    def test_compat_tts_requires_text(self) -> None:
        status, _headers, data = self.request("GET", "/tts?voice=alloy")
        self.assertEqual(status, 400)
        self.assertIn("text", json.loads(data)["error"]["message"])

    def test_import_then_speak_then_delete(self) -> None:
        wav = self.root / "ref.wav"
        wav.write_bytes(audio.tone_wav_bytes(2.0))
        status, _headers, data = self.request(
            "POST",
            "/v1/voices",
            {"name": "初音未来", "character": "初音未来", "reference": str(wav), "consent": True, "ref_text": "你好"},
        )
        self.assertEqual(status, 201, data)
        profile = json.loads(data)
        self.assertEqual(profile["kind"], "reference")
        self.assertTrue(profile["ready"])

        status, _headers, data = self.request("GET", "/v1/voices")
        listing = json.loads(data)
        self.assertEqual(len(listing["data"]), 1)
        voice_id = listing["default"]

        status, headers, data = self.request(
            "POST", "/v1/audio/speech", {"input": "测试一下", "voice": voice_id}
        )
        self.assertEqual(status, 200)
        self.assertTrue(data.startswith(b"RIFF"))
        # GPT-SoVITS 连不上，降级到 mock 并带上说明
        self.assertTrue(headers.get("x-voiceforge-note"))

        status, _headers, data = self.request("GET", f"/v1/voices/{urllib.parse.quote(voice_id)}/preview")
        self.assertEqual(status, 200)
        self.assertTrue(data.startswith(b"RIFF"))

        status, _headers, _data = self.request(
            "PATCH", f"/v1/voices/{urllib.parse.quote(voice_id)}", {"params": {"pitch": 5}}
        )
        self.assertEqual(status, 200)

        status, _headers, _data = self.request("DELETE", f"/v1/voices/{urllib.parse.quote(voice_id)}")
        self.assertEqual(status, 200)
        status, _headers, data = self.request("GET", "/v1/voices")
        self.assertEqual(json.loads(data)["data"], [])

    def test_upload_multipart(self) -> None:
        from voiceforge.multipart import encode_form

        wav = audio.tone_wav_bytes(2.0)
        body, content_type = encode_form(
            {"name": "上传音色", "consent": "true", "character": "测试角色"},
            [("reference", "ref.wav", wav)],
        )
        status, _headers, data = self.request(
            "POST", "/v1/voices/import/upload", raw=body, headers={"Content-Type": content_type}
        )
        self.assertEqual(status, 201, data)
        self.assertEqual(json.loads(data)["kind"], "reference")

    def test_convert_requires_rvc(self) -> None:
        from voiceforge.multipart import encode_form

        body, content_type = encode_form({"voice": "x"}, [("file", "in.wav", audio.tone_wav_bytes(1.0))])
        status, _headers, data = self.request(
            "POST", "/convert", raw=body, headers={"Content-Type": content_type}
        )
        self.assertEqual(status, 503)
        self.assertIn("RVC", json.loads(data)["error"]["message"])

    def test_convert_reference_voice_uses_asr(self) -> None:
        from voiceforge.multipart import encode_form

        wav = self.root / "ref.wav"
        wav.write_bytes(audio.tone_wav_bytes(2.0))
        status, _headers, data = self.request(
            "POST",
            "/v1/voices",
            {"name": "参考音色", "reference": str(wav), "consent": True},
        )
        self.assertEqual(status, 201, data)
        voice_id = json.loads(data)["id"]

        body, content_type = encode_form({"voice": voice_id}, [("file", "in.wav", audio.tone_wav_bytes(1.0))])
        with mock.patch("voiceforge.server.proxy_transcribe", return_value={"text": "你好呀"}):
            status, headers, data = self.request(
                "POST", "/convert", raw=body, headers={"Content-Type": content_type}
            )
        self.assertEqual(status, 200, data)
        self.assertTrue(data.startswith(b"RIFF"))
        self.assertEqual(headers["x-voiceforge-convert-mode"], "reference")
        self.assertEqual(urllib.parse.unquote(headers["x-voiceforge-transcript"]), "你好呀")

    def test_voice_match_and_reuse_rvc(self) -> None:
        from voiceforge.multipart import encode_form

        pth = self.root / "miku.pth"
        pth.write_bytes(b"PK\x03\x04" + b"\0" * (1 << 20))
        index = self.root / "miku.index"
        index.write_bytes(b"IwFl" + b"\0" * 70000)
        wav = self.root / "miku.wav"
        wav.write_bytes(audio.tone_wav_bytes(2.0))
        status, _headers, data = self.request(
            "POST",
            "/v1/voices",
            {
                "name": "Miku 测试",
                "model": str(pth),
                "index": str(index),
                "reference": str(wav),
                "consent": True,
            },
        )
        self.assertEqual(status, 201, data)
        profile = json.loads(data)
        self.assertEqual(profile["kind"], "rvc")

        query = urllib.parse.quote("miku.wav")
        status, _headers, data = self.request("GET", f"/v1/voices/match?q={query}")
        self.assertEqual(status, 200)
        matched = json.loads(data)["data"]
        self.assertEqual(matched[0]["id"], profile["id"])
        self.assertTrue(matched[0]["has_rvc"])

        body, content_type = encode_form(
            {"name": "复用音色", "consent": "true", "reuse": profile["id"]},
            [("reference", "new.wav", audio.tone_wav_bytes(2.0))],
        )
        status, _headers, data = self.request(
            "POST", "/v1/voices/import/upload", raw=body, headers={"Content-Type": content_type}
        )
        self.assertEqual(status, 201, data)
        reused = json.loads(data)
        self.assertEqual(reused["kind"], "rvc")
        self.assertTrue(reused["files"]["model_pth"])

    def test_bad_json(self) -> None:
        status, _headers, data = self.request(
            "POST", "/v1/audio/speech", raw=b"{oops", headers={"Content-Type": "application/json"}
        )
        self.assertEqual(status, 400)

    def test_ui_page_and_assets(self) -> None:
        status, headers, data = self.request("GET", "/ui")
        self.assertEqual(status, 200)
        self.assertIn("text/html", headers["content-type"])
        self.assertIn("Voiceforge".encode("utf-8"), data)

        for name in ("style.css", "app.js", "favicon.svg"):
            status, headers, data = self.request("GET", f"/ui/{name}")
            self.assertEqual(status, 200, name)
            self.assertTrue(data, name)
        status, headers, _data = self.request("GET", "/ui/app.js")
        self.assertIn("javascript", headers["content-type"])

        # 浏览器直接打开根路径时跳到调试页面，脚本/客户端仍拿到 JSON 帮助
        status, headers, _data = self.request("GET", "/", headers={"Accept": "text/html"})
        self.assertEqual(status, 302)
        self.assertEqual(headers["location"], "/ui")
        status, _headers, data = self.request("GET", "/")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(data)["service"], "voiceforge")

    def test_pet_manifest(self) -> None:
        status, _headers, data = self.request("GET", "/v1/pet/manifest")
        self.assertEqual(status, 200)
        payload = json.loads(data)
        self.assertEqual(payload["service"], "voiceforge")
        self.assertTrue(payload["openai"]["base_url"].endswith("/v1"))
        self.assertIn(f":{self.port}/v1", payload["openai"]["base_url"])
        for key in ("tts", "stt", "voice_clone", "voice_convert", "voices", "pet_event", "pet_hook", "pet_tools"):
            self.assertIn(key, payload["capabilities"])
        self.assertTrue(payload["ui"].endswith("/ui"))

    def test_pet_adapters(self) -> None:
        status, _headers, data = self.request("GET", "/v1/pet/adapters")
        self.assertEqual(status, 200)
        payload = json.loads(data)
        ids = [item["id"] for item in payload["data"]]
        self.assertIn("trae", ids)
        self.assertIn("openai", ids)
        self.assertIn("cc-switch", ids)
        cc_switch = next(item for item in payload["data"] if item["id"] == "cc-switch")
        self.assertEqual([mode["id"] for mode in cc_switch["modes"]], ["hook", "event", "openai"])
        trae = next(item for item in payload["data"] if item["id"] == "trae")
        self.assertEqual([mode["id"] for mode in trae["modes"]], ["custom_tts", "skill_tool", "voice_input"])
        self.assertTrue(trae["endpoints"]["tts"]["url"].endswith("/v1/audio/speech"))
        self.assertTrue(trae["plugin"]["install_url"].endswith("/v1/pet/trae/install"))
        self.assertTrue(trae["plugin"]["download_url"].endswith("/v1/pet/trae/plugin.zip"))

        status, _headers, data = self.request("GET", "/v1/pet/adapters/trae")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(data)["data"]["id"], "trae")

        status, _headers, data = self.request("GET", "/v1/pet/adapters/unknown")
        self.assertEqual(status, 404)
        self.assertIn("找不到接入方式", json.loads(data)["error"]["message"])



class AuthTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg = AppConfig(data_dir=str(Path(self.tmp.name) / "data"))
        self.cfg.server.token = "secret"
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

    def request(self, method: str, path: str, payload=None, headers=None):
        body = None
        hdrs = dict(headers or {})
        if payload is not None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            hdrs["Content-Type"] = "application/json"
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=15)
        conn.request(method, path, body=body, headers=hdrs)
        response = conn.getresponse()
        data = response.read()
        status = response.status
        conn.close()
        return status, data

    def test_write_requires_token(self) -> None:
        status, _data = self.request("POST", "/v1/voices", {"name": "x", "consent": True})
        self.assertEqual(status, 401)
        status, _data = self.request("POST", "/v1/audio/speech", {"input": "hi"})
        self.assertEqual(status, 401)
        status, _data = self.request(
            "POST", "/v1/audio/speech", {"input": "hi"}, headers={"Authorization": "Bearer secret"}
        )
        self.assertEqual(status, 200)
        # GET 不要求 token，方便面板/桌宠探测
        status, _data = self.request("GET", "/health")
        self.assertEqual(status, 200)


if __name__ == "__main__":
    unittest.main()
