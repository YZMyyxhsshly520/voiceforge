"""本地 ASR 桥接服务：FunASR SenseVoice 提供 OpenAI 兼容的 /v1/audio/transcriptions。

它跑在装了 funasr 的那个推理环境里（默认是 GPT-SoVITS 的 venv），
由 voiceforge 在「启用 ASR」后自动拉起；桌宠只需要把语音输入指向 voiceforge 的 8765。

手动启动：
  D:/voiceforge-engines/venv/Scripts/python.exe tools/asr_server.py --port 9883
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import threading
import traceback
from email.parser import BytesParser
from email.policy import default as email_policy
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
# 模型缓存要放 ASCII 路径：sentencepiece 读不了中文目录名，会报 NOT_FOUND
_cache_root = os.environ.get("LOCALAPPDATA") or str(PROJECT_ROOT / "data")
os.environ.setdefault("MODELSCOPE_CACHE", str(Path(_cache_root) / "voiceforge" / "asr" / "modelscope"))
os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")

STATE = {"model": None, "loading": False, "error": ""}
LOCK = threading.Lock()


def get_model():
    """首次请求时加载 SenseVoiceSmall；模型会缓存到 data/asr 下，之后离线可用。"""
    if STATE["model"] is not None:
        return STATE["model"]
    with LOCK:
        if STATE["model"] is None:
            STATE["loading"] = True
            try:
                from funasr import AutoModel

                STATE["model"] = AutoModel(
                    model="iic/SenseVoiceSmall",
                    device="cpu",
                    disable_update=True,
                )
                STATE["error"] = ""
            finally:
                STATE["loading"] = False
    return STATE["model"]


def transcribe(path: str, language: str = "auto") -> str:
    model = get_model()
    result = model.generate(
        input=path,
        cache={},
        language=language or "auto",
        use_itn=True,
        batch_size_s=60,
        merge_vad=True,
        merge_length_s=15,
    )
    text = ""
    if result:
        raw = result[0].get("text", "")
        try:
            from funasr.utils.postprocess_utils import rich_transcription_postprocess

            text = rich_transcription_postprocess(raw)
        except Exception:  # noqa: BLE001 后处理失败就用原始文本
            text = raw
    return str(text).strip()


def parse_multipart(body: bytes, content_type: str):
    fields: dict[str, str] = {}
    files: list[tuple[str, bytes]] = []
    if "multipart/form-data" not in content_type:
        return fields, files
    raw = b"Content-Type: " + content_type.encode("utf-8") + b"\r\nMIME-Version: 1.0\r\n\r\n" + body
    message = BytesParser(policy=email_policy).parsebytes(raw)
    for part in message.iter_parts():
        name = part.get_param("name", header="content-disposition") or ""
        filename = part.get_filename()
        payload = part.get_payload(decode=True) or b""
        if filename:
            files.append((filename, payload))
        else:
            fields[name] = payload.decode("utf-8", "replace")
    return fields, files


class Handler(BaseHTTPRequestHandler):
    server_version = "voiceforge-asr/0.1"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        print("%s - %s" % (self.address_string(), fmt % args), flush=True)

    def _send(self, status: int, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, status: int, payload) -> None:
        self._send(status, json.dumps(payload, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

    def do_OPTIONS(self):
        self._send(204, b"", "text/plain")

    def do_GET(self):
        if self.path.split("?")[0] in ("/health", "/"):
            self._json(
                200,
                {
                    "ok": True,
                    "model": "iic/SenseVoiceSmall",
                    "loaded": STATE["model"] is not None,
                    "loading": STATE["loading"],
                    "error": STATE["error"],
                },
            )
            return
        self._json(404, {"error": "没有这个接口：%s" % self.path})

    def do_POST(self):
        if self.path.split("?")[0] not in ("/v1/audio/transcriptions", "/transcribe"):
            self._json(404, {"error": "没有这个接口：%s" % self.path})
            return
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            self._json(400, {"error": "空请求体"})
            return
        body = self.rfile.read(length)
        try:
            fields, files = parse_multipart(body, self.headers.get("Content-Type", ""))
            if not files:
                self._json(400, {"error": "缺少音频文件（字段名 file）"})
                return
            filename, payload = files[0]
            suffix = Path(filename or "audio.wav").suffix or ".wav"
            handle = tempfile.NamedTemporaryFile(suffix=suffix, delete=False)
            handle.write(payload)
            handle.close()
            try:
                text = transcribe(handle.name, fields.get("language", "auto"))
            finally:
                try:
                    os.unlink(handle.name)
                except OSError:
                    pass
        except Exception as exc:  # noqa: BLE001 把异常回给调用方
            traceback.print_exc()
            STATE["error"] = "%s: %s" % (type(exc).__name__, exc)
            self._json(500, {"error": STATE["error"]})
            return
        self._json(200, {"text": text, "model": "iic/SenseVoiceSmall"})


def main() -> int:
    parser = argparse.ArgumentParser(description="FunASR SenseVoice ASR 服务")
    parser.add_argument("--port", type=int, default=9883)
    parser.add_argument("--host", default="127.0.0.1")
    args = parser.parse_args()
    httpd = ThreadingHTTPServer((args.host, args.port), Handler)
    httpd.daemon_threads = True
    print("ASR 服务已启动：http://%s:%s/v1/audio/transcriptions" % (args.host, args.port), flush=True)
    threading.Thread(target=get_model, daemon=True).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
