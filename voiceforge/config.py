"""服务配置：一个 JSON 文件，缺失时用默认值。"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path


@dataclass
class ServerConfig:
    """HTTP 服务本身。默认只听本机回环，避免音色档案被局域网随便调用。"""

    host: str = "127.0.0.1"
    port: int = 8765
    # 设了 token 后，所有写操作（导入/克隆/删除）都要带 Authorization: Bearer <token>
    token: str = ""


@dataclass
class EngineConfig:
    """一个需要被拉起的推理引擎（GPT-SoVITS / RVC）的启动方式。

    dir 留空时按默认位置找：项目下 engines/<名字>、项目下 <名字>，以及几个常见安装路径。
    script 留空时按 scripts 的顺序在 dir 里找第一个存在的启动脚本。
    """

    enabled: bool = True
    autostart: bool = True
    # 引擎安装目录；留空自动探测
    dir: str = ""
    # 启动脚本候选（相对 dir）
    scripts: list[str] = field(default_factory=lambda: ["api_v2.py", "api.py", "infer-web.py"])
    # 健康探测地址；留空时用 backend 里的 gptsovits_url / rvc_url
    url: str = ""
    # 留空时按脚本给默认参数（api_v2.py 用 -a 127.0.0.1 -p <端口>）
    args: list[str] = field(default_factory=list)
    # 用哪个 Python 解释器；留空用当前 voiceforge 的解释器
    python: str = ""
    port: int = 0
    # 启动后最多等多久端口通
    startup_timeout: float = 180.0
    # 额外的环境变量
    env: dict[str, str] = field(default_factory=dict)


@dataclass
class BackendConfig:
    """推理后端。chain 是尝试顺序，前一个不可用才退到下一个。"""

    # 默认不含 rvc：RVC 需要外部进程和显卡，作为可选卖点按需加回（gptsovits → rvc → edge → mock）
    chain: list[str] = field(default_factory=lambda: ["gptsovits", "edge", "mock"])
    # my-neuro 的 GPT-SoVITS-Bundle 默认在 5000；官方 api_v2.py 也是 9880/5000 这种
    gptsovits_url: str = "http://127.0.0.1:5000"
    # v1 = my-neuro 那套 api.py（启动参数带 -s/-dr），v2 = 官方 api_v2.py
    gptsovits_style: str = "v1"
    gptsovits_timeout: float = 120.0
    # 底声 TTS：RVC 只有权重时必须先合成一句正常的话再换声，留空则退到提示音
    base_tts_url: str = ""
    base_tts_key: str = ""
    base_tts_model: str = "FunAudioLLM/CosyVoice2-0.5B"
    base_tts_voice: str = "anna"
    # cortico-world-rvc-for-coopanion 的常驻接口
    rvc_url: str = "http://127.0.0.1:9881"
    rvc_token: str = ""
    rvc_timeout: float = 180.0
    # Edge TTS：本地引擎不可用时的拟人兜底（微软在线神经音色，中文自然、支持流式）
    edge_enabled: bool = True
    edge_voice: str = "zh-CN-XiaoxiaoNeural"
    # 音高整体偏移（Hz）：晓晓 +1Hz 会更亮一点，但不至于发尖
    edge_pitch: int = 0
    edge_timeout: float = 30.0
    # mock 后端生成的提示音采样率
    mock_sample_rate: int = 22050


@dataclass
class AsrConfig:
    """语音识别（桌宠的「听」）。默认关闭，安装插件后由 install / asr enable 引导开启。"""

    enabled: bool = False
    # 启用后默认随 voiceforge serve 一起拉起；设为 false 则只允许手动启动
    auto_start: bool = True
    url: str = "http://127.0.0.1:9883"
    model: str = "iic/SenseVoiceSmall"
    language: str = "auto"
    timeout: float = 120.0


@dataclass
class SpeechConfig:
    """把「模型回复」变成更像真人说话的参数。

    文本层负责去 markdown / 舞台提示、把符号读成口语、按句切分；
    合成层负责采样随机性、句间停顿和音频润色。
    """

    # 文本口语化
    normalize: bool = True
    strip_markup: bool = True
    strip_stage_directions: bool = True
    # 分句合成：长回复按句请求引擎，句间插入自然停顿
    segment: bool = True
    # RVC 是否逐句换声；false 时先逐句合成底声、拼接停顿后只换声一次
    segment_rvc: bool = False
    max_chars: int = 42
    min_chars: int = 5
    # 角色语气：xiaoxiao / companion / lively / calm / cool / cute / energetic / gentle / tsundere / narrator / sleepy
    persona: str = "companion"
    # 角色语气基准语速，句级微调再乘在它上面
    speed: float = 1.0
    # 按句型（疑问/感叹/省略）和情绪做韵律微调
    prosody: bool = True
    emotion: str = ""
    # 情绪强度：对应 Chatterbox 的 exaggeration，0 平铺、1 满情绪
    emotion_strength: float = 0.65
    # 情绪参数微调：{joy: {speed: 1.1, gain: 1.02, pause: 0.9, pitch: 0.8}}
    emotion_params: dict = field(default_factory=dict)
    # 口语填充强度：对应 ChatTTS 的聊天感，0 关闭，越高越多「嗯/那个/笑声」
    oral: float = 0.0
    # 变声器预设：off/crisp/cute/deep/chipmunk/robot/radio/alien/whisper/child/ethereal/elder
    voice_changer: str = "off"
    # 停顿（秒）
    pause_scale: float = 1.0
    comma_pause: float = 0.14
    sentence_pause: float = 0.30
    paragraph_pause: float = 0.55
    pause_jitter: float = 0.18
    # GPT-SoVITS 采样：温度/核采样/重复惩罚让语气不那么平
    temperature: float = 0.90
    top_p: float = 0.90
    top_k: int = 15
    repetition_penalty: float = 1.35
    fragment_interval: float = 0.24
    text_split_method: str = "cut5"
    speed_jitter: float = 0.025
    sample_steps: int | None = None
    # 快速起播：第一句太长时先在逗号处切开，让桌宠更早出声
    fast_start: bool = True
    first_chars: int = 14
    # 音频后处理（pedalboard）：变调、轻混响、压缩、限幅
    fx: bool = True
    # 整体变调半音数：+1 更亮更萌，-1 更低沉
    pitch_shift: float = 0.0
    # 每句随机变调幅度（半音），避免整段一个音高
    fx_jitter: float = 0.08
    # 混响湿度 0~1；只加一点点空间感，太大会糊
    reverb_mix: float = 0.035
    # 音频润色：响度、轻压缩、EQ、淡入淡出
    humanize: bool = True
    loudness: float = -16.0
    true_peak: float = -1.5
    volume: float = 1.0
    trim_silence: bool = True


@dataclass
class CatalogConfig:
    """音色来源检索。"""

    hf_limit: int = 12
    # 国内直连 huggingface.co 常常被拒，可换成镜像 https://hf-mirror.com
    hf_base: str = "https://huggingface.co"
    github_search: bool = True
    # 是否允许「抓公开网络音频当参考音色」这条兜底路径，默认关闭
    allow_web_samples: bool = False
    http_timeout: float = 20.0
    user_agent: str = "voiceforge/0.1 (+local desktop-pet voice service)"


def default_engines() -> dict[str, "EngineConfig"]:
    """推理引擎的默认启动配置。dir 留空 = 自动探测安装位置。"""
    project_root = Path(__file__).resolve().parent.parent
    return {
        "gptsovits": EngineConfig(
            scripts=["api_v2.py", "api.py", "infer-web.py"],
            port=5000,
            startup_timeout=240.0,
        ),
        "rvc": EngineConfig(
            scripts=["server.py", "api.py", "app.py", "main.py"],
            port=9881,
            startup_timeout=120.0,
        ),
        # ASR 桥接脚本在项目 tools/ 下，跑在装有 funasr 的推理环境里
        "asr": EngineConfig(
            enabled=False,
            dir=str(project_root),
            scripts=["tools/asr_server.py"],
            args=["--port", "9883"],
            port=9883,
            startup_timeout=180.0,
        ),
    }


def _section(cls, raw: dict | None):
    """只取 dataclass 认识的字段，旧配置多出来的键不会让加载失败。"""
    raw = raw or {}
    fields = {f.name for f in cls.__dataclass_fields__.values()}
    return cls(**{k: v for k, v in raw.items() if k in fields})


@dataclass
class AppConfig:
    data_dir: str = "data"
    server: ServerConfig = field(default_factory=ServerConfig)
    backend: BackendConfig = field(default_factory=BackendConfig)
    catalog: CatalogConfig = field(default_factory=CatalogConfig)
    asr: AsrConfig = field(default_factory=AsrConfig)
    speech: SpeechConfig = field(default_factory=SpeechConfig)
    # 引擎进程：安装插件 / 启动服务时自动拉起
    engines: dict[str, EngineConfig] = field(default_factory=default_engines)

    def __post_init__(self) -> None:
        # ASR 的启用状态以 asr.enabled 为准：启用了就随主服务自动拉起，
        # auto_start=false 时只允许手动 POST /v1/engines/start。
        spec = self.engines.get("asr")
        if spec is not None:
            spec.enabled = self.asr.enabled
            spec.autostart = self.asr.enabled and self.asr.auto_start

    @property
    def voices_dir(self) -> Path:
        return Path(self.data_dir).expanduser().resolve() / "voices"

    @property
    def work_dir(self) -> Path:
        return Path(self.data_dir).expanduser().resolve() / "work"

    @classmethod
    def load(cls, path: str | Path | None) -> "AppConfig":
        if path is None:
            return cls()
        file = Path(path).expanduser()
        if not file.exists():
            return cls()
        raw = json.loads(file.read_text(encoding="utf-8"))
        engines = default_engines()
        for name, value in (raw.get("engines") or {}).items():
            base = engines.get(name, EngineConfig())
            merged = {**asdict(base), **{k: v for k, v in value.items() if k in base.__dataclass_fields__}}
            engines[name] = EngineConfig(**merged)
        return cls(
            data_dir=raw.get("data_dir", "data"),
            server=ServerConfig(**raw.get("server", {})),
            backend=BackendConfig(**raw.get("backend", {})),
            catalog=CatalogConfig(**raw.get("catalog", {})),
            asr=AsrConfig(**raw.get("asr", {})),
            speech=_section(SpeechConfig, raw.get("speech")),
            engines=engines,
        )

    def save(self, path: str | Path) -> None:
        file = Path(path).expanduser()
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(
            json.dumps(asdict(self), ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
