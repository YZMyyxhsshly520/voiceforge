"""本机 HTTP 服务：对外只暴露一个 OpenAI 兼容的 TTS 和一组音色档案接口。

默认只监听 127.0.0.1，桌宠（my-neuro、AIRI、Coopanion 的其它插件）把它
当成「自定义 TTS 地址」填进去即可；需要局域网共享时改 server.host，并务必
配上 server.token。
"""

from __future__ import annotations

import base64
import json
import shutil
import tempfile
import urllib.parse
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import audio, clone, compat, importer, matcher, murmur, packs, pets, petpack, petbridge, speech, traeplugin, voicefx
from . import __version__
from . import asr as asr_mod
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
WEB_DIR = Path(__file__).resolve().parent / "web"
STATIC_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".ico": "image/x-icon",
    ".png": "image/png",
}
CORS_HEADERS = {
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Headers": (
        "Authorization, Content-Type, X-Microsoft-OutputFormat, "
        "xi-api-key, Ocp-Apim-Subscription-Key"
    ),
    "Access-Control-Allow-Methods": "GET, POST, PATCH, DELETE, OPTIONS",
    "Access-Control-Expose-Headers": (
        "X-Voiceforge-Backend, X-Voiceforge-Voice, X-Voiceforge-Persona, "
        "X-Voiceforge-Emotion, X-Voiceforge-Segments, X-Voiceforge-Words, "
        "X-Voiceforge-Note, X-Voiceforge-Stream, X-Voiceforge-Sample-Rate, X-Voiceforge-Channels, "
        "X-Voiceforge-Convert-Mode, X-Voiceforge-Transcript"
    ),
    "Access-Control-Max-Age": "86400",
}

HELP = {
    "service": "voiceforge",
    "usage": "把 base_url 指向 http://<host>:<port>/v1，即可作为 OpenAI 兼容 TTS 使用",
    "markup": (
        "文本内嵌 [joy]/[sad]/[soft]/[excited]/[shy]/[angry]/[surprise]/[fear]/[disgust]/[proud]/"
        "[confused]/[sleepy]/[tsundere]/[love]/[panic]/[cold]/[neutral] 切换情绪；"
        "[laugh]/[sigh]/[breath]/[cough]/[hum]/[gasp]/[sniff]/[scream]/[hmph] 等副语言标记会被念出来或变成停顿"
    ),
    "sync": "stream_format=ndjson 的每句事件带 words[{text,start,end}]，可直接驱动字幕/Live2D 口型",
    "routes": {
        "GET /": "本帮助（浏览器打开会自动跳到调试页面）",
        "GET /ui": "可视化声音调试页面：试听、音色克隆、音色转换、语音识别",
        "GET /health": "健康检查与后端/引擎状态",
        "GET /v1/pet/manifest": "AI 宠物接入清单：TTS/STT/克隆/转换地址与默认参数",
        "GET /v1/pet/adapters": "AI 宠物接入方式：trae / cc-switch / openai / vpet / generic / coopanion",
        "GET /v1/pet/tools": "CC Switch 16 个 AI 工具 + 常见桌宠的接入矩阵",
        "POST /v1/pet/event": "通用宠物事件：{tool,event,text,voice,play}，返回台词与音频元数据",
        "POST /v1/pet/hook/{tool}": "Hook/notify 入口：接受原始事件 JSON，自动选台词并播放",
        "GET/POST /v1/pet/speech": "接入方式的服务端默认播放开关：GET 查状态，POST {adapter, enabled} 切换并试播",
        "GET /v1/pet/trae/plugin.zip": "下载 Trae 宠物语音技能包（SKILL.md + speak.py + 本机 TTS 地址）",
        "POST /v1/pet/trae/install": "把 Trae 宠物语音技能装进 ~/.trae-cn/skills，写入本机 TTS 地址并打开默认播放",
        "GET /v1/pet/packages": "通用宠物语音插件包清单：openai / vpet / my-neuro / coopanion / generic / trae",
        "GET /v1/pet/package.zip": "下载指定目标的插件包 ?target=openai；包内 install.py 会在下载它的电脑上自动匹配 TTS 地址",
        "POST /v1/pet/package/install": "把目标装到本机：{target,voice}；Trae 写技能、VPet 改 settings.json、其余写 ~/.voiceforge/adapters",
        "GET /v1/engines": "GPT-SoVITS / RVC 进程状态",
        "POST /v1/engines/start": "拉起 GPT-SoVITS(5000) 与 RVC(9881)：{names?,wait?}",
        "POST /v1/engines/stop": "结束本项目拉起的引擎进程",
        "GET /v1/models": "OpenAI 风格的模型列表（客户端探测用）",
        "POST /v1/audio/speech": "OpenAI 兼容语音合成：{model,input,voice,response_format,speed}；stream=true 可逐句流式返回",
        "POST /v1/audio/speech（stream）": "流式：stream_format=ndjson（每句一条 JSON+base64 wav+词级时间戳）或 pcm（裸 16-bit PCM）",
        "GET|POST /tts": "通用兼容接口：text/voice/format/speed 或 GPT-SoVITS 字段，返回音频",
        "GET|POST /api/tts": "/tts 的别名，兼容 ChatWaifu / AI-vtuber / Edge TTS 客户端",
        "GET /voice": "通用音色列表（同时返回 voices/data/默认音色）",
        "POST /cognitiveservices/v1": "Azure TTS 兼容：请求体为 SSML，按 X-Microsoft-OutputFormat 返回音频",
        "POST /v1/text-to-speech/{voice_id}": "ElevenLabs 兼容：{text}，返回 mp3",
        "POST /v1/audio/transcriptions": "OpenAI 兼容语音识别（multipart: file + language，代理到本地 ASR）",
        "GET /v1/asr": "ASR 状态与修复指引：enabled/reachable/guide/日志路径/启用命令",
        "POST /v1/audio/plan": "只返回分句/停顿/语速/情绪计划，不合成音频（给 Live2D 口型同步）",
        "POST /v1/pet/murmur": "桌宠自言自语/吐槽：{event, speak?, voice?}，文本内嵌 [joy]/[laugh] 等标记",
        "GET /v1/pet/murmur": "列出可用的自言自语事件（idle/busy/night/tease…）",
        "GET /v1/personas": "角色语气预设：xiaoxiao / companion / lively / calm / cool / cute / energetic / gentle / tsundere / narrator / sleepy",
        "GET /v1/emotions": "情绪参数：16 种情绪各自的语速/音量/停顿/音高倍率与中文标签",
        "GET /v1/voice-changers": "变声器预设：off/crisp/cute/deep/chipmunk/robot/radio/alien/whisper/child/ethereal/elder",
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
    "persona", "prosody", "emotion", "speed", "emotion_params",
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

        def _redirect(self, location: str) -> None:
            self.send_response(302)
            self.send_header("Location", location)
            self.send_header("Content-Length", "0")
            for key, value in CORS_HEADERS.items():
                self.send_header(key, value)
            self.end_headers()

        def _static(self, name: str) -> None:
            """只允许访问 web/ 下的单层文件，避免路径穿越。"""
            safe = Path(str(name or "")).name
            path = WEB_DIR / safe
            if not safe or not path.is_file():
                raise VoiceError(f"找不到静态资源：{name}")
            suffix = path.suffix.lower()
            self._send(
                200,
                path.read_bytes(),
                STATIC_TYPES.get(suffix, "application/octet-stream"),
                {"Cache-Control": "no-cache"},
            )

        def _base_url(self) -> str:
            """按请求的 Host 生成地址，手机/局域网访问时复制到的就是能用的地址。"""
            host = (self.headers.get("Host") or "").strip()
            if not host or any(ch in host for ch in "/\\\"'<>@ "):
                host = f"{app.cfg.server.host}:{app.cfg.server.port}"
            return f"http://{host}"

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

        def _body_params(self) -> dict:
            """兼容 JSON、表单、multipart 和纯文本；只取文本字段。"""
            raw = self._read_body()
            if not raw:
                return {}
            content_type = (self.headers.get("Content-Type") or "").lower()
            if "multipart/form-data" in content_type:
                fields, _files = parse_form(raw, self.headers.get("Content-Type", ""))
                return fields
            text = raw.decode("utf-8", "replace")
            if "application/json" in content_type or text.lstrip().startswith("{"):
                try:
                    data = json.loads(text)
                except json.JSONDecodeError as exc:
                    raise VoiceError(f"请求体不是合法 JSON：{exc}") from exc
                return data if isinstance(data, dict) else {}
            if "x-www-form-urlencoded" in content_type or "=" in text:
                return {
                    key: values[-1]
                    for key, values in urllib.parse.parse_qs(text, keep_blank_values=True).items()
                }
            return {"text": text.strip()}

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
            # 可视化调试页面
            if seg in (["ui"], ["debug"]):
                self._static("index.html")
                return
            if len(seg) == 2 and seg[0] in ("ui", "debug"):
                self._static(seg[1])
                return
            # /health
            if seg == ["health"] and method == "GET":
                self._json(
                    {
                        "ok": True,
                        "version": __version__,
                        "routes": len(HELP.get("routes") or {}),
                        "voices": len(app.store.list()),
                        "backends": app.engine.status(),
                        "engines": app.services.status(),
                        "asr": asr_mod.status(app.cfg),
                        "ui": "/ui",
                        "data_dir": str(app.cfg.voices_dir),
                    }
                )
                return
            if not seg:
                if "text/html" in (self.headers.get("Accept") or ""):
                    self._redirect("/ui")
                    return
                self._json({**HELP, "ui": "/ui"})
                return
            # ---------- AI 宠物接入 ----------
            if seg == ["v1", "pet", "manifest"] and method == "GET":
                profile = app.resolve_voice(None)
                self._json(
                    pets.manifest(
                        app.cfg,
                        self._base_url(),
                        profile.id,
                        [item.id for item in app.store.list()],
                    )
                )
                return
            if seg == ["v1", "pet", "adapters"] and method == "GET":
                self._pet_adapters(query)
                return
            if len(seg) == 4 and seg[:3] == ["v1", "pet", "adapters"] and method == "GET":
                self._pet_adapters({"id": [seg[3]]})
                return
            if seg == ["v1", "pet", "tools"] and method == "GET":
                self._json({"data": pets.tool_matrix(self._base_url()), "cc_switch_tools": 16})
                return
            if seg == ["v1", "pet", "event"] and method in ("GET", "POST"):
                self._pet_event(query)
                return
            if seg == ["v1", "pet", "speech"] and method in ("GET", "POST"):
                self._pet_speech()
                return
            if seg == ["v1", "pet", "trae", "plugin.zip"] and method == "GET":
                self._trae_plugin_zip()
                return
            if seg == ["v1", "pet", "trae", "install"] and method == "POST":
                self._trae_plugin_install()
                return
            if seg == ["v1", "pet", "packages"] and method == "GET":
                self._pet_packages()
                return
            if seg == ["v1", "pet", "package.zip"] and method == "GET":
                self._pet_package_zip(query)
                return
            if seg == ["v1", "pet", "package", "install"] and method == "POST":
                self._pet_package_install()
                return
            if len(seg) == 4 and seg[:3] == ["v1", "pet", "hook"] and method in ("GET", "POST"):
                self._pet_hook(seg[3], query)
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
            # ---------- 通用桌宠协议兼容 ----------
            if seg in (["tts"], ["api", "tts"], ["v1", "tts"], ["api", "v1", "tts"]) and method in ("GET", "POST"):
                self._compat_tts(query)
                return
            if seg in (["voice"], ["voices"], ["api", "voices"], ["v1", "audio", "voices"]) and method == "GET":
                self._compat_voices()
                return
            if seg == ["cognitiveservices", "v1"] and method == "POST":
                self._azure_tts()
                return
            if len(seg) == 3 and seg[:2] == ["v1", "text-to-speech"] and method == "POST":
                self._elevenlabs_tts(seg[2], query)
                return
            if len(seg) == 4 and seg[:2] == ["v1", "text-to-speech"] and seg[3] == "stream" and method == "POST":
                self._elevenlabs_tts(seg[2], query)
                return
            if seg == ["v1", "voice-packs"] and method == "GET":
                q = (query.get("q") or [""])[0].strip()
                self._json({"data": packs.search_packs(q, app.cfg)})
                return
            if seg == ["v1", "personas"] and method == "GET":
                self._json({"data": speech.persona_presets()})
                return
            if seg == ["v1", "emotions"] and method == "GET":
                self._json(
                    {
                        "data": [{"id": key, **value} for key, value in speech.EMOTIONS.items()],
                        "default": "neutral",
                        "strength": {"min": 0.0, "max": 1.5, "default": 0.65},
                    }
                )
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
            if seg == ["v1", "asr"] and method == "GET":
                self._asr_status()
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
            self._error(
                404,
                f"没有这个接口：/{'/'.join(seg)}",
                "GET / 可以看到全部路由；如果是刚升级的版本，请重启 voiceforge serve——旧进程不会加载新接口",
            )

        # ---------- AI 宠物接入 ----------

        def _pet_adapters(self, query: dict) -> None:
            base = self._base_url()
            items = pets.adapters(app.cfg, base, app.resolve_voice(None).id)
            wanted = (query.get("id") or [""])[0].strip().lower()
            if wanted:
                matched = [item for item in items if item["id"] == wanted]
                if not matched:
                    raise VoiceError(f"找不到接入方式：{wanted}")
                self._json({"data": matched[0], "ui": base + "/ui"})
                return
            self._json(
                {
                    "data": items,
                    "ui": base + "/ui",
                    "manifest": base + "/v1/pet/manifest",
                    "tools": base + "/v1/pet/tools",
                }
            )

        @staticmethod
        def _q(query: dict, name: str, default: str = "") -> str:
            values = query.get(name) or []
            return values[0] if values else default

        @staticmethod
        def _flag(value) -> bool:
            if isinstance(value, bool):
                return value
            return str(value or "").strip().lower() in ("1", "true", "yes", "on", "play")

        def _pet_payload(self, tool: str, query: dict, default_play: bool, body: dict | None = None) -> dict:
            """把 hook 的原始 JSON / GET 参数 / 普通表单统一成一次宠物事件。"""
            if body is None:
                body = self._body_params() if self.command == "POST" else {}
            if not isinstance(body, dict):
                body = {}
            event = str(body.get("event") or self._q(query, "event") or "")
            text = str(body.get("text") or self._q(query, "text") or "")
            voice = str(body.get("voice") or self._q(query, "voice") or "")
            composed = petbridge.compose(tool, body, event=event, text=text, voice=voice)

            speak_raw = body.get("speak", self._q(query, "speak", "1"))
            play_raw = body.get("play")
            if play_raw is None:
                play_raw = self._q(query, "play", "")
            if str(play_raw or "").strip() == "":
                # 没显式指定 play 时跟随接入方式的「语音输出」开关
                play = default_play or pets.speech_enabled(app.cfg, pets.speech_owner(composed["tool"]))
            else:
                play = self._flag(play_raw)
            audio_raw = body.get("audio", self._q(query, "audio", "0"))
            speak = self._flag(speak_raw)
            want_audio = self._flag(audio_raw)

            result_payload = {
                "ok": True,
                "tool": composed["tool"],
                "event": composed["event"],
                "text": composed["text"],
                "emotion": composed["emotion"],
                "voice": voice or app.resolve_voice(None).id,
                "backend": "",
                "format": "wav",
                "bytes": 0,
                "played": False,
            }
            if not speak:
                return result_payload

            data, fmt, result, profile = app.speak(composed["text"], voice or None, "wav", None, {})
            result_payload.update(
                {
                    "voice": profile.id,
                    "backend": result.backend,
                    "format": fmt,
                    "bytes": len(data),
                    "segments": result.segments,
                    "words": len(result.word_timings or []),
                    "played": petbridge.play_bytes(data, fmt) if play else False,
                }
            )
            if want_audio:
                result_payload["audio_base64"] = base64.b64encode(data).decode("ascii")
            return result_payload

        def _pet_event(self, query: dict) -> None:
            body = self._body_params() if self.command == "POST" else {}
            if not isinstance(body, dict):
                body = {}
            # /v1/pet/event 的 tool 主要放在 body 里，query 里的作为兜底
            tool = str(body.get("tool") or self._q(query, "tool", "generic")).strip() or "generic"
            payload = self._pet_payload(tool, query, default_play=False, body=body)
            payload["hint"] = "加 ?play=1 让服务端直接播放；加 ?audio=1 返回 base64 音频"
            self._json(payload)

        def _pet_hook(self, tool: str, query: dict) -> None:
            payload = self._pet_payload(tool, query, default_play=True)
            # Hook 输出保持克制：不返回 decision，避免阻塞或改写工具行为
            payload["hook"] = tool
            self._json(payload)

        def _pet_speech(self) -> None:
            """接入方式的「开启语音输出」开关：先试播成功再落盘，避免开关开了却没声音。"""
            base = self._base_url()
            if self.command != "POST":
                self._json(
                    {
                        "data": pets.speech_all(app.cfg),
                        "adapters": list(pets.ADAPTER_IDS),
                        "toggle_url": base + "/v1/pet/speech",
                    }
                )
                return
            body = self._body_params()
            adapter = str(body.get("adapter") or "").strip().lower()
            if adapter not in pets.ADAPTER_IDS:
                raise VoiceError(
                    f"找不到接入方式：{adapter or '（空）'}，可选：{', '.join(pets.ADAPTER_IDS)}"
                )
            enabled = self._flag(body.get("enabled", True))
            want_audio = self._flag(body.get("audio", False))
            payload = {
                "ok": True,
                "adapter": adapter,
                "enabled": enabled,
                "toggle_url": base + "/v1/pet/speech",
            }
            if enabled and self._flag(body.get("preview", True)):
                text = str(body.get("text") or pets.DEFAULT_SPEECH_TEXT)
                voice = str(body.get("voice") or "") or None
                try:
                    data, fmt, result, profile = app.speak(text, voice, "wav", None, {})
                except Exception as exc:  # noqa: BLE001 试播失败就不落盘，保证开关状态可信
                    raise VoiceError(f"试播失败，未开启 {adapter} 的语音输出：{exc}") from exc
                played = petbridge.play_bytes(data, fmt)
                payload.update(
                    {
                        "text": text,
                        "voice": profile.id,
                        "backend": result.backend,
                        "format": fmt,
                        "bytes": len(data),
                        "played": played,
                    }
                )
                # 本机放不出来（服务在远端/无音频设备）时也带上音频，插件或页面可自行播放
                if want_audio or not played:
                    payload["audio_base64"] = base64.b64encode(data).decode("ascii")
            # 试播成功后才写入开关；关闭时直接写
            try:
                payload["switches"] = pets.set_speech(app.cfg, adapter, enabled)
            except OSError as exc:
                raise VoiceError(f"语音输出开关写入失败：{exc}（检查 data 目录权限）") from exc
            self._json(payload)

        # ---------- Trae 宠物语音技能 ----------

        def _trae_plugin_zip(self) -> None:
            """下载技能包：config.json 写本次请求 Host，换电脑后仍指向可用的 TTS 地址。"""
            base = self._base_url()
            voice = app.resolve_voice(None).id
            project_dir = str(Path(__file__).resolve().parents[1])
            data = traeplugin.zip_bytes(
                base, app.cfg.server.token or "voiceforge", voice, project_dir
            )
            self._send(
                200,
                data,
                "application/zip",
                {"Content-Disposition": 'attachment; filename="voiceforge-pet-skill.zip"'},
            )

        def _trae_plugin_install(self) -> None:
            """把技能装到本机 Trae 全局技能目录，并打开 trae 的服务端默认播放。"""
            body = self._body_params()
            voice = str(body.get("voice") or "") or app.resolve_voice(None).id
            try:
                result = traeplugin.install(app.cfg, self._base_url(), voice)
            except OSError as exc:
                raise VoiceError(f"技能写入失败：{exc}（检查 ~/.trae-cn/skills 目录权限）") from exc
            try:
                result["switches"] = pets.set_speech(app.cfg, "trae", True)
            except OSError as exc:
                raise VoiceError(f"语音开关写入失败：{exc}（检查 data 目录权限）") from exc
            self._json(result)

        # ---------- 通用宠物语音插件包 ----------

        def _pet_packages(self) -> None:
            """一份清单覆盖大多数桌宠：各自该填什么、从哪下载、装到哪。"""
            base = self._base_url()
            self._json(
                {
                    "data": petpack.packages(
                        base, app.cfg.server.token or "voiceforge", app.resolve_voice(None).id
                    ),
                    "install_url": base + "/v1/pet/package/install",
                    "download_url": base + "/v1/pet/package.zip?target=openai",
                    "targets": list(petpack.TARGET_IDS),
                }
            )

        def _pet_package_zip(self, query: dict) -> None:
            """下载插件包：地址写本次请求的 Host；换电脑后 install.py 会重新探测本机地址。"""
            base = self._base_url()
            target = petpack.normalize(self._q(query, "target", "openai"))
            voice = self._q(query, "voice", "") or app.resolve_voice(None).id
            data = petpack.zip_bytes(
                target,
                base,
                app.cfg.server.token or "voiceforge",
                voice,
                str(Path(__file__).resolve().parents[1]),
            )
            self._send(
                200,
                data,
                "application/zip",
                {"Content-Disposition": f'attachment; filename="voiceforge-pet-{target}.zip"'},
            )

        def _pet_package_install(self) -> None:
            """装到本机：Trae 写技能目录、VPet 改 settings.json、其余写 ~/.voiceforge/adapters。"""
            body = self._body_params()
            target = petpack.normalize(str(body.get("target") or "openai"))
            voice = str(body.get("voice") or "") or app.resolve_voice(None).id
            try:
                result = petpack.install(app.cfg, target, self._base_url(), voice)
            except OSError as exc:
                raise VoiceError(f"插件写入失败：{exc}（检查 ~/.voiceforge/adapters 目录权限）") from exc
            try:
                result["switches"] = pets.set_speech(app.cfg, petpack.speech_adapter(target), True)
            except OSError as exc:
                raise VoiceError(f"语音开关写入失败：{exc}（检查 data 目录权限）") from exc
            self._json(result)

        # ---------- 语音识别（ASR 代理） ----------

        def _asr_status(self) -> None:
            """ASR 状态与修复指引：插件和调试页靠它判断桌宠的「听」是否可用。"""
            info = asr_mod.status(app.cfg)
            log = Path(app.cfg.data_dir).expanduser().resolve() / "work" / "engine-logs" / "asr.log"
            self._json(
                {
                    "data": info,
                    "guide": asr_mod.guide(app.cfg),
                    "log": str(log),
                    "log_exists": log.is_file(),
                    "enable_command": "py -3.14 -m voiceforge asr enable --yes",
                    "start": self._base_url() + "/v1/engines/start",
                }
            )

        def _transcribe(self) -> None:
            fields, files = parse_form(self._read_body(), self.headers.get("Content-Type", ""))
            if not files:
                raise VoiceError("缺少音频文件（字段名 file）")
            part = files[0]
            try:
                payload = proxy_transcribe(app.cfg, part.data, part.filename or "audio.wav", fields.get("language", ""))
            except RuntimeError as exc:
                if not app.cfg.asr.enabled:
                    hint = "ASR 未启用：在 /ui 的「语音识别」页点「检查 ASR 状态」，或运行 py -3.14 -m voiceforge asr enable --yes"
                elif not asr_mod.status(app.cfg)["reachable"]:
                    hint = "ASR 已启用但服务没起来：看 data/work/engine-logs/asr.log，或 POST /v1/engines/start {\"names\": [\"asr\"]}"
                else:
                    hint = "ASR 在线但这次识别失败：稍后重试，或换一段更短的音频"
                self._error(503, str(exc), hint)
                return
            self._json(payload)

        # ---------- 语音合成 ----------

        def _speech(self, query: dict | None = None) -> None:
            self._speech_payload(self._body_json(), query or {})

        @staticmethod
        def _param(params: dict, *names: str, default=None):
            for name in names:
                value = params.get(name)
                if value not in (None, ""):
                    return value
            return default

        def _compat_tts(self, query: dict) -> None:
            """通用 /tts、/api/tts：兼容 GPT-SoVITS、Edge TTS 和普通 text= 客户端。"""
            params = {key: values[-1] for key, values in query.items()}
            if self.command != "GET":
                params.update(self._body_params())
            text = str(self._param(params, "text", "input", "message", "content", "prompt", "say", "ssml") or "").strip()
            if not text:
                raise VoiceError("缺少 text（要读的文本）")

            parsed = compat.parse_ssml(text) if "<speak" in text.lower() else None
            if parsed is not None:
                text = parsed.text or text

            voice = self._param(params, "voice", "voice_id", "voiceId", "speaker", "speaker_id", "speakerId")
            if not voice and parsed is not None:
                voice = parsed.voice
            ref_path = self._param(params, "ref_audio_path", "refer_wav_path")
            if not voice and ref_path:
                for profile in app.store.list():
                    reference = profile.files.get("reference")
                    if reference and str(reference) == str(ref_path):
                        voice = profile.id
                        break

            fmt = compat.normalize_format(
                self._param(params, "response_format", "format", "media_type", "audio_format", "output_format")
            ) or "wav"
            speed = compat.parse_speed(self._param(params, "speed", "rate", "speed_ratio", "time_scale", "timeScale"))
            if speed is None and parsed is not None:
                speed = parsed.speed
            pitch_value = self._param(params, "pitch", "pitch_shift", "pitchShift")
            pitch_shift, edge_pitch = compat.parse_pitch(pitch_value)
            if pitch_shift is None and edge_pitch is None and parsed is not None:
                pitch_shift, edge_pitch = parsed.pitch_shift, parsed.edge_pitch
            volume = compat.parse_volume(self._param(params, "volume", "gain", "loudness"))
            if volume is None and parsed is not None:
                volume = parsed.volume

            body = {
                "input": text,
                "voice": voice,
                "response_format": fmt,
                "speed": speed,
            }
            if pitch_shift is not None:
                body["pitch_shift"] = pitch_shift
            if edge_pitch is not None:
                body["edge_pitch"] = edge_pitch
            if volume is not None:
                body["volume"] = volume
            for key in SPEECH_OPTION_KEYS:
                if key in params:
                    body[key] = params[key]
            if params.get("stream") is not None:
                body["stream"] = params["stream"]
            self._speech_payload(body, query)

        def _compat_voices(self) -> None:
            """给 GPT-SoVITS / ElevenLabs / 通用客户端看的简单音色列表。"""
            profiles = app.store.list()
            items = []
            for profile in profiles:
                items.append(
                    {
                        "id": profile.id,
                        "voice_id": profile.id,
                        "name": profile.name,
                        "character": profile.character,
                        "backend": profile.kind,
                        "kind": profile.kind,
                        "ready": _summarize(profile)["ready"],
                        "labels": {"description": profile.character or profile.name},
                    }
                )
            for edge_voice in EDGE_VOICES:
                if any(item["id"] == edge_voice["id"] for item in items):
                    continue
                items.append(
                    {
                        "id": edge_voice["id"],
                        "voice_id": edge_voice["id"],
                        "name": edge_voice["label"],
                        "character": edge_voice["label"],
                        "backend": "edge",
                        "kind": "edge",
                        "ready": app.engine.edge.available(),
                        "labels": {"description": edge_voice["label"]},
                    }
                )
            default = app.resolve_voice(None).id if profiles else (EDGE_VOICES[0]["id"] if EDGE_VOICES else "default")
            self._json({"voices": items, "data": items, "default": default})

        def _azure_tts(self) -> None:
            """Azure Speech 兼容：请求体是 SSML，按 X-Microsoft-OutputFormat 返回音频。"""
            raw = self._read_body().decode("utf-8", "replace")
            if not raw.strip():
                raise VoiceError("缺少 SSML 请求体")
            parsed = compat.parse_ssml(raw)
            if not parsed.text:
                raise VoiceError("SSML 里没有可朗读的文本")
            output_format = self.headers.get("X-Microsoft-OutputFormat", "")
            body = {
                "input": parsed.text,
                "voice": parsed.voice,
                "response_format": compat.azure_format(output_format),
            }
            if parsed.speed is not None:
                body["speed"] = parsed.speed
            if parsed.pitch_shift is not None:
                body["pitch_shift"] = parsed.pitch_shift
            if parsed.edge_pitch is not None:
                body["edge_pitch"] = parsed.edge_pitch
            if parsed.volume is not None:
                body["volume"] = parsed.volume
            self._speech_payload(body, {})

        def _elevenlabs_tts(self, voice_id: str, query: dict) -> None:
            """ElevenLabs 兼容：POST /v1/text-to-speech/{voice_id}，返回 mp3。"""
            body = self._body_json()
            body["input"] = body.get("input") or body.get("text") or ""
            body["voice"] = body.get("voice") or voice_id
            output_format = (query.get("output_format") or [""])[0]
            body["response_format"] = compat.normalize_format(output_format) or "mp3"
            self._speech_payload(body, query)

        def _speech_payload(self, body: dict, query: dict) -> None:
            text = str(body.get("input") or body.get("text") or "").strip()
            if not text:
                raise VoiceError("缺少 input（要读的文本）")
            parsed = compat.parse_ssml(text) if "<speak" in text.lower() else None
            if parsed is not None:
                text = parsed.text or text
            fmt = compat.normalize_format(body.get("response_format") or body.get("format")) or "wav"
            speed = compat.parse_speed(body.get("speed"))
            # 桌宠常把 voice 填成 alloy/nova 这类默认名，找不到就退回默认音色，别让请求失败
            voice_ref = body.get("voice") or None
            options = _speech_options(body)
            if parsed is not None:
                if not voice_ref:
                    voice_ref = parsed.voice or None
                if speed is None:
                    speed = parsed.speed
                if parsed.pitch_shift is not None and "pitch_shift" not in options:
                    options["pitch_shift"] = parsed.pitch_shift
                if parsed.edge_pitch is not None and "edge_pitch" not in options:
                    options["edge_pitch"] = parsed.edge_pitch
                if parsed.volume is not None and "volume" not in options:
                    options["volume"] = parsed.volume
            if voice_ref and app.store.find(str(voice_ref)) is None:
                if compat.is_edge_voice(str(voice_ref)):
                    options.setdefault("edge_voice", str(voice_ref))
                voice_ref = None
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
            if profile.has_reference() and not profile.has_model():
                self._reference_convert(part, profile, fields)
                return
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
                if profile.has_reference():
                    self._reference_convert(part, profile, fields)
                    return
                self._error(503, f"RVC 后端不可用：{exc}", "先启动 cortico-world-rvc-for-coopanion 插件")
                return
            self._send(200, result.audio, "audio/wav", {"X-Voiceforge-Backend": "rvc"})

        def _reference_convert(self, part, profile: VoiceProfile, fields: dict) -> None:
            """没有 RVC 权重时的换声：先识别文字，再用目标参考音色重新合成。"""
            language = str(fields.get("language") or app.cfg.asr.language or "auto")
            try:
                transcript = proxy_transcribe(
                    app.cfg, part.data, part.filename or "input.wav", language
                )
            except RuntimeError as exc:
                self._error(
                    503,
                    f"参考音色转换需要语音识别：{exc}",
                    "启动 ASR：POST /v1/engines/start {\"names\": [\"asr\"], \"wait\": true}",
                )
                return
            text = str(transcript.get("text") or "").strip()
            if not text:
                self._error(422, "没有识别出文字，无法用参考音色重新合成")
                return
            fmt = str(fields.get("format") or "wav").lower()
            data, out_format, result, used = app.speak(text, profile.id, fmt, None, {})
            mime = {"wav": "audio/wav", "mp3": "audio/mpeg", "opus": "audio/ogg", "flac": "audio/flac"}.get(
                out_format, "application/octet-stream"
            )
            self._send(
                200,
                data,
                mime,
                {
                    "X-Voiceforge-Backend": result.backend,
                    "X-Voiceforge-Voice": urllib.parse.quote(used.id),
                    "X-Voiceforge-Convert-Mode": "reference",
                    "X-Voiceforge-Transcript": urllib.parse.quote(text),
                    "X-Voiceforge-Note": urllib.parse.quote(" | ".join(result.notes)) if result.notes else "",
                },
            )

        # ---------- 音色档案 ----------

        def _voices(self, method: str, rest: list[str], query: dict) -> None:
            if rest == ["match"] and method == "GET":
                q = (query.get("q") or [""])[0].strip()
                self._json(
                    {
                        "data": matcher.rank_profiles(app.store.list(), q) if q else [],
                        "query": q,
                    }
                )
                return
            if not rest:
                if method == "GET":
                    items = [_summarize(p) for p in app.store.list()]
                    self._json(
                        {
                            "object": "list",
                            "data": items,
                            "voices": [
                                {
                                    "voice_id": item["id"],
                                    "name": item["name"],
                                    "labels": {"description": item.get("character") or item["name"]},
                                }
                                for item in items
                            ],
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
            reuse = str(fields.get("reuse") or fields.get("reuse_model") or "").strip()
            if reuse:
                source = app.store.find(reuse)
                if source is None:
                    raise VoiceError(f"找不到可复用的音色：{reuse}")
                for key, attr in (("model_pth", "model"), ("model_index", "index")):
                    if getattr(spec, attr):
                        continue
                    src = source.file_path(key)
                    if src and src.exists():
                        target = upload_dir / src.name
                        if not target.exists():
                            shutil.copyfile(src, target)
                        setattr(spec, attr, str(target))
                if spec.model:
                    spec.kind = "rvc"
                    # 权重是从已有档案复制的，跳过同源去重
                    spec.allow_duplicate = True
            if not spec.name:
                spec.name = Path(spec.reference or spec.model or "voice").stem or "voice"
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
