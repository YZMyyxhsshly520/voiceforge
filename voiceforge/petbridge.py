"""通用 AI 宠物事件桥：把各家工具的 hook / statusline 事件统一成一句话和一段语音。

CC Switch 本身是供应商切换器，不提供宠物 API；它管理的 AI 工具各有自己的宠物/通知形态
（Claude Code hooks、Codex notify、OpenCode 插件、MCP 工具等）。这里不绑定具体平台，
只做三件事：

1. 从任意 JSON 里认出事件名（Stop / agent-turn-complete / Notification…）；
2. 生成一句符合情绪的短台词，必要时读取 Claude 的 transcript 拿最后一句回复；
3. 合成音频，并可在本机直接播放。

任何能执行命令或发 HTTP 的工具，都可以把事件 POST 到 /v1/pet/hook/{tool} 后得到声音。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import uuid
from pathlib import Path

MAX_TEXT = 140

EVENT_ALIASES = {
    "sessionstart": "session_start",
    "session-start": "session_start",
    "session_start": "session_start",
    "start": "session_start",
    "userpromptsubmit": "prompt",
    "user-prompt-submit": "prompt",
    "prompt": "prompt",
    "pretooluse": "tool",
    "pre-tool-use": "tool",
    "posttooluse": "tool",
    "post-tool-use": "tool",
    "tool": "tool",
    "stop": "done",
    "done": "done",
    "completed": "done",
    "complete": "done",
    "success": "done",
    "agent-turn-complete": "done",
    "agent_turn_complete": "done",
    "notification": "notification",
    "notify": "notification",
    "permission": "notification",
    "permissionrequest": "notification",
    "ask": "notification",
    "error": "error",
    "failed": "error",
    "failure": "error",
    "idle": "idle",
    "waiting": "idle",
    "sessionend": "idle",
    "session-end": "idle",
    "thinking": "thinking",
    "reasoning": "thinking",
}

EVENT_EMOTION = {
    "session_start": "joy",
    "prompt": "soft",
    "tool": "soft",
    "thinking": "soft",
    "done": "joy",
    "notification": "surprise",
    "error": "sad",
    "idle": "sleepy",
}

EVENT_LINES = {
    "session_start": (
        "[joy]开工啦，我在这里陪着你。",
        "[soft]欢迎回来，今天想先做什么？",
        "[joy]准备好啦，随时可以开始。",
    ),
    "prompt": (
        "[soft]收到，我先想想。",
        "[joy]好，交给我吧。",
        "[soft]明白，马上处理。",
    ),
    "tool": (
        "[soft]正在处理，稍等一下。",
        "[soft]我来看看这一步。",
    ),
    "thinking": (
        "[soft]让我想一想。",
        "[soft]嗯…整理一下思路。",
    ),
    "done": (
        "[joy]搞定啦！[laugh]要不要检查一下？",
        "[proud]完成，厉害吧？",
        "[joy]这一轮结束了，休息一下？",
    ),
    "notification": (
        "[surprise]有新的消息需要你确认。",
        "[soft]主人，看一下这边。",
        "[surprise]诶？需要你做决定。",
    ),
    "error": (
        "[sad]这一步出错了，我们一起看看。",
        "[fear]有点不对，快来看一下。",
        "[soft]遇到点问题，别急，我陪你查。",
    ),
    "idle": (
        "[sleepy]我先打个盹，需要就叫我。",
        "[soft]忙完了吗？要不要歇一会儿。",
    ),
}

TEXT_KEYS = (
    "text",
    "message",
    "last-assistant-message",
    "last_assistant_message",
    "lastAssistantMessage",
    "summary",
    "content",
    "prompt",
    "input",
)

_EVENT_KEYS = ("hook_event_name", "hookEventName", "event", "event_name", "eventName", "type", "kind")


def tool_id(value: str | None) -> str:
    """把 claude_code / Claude Code / claude.code 归一成 claude-code。"""
    text = re.sub(r"[\s_.]+", "-", str(value or "generic").strip().lower())
    return re.sub(r"[^a-z0-9-]", "", text) or "generic"


def _first_text(payload: dict) -> str:
    for key in TEXT_KEYS:
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
        if isinstance(value, (int, float)):
            return str(value)
    return ""


def _read_transcript(path: str) -> str:
    """Claude Code 的 Stop 事件不带最后回复，从 transcript 末尾补一条。"""
    if not path:
        return ""
    file = Path(path)
    if not file.is_file() or file.stat().st_size > 30 * 1024 * 1024:
        return ""
    try:
        with file.open("rb") as handle:
            handle.seek(max(0, file.stat().st_size - 200_000))
            lines = handle.read().decode("utf-8", "replace").splitlines()
    except OSError:
        return ""
    for line in reversed(lines):
        try:
            item = json.loads(line)
        except json.JSONDecodeError:
            continue
        if item.get("type") != "assistant":
            continue
        message = item.get("message") or {}
        content = message.get("content")
        if isinstance(content, str) and content.strip():
            return content.strip()
        if isinstance(content, list):
            texts = [part.get("text", "") for part in content if isinstance(part, dict) and part.get("type") == "text"]
            joined = " ".join(texts).strip()
            if joined:
                return joined
    return ""


def _clean(text: str) -> str:
    text = re.sub(r"[`*_#>]+", "", text)
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) <= MAX_TEXT:
        return text
    cut = text[:MAX_TEXT]
    for mark in ("。", "！", "？", "，", ".", "!", "?", ","):
        index = cut.rfind(mark)
        if index >= 40:
            return cut[: index + 1]
    return cut.rstrip() + "…"


def canonical_event(tool: str, payload: dict) -> str:
    raw = ""
    for key in _EVENT_KEYS:
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            raw = value.strip()
            break
    key = re.sub(r"[\s_]+", "-", raw.lower())
    if key in EVENT_ALIASES:
        return EVENT_ALIASES[key]
    if "complete" in key or "stop" in key or "done" in key:
        return "done"
    if "error" in key or "fail" in key:
        return "error"
    if "notif" in key or "permission" in key:
        return "notification"
    if "start" in key:
        return "session_start"
    if _first_text(payload):
        return "notification"
    return "idle"


def compose(
    tool: str,
    payload: dict,
    *,
    event: str = "",
    text: str = "",
    voice: str = "",
) -> dict:
    """返回 {tool, event, text, emotion, voice}；text 已带情绪标记。"""
    tool = tool_id(tool)
    if event:
        key = re.sub(r"[\s_]+", "-", event.strip().lower())
        name = EVENT_ALIASES.get(key, event.strip().lower())
    else:
        name = canonical_event(tool, payload)
    name = re.sub(r"[^a-z0-9_]", "", name) or "notification"

    spoken = text.strip() if text else ""
    if not spoken:
        if name in ("notification", "error"):
            spoken = _first_text(payload)
        if not spoken and name == "done":
            spoken = _read_transcript(str(payload.get("transcript_path") or ""))
    if spoken:
        spoken = _clean(spoken)
    if not spoken:
        lines = EVENT_LINES.get(name) or EVENT_LINES["notification"]
        digest = hashlib.md5(f"{tool}:{name}".encode("utf-8")).hexdigest()
        spoken = lines[int(digest, 16) % len(lines)]
    elif not re.match(r"^\s*\[[^\]]+\]", spoken):
        spoken = f"[{EVENT_EMOTION.get(name, 'neutral')}]" + spoken
    return {
        "tool": tool,
        "event": name,
        "text": spoken,
        "emotion": EVENT_EMOTION.get(name, "neutral"),
        "voice": voice,
    }


def play_bytes(data: bytes, fmt: str = "wav") -> bool:
    """在本机异步播放；wav 走 winsound，其它格式或非 Windows 走 ffplay。"""
    suffix = "wav" if fmt in ("wav", "pcm") else fmt
    path = Path(tempfile.gettempdir()) / f"voiceforge-pet-{uuid.uuid4().hex}.{suffix}"
    try:
        path.write_bytes(data)
    except OSError:
        return False
    if os.name == "nt" and suffix == "wav":
        try:
            import winsound

            winsound.PlaySound(str(path), winsound.SND_FILENAME | winsound.SND_ASYNC)
            return True
        except Exception:
            pass
    ffplay = shutil.which("ffplay")
    if ffplay:
        try:
            subprocess.Popen(
                [ffplay, "-nodisp", "-autoexit", "-loglevel", "quiet", str(path)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            return True
        except OSError:
            return False
    return False
