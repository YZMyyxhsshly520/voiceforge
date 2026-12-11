"""推理引擎进程监管：安装插件 / 启动服务时把 GPT-SoVITS(5000) 和 RVC(9881) 拉起来。

这里只做「找得到就启动、找不到就说明白」这件事：
- 先看端口通不通，通了就直接复用，不重复启动；
- 端口不通就按配置里的目录找启动脚本（项目 engines/<名字>、项目根目录下的同名目录，
  以及 C/D/E 盘和用户目录下几个常见安装位置），找到就 Popen；
- 找不到就返回「未安装」并在提示里给出放哪儿，绝不让整个服务起不来。

启动的进程记在 ServiceManager 里，voiceforge serve 退出时一起收掉（Windows 用
taskkill /T 结束整棵树，避免 python 子进程残留）。
"""

from __future__ import annotations

import atexit
import os
import socket
import subprocess
import sys
import time
import urllib.parse
from pathlib import Path

from .config import AppConfig, EngineConfig

PROJECT_ROOT = Path(__file__).resolve().parent.parent

# 同一个引擎在不同整合包里叫法不一样，按顺序找
COMMON_NAMES = {
    "gptsovits": [
        "GPT-SoVITS",
        "GPT-SoVITS-Bundle",
        "GPT_SoVITS",
        "gpt-sovits",
        "GPT-SoVITS-1004",
    ],
    "rvc": [
        "RVC",
        "rvc",
        "Retrieval-based-Voice-Conversion-WebUI",
        "cortico-world-rvc-for-coopanion",
        "RVC-WebUI",
    ],
}

# 脚本名 → 默认启动参数（没在配置里写 args 时用）
SCRIPT_ARGS = {
    "api_v2.py": lambda port: ["-a", "127.0.0.1", "-p", str(port)],
    "api.py": lambda port: ["-p", str(port)],
}

DEFAULT_PORTS = {"gptsovits": 5000, "rvc": 9881}


def url_port(url: str) -> int:
    parsed = urllib.parse.urlparse(url)
    if parsed.port:
        return parsed.port
    return 443 if parsed.scheme == "https" else 80


def tcp_ok(url: str, timeout: float = 1.0) -> bool:
    """只看端口通不通，不要求引擎真的能推理（握手要模型，太慢）。"""
    if not url:
        return False
    parsed = urllib.parse.urlparse(url)
    if not parsed.hostname:
        return False
    try:
        with socket.create_connection((parsed.hostname, url_port(url)), timeout=timeout):
            return True
    except OSError:
        return False


def wait_port(url: str, timeout: float, proc: subprocess.Popen | None = None, interval: float = 0.5) -> bool:
    """等端口起来；进程中途退出就提前返回 False，不干等到超时。"""
    deadline = time.monotonic() + max(0.0, timeout)
    while time.monotonic() < deadline:
        if tcp_ok(url, 0.8):
            return True
        if proc is not None and proc.poll() is not None:
            return False
        time.sleep(interval)
    return tcp_ok(url, 0.8)


def pids_on_port(port: int) -> list[int]:
    """Windows 上按端口找监听进程，用来收掉不是本进程拉起的引擎。"""
    if not port or os.name != "nt":
        return []
    try:
        out = subprocess.run(
            ["netstat", "-ano"], capture_output=True, text=True, check=False, timeout=15
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    pids: set[int] = set()
    for line in out.splitlines():
        parts = line.split()
        if not any(p.upper() == "LISTENING" for p in parts):
            continue
        if not any(p.rsplit(":", 1)[-1] == str(port) for p in parts[:3]):
            continue
        try:
            pids.add(int(parts[-1]))
        except ValueError:
            continue
    return sorted(pids)


class ServiceManager:
    """按配置启动/停止推理引擎，并记住自己拉起的进程。"""

    def __init__(self, cfg: AppConfig, *, log_dir: str | Path | None = None) -> None:
        self.cfg = cfg
        self.log_dir = Path(log_dir) if log_dir else cfg.work_dir / "engine-logs"
        self.procs: dict[str, subprocess.Popen] = {}
        self.pending: set[str] = set()
        self._logs: list = []
        self._closed = False

    # ---------- 地址 ----------

    def url_of(self, name: str) -> str:
        spec = self.cfg.engines.get(name)
        if spec and spec.url:
            return spec.url
        if name == "gptsovits":
            return self.cfg.backend.gptsovits_url
        if name == "rvc":
            return self.cfg.backend.rvc_url
        if name == "asr":
            return self.cfg.asr.url
        # 兜底：只要配了端口就按本机地址探测，别让健康检查失效
        if spec and spec.port:
            return f"http://127.0.0.1:{spec.port}"
        return ""

    def port_of(self, name: str) -> int:
        spec = self.cfg.engines.get(name)
        if spec and spec.port:
            return spec.port
        url = self.url_of(name)
        if url:
            return url_port(url)
        return DEFAULT_PORTS.get(name, 0)

    def names(self, names: list[str] | None = None) -> list[str]:
        if names:
            return names
        # 先语音合成链路，再 ASR，最后是按配置追加的其它引擎
        ordered = ["gptsovits", "rvc", "asr"]
        return [n for n in ordered if n in self.cfg.engines] + [
            n for n in self.cfg.engines if n not in ordered
        ]

    # ---------- 安装位置 ----------

    def candidates(self, name: str, spec: EngineConfig) -> list[Path]:
        """按优先级列出可能的引擎目录（只查一层，不做全盘搜索）。"""
        dirs: list[Path] = []
        if spec.dir:
            base = Path(spec.dir).expanduser()
            dirs.append(base if base.is_absolute() else PROJECT_ROOT / base)
        dirs.append(PROJECT_ROOT / "engines" / name)
        dirs.append(PROJECT_ROOT / name)
        dirs.append(PROJECT_ROOT / "vendor" / name)
        roots = [Path.home(), Path.home() / "Desktop", Path("C:/"), Path("D:/"), Path("E:/")]
        for root in roots:
            for alias in COMMON_NAMES.get(name, [name]):
                dirs.append(root / alias)
        # 去重但保留顺序
        seen: set[str] = set()
        unique: list[Path] = []
        for item in dirs:
            key = str(item).lower()
            if key not in seen:
                seen.add(key)
                unique.append(item)
        return unique

    def resolve(self, name: str, spec: EngineConfig) -> dict:
        """找到可用的（目录, 启动脚本）；找不到则 script=None 并带上搜索过的位置。"""
        searched: list[str] = []
        for base in self.candidates(name, spec):
            if not base.is_dir():
                continue
            searched.append(str(base))
            for script_name in spec.scripts:
                target = base / script_name
                if target.is_file():
                    return {"dir": base, "script": target, "searched": searched}
            # 整合包常把代码再套一层，例如 GPT-SoVITS/GPT-SoVITS/api_v2.py
            try:
                children = [p for p in base.iterdir() if p.is_dir()]
            except OSError:
                children = []
            for child in children[:12]:
                for script_name in spec.scripts[:2]:
                    target = child / script_name
                    if target.is_file():
                        return {"dir": child, "script": target, "searched": searched}
        return {"dir": None, "script": None, "searched": searched}

    # ---------- 状态 ----------

    def status(self) -> list[dict]:
        items: list[dict] = []
        for name in self.names():
            spec = self.cfg.engines.get(name)
            if spec is None:
                continue
            url = self.url_of(name)
            port = self.port_of(name)
            proc = self.procs.get(name)
            alive = proc is not None and proc.poll() is None
            if not spec.enabled:
                state, message = "disabled", "配置里禁用了"
            elif tcp_ok(url, 0.5):
                self.pending.discard(name)
                state = "running"
                message = "端口已在监听" + ("（本项目启动）" if alive else "（外部进程）")
            elif name in self.pending:
                state = "starting"
                message = "正在启动，模型加载可能比较慢"
            else:
                found = self.resolve(name, spec)
                if found["script"] is None:
                    state, message = "not_installed", f"没找到启动脚本，把引擎放到 {PROJECT_ROOT / 'engines' / name}"
                else:
                    state = "stopped"
                    message = f"已安装：{found['script']}"
            items.append(
                {
                    "name": name,
                    "url": url,
                    "port": port,
                    "state": state,
                    "pid": proc.pid if alive else None,
                    "message": message,
                }
            )
        return items

    # ---------- 启动 ----------

    def start(self, names: list[str] | None = None, *, wait: bool = True, force: bool = False) -> list[dict]:
        results: list[dict] = []
        for name in self.names(names):
            spec = self.cfg.engines.get(name)
            if spec is None:
                results.append({"name": name, "state": "unknown", "message": "配置里没有这个引擎"})
                continue
            url = self.url_of(name)
            if not spec.enabled and not force:
                results.append({"name": name, "state": "disabled", "message": "配置里禁用了"})
                continue
            if tcp_ok(url, 0.8):
                results.append({"name": name, "state": "running", "message": "端口已在监听，直接复用"})
                continue
            if not spec.autostart and not force:
                results.append({"name": name, "state": "stopped", "message": "autostart=false，需要手动启动"})
                continue
            found = self.resolve(name, spec)
            if found["script"] is None:
                results.append(
                    {
                        "name": name,
                        "state": "not_installed",
                        "message": f"未安装：把引擎目录放到 {PROJECT_ROOT / 'engines' / name}，"
                        f"或在 voiceforge.json 里填 engines.{name}.dir",
                    }
                )
                continue
            proc, error = self._launch(name, spec, found)
            if proc is None:
                results.append({"name": name, "state": "error", "message": error})
                continue
            self.procs[name] = proc
            self.pending.add(name)
            if not wait:
                results.append(
                    {"name": name, "state": "starting", "pid": proc.pid, "message": f"已拉起：{found['script']}"}
                )
                continue
            try:
                ok = wait_port(url, spec.startup_timeout, proc=proc)
            finally:
                self.pending.discard(name)
            if ok:
                results.append(
                    {
                        "name": name,
                        "state": "running",
                        "pid": proc.pid,
                        "message": f"{found['script'].name} 已监听 {self.port_of(name)}",
                    }
                )
            else:
                tail = self._log_tail(name)
                results.append(
                    {
                        "name": name,
                        "state": "failed",
                        "pid": proc.pid,
                        "message": f"超时未监听 {self.port_of(name)}；日志 {self.log_dir / (name + '.log')}"
                        + (f"；末尾：{tail}" if tail else ""),
                    }
                )
        return results

    def _launch(self, name: str, spec: EngineConfig, found: dict) -> tuple[subprocess.Popen | None, str]:
        script: Path = found["script"]
        python = spec.python or sys.executable
        port = self.port_of(name)
        args = list(spec.args) or SCRIPT_ARGS.get(script.name, lambda _port: [])(port)
        cmd = [python, str(script), *args]
        env = os.environ.copy()
        for key, value in spec.env.items():
            # 支持 "PATH": "D:/ffmpeg/bin;%PATH%" 这种写法，把引擎依赖的 DLL 目录挂进去
            env[key] = os.path.expandvars(str(value))
        env.setdefault("PYTHONIOENCODING", "utf-8")
        env["PYTHONUNBUFFERED"] = "1"
        flags = 0
        if os.name == "nt":
            flags = subprocess.CREATE_NEW_PROCESS_GROUP | getattr(subprocess, "CREATE_NO_WINDOW", 0)
        self.log_dir.mkdir(parents=True, exist_ok=True)
        log_path = self.log_dir / f"{name}.log"
        try:
            handle = open(log_path, "ab")
            self._logs.append(handle)
            handle.write(f"\n===== {time.strftime('%Y-%m-%d %H:%M:%S')} {' '.join(cmd)} (cwd={script.parent})\n".encode("utf-8"))
            handle.flush()
            proc = subprocess.Popen(
                cmd,
                cwd=str(script.parent),
                stdin=subprocess.DEVNULL,
                stdout=handle,
                stderr=subprocess.STDOUT,
                env=env,
                creationflags=flags,
            )
            return proc, ""
        except OSError as exc:
            return None, f"启动失败：{exc}"

    def _log_tail(self, name: str, limit: int = 300) -> str:
        path = self.log_dir / f"{name}.log"
        try:
            data = path.read_bytes()[-4000:]
            text = data.decode("utf-8", "replace").strip().replace("\r", "")
            return text[-limit:] if text else ""
        except OSError:
            return ""

    # ---------- 停止 ----------

    def stop(self, names: list[str] | None = None, *, force: bool = False) -> list[dict]:
        results: list[dict] = []
        for name in self.names(names):
            proc = self.procs.pop(name, None)
            if proc is None or proc.poll() is not None:
                if force:
                    victims = pids_on_port(self.port_of(name))
                    for pid in victims:
                        subprocess.run(
                            ["taskkill", "/T", "/F", "/PID", str(pid)], capture_output=True, check=False
                        )
                    if victims:
                        results.append(
                            {
                                "name": name,
                                "state": "stopped",
                                "message": f"按端口 {self.port_of(name)} 结束了进程 {', '.join(map(str, victims))}",
                            }
                        )
                        continue
                results.append({"name": name, "state": "stopped", "message": "没有本项目启动的进程"})
                continue
            if os.name == "nt":
                subprocess.run(
                    ["taskkill", "/T", "/F", "/PID", str(proc.pid)],
                    capture_output=True,
                    check=False,
                )
            else:
                proc.terminate()
            try:
                proc.wait(timeout=8)
            except subprocess.TimeoutExpired:
                proc.kill()
            results.append({"name": name, "state": "stopped", "message": f"已结束进程 {proc.pid}"})
        return results

    def close(self) -> None:
        if self._closed:
            return
        self.stop()
        for handle in self._logs:
            try:
                handle.close()
            except OSError:
                pass
        self._logs.clear()
        self._closed = True

    def close_at_exit(self) -> None:
        atexit.register(self.close)
