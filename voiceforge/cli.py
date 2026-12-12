"""命令行入口：serve / voices / search / clone / import / export …"""

from __future__ import annotations

import argparse
import json
import sys
import threading
import time
from pathlib import Path

from . import __version__, audio, catalog, clone as clone_mod, fx, importer, installer, packs, petpack, presets, speech, voicefx
from . import asr as asr_mod
from .backends.edge import EdgeTtsBackend
from .catalog import CatalogError
from .config import AppConfig
from .models import VoiceProfile
from .server import serve
from .services import ServiceManager, tcp_ok
from .store import VoiceError, VoiceStore

DEFAULT_CONFIG = "voiceforge.json"


def _load(args) -> AppConfig:
    cfg = AppConfig.load(args.config)
    if getattr(args, "data_dir", None):
        cfg.data_dir = args.data_dir
    return cfg


def _print_profile(profile: VoiceProfile) -> None:
    print(f"- {profile.id}  「{profile.name}」  kind={profile.kind}  ready={profile.has_model() or profile.has_reference()}")
    if profile.character:
        print(f"    character: {profile.character}")
    if profile.files:
        print(f"    files: {', '.join(profile.files)}")
    line = f"    params: pitch={profile.params['pitch']} index_rate={profile.params['index_rate']} protect={profile.params['protect']}"
    extra = [
        f"{key}={profile.params[key]}"
        for key in ("speed", "volume", "temperature", "humanize", "persona", "emotion")
        if key in profile.params
    ]
    if extra:
        line += "  " + " ".join(extra)
    print(line)


def _print_engine(item: dict) -> None:
    print(f"  {item['name']:10} {item['state']:14} {item.get('url') or '-':34} {item.get('message', '')}")


def cmd_init(args) -> int:
    path = Path(args.config)
    if path.exists() and not args.force:
        print(f"配置已存在：{path}（加 --force 覆盖）")
        return 0
    AppConfig().save(path)
    print(f"已写入默认配置：{path}")
    print("接着运行：voiceforge serve")
    return 0


def _autostart_engines(manager: ServiceManager) -> None:
    """后台线程里拉起引擎，避免 GPT-SoVITS 加载模型把 HTTP 服务堵住。

    每个引擎各用一个线程：ASR 只加载一个小模型，不该排在 GPT-SoVITS 后面等。
    """
    try:
        threads = []
        for name in manager.names():
            def boot(engine: str = name) -> None:
                try:
                    for item in manager.start([engine], wait=True):
                        print(f"  [引擎] {item['name']} {item['state']}：{item.get('message', '')}", flush=True)
                except Exception as exc:  # noqa: BLE001 单个引擎失败不影响其他引擎
                    print(f"  [引擎] {engine} 自动启动出错：{exc}", flush=True)

            thread = threading.Thread(target=boot, daemon=True)
            thread.start()
            threads.append(thread)
        for thread in threads:
            thread.join()
    except Exception as exc:  # noqa: BLE001 自启失败不影响 TTS 服务
        print(f"  [引擎] 自动启动出错：{exc}", flush=True)


def cmd_serve(args) -> int:
    cfg = _load(args)
    if args.token:
        cfg.server.token = args.token
    if not Path(args.config).exists():
        cfg.save(args.config)
        print(f"未找到配置，已生成默认配置：{args.config}")
    manager = ServiceManager(cfg)
    httpd = serve(cfg, host=args.host, port=args.port, services=manager)
    host, port = httpd.server_address[0], httpd.server_address[1]
    print(f"voiceforge {__version__} 已启动：http://{host}:{port}")
    print(f"  OpenAI 兼容地址：http://{host}:{port}/v1   （base_url 填这个，model 随便写）")
    print(f"  声音调试台：http://{host}:{port}/ui   （试听 / 克隆 / 转换 / 识别）")
    print(f"  AI 宠物接入清单：http://{host}:{port}/v1/pet/manifest")
    print(f"  音色目录：{cfg.voices_dir}")
    print(f"  后端链路：{', '.join(cfg.backend.chain)}")
    print(f"    GPT-SoVITS → {cfg.backend.gptsovits_url or '(未配置)'}")
    print(f"    RVC        → {cfg.backend.rvc_url or '(未配置)'}")
    print(f"    底声 TTS   → {cfg.backend.base_tts_url or '(未配置，RVC 会退回提示音)'}")
    print(
        "  人声："
        f"分句={'开' if cfg.speech.segment else '关'}"
        f"  快速起播={'开' if cfg.speech.fast_start else '关'}"
        f"  润色={'开' if cfg.speech.humanize else '关'}"
        f"  后处理={'开' if cfg.speech.fx and fx.available() else '关'}"
        f"  响度={cfg.speech.loudness} LUFS"
        f"  ffmpeg={'可用' if audio.ffmpeg_available() else '缺失'}"
    )
    print(
        "  兜底："
        f"Edge TTS={'可用' if EdgeTtsBackend(cfg).available() else '不可用（pip install edge-tts）'}"
        f"  流式接口=/v1/audio/speech?stream=1"
    )
    if getattr(args, "no_engines", False):
        print("  推理引擎：--no-engines，本次不自动启动")
    else:
        print("  推理引擎：后台启动中（找不到引擎会自动跳过，用 /health 看状态）")
        threading.Thread(target=_autostart_engines, args=(manager,), daemon=True).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止")
    finally:
        httpd.server_close()
        manager.close()
    return 0


def cmd_services(args) -> int:
    cfg = _load(args)
    manager = ServiceManager(cfg)
    action = args.action
    names = args.name or None
    if action == "status":
        print("推理引擎：")
        for item in manager.status():
            _print_engine(item)
        print(f"日志目录：{manager.log_dir}")
        return 0
    if action in ("start", "restart"):
        if action == "restart":
            for item in manager.stop(names, force=True):
                print(f"  停止 {item['name']}：{item['message']}")
        print("启动推理引擎：")
        results = manager.start(names, wait=not args.no_wait)
        for item in results:
            print(f"  {item['name']:10} {item['state']:14} {item.get('message', '')}")
        print(f"日志目录：{manager.log_dir}")
        return 0 if all(item["state"] in ("running", "starting", "not_installed", "disabled") for item in results) else 1
    if action == "stop":
        for item in manager.stop(names, force=args.force):
            print(f"  {item['name']:10} {item['state']:10} {item['message']}")
        return 0
    print(f"不认识的动作：{action}")
    return 1


def cmd_install(args) -> int:
    cfg = _load(args)
    if not Path(args.config).exists():
        cfg.save(args.config)
        print(f"未找到配置，已生成默认配置：{args.config}")
    result = installer.install(
        cfg,
        args.config,
        plugin=args.plugin,
        apply=args.apply,
        wait_engines=args.wait_engines,
        voice=args.voice or "",
        preset=args.preset,
        preset_consent=args.yes_rights,
    )
    server = result["server"]
    print(f"① voiceforge：{server['state']}  {server['url']}")
    print(f"   {server['message']}" + (f"（日志 {server['log']}）" if server.get("log") else ""))
    print("② 推理引擎：")
    for item in result["engines"]:
        _print_engine(item)
    if not result["engines"]:
        print("  （没拿到引擎状态，稍后用 voiceforge services status 再看）")
    print(f"③ 插件配置：{result['adapter']}")
    if result["vpet"]:
        vpet = result["vpet"]
        print(f"   VPetTTS：{vpet['message']}")
        print(f"   {vpet['path']}" + (f"（备份 {vpet.get('backup')}）" if vpet.get("backup") else ""))
        if not vpet.get("ok"):
            print(f"   {vpet.get('message', '')}")
    if result.get("trae_plugin"):
        trae = result["trae_plugin"]
        print(f"   Trae 宠物语音技能：{trae['path']}")
        print(f"   本机 TTS 地址：{trae['base_url']}（音色 {trae['voice'] or '默认'}）")
        print(f"   {trae.get('hint', '')}")
    if result.get("package") and not result.get("trae_plugin"):
        package = result["package"]
        print(f"   语音插件：{package['dir']}")
        print(f"   直接念一句：py -3 {package['speak']} \"主人，我回来啦\"")
        print(f"   {package.get('hint', '')}")
    print(f"   目标插件：{installer.PLUGIN_TITLES.get(args.plugin, args.plugin)}")
    print("④ ASR 引导（语音输入）：")
    for line in result["asr_guide"]:
        print(f"   {line}")
    preset = result.get("preset")
    if preset:
        if preset["ok"]:
            state = "已新建档案" if preset["created"] else "档案已存在"
            print(f"⑤ 预设音色：{state} {preset['id']}（{preset['name']}）")
            rvc = preset.get("rvc") or {}
            if rvc.get("synced"):
                print(f"   已同步到 RVC 权重目录：{rvc['path']}")
            elif rvc.get("reason"):
                print(f"   RVC 未同步：{rvc['reason']}")
        else:
            print(f"⑤ 预设音色：未导入 — {preset['message']}")
    print("接着启动桌宠即可；引擎缺失时 voiceforge 会退到 mock 提示音并在响应头里说明原因。")
    return 0


def cmd_asr(args) -> int:
    cfg = _load(args)
    if args.action == "status":
        info = asr_mod.status(cfg)
        print(f"ASR 状态：{info['state']}  {info['url']}")
        print(f"  模型：{info['model']}  语言：{info['language']}")
        print(f"  解释器：{info['python'] or '(未配置)'}")
        print(f"  脚本：{info['script']}")
        for line in asr_mod.guide(cfg):
            print(f"  {line}")
        return 0
    if args.action == "enable":
        result = asr_mod.enable(cfg, args.config, start=not args.no_start)
        print(result["message"])
        for item in result.get("started") or []:
            _print_engine(item)
        if args.no_start:
            return 0
        return 0 if result.get("reachable") else 1
    if args.action == "disable":
        result = asr_mod.disable(cfg, args.config)
        print("已关闭 ASR（配置已写回，进程已停）")
        for item in result["stopped"]:
            print(f"  {item['name']:10} {item['state']:10} {item['message']}")
        return 0
    print(f"不认识的动作：{args.action}")
    return 1


def cmd_voices(args) -> int:
    cfg = _load(args)
    store = VoiceStore(cfg.voices_dir)
    profiles = store.list()
    if not profiles:
        print("还没有音色档案。可以用 voiceforge import 或 voiceforge clone 建一个。")
        return 0
    for profile in profiles:
        _print_profile(profile)
    return 0


def cmd_hook(args) -> int:
    """给 Claude Code / Codex 等 AI 工具的 hook/notify 用：stdin 或参数进，语音出。"""
    import urllib.error
    import urllib.parse
    import urllib.request

    cfg = _load(args)
    raw = ""
    if args.payload:
        raw = args.payload
    elif args.extra:
        raw = " ".join(args.extra)
    elif not sys.stdin.isatty():
        raw = sys.stdin.read()
    payload = {}
    if raw.strip():
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            payload = {"text": raw.strip()}
    if not isinstance(payload, dict):
        payload = {"text": str(payload)}
    if args.text:
        payload["text"] = args.text
    if args.event:
        payload["event"] = args.event
    payload["play"] = bool(args.play)
    if getattr(args, "voice", None):
        payload["voice"] = args.voice

    host = cfg.server.host if cfg.server.host not in ("0.0.0.0", "::") else "127.0.0.1"
    url = f"http://{host}:{cfg.server.port}/v1/pet/hook/{urllib.parse.quote(args.tool)}"
    if cfg.server.token:
        url += "?token=" + urllib.parse.quote(cfg.server.token)
    request = urllib.request.Request(
        url,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            print(response.read().decode("utf-8"))
        return 0
    except urllib.error.URLError as exc:
        print(f"voiceforge hook 失败：{exc}（先运行 voiceforge serve）", file=sys.stderr)
        return 1


def cmd_doctor(args) -> int:
    cfg = _load(args)
    store = VoiceStore(cfg.voices_dir)
    print(f"voiceforge {__version__}  ·  Python {sys.version.split()[0]}")
    print(f"数据目录：{cfg.voices_dir}（{len(store.list())} 个音色）")
    print("推理后端：")
    for name, url in (
        ("GPT-SoVITS", cfg.backend.gptsovits_url),
        ("RVC", cfg.backend.rvc_url),
        ("底声 TTS", cfg.backend.base_tts_url),
    ):
        state = "可达" if url and tcp_ok(url) else ("未配置" if not url else "不可达")
        print(f"  {name:10} {url or '-':42} {state}")
    print("人声处理：")
    print(f"  分句合成：{'开' if cfg.speech.segment else '关'}  人声润色：{'开' if cfg.speech.humanize else '关'}")
    print(
        f"  快速起播：{'开' if cfg.speech.fast_start else '关'}"
        f"  pedalboard 后处理：{'可用' if fx.available() else '未安装'}"
        f"  Edge TTS：{'可用' if EdgeTtsBackend(cfg).available() else '未安装/未启用'}"
    )
    print(f"  响度目标：{cfg.speech.loudness} LUFS   ffmpeg：{'可用' if audio.ffmpeg_available() else '缺失（润色会跳过）'}")
    print("推理引擎进程：")
    for item in ServiceManager(cfg).status():
        _print_engine(item)
    print("检索源：")
    for name, result in catalog.check_reachability(cfg.catalog).items():
        if result["ok"]:
            print(f"  {name:12} 可达")
        else:
            print(f"  {name:12} 不可达：{result.get('error', '')}")
    print("提示：检索源不可达时，用 voiceforge import 手动给本地文件或直链；"
          "引擎未安装时把 GPT-SoVITS / RVC 放到项目 engines/ 下，或改 voiceforge.json 的 engines 段。")
    return 0


def cmd_packs(args) -> int:
    cfg = _load(args)
    items = packs.search_packs(args.query or "", cfg)
    if args.json:
        print(json.dumps(items, ensure_ascii=False, indent=2))
        return 0
    if not items:
        print("没有找到相关音色包来源；可以换关键词，或用 voiceforge search 直接搜角色名。")
        return 0
    for item in items:
        print(f"- {item['name']}  [{item['provider']}]")
        print(f"  {item['url']}")
        if item.get("note"):
            print(f"  {item['note']}")
    print("下载后建档案：voiceforge import --name 角色 --model xxx.pth --index xxx.index --yes-rights")
    return 0


def cmd_package(args) -> int:
    """把某个目标的宠物语音插件包导出成目录：GitHub 上的 packages/ 也用它生成。"""
    cfg = _load(args)
    base = args.base_url or installer.base_url(cfg)
    voice = args.voice or installer.first_voice(cfg)
    out = Path(args.out) if args.out else Path(cfg.data_dir).expanduser() / "packages" / args.target
    # 仓库里的占位包不写本机项目路径；本机自用默认指向当前仓库，服务没跑时能直接拉起
    project_dir = args.project_dir
    if project_dir is None:
        project_dir = str(Path(__file__).resolve().parents[1])
    out.mkdir(parents=True, exist_ok=True)
    files = petpack.package_files(
        args.target,
        base,
        cfg.server.token or "voiceforge",
        voice,
        project_dir,
    )
    for name, content in files.items():
        path = out / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        print(str(path))
    print(f"目标：{petpack.TARGETS[args.target]['title']}  TTS 地址：{base}  音色：{voice or '默认'}")
    return 0


def cmd_plan(args) -> int:
    from .server import App

    cfg = _load(args)
    app = App(cfg)
    options = {}
    if args.persona:
        options["persona"] = args.persona
    if args.emotion:
        options["emotion"] = args.emotion
    plan = app.plan(args.text, args.voice or None, options)
    if args.json:
        print(json.dumps(plan, ensure_ascii=False, indent=2))
        return 0
    print(f"语气：{plan['persona']}  情绪：{plan['emotion']}  总停顿：{plan['total_pause']}s")
    for index, item in enumerate(plan["segments"], 1):
        print(
            f"{index}. speed={item['speed']:.2f} gain={item['gain']:.2f} "
            f"pause={item['pause']:.2f}s  {item['text']}"
        )
    return 0


def cmd_say(args) -> int:
    """试听入口：默认逐句流式打印耗时，-o 写出一整段 wav。"""
    from .server import App

    cfg = _load(args)
    app = App(cfg)
    options: dict = {}
    if args.persona:
        options["persona"] = args.persona
    if args.emotion:
        options["emotion"] = args.emotion
    if args.pitch is not None:
        options["pitch_shift"] = args.pitch
    if args.fx is not None:
        options["fx"] = args.fx
    if args.fast_start is not None:
        options["fast_start"] = args.fast_start
    if args.oral is not None:
        options["oral"] = args.oral
    if args.emotion_strength is not None:
        options["emotion_strength"] = args.emotion_strength
    if args.voice_changer:
        options["voice_changer"] = args.voice_changer
    voice = args.voice or None

    if args.output:
        data, _fmt, result, _profile = app.speak(args.text, voice, "wav", args.speed, options)
        Path(args.output).write_bytes(data)
        print(f"已写入 {args.output}（{len(data)} 字节，后端 {result.backend}，{result.segments} 句）")
        if result.notes:
            print("  " + " | ".join(result.notes))
        return 0

    started = time.monotonic()
    count = 0
    for chunk, _profile in app.speak_stream(args.text, voice, args.speed, options):
        count += 1
        tags = f" tags={','.join(chunk.tags)}" if chunk.tags else ""
        print(f"[{chunk.elapsed:5.2f}s] {chunk.backend:10} {chunk.emotion:8} {chunk.speed:.2f}x{tags}  {chunk.text}")
        if chunk.word_timings:
            print(f"           words={len(chunk.word_timings)}（可用于字幕/口型同步）")
        if chunk.notes:
            print("           " + " | ".join(chunk.notes))
    print(f"共 {count} 句，墙钟 {time.monotonic() - started:.2f}s（首句耗时看第一行 elapsed）")
    return 0


def cmd_changer(args) -> int:
    """列出/切换变声器预设；切换会同时写入配置和默认音色档案。"""
    cfg = _load(args)
    if not args.name:
        print(f"当前变声器：{cfg.speech.voice_changer}")
        for item in voicefx.names():
            mark = "*" if item["id"] == cfg.speech.voice_changer else " "
            print(f" {mark} {item['id']:<9} {item['label']}  {item['description']}")
        return 0

    name = str(args.name).strip().lower()
    if name not in {item["id"] for item in voicefx.names()}:
        print(f"未知变声器：{name}")
        return 2
    cfg.speech.voice_changer = name
    path = Path(args.config)
    raw = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    raw.setdefault("speech", {})["voice_changer"] = name
    path.write_text(json.dumps(raw, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    # 服务端每次请求都会重新读取音色档案，所以改默认档案即可热生效。
    from .server import App

    app = App(cfg)
    profile = app.store.get(args.voice) if args.voice else app.resolve_voice(None)
    profile.params["voice_changer"] = name
    app.store.save(profile)
    print(f"已切换：{profile.id} → 变声器 {name}（{voicefx.PRESETS[name]['label']}）")
    return 0


def cmd_murmur(args) -> int:
    """生成一条自言自语；--speak 时顺便合成音频。"""
    from .server import App
    from . import murmur

    context = json.loads(args.context) if args.context else None
    data = murmur.murmur(args.event, seed=args.seed, context=context)
    print(json.dumps(data, ensure_ascii=False, indent=2))
    if not args.speak:
        return 0

    cfg = _load(args)
    app = App(cfg)
    options: dict = {"emotion": data["emotion"]}
    if args.oral is not None:
        options["oral"] = args.oral
    wav, _fmt, result, _profile = app.speak(data["text"], args.voice or None, "wav", args.speed, options)
    target = Path(args.output) if args.output else Path(cfg.work_dir) / f"murmur_{data['event']}.wav"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(wav)
    print(f"已写入 {target}（{result.backend}，{result.segments} 句）")
    return 0


def cmd_search(args) -> int:
    cfg = _load(args)
    candidates = clone_mod.search(args.query, cfg)
    if args.json:
        print(json.dumps([c.to_dict() for c in candidates], ensure_ascii=False, indent=2))
        return 0
    if not candidates:
        print("没有检索到结果（检查网络，或用 import 手动导入）")
        return 0
    for index, candidate in enumerate(candidates):
        print(f"[{index}] {candidate.score:.2f}  {candidate.provider:12} {candidate.title}")
        if candidate.detail:
            print(f"      {candidate.detail}")
    return 0


def cmd_clone(args) -> int:
    cfg = _load(args)
    store = VoiceStore(cfg.voices_dir)
    result = clone_mod.clone(
        store,
        args.query,
        cfg,
        accept_rights=args.yes_rights,
        candidate_index=args.candidate,
        allow_reference_fallback=not args.no_reference,
    )
    profile = result["profile"]
    print(f"已建档：{profile.id}（来自 {result['candidate'].provider} / {result['candidate'].title}）")
    _print_profile(profile)
    return 0


def cmd_import(args) -> int:
    cfg = _load(args)
    store = VoiceStore(cfg.voices_dir)
    spec = importer.ImportSpec(
        name=args.name,
        character=args.character or "",
        aliases=args.alias or [],
        cv=args.cv or "",
        license=args.license,
        consent=args.yes_rights,
        source_url=args.source_url or "",
        notes=args.notes or "",
        params={"pitch": args.pitch, "index_rate": args.index_rate, "protect": args.protect},
        model=args.model or "",
        index=args.index or "",
        reference=args.reference or "",
        ref_text=args.ref_text or "",
        ref_lang=args.ref_lang,
        kind=args.kind or "",
    )
    profile = importer.build(store, spec, cfg)
    print(f"已建档：{profile.id}")
    _print_profile(profile)
    return 0


def cmd_import_folder(args) -> int:
    cfg = _load(args)
    store = VoiceStore(cfg.voices_dir)
    profile = importer.import_folder(store, args.folder, cfg, name=args.name or "")
    print(f"已从目录建档：{profile.id}")
    _print_profile(profile)
    return 0


def cmd_import_bundle(args) -> int:
    cfg = _load(args)
    store = VoiceStore(cfg.voices_dir)
    profile = importer.import_bundle(store, args.bundle, cfg)
    print(f"已导入音色包：{profile.id}")
    _print_profile(profile)
    return 0


def cmd_export(args) -> int:
    cfg = _load(args)
    store = VoiceStore(cfg.voices_dir)
    path = importer.export_bundle(store, args.ref, args.output)
    print(f"已导出：{path}")
    return 0


def cmd_update(args) -> int:
    cfg = _load(args)
    store = VoiceStore(cfg.voices_dir)
    patch: dict = {"params": {}}
    if args.pitch is not None:
        patch["params"]["pitch"] = args.pitch
    if args.index_rate is not None:
        patch["params"]["index_rate"] = args.index_rate
    if args.protect is not None:
        patch["params"]["protect"] = args.protect
    for key in ("temperature", "top_p", "top_k", "speed", "volume", "pause_scale", "humanize", "persona", "emotion"):
        value = getattr(args, key, None)
        if value is not None:
            patch["params"][key] = value
    for key in ("character", "license", "notes"):
        value = getattr(args, key)
        if value is not None:
            patch[key] = value
    if args.alias:
        patch["aliases"] = args.alias
    if not patch["params"]:
        patch.pop("params")
    profile = importer.update(store, args.ref, patch)
    print(f"已更新：{profile.id}")
    _print_profile(profile)
    return 0


def cmd_delete(args) -> int:
    cfg = _load(args)
    store = VoiceStore(cfg.voices_dir)
    if not args.yes:
        print(f"确认删除 {args.ref}？加 --yes 执行。")
        return 1
    removed = store.delete(args.ref)
    print(f"已删除：{removed}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="voiceforge", description="给桌宠用的本地音色服务（OpenAI 兼容 TTS + 音色档案）")
    parser.add_argument("--version", action="version", version=f"voiceforge {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    def common(name: str, help_text: str) -> argparse.ArgumentParser:
        item = sub.add_parser(name, help=help_text)
        item.add_argument("--config", default=DEFAULT_CONFIG, help="配置文件路径")
        item.add_argument("--data-dir", default=None, help="覆盖数据目录")
        return item

    init = common("init", "写一份默认配置")
    init.add_argument("--force", action="store_true")
    init.set_defaults(func=cmd_init)

    serve_parser = common("serve", "启动 HTTP 服务（默认自动拉起推理引擎）")
    serve_parser.add_argument("--host", default=None)
    serve_parser.add_argument("--port", type=int, default=None)
    serve_parser.add_argument("--token", default="", help="设置后写操作需要 Bearer token")
    serve_parser.add_argument("--no-engines", action="store_true", help="不自动启动 GPT-SoVITS / RVC")
    serve_parser.set_defaults(func=cmd_serve)

    hook = common("hook", "AI 工具 hook/notify 入口：读 stdin 或参数里的 JSON，合成并播放")
    hook.add_argument("tool", nargs="?", default="generic", help="claude-code / codex / opencode …")
    hook.add_argument("--text", default="", help="直接指定台词，不传则按事件生成")
    hook.add_argument("--event", default="", help="done / error / notification / idle …")
    hook.add_argument("--payload", default="", help="事件 JSON；不填则读 stdin 或位置参数")
    hook.add_argument("extra", nargs="*", help="工具通过参数传入的事件 JSON")
    hook.add_argument("--play", action=argparse.BooleanOptionalAction, default=True)
    hook.add_argument("--voice", default="", help="指定音色 id")
    hook.set_defaults(func=cmd_hook)

    services = common("services", "管理 GPT-SoVITS(5000) / RVC(9881) 进程")
    services.add_argument("action", choices=["status", "start", "stop", "restart"])
    services.add_argument("--name", action="append", default=[], help="只处理指定引擎，可重复")
    services.add_argument("--no-wait", action="store_true", help="启动后不等端口就返回")
    services.add_argument("--force", action="store_true", help="停止时按端口结束没登记过的进程")
    services.set_defaults(func=cmd_services)

    install = common("install", "安装插件：拉起服务与引擎，并按桌宠生成接入配置")
    install.add_argument("--plugin", choices=list(installer.PLUGINS), default="vpet")
    install.add_argument(
        "--apply",
        action="store_true",
        help="写入插件：VPetTTS 改 settings.json；Trae 装技能；其余目标写 ~/.voiceforge/adapters/<target>",
    )
    install.add_argument("--voice", default="", help="写进插件的音色 id，留空用第一个音色")
    install.add_argument("--wait-engines", type=float, default=20.0, help="等引擎就绪的秒数")
    install.add_argument(
        "--preset",
        choices=presets.preset_names(),
        default=None,
        help="装完自动导入的内置音色（miku = 初音未来 / dafeiyu = 大肥鱼）",
    )
    install.add_argument("--yes-rights", action="store_true", help="确认拥有预设音色的使用权")
    install.set_defaults(func=cmd_install)

    package_parser = common("package", "导出宠物语音插件包目录（openai/vpet/my-neuro/coopanion/generic/trae）")
    package_parser.add_argument("--target", choices=list(petpack.TARGET_IDS), default="openai")
    package_parser.add_argument("--out", default="", help="输出目录，默认 data/packages/<target>")
    package_parser.add_argument("--base-url", default="", help="写进包的 TTS 地址，默认用配置里的监听地址")
    package_parser.add_argument("--voice", default="", help="默认音色 id，留空用第一个音色")
    package_parser.add_argument(
        "--project-dir",
        default=None,
        help="写进 config.json 的项目目录（服务没跑时用于拉起）；传空字符串表示不写",
    )
    package_parser.set_defaults(func=cmd_package)

    asr_parser = common("asr", "ASR 语音识别：引导启用本地 SenseVoice")
    asr_parser.add_argument("action", choices=["status", "enable", "disable"])
    asr_parser.add_argument("--no-start", action="store_true", help="只写配置，不立刻拉起识别服务")
    asr_parser.add_argument("--yes", action="store_true", help="跳过确认提示（脚本调用用）")
    asr_parser.set_defaults(func=cmd_asr)

    voices = common("voices", "列出音色档案")
    voices.set_defaults(func=cmd_voices)

    doctor = common("doctor", "自检：后端端口与检索源可达性")
    doctor.set_defaults(func=cmd_doctor)

    plan_parser = common("plan", "只预览分句、停顿、语速和情绪，不合成音频")
    plan_parser.add_argument("text", help="要分析的文本")
    plan_parser.add_argument("--voice", default="", help="音色 id/名称；留空用默认音色")
    plan_parser.add_argument("--persona", choices=list(speech.PERSONAS), default=None)
    plan_parser.add_argument("--emotion", default=None)
    plan_parser.add_argument("--json", action="store_true")
    plan_parser.set_defaults(func=cmd_plan)

    say_parser = common("say", "试听一句：默认逐句流式打印耗时，-o 写整段 wav")
    say_parser.add_argument("text", help="要合成的文本")
    say_parser.add_argument("--voice", default="", help="音色 id/名称；留空用默认音色")
    say_parser.add_argument("-o", "--output", default="", help="写成整段 wav，而不是逐句打印")
    say_parser.add_argument("--speed", type=float, default=None)
    say_parser.add_argument("--persona", choices=list(speech.PERSONAS), default=None)
    say_parser.add_argument("--emotion", default=None)
    say_parser.add_argument("--pitch", type=float, default=None, help="变调半音，例如 +1 更萌")
    say_parser.add_argument("--no-fx", dest="fx", action="store_false", default=None, help="关闭 pedalboard 后处理")
    say_parser.add_argument(
        "--no-fast-start", dest="fast_start", action="store_false", default=None, help="关闭首句快速起播"
    )
    say_parser.add_argument("--oral", type=float, default=None, help="口语填充强度 0~1（嗯/那个/笑声）")
    say_parser.add_argument("--emotion-strength", type=float, default=None, help="情绪强度 0~1")
    say_parser.add_argument(
        "--voice-changer", default=None, choices=[item["id"] for item in voicefx.names()], help="变声器预设"
    )
    say_parser.set_defaults(func=cmd_say)

    changer_parser = common("changer", "查看/切换变声器预设（立即作用于默认音色）")
    changer_parser.add_argument("name", nargs="?", default="", help="off/cute/deep/chipmunk/robot/radio/alien/whisper")
    changer_parser.add_argument("--voice", default="", help="只改指定音色档案")
    changer_parser.set_defaults(func=cmd_changer)

    murmur_parser = common("murmur", "桌宠自言自语/吐槽：默认只打印文本，--speak 合成音频")
    murmur_parser.add_argument("event", nargs="?", default="idle", help="idle/busy/night/tease/error…")
    murmur_parser.add_argument("--seed", type=int, default=None)
    murmur_parser.add_argument("--context", default="", help='JSON 上下文，例如 {"name":"主人"}')
    murmur_parser.add_argument("--speak", action="store_true")
    murmur_parser.add_argument("--voice", default="")
    murmur_parser.add_argument("--speed", type=float, default=None)
    murmur_parser.add_argument("--oral", type=float, default=None)
    murmur_parser.add_argument("-o", "--output", default="")
    murmur_parser.set_defaults(func=cmd_murmur)

    pack_parser = common("packs", "查看/搜索社区音色包来源（GitHub、HuggingFace）")
    pack_parser.add_argument("query", nargs="?", default="", help="关键词，例如 原神 / miku / rvc")
    pack_parser.add_argument("--json", action="store_true")
    pack_parser.set_defaults(func=cmd_packs)

    search = common("search", "只检索角色音源，不下载")
    search.add_argument("query")
    search.add_argument("--json", action="store_true")
    search.set_defaults(func=cmd_search)

    clone = common("clone", "输入角色名，自动检索并建档")
    clone.add_argument("query")
    clone.add_argument("--yes-rights", action="store_true", help="确认拥有该声音的使用权")
    clone.add_argument("--candidate", type=int, default=0, help="从第几个候选开始尝试")
    clone.add_argument("--no-reference", action="store_true", help="禁用公开参考音频兜底")
    clone.set_defaults(func=cmd_clone)

    imp = common("import", "手动建音色档案（文件或 URL）")
    imp.add_argument("--name", required=True, help="音色名，也是桌宠里填的 voice")
    imp.add_argument("--model", default="", help=".pth 权重（本地路径或 URL）")
    imp.add_argument("--index", default="", help=".index 索引（可选）")
    imp.add_argument("--reference", default="", help="参考音频（零样本时用）")
    imp.add_argument("--ref-text", default="", help="参考音频对应的文本")
    imp.add_argument("--ref-lang", default="zh")
    imp.add_argument("--character", default="")
    imp.add_argument("--alias", action="append", default=[], help="别名，可重复")
    imp.add_argument("--cv", default="", help="声优/音源")
    imp.add_argument("--license", default="unknown")
    imp.add_argument("--source-url", default="")
    imp.add_argument("--notes", default="")
    imp.add_argument("--kind", default="", help="rvc / reference / mock，留空自动判断")
    imp.add_argument("--pitch", type=int, default=0)
    imp.add_argument("--index-rate", type=float, default=0.75)
    imp.add_argument("--protect", type=float, default=0.33)
    imp.add_argument("--yes-rights", action="store_true", help="确认拥有该声音的使用权")
    imp.set_defaults(func=cmd_import)

    folder = common("import-folder", "从一个目录自动认领权重/索引/参考音频")
    folder.add_argument("folder")
    folder.add_argument("--name", default="")
    folder.set_defaults(func=cmd_import_folder)

    bundle = common("import-bundle", "导入别人导出的音色包 zip")
    bundle.add_argument("bundle")
    bundle.set_defaults(func=cmd_import_bundle)

    export = common("export", "把音色导出成可分享的 zip")
    export.add_argument("ref")
    export.add_argument("-o", "--output", required=True)
    export.set_defaults(func=cmd_export)

    update = common("update", "改音色描述与参数")
    update.add_argument("ref")
    update.add_argument("--pitch", type=int, default=None)
    update.add_argument("--index-rate", type=float, default=None)
    update.add_argument("--protect", type=float, default=None)
    update.add_argument("--temperature", type=float, default=None, help="采样温度，越高语气越活")
    update.add_argument("--top-p", dest="top_p", type=float, default=None)
    update.add_argument("--top-k", dest="top_k", type=int, default=None)
    update.add_argument("--speed", type=float, default=None)
    update.add_argument("--volume", type=float, default=None)
    update.add_argument("--pause-scale", dest="pause_scale", type=float, default=None)
    update.add_argument("--humanize", action=argparse.BooleanOptionalAction, default=None, help="是否做人声润色")
    update.add_argument("--persona", choices=list(speech.PERSONAS), default=None, help="角色语气预设")
    update.add_argument("--emotion", default=None, help="情绪标签：neutral/joy/sad/soft/excited/shy/surprise/fear/proud/sleepy/tsundere…")
    update.add_argument("--character", default=None)
    update.add_argument("--alias", action="append", default=None)
    update.add_argument("--license", default=None)
    update.add_argument("--notes", default=None)
    update.set_defaults(func=cmd_update)

    delete = common("delete", "删除音色")
    delete.add_argument("ref")
    delete.add_argument("--yes", action="store_true")
    delete.set_defaults(func=cmd_delete)

    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except (VoiceError, CatalogError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2
