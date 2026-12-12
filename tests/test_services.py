"""引擎监管与安装流程测试：用假引擎脚本验证启停、跳过与状态，不依赖真模型。"""

from __future__ import annotations

import json
import socket
import tempfile
import time
import unittest
from pathlib import Path

from voiceforge import installer
from voiceforge.config import AppConfig, EngineConfig
from voiceforge.services import ServiceManager, wait_port

FAKE_ENGINE = """
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer

port = int(sys.argv[1])


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Length", "2")
        self.end_headers()
        self.wfile.write(b"ok")

    def log_message(self, *args):
        pass


HTTPServer(("127.0.0.1", port), Handler).serve_forever()
"""


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def port_open(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.5):
            return True
    except OSError:
        return False


class EngineSupervisorTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.port = free_port()
        self.dir = self.root / "fake-engine"
        self.dir.mkdir()
        (self.dir / "server.py").write_text(FAKE_ENGINE, encoding="utf-8")
        self.cfg = AppConfig(data_dir=str(self.root / "data"))
        self.cfg.engines = {
            "fake": EngineConfig(
                dir=str(self.dir), scripts=["server.py"], args=[str(self.port)],
                port=self.port, url=f"http://127.0.0.1:{self.port}", startup_timeout=30.0,
            )
        }
        self.manager = ServiceManager(self.cfg)

    def tearDown(self) -> None:
        self.manager.close()
        self.tmp.cleanup()

    def test_start_then_stop(self) -> None:
        results = self.manager.start(wait=True)
        self.assertEqual(results[0]["state"], "running", results)
        self.assertTrue(port_open(self.port))
        self.assertEqual(self.manager.status()[0]["state"], "running")
        self.assertIsNotNone(self.manager.status()[0]["pid"])

        stopped = self.manager.stop()
        self.assertEqual(stopped[0]["state"], "stopped")
        time.sleep(0.5)
        self.assertFalse(port_open(self.port))

    def test_reuse_running_port(self) -> None:
        self.manager.start(wait=True)
        other = ServiceManager(self.cfg)
        try:
            results = other.start(wait=True)
            self.assertEqual(results[0]["state"], "running")
            self.assertIn("复用", results[0]["message"])
            self.assertNotIn("fake", other.procs)  # 没重复拉起
        finally:
            other.close()

    def test_missing_engine_is_skipped(self) -> None:
        # 用没人监听的端口，免得本机真装了引擎时把这条用例测成 running
        self.cfg.backend.gptsovits_url = f"http://127.0.0.1:{free_port()}"
        self.cfg.engines = {"gptsovits": EngineConfig(dir=str(self.root / "not-here"), scripts=["api_v2.py"])}
        manager = ServiceManager(self.cfg)
        try:
            results = manager.start(names=["gptsovits"], wait=True)
            self.assertEqual(results[0]["state"], "not_installed")
            self.assertIn("engines", results[0]["message"])
        finally:
            manager.close()

    def test_dead_process_reports_failure_fast(self) -> None:
        (self.dir / "server.py").write_text("import sys\nsys.exit(3)\n", encoding="utf-8")
        started = time.monotonic()
        results = self.manager.start(wait=True)
        elapsed = time.monotonic() - started
        self.assertEqual(results[0]["state"], "failed")
        self.assertLess(elapsed, 10.0)  # 进程退出要立刻返回，而不是干等 30 秒
        self.assertTrue((self.cfg.work_dir / "engine-logs" / "fake.log").exists())

    def test_wait_port_false_for_closed_port(self) -> None:
        self.assertFalse(wait_port(f"http://127.0.0.1:{free_port()}", 1.0))


class InstallerTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.cfg = AppConfig(data_dir=str(self.root / "data"))
        self.cfg.server.port = 8799

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_adapter_pack_vpet(self) -> None:
        pack = installer.adapter_pack(self.cfg, "vpet")
        self.assertEqual(pack["Provider"], "OpenAI")
        self.assertEqual(pack["OpenAI"]["BaseUrl"], "http://127.0.0.1:8799/v1")
        self.assertEqual(pack["OpenAI"]["Model"], "voiceforge")

    def test_adapter_pack_coopanion(self) -> None:
        pack = installer.adapter_pack(self.cfg, "coopanion")
        self.assertEqual(pack["B_convert_bridge"]["url"], "http://127.0.0.1:8799/convert")

    def test_adapter_pack_trae(self) -> None:
        pack = installer.adapter_pack(self.cfg, "trae")
        self.assertEqual(pack["id"], "trae")
        self.assertEqual([mode["id"] for mode in pack["modes"]], ["custom_tts", "skill_tool", "voice_input"])
        self.assertEqual(pack["config"]["base_url"], "http://127.0.0.1:8799/v1")
        self.assertEqual(pack["_调试页"], "http://127.0.0.1:8799/ui")

    def test_write_adapter_pack(self) -> None:
        path = installer.write_adapter_pack(self.cfg, "airi", voice="小助手")
        self.assertTrue(path.exists())
        saved = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(saved["voice"], "小助手")
        self.assertEqual(saved["base_url"], "http://127.0.0.1:8799/v1")

    def test_patch_vpet_settings(self) -> None:
        target = self.root / "settings.json"
        target.write_text(
            json.dumps({"Provider": "Free", "OpenAI": {"ApiKey": "", "BaseUrl": "", "Format": "mp3"}}),
            encoding="utf-8",
        )
        result = installer.patch_vpet_settings(self.cfg, voice="小助手", path=target)
        self.assertTrue(result["ok"])
        saved = json.loads(target.read_text(encoding="utf-8"))
        self.assertEqual(saved["Provider"], "OpenAI")
        self.assertEqual(saved["OpenAI"]["BaseUrl"], "http://127.0.0.1:8799/v1")
        self.assertEqual(saved["OpenAI"]["Voice"], "小助手")
        self.assertFalse(saved["EnableCache"])
        self.assertFalse(saved["TextFilter"]["SquareBracket"])
        self.assertTrue(Path(result["backup"]).exists())

    def test_patch_missing_settings(self) -> None:
        result = installer.patch_vpet_settings(self.cfg, path=self.root / "nope.json")
        self.assertFalse(result["ok"])
        self.assertIn("没找到", result["message"])


if __name__ == "__main__":
    unittest.main()
