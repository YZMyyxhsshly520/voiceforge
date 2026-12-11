"""GPT-SoVITS 后端：接 my-neuro 的 GPT-SoVITS-Bundle 或官方 api。

my-neuro 的启动方式（见仓库 2.TTS.bat）是
`runtime\\python.exe api.py -p 5000 -d cuda -s role_voice_api/<角色>/merge.pth -dr <参考音频> ...`，
即「权重和参考音频在启动时就固定」，请求只需要带文本。官方的 api_v2.py
则支持运行时切换权重。两种 payload 字段名不一样，这里按 style 分开。
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request

from ..config import AppConfig
from ..models import VoiceProfile
from .base import Backend, BackendUnavailable, SynthResult


class GptSovitsBackend(Backend):
    name = "gptsovits"

    def __init__(self, cfg: AppConfig) -> None:
        self.cfg = cfg
        self.base = cfg.backend.gptsovits_url.rstrip("/")
        self.style = cfg.backend.gptsovits_style

    def _post(self, path: str, payload: dict) -> bytes:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        request = urllib.request.Request(
            self.base + path,
            data=data,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=self.cfg.backend.gptsovits_timeout) as response:
                body = response.read()
                content_type = response.headers.get("Content-Type", "")
        except urllib.error.HTTPError as exc:
            detail = exc.read()[:200].decode("utf-8", "replace")
            raise BackendUnavailable(f"GPT-SoVITS 返回 {exc.code}：{detail}") from exc
        except (urllib.error.URLError, TimeoutError) as exc:
            raise BackendUnavailable(f"连不上 GPT-SoVITS（{self.base}）：{exc}") from exc
        if "json" in content_type:
            raise BackendUnavailable(f"GPT-SoVITS 报错：{body[:200].decode('utf-8', 'replace')}")
        if not body:
            raise BackendUnavailable("GPT-SoVITS 返回了空音频")
        return body

    def _prepare(self, profile: VoiceProfile) -> None:
        if self.style != "v2":
            return
        model = profile.file_path("model_pth")
        if model is not None:
            self._post("/set_sovits_weights", {"weights_path": str(model)})

    def synthesize(self, text: str, profile: VoiceProfile, params: dict) -> SynthResult:
        reference = profile.file_path("ref_audio")
        if reference is None:
            raise BackendUnavailable("该音色没有参考音频，GPT-SoVITS 无法合成")
        self._prepare(profile)
        prompt_text = profile.files.get("ref_text", "")
        lang = profile.files.get("ref_lang", "zh")
        if self.style == "v2":
            # 官方 api_v2.py 的采样参数：温度/核采样/重复惩罚决定语气是否自然，
            # fragment_interval 控制句内停顿；逐句请求时不要太大，避免和句间停顿叠加。
            payload = {
                "text": text,
                "text_lang": lang,
                "ref_audio_path": str(reference),
                "prompt_text": prompt_text,
                "prompt_lang": lang,
                "top_k": int(params.get("top_k", 15)),
                "top_p": float(params.get("top_p", 0.9)),
                "temperature": float(params.get("temperature", 0.9)),
                "text_split_method": str(params.get("text_split_method", "cut5")),
                "batch_size": 1,
                "speed_factor": float(params.get("speed", 1.0)),
                "fragment_interval": float(params.get("fragment_interval", 0.24)),
                "seed": int(params.get("seed", -1)),
                "parallel_infer": True,
                "repetition_penalty": float(params.get("repetition_penalty", 1.35)),
                "media_type": "wav",
                "streaming": False,
            }
            if params.get("sample_steps"):
                payload["sample_steps"] = int(params["sample_steps"])
        else:
            # my-neuro 的 api.py：参考音频由启动参数决定时这两个字段可留空
            payload = {
                "text": text,
                "text_language": lang,
                "refer_wav_path": str(reference),
                "prompt_text": prompt_text,
                "prompt_language": lang,
            }
        body = self._post("/tts", payload)
        return SynthResult(audio=body, format="wav", backend="gptsovits", sample_rate=32000)
