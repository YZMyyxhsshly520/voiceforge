"""兜底音源：公开网络上的参考音频（默认关闭）。

这条路只做「搜索 + 给出链接」，用于找不到现成 RVC 权重、但有干净人声
片段时走 GPT-SoVITS 零样本克隆。因为涉及他人声音权益，必须在配置里显式
打开 `allow_web_samples` 并在调用时确认授权。搜索依赖 DuckDuckGo 的 HTML
页面，失败时安静返回空列表，不影响主流程。
"""

from __future__ import annotations

import html
import re
import urllib.parse
import urllib.request

from .config import AppConfig
from .models import Candidate

LINK_RE = re.compile(r'<a[^>]+class="result__a"[^>]+href="([^"]+)"[^>]*>(.*?)</a>', re.I | re.S)
TAG_RE = re.compile(r"<[^>]+>")


def _clean(fragment: str) -> str:
    return html.unescape(TAG_RE.sub("", fragment)).strip()


def _unwrap(link: str) -> str:
    """DuckDuckGo 的结果链接是 /l/?uddg=<编码后的真实地址>。"""
    parsed = urllib.parse.urlparse(link if link.startswith("http") else "https:" + link)
    query = urllib.parse.parse_qs(parsed.query)
    if "uddg" in query:
        return query["uddg"][0]
    return link


def search_reference_audio(query: str, cfg: AppConfig) -> list[Candidate]:
    if not cfg.catalog.allow_web_samples:
        return []
    url = "https://duckduckgo.com/html/?q=" + urllib.parse.quote(f"{query} 语音台词 片段")
    request = urllib.request.Request(url, headers={"User-Agent": cfg.catalog.user_agent})
    try:
        with urllib.request.urlopen(request, timeout=cfg.catalog.http_timeout) as response:
            page = response.read().decode("utf-8", "replace")
    except Exception:
        return []
    out: list[Candidate] = []
    for link, title in LINK_RE.findall(page)[:10]:
        real = _unwrap(link)
        if not real.startswith("http"):
            continue
        out.append(Candidate(provider="web", title=_clean(title) or real, url=real, detail="公开网页"))
    return out
