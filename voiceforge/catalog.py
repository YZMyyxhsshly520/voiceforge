"""音源检索：HuggingFace 模型库 / GitHub 仓库。

只用标准库 urllib，不引入 requests；所有网络失败都转成可读的中文提示，
让上层决定是报错还是降级。
"""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from . import matcher
from .config import CatalogConfig
from .models import Candidate

MAX_DOWNLOAD_BYTES = 4 << 30  # 4 GB，挡住异常大的文件


class CatalogError(Exception):
    pass


def _request(url: str, cfg: CatalogConfig, *, accept: str = "application/json") -> urllib.request.Request:
    return urllib.request.Request(
        url,
        headers={
            "User-Agent": cfg.user_agent,
            "Accept": accept,
        },
    )


def http_json(url: str, cfg: CatalogConfig) -> object:
    try:
        with urllib.request.urlopen(_request(url, cfg), timeout=cfg.http_timeout) as response:
            return json.loads(response.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as exc:
        raise CatalogError(f"请求 {url} 失败：HTTP {exc.code}") from exc
    except urllib.error.URLError as exc:
        raise CatalogError(f"连不上 {url}：{exc.reason}") from exc
    except json.JSONDecodeError as exc:
        raise CatalogError(f"{url} 返回的不是 JSON") from exc


def download(url: str, dest: str | Path, cfg: CatalogConfig) -> Path:
    """下载到 dest，返回路径。超过体积上限会中断。"""
    target = Path(dest)
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        with urllib.request.urlopen(_request(url, cfg, accept="*/*"), timeout=max(cfg.http_timeout, 60)) as response:
            total = 0
            with open(target, "wb") as handle:
                while True:
                    chunk = response.read(1 << 20)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > MAX_DOWNLOAD_BYTES:
                        raise CatalogError("文件超过 4 GB，已中断下载")
                    handle.write(chunk)
    except urllib.error.HTTPError as exc:
        raise CatalogError(f"下载 {url} 失败：HTTP {exc.code}（可能需要登录或授权）") from exc
    except urllib.error.URLError as exc:
        raise CatalogError(f"下载 {url} 失败：{exc.reason}") from exc
    if target.stat().st_size == 0:
        raise CatalogError(f"{url} 下载下来是空文件")
    return target


def search_huggingface(query: str, cfg: CatalogConfig) -> list[Candidate]:
    base = cfg.hf_base.rstrip("/")
    url = (
        f"{base}/api/models?search="
        + urllib.parse.quote(query)
        + f"&limit={cfg.hf_limit}&sort=downloads&direction=-1"
    )
    try:
        raw = http_json(url, cfg)
    except CatalogError:
        return []
    if not isinstance(raw, list):
        return []
    out: list[Candidate] = []
    for item in raw:
        model_id = str(item.get("modelId") or item.get("id") or "")
        if not model_id:
            continue
        tags = [str(t) for t in (item.get("tags") or [])]
        out.append(
            Candidate(
                provider="huggingface",
                title=model_id,
                url=f"{base}/{model_id}",
                detail=", ".join(tags[:8]) + f"  ·  ↓{item.get('downloads', 0)}",
            )
        )
    return out


def huggingface_files(candidate: Candidate, cfg: CatalogConfig) -> Candidate:
    """补全候选里的可下载文件（.pth / .index / 参考音频）。"""
    base = cfg.hf_base.rstrip("/")
    model_id = candidate.title
    data = http_json(f"{base}/api/models/{urllib.parse.quote(model_id)}", cfg)
    if not isinstance(data, dict):
        return candidate
    siblings = data.get("siblings") or []
    names = [str(s.get("rfilename", "")) for s in siblings if isinstance(s, dict)]
    files: list[dict[str, str]] = []
    for name in names:
        lower = name.lower()
        if lower.endswith((".pth", ".pt", ".ckpt")):
            kind = "model"
        elif lower.endswith(".index"):
            kind = "index"
        elif lower.endswith((".wav", ".mp3", ".flac")):
            kind = "reference"
        else:
            continue
        files.append(
            {
                "name": name,
                "kind": kind,
                "url": f"{base}/{model_id}/resolve/main/{urllib.parse.quote(name)}",
            }
        )
    # 模型排前面，方便上层直接取第一个
    files.sort(key=lambda f: {"model": 0, "index": 1, "reference": 2}[f["kind"]])
    candidate.files = files
    return candidate


def search_github(query: str, cfg: CatalogConfig) -> list[Candidate]:
    url = (
        "https://api.github.com/search/repositories?q="
        + urllib.parse.quote(f"{query} rvc")
        + f"&sort=stars&per_page={min(cfg.hf_limit, 10)}"
    )
    try:
        raw = http_json(url, cfg)
    except CatalogError:
        return []
    if not isinstance(raw, dict):
        return []
    out: list[Candidate] = []
    for item in raw.get("items") or []:
        if not isinstance(item, dict):
            continue
        out.append(
            Candidate(
                provider="github",
                title=str(item.get("full_name", "")),
                url=str(item.get("html_url", "")),
                detail=f"★{item.get('stargazers_count', 0)} · {item.get('description') or ''}"[:160],
            )
        )
    return out


def search(query: str, cfg: CatalogConfig) -> list[Candidate]:
    """合并多源结果并按相关度排序。没有可下载文件的仓库仍然保留，供人工判断。"""
    candidates = search_huggingface(query, cfg)
    if cfg.github_search:
        candidates += search_github(query, cfg)
    return matcher.rank(query, candidates, lambda c: c.texts)


def check_reachability(cfg: CatalogConfig) -> dict[str, dict]:
    """给 doctor 用：确认检索源到底通不通，避免「搜不到」被误认为「没有」。"""
    probes = {
        "huggingface": f"{cfg.hf_base.rstrip('/')}/api/models?limit=1",
        "github": "https://api.github.com/rate_limit",
    }
    out: dict[str, dict] = {}
    for name, url in probes.items():
        try:
            http_json(url, cfg)
            out[name] = {"ok": True}
        except CatalogError as exc:
            out[name] = {"ok": False, "error": str(exc)}
    return out
