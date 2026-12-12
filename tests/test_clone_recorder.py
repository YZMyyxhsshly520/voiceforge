"""用真实录音（m4a）验证克隆上传、权重匹配与参考音色转换，以及 ASR 自启行为。

录音文件放在 tests/fixtures/recorder.m4a，取自系统录音机导出的 m4a，
用来确认 m4a 能直接走「拖入音频 → 建档 → 匹配/复用 → 参考音色转换」整条链路。
"""

from __future__ import annotations

import http.client
import json
import tempfile
import threading
import unittest
import urllib.parse
from pathlib import Path
from unittest import mock

from voiceforge import audio, cli, importer
from voiceforge.config import AppConfig
from voiceforge.multipart import encode_form
from voiceforge.server import serve

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "recorder.m4a"
RECORDER_NAME = "录音机-20261212-1738.m4a"


class RecorderFixtureTest(unittest.TestCase):
    """录音文件本身要能被当作参考音频接受。"""

    def test_fixture_is_supported_audio(self) -> None:
        self.assertTrue(FIXTURE.is_file(), f"缺少测试录音：{FIXTURE}")
        self.assertTrue(audio.is_audio_name(FIXTURE.name))
        info = audio.probe_audio(FIXTURE)
        self.assertEqual(info["format"], "m4a")
        self.assertEqual(info["bytes"], FIXTURE.stat().st_size)

    def test_fixture_passes_reference_check(self) -> None:
        info = importer.check_reference_file(FIXTURE)
        self.assertEqual(info["format"], "m4a")


class RecorderCloneHttpTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.cfg = AppConfig(data_dir=str(self.root / "data"))
        self.cfg.backend.gptsovits_url = "http://127.0.0.1:1"
        self.cfg.backend.rvc_url = "http://127.0.0.1:1"
        # 参考音色重合成时不要连 Edge，测试只用 mock 后端出提示音
        self.cfg.backend.edge_enabled = False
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
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20)
        conn.request(method, path, body=body, headers=hdrs)
        response = conn.getresponse()
        data = response.read()
        result = (response.status, {k.lower(): v for k, v in response.getheaders()}, data)
        conn.close()
        return result

    def upload(self, fields: dict, filename: str = RECORDER_NAME):
        body, content_type = encode_form(fields, [("reference", filename, FIXTURE.read_bytes())])
        return self.request(
            "POST", "/v1/voices/import/upload", raw=body, headers={"Content-Type": content_type}
        )

    def test_upload_recorder_without_name_uses_filename(self) -> None:
        status, _headers, data = self.upload({"consent": "true"})
        self.assertEqual(status, 201, data)
        profile = json.loads(data)
        # 名称留空时用音频文件名推导，和调试台的自动填名一致
        self.assertEqual(profile["name"], Path(RECORDER_NAME).stem)
        self.assertEqual(profile["kind"], "reference")
        self.assertEqual(profile["files"]["ref_audio"], "ref.m4a")
        self.assertTrue(profile["ready"])

    def test_uploaded_recorder_is_matched_by_filename(self) -> None:
        status, _headers, data = self.upload({"consent": "true"})
        self.assertEqual(status, 201, data)
        voice_id = json.loads(data)["id"]

        query = urllib.parse.quote(RECORDER_NAME)
        status, _headers, data = self.request("GET", f"/v1/voices/match?q={query}")
        self.assertEqual(status, 200)
        matched = json.loads(data)["data"]
        self.assertTrue(matched)
        self.assertEqual(matched[0]["id"], voice_id)
        self.assertTrue(matched[0]["has_reference"])
        self.assertFalse(matched[0]["has_rvc"])

    def test_recorder_reuses_matched_rvc_weights(self) -> None:
        pth = self.root / "recorder-rvc.pth"
        pth.write_bytes(b"PK\x03\x04" + b"\0" * (1 << 20))
        index = self.root / "recorder-rvc.index"
        index.write_bytes(b"IwFl" + b"\0" * 70000)
        status, _headers, data = self.request(
            "POST",
            "/v1/voices",
            {"name": "录音机-20261212-1738", "model": str(pth), "index": str(index), "consent": True},
        )
        self.assertEqual(status, 201, data)
        source = json.loads(data)
        self.assertEqual(source["kind"], "rvc")

        # 放同一段录音、名称留空：命中已有 RVC 档案后应自动复制权重
        status, _headers, data = self.upload({"consent": "true", "reuse": source["id"]})
        self.assertEqual(status, 201, data)
        reused = json.loads(data)
        self.assertEqual(reused["kind"], "rvc")
        self.assertTrue(reused["files"]["model_pth"])
        self.assertTrue(reused["files"]["model_index"])
        self.assertTrue(reused["files"]["ref_audio"])

    def test_recorder_convert_falls_back_to_reference(self) -> None:
        status, _headers, data = self.upload({"consent": "true", "name": "录音机参考音色"})
        self.assertEqual(status, 201, data)
        voice_id = json.loads(data)["id"]

        body, content_type = encode_form({"voice": voice_id}, [("file", RECORDER_NAME, FIXTURE.read_bytes())])
        with mock.patch(
            "voiceforge.server.proxy_transcribe", return_value={"text": "今天也要一起加油"}
        ) as transcribe:
            status, headers, data = self.request(
                "POST", "/convert", raw=body, headers={"Content-Type": content_type}
            )
        self.assertEqual(status, 200, data)
        self.assertTrue(data.startswith(b"RIFF"))
        self.assertEqual(headers["x-voiceforge-convert-mode"], "reference")
        self.assertEqual(urllib.parse.unquote(headers["x-voiceforge-transcript"]), "今天也要一起加油")
        # 转写收到的就是原始 m4a 字节，确认录音格式没在入口被拦下
        sent = transcribe.call_args[0][1]
        self.assertEqual(len(sent), FIXTURE.stat().st_size)


class AsrAutoStartTest(unittest.TestCase):
    """ASR 的启用状态写进配置后要能随主服务自动拉起。"""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.config_path = self.root / "voiceforge.json"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_config_file_enables_asr_engine(self) -> None:
        self.config_path.write_text(
            json.dumps({"data_dir": str(self.root / "data"), "asr": {"enabled": True}}),
            encoding="utf-8",
        )
        cfg = AppConfig.load(self.config_path)
        self.assertTrue(cfg.engines["asr"].enabled)
        self.assertTrue(cfg.engines["asr"].autostart)

    def test_config_file_respects_manual_start(self) -> None:
        self.config_path.write_text(
            json.dumps(
                {"data_dir": str(self.root / "data"), "asr": {"enabled": True, "auto_start": False}}
            ),
            encoding="utf-8",
        )
        cfg = AppConfig.load(self.config_path)
        self.assertTrue(cfg.engines["asr"].enabled)
        self.assertFalse(cfg.engines["asr"].autostart)

    def test_disabled_asr_keeps_engine_off(self) -> None:
        self.config_path.write_text(
            json.dumps(
                {
                    "data_dir": str(self.root / "data"),
                    "asr": {"enabled": False},
                    "engines": {"asr": {"enabled": True, "autostart": True}},
                }
            ),
            encoding="utf-8",
        )
        cfg = AppConfig.load(self.config_path)
        self.assertFalse(cfg.engines["asr"].enabled)
        self.assertFalse(cfg.engines["asr"].autostart)

    def test_autostart_does_not_serialize_engines(self) -> None:
        """ASR 不该排在慢引擎后面：慢引擎要等 ASR 先起来。"""

        class SlowFirst:
            def __init__(self) -> None:
                self.asr_done = threading.Event()
                self.order: list[str] = []
                self.failed = ""

            def names(self) -> list[str]:
                return ["gptsovits", "asr"]

            def start(self, names=None, *, wait=True, force=False):
                name = (names or ["gptsovits"])[0]
                if name == "gptsovits":
                    # 串行实现会在这里等到超时，说明 ASR 被堵在后面
                    if not self.asr_done.wait(3):
                        self.failed = "慢引擎没有等到 ASR，启动被串行化了"
                        return [{"name": name, "state": "failed", "message": self.failed}]
                else:
                    self.asr_done.set()
                self.order.append(name)
                return [{"name": name, "state": "running", "message": "ok"}]

        manager = SlowFirst()
        with mock.patch("builtins.print"):
            cli._autostart_engines(manager)  # type: ignore[arg-type]
        self.assertEqual(manager.failed, "")
        self.assertEqual(manager.order, ["asr", "gptsovits"])

    def test_autostart_keeps_going_after_one_engine_fails(self) -> None:
        started: list[str] = []

        class Broken:
            def names(self) -> list[str]:
                return ["broken", "asr"]

            def start(self, names=None, *, wait=True, force=False):
                name = (names or ["broken"])[0]
                if name == "broken":
                    raise RuntimeError("引擎脚本不存在")
                started.append(name)
                return [{"name": name, "state": "running", "message": "ok"}]

        with mock.patch("builtins.print"):
            cli._autostart_engines(Broken())  # type: ignore[arg-type]
        self.assertEqual(started, ["asr"])


if __name__ == "__main__":
    unittest.main()
