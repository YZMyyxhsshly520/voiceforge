"""合成总控：根据音色档案决定走哪条后端链路。

两条主路径：
- 有 .pth 权重（kind=rvc）→ 先用底声 TTS 合成一句正常的话，再交给 RVC 换音色；
- 只有参考音频（kind=reference）→ 直接走 GPT-SoVITS 零样本。

为了更像真人，这里多了三层处理：
1. `speech.prepare_text` 把 markdown/符号/舞台提示改写成口语；
2. 长回复按句合成，句间插入自然停顿，每句的语速/温度有极小幅随机；
3. `humanize` 用 ffmpeg 做响度归一、轻压缩、EQ 和淡入淡出。
"""

from __future__ import annotations

import time
from dataclasses import replace

from .. import audio, fx, humanize, speech, voicefx
from ..config import AppConfig
from ..models import VoiceProfile
from .base import BackendUnavailable, StreamChunk, SynthResult
from .edge import EdgeTtsBackend
from .gptsovits import GptSovitsBackend
from .mock import MockBackend
from .openai_tts import OpenAiTtsBackend
from .rvc import RvcBackend

_TTS_KEYS = (
    "speed", "temperature", "top_p", "top_k", "repetition_penalty",
    "fragment_interval", "text_split_method", "sample_steps", "speed_jitter",
    "edge_voice", "edge_pitch", "emotion_strength",
)
_FX_KEYS = (
    "humanize", "segment", "segment_rvc", "pause_scale", "volume",
    "pause_jitter", "comma_pause", "sentence_pause", "paragraph_pause",
    "max_chars", "min_chars", "trim_silence", "speed_jitter", "prosody",
    "fx", "pitch_shift", "fx_jitter", "reverb_mix", "fast_start", "first_chars",
    "emotion_strength", "oral", "voice_changer",
)


def _bool(value) -> bool:
    if isinstance(value, str):
        return value.strip().lower() not in ("", "0", "false", "no", "off", "none")
    return bool(value)


def _coerce(key: str, value):
    if key in ("humanize", "segment", "segment_rvc", "trim_silence", "prosody", "fx", "fast_start"):
        return _bool(value)
    if key in ("max_chars", "min_chars", "top_k", "sample_steps", "first_chars"):
        return int(value)
    if key in ("text_split_method", "persona", "emotion", "edge_voice", "voice_changer"):
        return str(value)
    return float(value)


def _unique(items: list[str]) -> list[str]:
    return list(dict.fromkeys(item for item in items if item))


class SynthEngine:
    def __init__(self, cfg: AppConfig, store=None) -> None:
        self.cfg = cfg
        self.store = store
        self.mock = MockBackend(cfg)
        self.gptsovits = GptSovitsBackend(cfg)
        self.rvc = RvcBackend(cfg)
        self.openai = OpenAiTtsBackend(cfg)
        self.edge = EdgeTtsBackend(cfg)

    def status(self) -> dict:
        return {
            "chain": list(self.cfg.backend.chain),
            "gptsovits": self.cfg.backend.gptsovits_url or None,
            "rvc": self.cfg.backend.rvc_url or None,
            "base_tts": self.cfg.backend.base_tts_url or None,
            "edge": self.edge.available(),
            "stream": True,
            "speech": {
                "segment": self.cfg.speech.segment,
                "humanize": self.cfg.speech.humanize,
                "persona": self.cfg.speech.persona,
                "prosody": self.cfg.speech.prosody,
                "fast_start": self.cfg.speech.fast_start,
                "fx": self.cfg.speech.fx and fx.available(),
                "emotion_strength": self.cfg.speech.emotion_strength,
                "oral": self.cfg.speech.oral,
                "voice_changer": self.cfg.speech.voice_changer,
                "word_sync": True,
                "ffmpeg": audio.ffmpeg_available(),
            },
        }

    # ---------- 对外入口 ----------

    def plan(self, text: str, profile: VoiceProfile, options: dict | None = None) -> dict:
        """只做「文本 → 韵律计划」，不合成音频；给 Live2D/前端做口型与动作同步。"""
        options = dict(options or {})
        cfg = self._speech_cfg(profile, options)
        raw = str(text or "")
        emotion = cfg.emotion or speech.detect_emotion(raw)
        if str(emotion).lower() in ("auto", "detect"):
            emotion = speech.detect_emotion(raw)
        prepared, segments = speech.prepare_request(raw, cfg, emotion)
        chunks = speech.plan_segments(segments, cfg) if cfg.segment else []
        if not chunks:
            first = segments[0]
            chunks = [
                speech.SpeechChunk(
                    prepared, 0.0, 1.0, 1.0, first.emotion, list(first.tags), 0.0, first.strength
                )
            ]
        return {
            "persona": cfg.persona,
            "emotion": emotion or "neutral",
            "prepared": prepared,
            "segments": [
                {
                    "text": item.text,
                    "pause": round(item.pause, 3),
                    "speed": round(item.speed * cfg.speed, 3),
                    "gain": round(item.gain, 3),
                    "emotion": item.emotion,
                    "tags": list(item.tags),
                    "pitch": round(item.pitch, 2),
                    "strength": round(item.strength, 2),
                }
                for item in chunks
            ],
            "total_pause": round(sum(item.pause for item in chunks), 3),
        }

    def synthesize(self, text: str, profile: VoiceProfile, speed: float | None = None, options: dict | None = None) -> SynthResult:
        cfg, params, emotion, chunks = self._request_context(text, profile, speed, options)

        notes: list[str] = []

        # 大肥鱼这类 RVC 音色：逐句合成底声、拼接停顿，再一次性换声。
        # 这样既保留句级节奏，又不会为每一句加载/推理一次 RVC。
        rvc_batch = (
            profile.has_model()
            and "rvc" in self.cfg.backend.chain
            and not cfg.segment_rvc
            and len(chunks) > 1
        )

        if rvc_batch:
            result = self._rvc_batch(chunks, profile, params, cfg, notes)
            if result is None:
                fallback = self.mock.synthesize(text, profile, params)
                fallback.persona = cfg.persona
                fallback.emotion = emotion or "neutral"
                fallback.segments = len(chunks)
                fallback.notes = _unique(notes + fallback.notes + ["底声合成失败，整段降级为提示音"])
                return fallback
        elif len(chunks) == 1:
            chunk = chunks[0]
            chunk_params = speech.sampling_params(cfg, params, index=0, count=1)
            chunk_params["speed"] = float(chunk_params.get("speed", 1.0)) * chunk.speed
            chunk_params["emotion"] = chunk.emotion
            chunk_params["emotion_strength"] = chunk.strength
            chunk_params["tags"] = list(chunk.tags)
            chunk_params["persona"] = cfg.persona
            result = self._synthesize_once(chunk.text, profile, chunk_params, notes)
            if result.backend != "mock":
                result.audio = self._change_voice(result.audio, cfg, notes)
            if result.backend != "mock" and cfg.fx:
                extra = 0.0 if result.backend == "edge" else chunk.pitch
                processed, fx_note = fx.apply(result.audio, cfg, jitter=True, extra_pitch=extra)
                if processed is not None:
                    result.audio = processed
                if fx_note:
                    notes.append(fx_note)
            if result.backend != "mock" and abs(chunk.gain - 1.0) > 1e-3:
                result.audio = audio.scale_wav(result.audio, chunk.gain)
        else:
            results: list[tuple[SynthResult, float, float]] = []
            for index, chunk in enumerate(chunks):
                chunk_params = speech.sampling_params(cfg, params, index=index, count=len(chunks))
                chunk_params["speed"] = float(chunk_params.get("speed", 1.0)) * chunk.speed
                chunk_params["emotion"] = chunk.emotion
                chunk_params["emotion_strength"] = chunk.strength
                chunk_params["tags"] = list(chunk.tags)
                chunk_params["persona"] = cfg.persona
                chunk_result = self._synthesize_once(chunk.text, profile, chunk_params, notes)
                if chunk_result.backend == "mock":
                    fallback = self.mock.synthesize(text, profile, params)
                    fallback.persona = cfg.persona
                    fallback.emotion = emotion or "neutral"
                    fallback.segments = len(chunks)
                    fallback.notes = _unique(notes + fallback.notes + [f"第 {index + 1} 句真实引擎不可用，整段降级为提示音"])
                    return fallback
                chunk_result.audio = self._change_voice(chunk_result.audio, cfg, notes)
                if cfg.fx:
                    extra = 0.0 if chunk_result.backend == "edge" else chunk.pitch
                    processed, fx_note = fx.apply(chunk_result.audio, cfg, jitter=True, extra_pitch=extra)
                    if processed is not None:
                        chunk_result.audio = processed
                    if fx_note:
                        notes.append(fx_note)
                results.append((chunk_result, chunk.pause, chunk.gain))

            merged, join_note = humanize.join(
                [(item.audio, pause, gain) for item, pause, gain in results],
                cfg,
            )
            if merged is None:
                result = results[0][0]
                notes.append(join_note)
            else:
                first = results[0][0]
                result = SynthResult(
                    audio=merged,
                    format="wav",
                    backend=first.backend,
                    sample_rate=first.sample_rate,
                    notes=[join_note] if join_note else [],
                )

        if result.backend != "mock" and cfg.humanize:
            polished, note = humanize.polish(result.audio, cfg)
            if polished is not None:
                result.audio = polished
            if note:
                notes.append(note)

        result.persona = cfg.persona
        result.emotion = emotion or "neutral"
        result.segments = len(chunks)
        if not result.word_timings:
            joined_text = "".join(chunk.text for chunk in chunks)
            duration = float(audio.wav_info(result.audio).get("duration", 0.0))
            result.word_timings = speech.estimate_timings(joined_text, duration)
        notes.append(f"语气 {cfg.persona} · 情绪 {result.emotion} · {len(chunks)} 句")
        result.notes = _unique(notes + result.notes)
        return result

    def synthesize_stream(self, text: str, profile: VoiceProfile, speed: float | None = None, options: dict | None = None):
        """逐句产出音频：首句合成完就能播，不用等整段回复。

        这是低延迟流式的核心：把 RealtimeTTS「文本流 → 音频流」的思路
        落在这条链路上——先分句，每合成完一句就 `yield`，桌宠可以边播边等。
        流式模式不做整段响度归一（必须等全部音频），只做句级后处理。
        """
        cfg, params, _emotion, chunks = self._request_context(text, profile, speed, options)
        started = time.monotonic()
        for index, chunk in enumerate(chunks):
            notes: list[str] = []
            chunk_params = speech.sampling_params(cfg, params, index=index, count=len(chunks))
            chunk_params["speed"] = float(chunk_params.get("speed", 1.0)) * chunk.speed
            chunk_params["emotion"] = chunk.emotion
            chunk_params["emotion_strength"] = chunk.strength
            chunk_params["tags"] = list(chunk.tags)
            chunk_params["persona"] = cfg.persona
            result = self._synthesize_once(chunk.text, profile, chunk_params, notes)
            audio_out = result.audio
            if result.backend != "mock":
                audio_out = self._change_voice(audio_out, cfg, notes)
                if cfg.fx:
                    extra = 0.0 if result.backend == "edge" else chunk.pitch
                    processed, fx_note = fx.apply(audio_out, cfg, jitter=True, extra_pitch=extra)
                    if processed is not None:
                        audio_out = processed
                    if fx_note:
                        notes.append(fx_note)
                if abs(chunk.gain - 1.0) > 1e-3:
                    audio_out = audio.scale_wav(audio_out, chunk.gain)
                # Edge 的时间戳以原始音频为基准，裁掉开头静音会让字幕提前，故跳过裁剪。
                if cfg.trim_silence and not result.word_timings:
                    audio_out = audio.trim_wav_silence(audio_out)
            if not result.word_timings:
                duration = float(audio.wav_info(audio_out).get("duration", 0.0))
                result.word_timings = speech.estimate_timings(chunk.text, duration)
            yield StreamChunk(
                audio=audio_out,
                text=chunk.text,
                index=index,
                format=result.format,
                backend=result.backend,
                sample_rate=result.sample_rate,
                pause=chunk.pause,
                speed=round(chunk.speed * cfg.speed, 3),
                gain=round(chunk.gain, 3),
                emotion=chunk.emotion,
                tags=list(chunk.tags),
                word_timings=result.word_timings,
                elapsed=round(time.monotonic() - started, 3),
                notes=_unique(notes + result.notes),
            )

    # ---------- 参数合并 ----------

    def _request_context(self, text: str, profile: VoiceProfile, speed, options: dict | None):
        """把一次请求整理成：人声配置、引擎参数、情绪、分句计划。

        `synthesize` 和 `synthesize_stream` 共用同一套整理逻辑，
        保证「流式」和「整段」听到的是同一个语气。
        """
        options = dict(options or {})
        params = dict(profile.params)
        if speed is not None:
            try:
                params["speed"] = float(speed)
            except (TypeError, ValueError):
                pass
        for key in _TTS_KEYS:
            if options.get(key) is not None:
                params[key] = options[key]

        cfg = self._speech_cfg(profile, options)
        profile_changer = profile.params.get("voice_changer")
        if profile_changer and options.get("voice_changer") is None:
            cfg.voice_changer = str(profile_changer)
        # 音色档案的 speed 默认是 1.0；没有显式改过时用角色语气的基准语速。
        if speed is None and options.get("speed") is None and abs(float(params.get("speed", 1.0)) - 1.0) < 1e-3:
            params["speed"] = cfg.speed
        raw_text = str(text or "")
        emotion = cfg.emotion or speech.detect_emotion(raw_text)
        if str(emotion).lower() in ("auto", "detect"):
            emotion = speech.detect_emotion(raw_text)
        prepared, segments = speech.prepare_request(raw_text, cfg, emotion)
        chunks = speech.plan_segments(segments, cfg) if cfg.segment else []
        if not chunks:
            first = segments[0]
            chunks = [
                speech.SpeechChunk(
                    prepared,
                    0.0,
                    1.0,
                    1.0,
                    first.emotion,
                    list(first.tags),
                    0.0,
                    first.strength,
                )
            ]
        params["emotion_strength"] = cfg.emotion_strength
        return cfg, params, emotion, chunks

    def _speech_cfg(self, profile: VoiceProfile, options: dict):
        cfg = replace(self.cfg.speech)
        persona = options.get("persona") or profile.params.get("persona") or cfg.persona
        cfg = speech.with_persona(cfg, str(persona))
        explicit_speed = options.get("speed")
        if explicit_speed is None:
            profile_speed = profile.params.get("speed")
            if profile_speed is not None and abs(float(profile_speed) - 1.0) > 1e-3:
                explicit_speed = profile_speed
        if explicit_speed is not None:
            try:
                cfg.speed = float(explicit_speed)
            except (TypeError, ValueError):
                pass
        for key in _FX_KEYS:
            for source in (profile.params, options):
                if source.get(key) is not None:
                    try:
                        setattr(cfg, key, _coerce(key, source[key]))
                    except (TypeError, ValueError):
                        continue
        emotion = options.get("emotion") or profile.params.get("emotion") or cfg.emotion
        cfg.emotion = str(emotion or "")
        custom = options.get("emotion_params")
        if not isinstance(custom, dict):
            custom = profile.params.get("emotion_params")
        if isinstance(custom, dict):
            cfg.emotion_params = custom
        return cfg

    def _rvc_batch(
        self,
        chunks: list[speech.SpeechChunk],
        profile: VoiceProfile,
        params: dict,
        cfg,
        notes: list[str],
    ) -> SynthResult | None:
        """逐句底声 + 句间停顿 + 一次性 RVC，兼顾节奏和推理成本。"""
        bases: list[tuple[SynthResult, float]] = []
        for index, chunk in enumerate(chunks):
            chunk_params = speech.sampling_params(cfg, params, index=index, count=len(chunks))
            chunk_params["speed"] = float(chunk_params.get("speed", 1.0)) * chunk.speed
            chunk_params["emotion"] = chunk.emotion
            chunk_params["emotion_strength"] = chunk.strength
            chunk_params["tags"] = list(chunk.tags)
            chunk_params["persona"] = cfg.persona
            base = self._base_speech(chunk.text, profile, chunk_params, notes)
            if base.backend == "mock":
                return None
            base.audio = audio.scale_wav(base.audio, chunk.gain)
            bases.append((base, chunk.pause))

        joined, join_note = humanize.join([(item.audio, pause, 1.0) for item, pause in bases], cfg)
        if joined is None:
            notes.append(join_note)
            return bases[0][0]
        try:
            result = self.rvc.convert(joined, profile, params)
            result.audio = self._change_voice(result.audio, cfg, notes)
            if cfg.fx:
                processed, fx_note = fx.apply(result.audio, cfg, jitter=False)
                if processed is not None:
                    result.audio = processed
                if fx_note:
                    notes.append(fx_note)
            notes.append(f"{join_note}，一次性换声")
            return result
        except BackendUnavailable as exc:
            notes.append(f"RVC 不可用，返回未换声底声：{exc}")
            first = bases[0][0]
            audio_out = joined
            audio_out = self._change_voice(audio_out, cfg, notes)
            if cfg.fx:
                processed, fx_note = fx.apply(joined, cfg, jitter=False)
                if processed is not None:
                    audio_out = processed
                if fx_note:
                    notes.append(fx_note)
            return SynthResult(
                audio=audio_out,
                format="wav",
                backend=first.backend,
                sample_rate=first.sample_rate,
            )

    # ---------- 单次合成（原有降级链路） ----------

    def _change_voice(self, data: bytes, cfg, notes: list[str]) -> bytes:
        """按预设做 DSP 变声；off/失败时原样返回，保证主链路不断。"""
        if voicefx.normalize(cfg.voice_changer) == "off":
            return data
        changed, note = voicefx.apply(data, cfg.voice_changer)
        if note:
            notes.append(note)
        return changed if changed is not None else data

    def _synthesize_once(self, text: str, profile: VoiceProfile, params: dict, notes: list[str]) -> SynthResult:
        # 只有权重时才能换声；先拿底声
        if profile.has_model() and "rvc" in self.cfg.backend.chain:
            base = self._base_speech(text, profile, params, notes)
            try:
                result = self.rvc.convert(base.audio, profile, params)
                if base.backend != "mock":
                    notes.append(f"底声来自 {base.backend}")
                return result
            except BackendUnavailable as exc:
                notes.append(f"RVC 不可用，先返回未换声的底声：{exc}")
                return base

        if profile.has_reference() and "gptsovits" in self.cfg.backend.chain:
            try:
                return self.gptsovits.synthesize(text, profile, params)
            except BackendUnavailable as exc:
                notes.append(f"GPT-SoVITS 不可用：{exc}")

        if self.edge.available() and "edge" in self.cfg.backend.chain:
            try:
                result = self.edge.synthesize(text, profile, params)
                notes.extend(result.notes)
                return result
            except BackendUnavailable as exc:
                notes.append(f"Edge TTS 不可用：{exc}")

        return self.mock.synthesize(text, profile, params)

    def _base_speech(self, text: str, profile: VoiceProfile, params: dict, notes: list[str]) -> SynthResult:
        if self.openai.available():
            try:
                return self.openai.synthesize(text, profile, params)
            except BackendUnavailable as exc:
                notes.append(f"底声 TTS 不可用：{exc}")
        # 本地没有底声 TTS 时，用 Edge 的拟人神经音色当底声，比提示音响得多。
        if self.edge.available():
            try:
                result = self.edge.synthesize(text, profile, params)
                notes.extend(result.notes)
                return result
            except BackendUnavailable as exc:
                notes.append(f"Edge 底声不可用：{exc}")
        # 没配底声 TTS 时，用 GPT-SoVITS 拿档案库里任意参考音色合成底声，
        # 这样「初音未来」这类只有 .pth 的音色也能说出人话再换声。
        fallback = self._gptsovits_base(text, params, notes)
        if fallback is not None:
            return fallback
        notes.append("没有配置 base_tts_url，底声用提示音代替（换声后仍是提示音）")
        return self.mock.synthesize(text, profile, params)

    def _gptsovits_base(self, text: str, params: dict, notes: list[str]) -> SynthResult | None:
        if "gptsovits" not in self.cfg.backend.chain or not self.cfg.backend.gptsovits_url:
            return None
        if self.store is None:
            return None
        for candidate in self.store.list():
            if not candidate.has_reference() or candidate.kind == "mock":
                continue
            try:
                result = self.gptsovits.synthesize(text, candidate, params)
            except BackendUnavailable as exc:
                notes.append(f"GPT-SoVITS 底声不可用：{exc}")
                return None
            notes.append(f"底声来自 GPT-SoVITS 参考音色「{candidate.name}」")
            return result
        notes.append("档案库里没有可用的参考音色，没法给 RVC 合成底声")
        return None
