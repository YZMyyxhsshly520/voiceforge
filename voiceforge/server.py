"""本机 HTTP 服务：对外只暴露一个 OpenAI 兼容的 TTS 和一组音色档案接口。

默认只监听 127.0.0.1，桌宠（my-neuro、AIRI、Coopanion 的其它插件）把它
当成「自定义 TTS 地址」填进去即可；需要局域网共享时改 server.host，并务必
配上 server.token。
"""

from __future__ import annotations

import base64
import json
import tempfile
import urllib.parse
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import audio, clone, importer, murmur, packs, speech, voicefx
from .backends import SynthEngine
from .backends.edge import EDGE_VOICES
from .catalog import CatalogError
from .config import AppConfig
from .models import VoiceProfile
from .multipart import parse_form
from .asr import proxy_transcribe
from .services import ServiceManager
from .store import VoiceError, VoiceStore

MAX_BODY_BYTES = 64 * 1024 * 1024
CORS_HEADERS = {
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Headers": "Authorization, Content-Type",
    "Access-Control-Allow-Methods": "GET, POST, PATCH, DELETE, OPTIONS",
}

HELP = {
    "service": "voiceforge",
    "usage": "把 base_url 指向 http://<host>:<port>/v1，即可作为 OpenAI 兼容 TTS 使用",
    "markup": "文本内嵌 [joy]/[sad]/[soft]/[excited]/[shy]/[angry]/[neutral] 切换情绪；[laugh]/[sigh]/[breath]/[cough]/[hum] 等副语言标记会被念出来或变成停顿",
    "sync": "stream_format=ndjson 的每句事件带 words[{text,start,end}]，可直接驱动字幕/Live2D 口型",
    "routes": {
        "GET /health": "健康检查与后端/引擎状态",
        "GET /v1/engines": "GPT-SoVITS / RVC 进程状态",
        "POST /v1/engines/start": "拉起 GPT-SoVITS(5000) 与 RVC(9881)：{names?,wait?}",
        "POST /v1/engines/stop": "结束本项目拉起的引擎进程",
        "GET /v1/models": "OpenAI 风格的模型列表（客户端探测用）",
        "POST /v1/audio/speech": "OpenAI 兼容语音合成：{model,input,voice,response_format,speed}；stream=true 可逐句流式返回",
        "POST /v1/audio/speech（stream）": "流式：stream_format=ndjson（每句一条 JSON+base64 wav+词级时间戳）或 pcm（裸 16-bit PCM）",
        "POST /v1/audio/transcriptions": "OpenAI 兼容语音识别（multipart: file + language，代理到本地 ASR）",
        "POST /v1/audio/plan": "只返回分句/停顿/语速/情绪计划，不合成音频（给 Live2D 口型同步）",
        "POST /v1/pet/murmur": "桌宠自言自语/吐槽：{event, speak?, voice?}，文本内嵌 [joy]/[laugh] 等标记",
        "GET /v1/pet/murmur": "列出可用的自言自语事件（idle/busy/night/tease…）",
        "GET /v1/personas": "角色语气预设：xiaoxiao / companion / lively / calm / cool",
        "GET /v1/voice-changers": "变声器预设：off/crisp/cute/deep/chipmunk/robot/radio/alien/whisper",
        "GET /v1/edge-voices": "Edge TTS 可选中文音色（本地引擎不可用时的拟人兜底）",
        "GET /v1/voice-packs": "社区音色包来源目录：?q= 会同时检索 GitHub/HuggingFace",
        "GET /v1/voices": "列出音色档案",
        "POST /v1/voices": "用 JSON 建档案（model/index/reference 可给本地路径或 URL）",
        "POST /v1/voices/import": "同上，语义更明确的别名",
        "POST /v1/voices/import/upload": "multipart 上传：model/index/reference 三个文件槽",
        "POST /v1/voices/clone": "输入角色名自动检索并建档：{query,accept_rights}",
        "GET /v1/voices/search?q=": "只检索不下载，返回候选",
        "GET /v1/voices/{ref}": "取单个音色档案",
        "PATCH /v1/voices/{ref}": "改描述/参数",
        "DELETE /v1/voices/{ref}": "删除音色",
        "GET /v1/voices/{ref}/preview?text=": "试听",
        "GET /v1/voices/{ref}/bundle": "导出音色包 zip",
        "POST /v1/voices/bundle": "导入音色包 zip",
        "POST /convert": "cortico RVC 插件兼容的变声接口（multipart）",
    },
}


SPEECH_OPTION_KEYS = (
    "humanize", "segment", "pause_scale", "volume", "temperature", "top_p",
    "top_k", "repetition_penalty", "speed_jitter", "fragment_interval",
    "text_split_method", "sample_steps", "max_chars", "min_chars", "trim_silence",
    "persona", "prosody", "emotion", "speed",
    "fx", "pitch_shift", "fx_jitter", "reverb_mix", "fast_start", "first_chars",
    "edge_voice", "edge_pitch", "emotion_strength", "oral", "voice_changer",
)


def _speech_options(body: dict) -> dict:
    """OpenAI 请求里允许带 voiceforge 专属人声参数，兼容 extra_body 嵌套。"""
    options: dict = {}
    for source in (body, body.get("extra_body"), body.get("voiceforge")):
        if isinstance(source, dict):
            for key in SPEECH_OPTION_KEYS:
                if source.get(key) is not None:
                    options[key] = source[key]
    return options


def _speed_value(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


class App:
    """把配置、档案库、合成引擎组装在一起，HTTP 层只管取用。"""

    def __init__(self, cfg: AppConfig, services: ServiceManager | None = None) -> None:
        self.cfg = cfg
        self.store = VoiceStore(cfg.voices_dir)
        self.engine = SynthEngine(cfg, self.store)
        self.services = services or ServiceManager(cfg)
        cfg.work_dir.mkdir(parents=True, exist_ok=True)

    # ---------- 音色解析 ----------

    def resolve_voice(self, ref: str | None) -> VoiceProfile:
        """空引用时用内置 Edge 晓晓；没有就退回第一个音色/临时 mock。"""
        if ref:
            return self.store.get(ref)
        profiles = self.store.list()
        if profiles:
            for profile in profiles:
                if profile.kind == "edge" or profile.params.get("edge_voice"):
                    return profile
            return profiles[0]
        return VoiceProfile(id="default", name="default", kind="mock")

    def speak(
        self,
        text: str,
        ref: str | None,
        fmt: str = "wav",
        speed: float | None = None,
        options: dict | None = None,
    ):
        profile = self.resolve_voice(ref)
        result = self.engine.synthesize(text, profile, speed, options)
        data, out_format = result.audio, result.format
        if fmt and fmt != out_format:
            converted = audio.transcode(data, out_format, fmt)
            if converted is not None:
                data, out_format = converted, fmt
            else:
                result.notes.append(f"没有 ffmpeg 可转 {fmt}，已返回 {out_format}")
        return data, out_format, result, profile

    def plan(self, text: str, ref: str | None, options: dict | None = None) -> dict:
        profile = self.resolve_voice(ref)
        return self.engine.plan(text, profile, options)

    def speak_stream(self, text: str, ref: str | None, speed: float | None = None, options: dict | None = None):
        """逐句产出 (StreamChunk, profile)，给 HTTP 流式接口和 CLI 共用。"""
        profile = self.resolve_voice(ref)
        for chunk in self.engine.synthesize_stream(text, profile, speed, options):
            yield chunk, profile


def _summarize(profile: VoiceProfile) -> dict:
    raw = profile.to_dict()
    raw.pop("sha256", None)
    raw["files"] = {k: v for k, v in profile.files.items()}
    raw["ready"] = profile.has_model() or profile.has_reference()
    return raw


def make_handler(app: App):
    class Handler(BaseHTTPRequestHandler):
        server_version = "voiceforge/0.1"
        protocol_version = "HTTP/1.1"

        # ---------- 基础工具 ----------

        def log_message(self, fmt: str, *args) -> None:  # 默认静音，CLI 想看得见时再打开
            return

        def _send(self, status: int, body: bytes, content_type: str, extra: dict | None = None) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            for key, value in CORS_HEADERS.items():
                self.send_header(key, value)
            for key, value in (extra or {}).items():
                self.send_header(key, value)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _json(self, payload, status: int = 200) -> None:
            body = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
            self._send(status, body, "application/json; charset=utf-8")

        def _error(self, status: int, message: str, hint: str = "") -> None:
            payload = {"error": {"message": message, "status": status}}
            if hint:
                payload["error"]["hint"] = hint
            self._json(payload, status)

        def _read_body(self) -> bytes:
            length = int(self.headers.get("Content-Length") or 0)
            if length > MAX_BODY_BYTES:
                raise VoiceError("请求体太大（上限 64 MB）")
            return self.rfile.read(length) if length else b""

        def _body_json(self) -> dict:
            raw = self._read_body()
            if not raw:
                return {}
            try:
                data = json.loads(raw.decode("utf-8"))
            except (json.JSONDecodeError, UnicodeDecodeError) as exc:
                raise VoiceError(f"请求体不是合法 JSON：{exc}") from exc
            if not isinstance(data, dict):
                raise VoiceError("请求体应为 JSON 对象")
            return data

        def _authorized(self) -> bool:
            token = app.cfg.server.token
            if not token:
                return True
            header = self.headers.get("Authorization") or ""
            if header.startswith("Bearer ") and header[7:].strip() == token:
                return True
            query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            return query.get("token", [""])[0] == token

        # ---------- 路由 ----------

        def do_OPTIONS(self) -> None:  # noqa: N802
            self._send(204, b"", "text/plain")

        def do_HEAD(self) -> None:  # noqa: N802
            self.do_GET()

        def do_GET(self) -> None:  # noqa: N802
            self._dispatch("GET")

        def do_POST(self) -> None:  # noqa: N802
            self._dispatch("POST")

        def do_PATCH(self) -> None:  # noqa: N802
            self._dispatch("PATCH")

        def do_DELETE(self) -> None:  # noqa: N802
            self._dispatch("DELETE")

        def _dispatch(self, method: str) -> None:
            parsed = urllib.parse.urlparse(self.path)
            segments = [urllib.parse.unquote(s) for s in parsed.path.strip("/").split("/") if s]
            query = urllib.parse.parse_qs(parsed.query)
            try:
                if method != "GET" and not self._authorized():
                    self._error(401, "缺少或错误的访问 token")
                    return
                self._route(method, segments, query)
            except VoiceError as exc:
                status = 404 if str(exc).startswith("找不到") else 400
                self._error(status, str(exc))
            except CatalogError as exc:
                self._error(502, f"检索失败：{exc}")
            except ValueError as exc:
                self._error(400, str(exc))
            except Exception as exc:  # 兜底：别让桌宠收到空响应
                self._error(500, f"服务内部错误：{exc}")

        def _route(self, method: str, seg: list[str], query: dict) -> None:
            # /health
            if seg == ["health"] and method == "GET":
                self._json(
                    {
                        "ok": True,
                        "voices": len(app.store.list()),
                        "backends": app.engine.status(),
                        "engines": app.services.status(),
                        "data_dir": str(app.cfg.voices_dir),
                    }
                )
                return
            if not seg:
                self._json(HELP)
                return
            if seg == ["v1", "engines"] and method == "GET":
                self._json({"data": app.services.status()})
                return
            if seg == ["v1", "engines", "start"] and method == "POST":
                body = self._body_json()
                names = body.get("names") or None
                self._json({"data": app.services.start(names, wait=bool(body.get("wait")), force=True)}, 202)
                return
            if seg == ["v1", "engines", "stop"] and method == "POST":
                body = self._body_json()
                self._json({"data": app.services.stop(body.get("names") or None)})
                return
            if seg == ["v1", "models"] and method == "GET":
                self._json({"object": "list", "data": [{"id": "voiceforge", "object": "model", "owned_by": "local"}]})
                return
            if seg == ["v1", "voice-packs"] and method == "GET":
                q = (query.get("q") or [""])[0].strip()
                self._json({"data": packs.search_packs(q, app.cfg)})
                return
            if seg == ["v1", "personas"] and method == "GET":
                self._json({"data": speech.persona_presets()})
                return
            if seg == ["v1", "edge-voices"] and method == "GET":
                self._json({"data": EDGE_VOICES, "enabled": app.engine.edge.available()})
                return
            if seg == ["v1", "voice-changers"] and method == "GET":
                self._json(
                    {
                        "data": voicefx.names(),
                        "current": app.cfg.speech.voice_changer,
                        "available": voicefx.available(),
                    }
                )
                return
            if seg == ["v1", "pet", "murmur"] and method == "GET":
                self._json({"data": murmur.event_list()})
                return
            if seg == ["v1", "pet", "murmur"] and method == "POST":
                self._murmur()
                return
            if seg in (["v1", "audio", "plan"], ["v1", "speech", "plan"]) and method == "POST":
                body = self._body_json()
                text = str(body.get("input") or body.get("text") or "").strip()
                if not text:
                    raise VoiceError("缺少 input（要分析的文本）")
                voice_ref = body.get("voice") or None
                if voice_ref and app.store.find(str(voice_ref)) is None:
                    voice_ref = None
                self._json({"data": app.plan(text, voice_ref, _speech_options(body))})
                return
            if seg == ["v1", "audio", "speech"] and method == "POST":
                self._speech(query)
                return
            if seg == ["v1", "audio", "transcriptions"] and method == "POST":
                self._transcribe()
                return
            if seg == ["convert"] and method == "POST":
                self._convert()
                return
            if seg[:2] == ["v1", "voices"]:
                self._voices(method, seg[2:], query)
                return
            self._error(404, f"没有这个接口：/{'/'.join(seg)}", "GET / 可以看到全部路由")

        # ---------- 语音识别（ASR 代理） ----------

        def _transcribe(self) -> None:
            fields, files = parse_form(self._read_body(), self.headers.get("Content-Type", ""))
            if not files:
                raise VoiceError("缺少音频文件（字段名 file）")
            part = files[0]
            try:
                payload = proxy_transcribe(app.cfg, part.data, part.filename or "audio.wav", fields.get("language", ""))
            except RuntimeError as exc:
                self._error(503, str(exc), "py -3.14 -m voiceforge asr enable --yes 可以一键启用本地识别")
                return
            self._json(payload)

        # ---------- 语音合成 ----------

        def _speech(self, query: dict | None = None) -> None:
            body = self._body_json()
            text = str(body.get("input") or body.get("text") or "").strip()
            if not text:
                raise VoiceError("缺少 input（要读的文本）")
            fmt = str(body.get("response_format") or "wav").lower()
            speed = body.get("speed")
            # 桌宠常把 voice 填成 alloy/nova 这类默认名，找不到就退回默认音色，别让请求失败
            voice_ref = body.get("voice") or None
            if voice_ref and app.store.find(str(voice_ref)) is None:
                voice_ref = None
            options = _speech_options(body)
            query = query or {}
            stream_flag = body.get("stream")
            if stream_flag is None:
                stream_flag = (query.get("stream") or ["0"])[0]
            if isinstance(stream_flag, str):
                stream = stream_flag.strip().lower() not in ("", "0", "false", "no", "off")
            else:
                stream = bool(stream_flag)
            stream_format = str(
                body.get("stream_format") or (query.get("stream_format") or [""])[0] or ""
            ).strip().lower()
            if stream:
                self._stream_speech(text, voice_ref, fmt, speed, options, stream_format)
                return

            if fmt == "pcm":
                data, _out_format, result, profile = app.speak(text, voice_ref, "wav", _speed_value(speed), options)
                converted = audio.wav_to_pcm(data)
                if converted is None and result.format == "wav":
                    info = audio.wav_info(data)
                    pcm = audio.transcode(data, "wav", "s16le")
                    if pcm is not None and info:
                        converted = (pcm, int(info["sample_rate"]), int(info["channels"]))
                if converted is None:
                    raise VoiceError("合成结果无法转成 PCM（需要 16-bit wav 或 ffmpeg）")
                pcm, rate, channels = converted
                self._send(
                    200,
                    pcm,
                    "audio/pcm",
                    {
                        "X-Voiceforge-Backend": result.backend,
                        "X-Voiceforge-Voice": urllib.parse.quote(profile.id),
                        "X-Voiceforge-Sample-Rate": str(rate),
                        "X-Voiceforge-Channels": str(channels),
                    },
                )
                return

            data, out_format, result, profile = app.speak(text, voice_ref, fmt, _speed_value(speed), options)
            mime = {"wav": "audio/wav", "mp3": "audio/mpeg", "opus": "audio/ogg", "flac": "audio/flac"}.get(
                out_format, "application/octet-stream"
            )
            self._send(
                200,
                data,
                mime,
                {
                    "X-Voiceforge-Backend": result.backend,
                    "X-Voiceforge-Voice": urllib.parse.quote(profile.id),
                    "X-Voiceforge-Persona": result.persona,
                    "X-Voiceforge-Emotion": result.emotion,
                    "X-Voiceforge-Segments": str(result.segments),
                    "X-Voiceforge-Words": str(len(result.word_timings)),
                    "X-Voiceforge-Note": urllib.parse.quote(" | ".join(result.notes)) if result.notes else "",
                },
            )

        def _murmur(self) -> None:
            """自言自语/吐槽：返回带标记的文本，可选直接合成音频。"""
            body = self._body_json()
            event = str(body.get("event") or "idle").strip().lower()
            context = body.get("context")
            data = murmur.murmur(
                event,
                seed=body.get("seed"),
                context=context if isinstance(context, dict) else None,
            )
            if body.get("speak"):
                voice_ref = body.get("voice") or None
                if voice_ref and app.store.find(str(voice_ref)) is None:
                    voice_ref = None
                options = _speech_options(body)
                options.setdefault("emotion", data["emotion"])
                wav, _fmt, result, profile = app.speak(
                    data["text"], voice_ref, "wav", _speed_value(body.get("speed")), options
                )
                data["audio"] = base64.b64encode(wav).decode("ascii")
                data["audio_format"] = "wav"
                data["backend"] = result.backend
                data["voice"] = profile.id
                data["notes"] = result.notes
            self._json({"data": data})

        # ---------- 流式合成 ----------

        def _write_stream_chunk(self, payload: bytes) -> None:
            """HTTP/1.1 chunked 编码的一帧。"""
            if not payload:
                return
            self.wfile.write(f"{len(payload):X}\r\n".encode("ascii") + payload + b"\r\n")
            self.wfile.flush()

        @staticmethod
        def _silence(rate: int, channels: int, pause: float) -> bytes:
            frames = max(0, int(rate * max(0.0, float(pause))))
            return b"\x00\x00" * frames * max(1, channels)

        def _chunk_pcm(self, chunk, target_rate: int = 0):
            wav = chunk.audio
            if chunk.format != "wav":
                wav = audio.transcode(wav, chunk.format, "wav")
                if wav is None:
                    return None
            info = audio.wav_info(wav)
            if target_rate and info.get("sample_rate") != target_rate:
                wav = audio.resample_wav(wav, target_rate)
                if wav is None:
                    return None
                info = audio.wav_info(wav)
            converted = audio.wav_to_pcm(wav)
            if converted is not None:
                return converted
            # 不是 16-bit PCM（有些引擎给 32-bit/float wav）时让 ffmpeg 转成裸 s16le。
            if not info:
                return None
            pcm = audio.transcode(wav, "wav", "s16le")
            if pcm is None:
                return None
            return pcm, int(info["sample_rate"]), int(info["channels"])

        def _ndjson_event(self, chunk) -> bytes:
            payload = {
                "index": chunk.index,
                "text": chunk.text,
                "audio": base64.b64encode(chunk.audio).decode("ascii"),
                "format": chunk.format,
                "backend": chunk.backend,
                "sample_rate": chunk.sample_rate,
                "pause": round(chunk.pause, 3),
                "speed": chunk.speed,
                "gain": chunk.gain,
                "emotion": chunk.emotion,
                "tags": list(chunk.tags),
                "words": chunk.word_timings,
                "elapsed": chunk.elapsed,
                "notes": chunk.notes,
            }
            return (json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8")

        def _stream_speech(self, text, voice_ref, fmt, speed, options, stream_format: str) -> None:
            """逐句流式返回：ndjson 给桌宠做口型/排程，pcm 给音频设备直接播。"""
            if not stream_format:
                stream_format = "pcm" if fmt == "pcm" else "ndjson"
            if stream_format not in ("ndjson", "pcm"):
                raise VoiceError("stream_format 只支持 ndjson 或 pcm")

            gen = app.speak_stream(text, voice_ref, _speed_value(speed), options)
            try:
                first = next(gen)
            except StopIteration:
                self._error(500, "没有生成任何音频")
                return
            first_chunk, first_profile = first

            rate = channels = 0
            first_pcm = b""
            if stream_format == "pcm":
                converted = self._chunk_pcm(first_chunk)
                if converted is None:
                    raise VoiceError(f"流式 PCM 需要 wav 输出，当前后端格式为 {first_chunk.format}")
                first_pcm, rate, channels = converted

            self.send_response(200)
            if stream_format == "pcm":
                self.send_header("Content-Type", "audio/pcm")
                self.send_header("X-Voiceforge-Sample-Rate", str(rate))
                self.send_header("X-Voiceforge-Channels", str(channels))
            else:
                self.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
            for key, value in CORS_HEADERS.items():
                self.send_header(key, value)
            self.send_header("Transfer-Encoding", "chunked")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Voiceforge-Stream", "1")
            self.send_header("X-Voiceforge-Backend", first_chunk.backend)
            self.send_header("X-Voiceforge-Voice", urllib.parse.quote(first_profile.id))
            self.end_headers()
            # 流式响应没有 Content-Length，交给 chunked 结束标记收尾，不再复用连接。
            self.close_connection = True

            try:
                if stream_format == "pcm":
                    self._write_stream_chunk(first_pcm + self._silence(rate, channels, first_chunk.pause))
                else:
                    self._write_stream_chunk(self._ndjson_event(first_chunk))
                for chunk, _profile in gen:
                    if stream_format == "pcm":
                        converted = self._chunk_pcm(chunk, rate)
                        if converted is None:
                            continue
                        pcm, _rate, _channels = converted
                        self._write_stream_chunk(pcm + self._silence(rate, channels, chunk.pause))
                    else:
                        self._write_stream_chunk(self._ndjson_event(chunk))
            except (BrokenPipeError, ConnectionResetError):
                return
            except Exception:  # noqa: BLE001 头已经发出，只能安静结束，不能改状态码
                return
            finally:
                try:
                    self.wfile.write(b"0\r\n\r\n")
                    self.wfile.flush()
                except OSError:
                    pass

        def _convert(self) -> None:
            """兼容 cortico RVC 插件的 /convert：上传一段音频换音色。"""
            fields, files = parse_form(self._read_body(), self.headers.get("Content-Type", ""))
            if not files:
                raise VoiceError("缺少音频文件（字段名 file）")
            part = files[0]
            if not audio.is_audio_name(part.filename or "input.wav"):
                raise VoiceError(f"不支持的音频扩展名：{part.filename}")
            voice_name = str(fields.get("voice", "")).strip()
            profile = app.store.find(voice_name) if voice_name else None
            if profile is None:
                profile = VoiceProfile(id=voice_name or "default", name=voice_name or "default")
            params = {
                "pitch": fields.get("pitch", profile.params["pitch"]),
                "index_rate": fields.get("indexRate", profile.params["index_rate"]),
                "protect": fields.get("protect", profile.params["protect"]),
                "rvc_voice": voice_name or profile.name,
            }
            try:
                params["pitch"] = int(float(params["pitch"]))
                params["index_rate"] = float(params["index_rate"])
                params["protect"] = float(params["protect"])
            except (TypeError, ValueError) as exc:
                raise VoiceError(f"参数不是数字：{exc}") from exc
            from .backends.base import BackendUnavailable

            try:
                result = app.engine.rvc.convert(part.data, profile, params)
            except BackendUnavailable as exc:
                self._error(503, f"RVC 后端不可用：{exc}", "先启动 cortico-world-rvc-for-coopanion 插件")
                return
            self._send(200, result.audio, "audio/wav", {"X-Voiceforge-Backend": "rvc"})

        # ---------- 音色档案 ----------

        def _voices(self, method: str, rest: list[str], query: dict) -> None:
            if not rest:
                if method == "GET":
                    self._json(
                        {
                            "object": "list",
                            "data": [_summarize(p) for p in app.store.list()],
                            "default": (app.store.list()[0].id if app.store.list() else None),
                        }
                    )
                    return
                if method == "POST":
                    self._import_json(self._body_json())
                    return
            if rest == ["import"] and method == "POST":
                self._import_json(self._body_json())
                return
            if rest == ["import", "upload"] and method == "POST":
                self._import_upload()
                return
            if rest == ["clone"] and method == "POST":
                self._clone(self._body_json())
                return
            if rest == ["search"] and method == "GET":
                q = (query.get("q") or [""])[0].strip()
                if not q:
                    raise VoiceError("缺少查询词 q")
                self._json({"candidates": [c.to_dict() for c in clone.search(q, app.cfg)]})
                return
            if rest == ["bundle"] and method == "POST":
                self._import_bundle()
                return

            ref, tail = rest[0], rest[1:]
            if tail == ["bundle"] and method == "GET":
                dest = Path(tempfile.mkdtemp(dir=app.cfg.work_dir)) / f"{ref}.zip"
                path = importer.export_bundle(app.store, ref, dest)
                self._send(
                    200,
                    path.read_bytes(),
                    "application/zip",
                    {"Content-Disposition": f'attachment; filename="{path.name}"'},
                )
                return
            if tail == ["preview"] and method == "GET":
                text = (query.get("text") or ["你好，我是你的桌面伙伴。"])[0]
                fmt = (query.get("format") or ["wav"])[0]
                data, out_format, result, _profile = app.speak(text, ref, fmt)
                self._send(200, data, f"audio/{out_format}", {"X-Voiceforge-Backend": result.backend})
                return
            if tail:
                self._error(404, f"没有这个音色子接口：{'/'.join(tail)}")
                return
            if method == "GET":
                self._json(_summarize(app.store.get(ref)))
                return
            if method == "PATCH":
                self._json(_summarize(importer.update(app.store, ref, self._body_json())))
                return
            if method == "DELETE":
                removed = app.store.delete(ref)
                self._json({"deleted": removed})
                return
            self._error(405, f"不支持的方法：{method}")

        def _import_json(self, body: dict) -> None:
            spec = importer.ImportSpec.from_dict(body)
            profile = importer.build(app.store, spec, app.cfg)
            self._json(_summarize(profile), 201)

        def _import_upload(self) -> None:
            fields, files = parse_form(self._read_body(), self.headers.get("Content-Type", ""))
            if "params" in fields and fields["params"].strip():
                try:
                    fields["params"] = json.loads(fields["params"])
                except json.JSONDecodeError:
                    raise VoiceError("params 必须是 JSON")
            spec = importer.ImportSpec.from_dict(fields)
            upload_dir = app.cfg.work_dir / "uploads" / uuid.uuid4().hex
            upload_dir.mkdir(parents=True, exist_ok=True)
            for part in files:
                name = Path(part.filename or part.field).name or part.field
                target = upload_dir / name
                target.write_bytes(part.data)
                if part.field in ("model", "model_pth", "pth"):
                    spec.model = str(target)
                elif part.field in ("index", "model_index"):
                    spec.index = str(target)
                elif part.field in ("reference", "ref_audio", "audio"):
                    spec.reference = str(target)
            profile = importer.build(app.store, spec, app.cfg)
            self._json(_summarize(profile), 201)

        def _import_bundle(self) -> None:
            content_type = self.headers.get("Content-Type", "")
            if "multipart" in content_type:
                _fields, files = parse_form(self._read_body(), content_type)
                if not files:
                    raise VoiceError("multipart 里没有 zip 文件")
                data, filename = files[0].data, files[0].filename or "bundle.zip"
            else:
                data, filename = self._read_body(), "bundle.zip"
            if not data:
                raise VoiceError("空请求体")
            target = app.cfg.work_dir / "uploads" / uuid.uuid4().hex / Path(filename).name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
            profile = importer.import_bundle(app.store, target, app.cfg)
            self._json(_summarize(profile), 201)

        def _clone(self, body: dict) -> None:
            query_text = str(body.get("query") or body.get("name") or "").strip()
            result = clone.clone(
                app.store,
                query_text,
                app.cfg,
                accept_rights=bool(body.get("accept_rights")),
                candidate_index=int(body.get("candidate") or 0),
                allow_reference_fallback=bool(body.get("allow_reference_fallback", True)),
            )
            self._json(
                {
                    "profile": _summarize(result["profile"]),
                    "candidate": result["candidate"].to_dict(),
                    "tried": result["tried"],
                },
                201,
            )

    return Handler


def serve(
    cfg: AppConfig,
    *,
    host: str | None = None,
    port: int | None = None,
    services: ServiceManager | None = None,
) -> ThreadingHTTPServer:
    app = App(cfg, services)
    bind_host = host or cfg.server.host
    bind_port = port if port is not None else cfg.server.port
    httpd = ThreadingHTTPServer((bind_host, bind_port), make_handler(app))
    httpd.daemon_threads = True
    httpd.app = app  # 便于 CLI 收尾时关掉引擎进程
    return httpd
