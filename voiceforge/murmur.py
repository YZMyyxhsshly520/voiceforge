"""桌宠自言自语 / 吐槽：借鉴 Dia 的「对话 + 非语言声音」写法。

Dia 的强项不是把每句话都说得字正腔圆，而是让对话里有笑声、叹气、
迟疑和自言自语。这里不加载 Dia 模型，而是把这套「独白语料 + 情绪标记」
抽成一个轻量生成器：

- 每个事件（空闲/忙碌/深夜/报错…）有多条台词；
- 台词里直接写 `[laugh]`、`[sigh]`、`[soft]` 等标记，后面由 emotion 模块解析；
- 同一个事件不会连续说同一句，避免桌宠像复读机；
- 可以用 seed 复现，方便测试和缓存。
"""

from __future__ import annotations

import random
import time
from collections import defaultdict

from . import emotion

EVENTS: dict[str, dict] = {
    "idle": {"label": "空闲", "lines": [
        ("[soft]诶…主人已经好一会儿没理我了。", "soft"),
        ("[sigh]好无聊啊，键盘都比我会聊天。", "sad"),
        ("[hum]要不要主动说点什么好呢…", "neutral"),
        ("[soft]桌面这么安静，是不是把我忘了呀。", "soft"),
    ]},
    "busy": {"label": "忙碌", "lines": [
        ("[soft]又在忙…那我先自己玩一会儿。", "soft"),
        ("[sigh]屏幕亮着，人却不理我。", "sad"),
        ("[soft]加油加油，忙完记得看看我。", "soft"),
    ]},
    "morning": {"label": "早晨", "lines": [
        ("[excited]早上好！今天也要一起加油！", "excited"),
        ("[soft]唔…让我再醒一会儿。", "soft"),
        ("[joy]新的一天，先从伸个懒腰开始吧。", "joy"),
    ]},
    "night": {"label": "深夜", "lines": [
        ("[soft]都这么晚了…再不睡，明天会困的哦。", "soft"),
        ("[sigh]熬夜的人，头发会偷偷跑掉的。", "sad"),
        ("[soft]我陪你到这一句，然后就去睡觉，好不好？", "soft"),
    ]},
    "sleepy": {"label": "困倦", "lines": [
        ("[yawn]哈啊…我有点困了。", "soft"),
        ("[soft]眼皮在打架…先眯一小会儿。", "soft"),
        ("[hum]呼…呼…", "neutral"),
    ]},
    "wake": {"label": "唤醒", "lines": [
        ("[surprise]诶？我醒了我醒了！", "excited"),
        ("[soft]唔…刚刚梦到自己在充电。", "soft"),
    ]},
    "success": {"label": "成功", "lines": [
        ("[excited]耶！搞定了！我就说可以的嘛。", "excited"),
        ("[laugh]哈哈，主人真厉害。", "joy"),
        ("[joy]这一下，值得给自己鼓个掌。", "joy"),
    ]},
    "error": {"label": "报错", "lines": [
        ("[angry]又报错了！这次真的不是我的锅。", "angry"),
        ("[sigh]唉，重启一下吧，重启解决九成问题。", "sad"),
        ("[soft]别急别急，我们一行一行看。", "soft"),
    ]},
    "lonely": {"label": "想念", "lines": [
        ("[sad]有点想你了。", "sad"),
        ("[soft]你是不是把我忘在桌面角落了…", "soft"),
        ("[sigh]算了，我继续在这里等你。", "sad"),
    ]},
    "hungry": {"label": "饿了", "lines": [
        ("[soft]电量不足…我想吃电。", "soft"),
        ("[hum]再不吃点数据，我就要瘦成图标了。", "neutral"),
    ]},
    "tease": {"label": "吐槽", "lines": [
        ("[joy]嘿嘿，被我抓到你又在摸鱼了吧？", "joy"),
        ("[chuckle]这个页面你已经看了十分钟啦。", "joy"),
        ("[soft]嘴上说最后一条，手却很诚实地点开了下一条。", "soft"),
        ("[laugh]你管这叫“马上就好”？", "joy"),
        ("[sigh]行吧，你忙，我负责在旁边叹气。", "sad"),
    ]},
    "praise": {"label": "夸奖", "lines": [
        ("[shy]嘿嘿…也没有那么厉害啦。", "shy"),
        ("[joy]被你夸到，今天一整天都会很开心。", "joy"),
    ]},
}

_LAST: dict[str, int] = {}


def event_list() -> list[dict]:
    return [
        {"event": key, "label": item["label"], "lines": len(item["lines"])}
        for key, item in EVENTS.items()
    ]


def murmur(
    event: str | None = None,
    *,
    seed: int | None = None,
    context: dict | None = None,
) -> dict:
    """返回一条可直接送进 TTS 的自言自语（带标记）。"""
    key = str(event or "").strip().lower()
    if key not in EVENTS:
        key = random.choice(list(EVENTS)) if not key else "idle"
    item = EVENTS[key]
    lines = item["lines"]
    rng = random.Random(seed if seed is not None else time.time_ns())

    indexes = list(range(len(lines)))
    if seed is None and len(indexes) > 1 and key in _LAST:
        indexes = [i for i in indexes if i != _LAST[key]] or indexes
    index = rng.choice(indexes)
    _LAST[key] = index

    template, mood = lines[index]
    values = defaultdict(str, context or {})
    try:
        text = template.format_map(values)
    except (ValueError, IndexError):
        text = template
    segments = emotion.parse_markup(text, mood)
    plain = "".join(segment.text for segment in segments)
    return {
        "event": key,
        "label": item["label"],
        "text": text,
        "plain": plain,
        "emotion": mood,
        "tags": emotion.tag_list(text),
    }
