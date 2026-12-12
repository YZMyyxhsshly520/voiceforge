# AI 宠物接入（CC Switch / 多工具）

## 1. 结论先说

CC Switch 是 AI 编程工具的**供应商切换与路由管理器**，本身没有宠物 API。它管理 16 个 AI 工具，这些工具的“宠物形态”通常来自各自的 Hook、notify、插件、MCP 或状态栏。

因此 Voiceforge 不去适配某个不存在的统一宠物协议，而是提供一个**通用宠物事件桥**：

| 入口 | 用途 |
|---|---|
| `POST /v1/pet/hook/{tool}` | 接收 Claude Code / Codex 等工具的原始 Hook JSON，自动识别事件、生成台词、合成并播放 |
| `POST /v1/pet/event` | 给插件、MCP、脚本用的标准事件入口 |
| `GET /v1/pet/tools` | 20 个工具/桌宠的接入矩阵（16 个 CC Switch 工具 + Trae/VPet/AIRI/通用） |
| `voiceforge hook <tool>` | 命令行桥接：读 stdin 或参数里的 JSON，转发到本地服务 |

任何能执行命令或发 HTTP 的宠物/工具，都能在 1 分钟内接上声音。

## 2. 事件归一

不同工具的事件名差异很大，服务会统一成 7 类：

| 标准事件 | 常见来源 | 默认情绪 | 默认台词 |
|---|---|---|---|
| `session_start` | SessionStart / start | joy | 开工啦 / 欢迎回来 |
| `prompt` | UserPromptSubmit / prompt | soft | 收到，我先想想 |
| `tool` | PreToolUse / PostToolUse | soft | 正在处理 |
| `thinking` | reasoning / thinking | soft | 让我想一想 |
| `done` | Stop / agent-turn-complete / done | joy | 搞定啦 / 完成 |
| `notification` | Notification / permission | surprise | 有新的消息需要确认 |
| `error` | error / failed / failure | sad | 这一步出错了 |
| `idle` | idle / SessionEnd | sleepy | 我先打个盹 |

识别字段：`hook_event_name`、`event`、`event_name`、`type`、`kind`。
正文优先取 `text`、`message`、`last-assistant-message`、`prompt`；Claude Code 的 Stop 没有正文时，会读取 `transcript_path` 最后一条 assistant 消息，截断到 140 字。

## 3. 工具矩阵

`GET /v1/pet/tools` 会返回完整矩阵，下面是摘要：

| 工具 | 推荐方式 | 说明 |
|---|---|---|
| Claude Code | Hook（原生） | `Stop` / `Notification` hook POST 到 `/v1/pet/hook/claude-code` |
| Codex | notify（原生） | `notify` 指向 `voiceforge hook codex` 或 curl |
| Claude Desktop | MCP / Skill | 用 MCP 的 HTTP/shell 工具调 `/v1/pet/event` |
| Gemini CLI | Hook / 包装命令 | 把事件 POST 到 `/v1/pet/hook/gemini-cli` |
| Grok Build | 自定义命令 / MCP | 调 `/v1/pet/event` |
| OpenCode | 插件事件 | `session.idle` / `session.error` 里 fetch |
| OpenClaw | MCP / Skill | 调 `/v1/pet/event` |
| Hermes Agent | MCP / Skill | 调 `/v1/pet/hook/hermes-agent` |
| Pi | 自定义命令 | 包装 CLI 或 MCP |
| MiniMax Code | MCP / Skill | 调 `/v1/pet/event` |
| Kimi Code | MCP / Skill | 调 `/v1/pet/event` |
| DeepSeek Harness | MCP / 包装命令 | 调 `/v1/pet/hook/deepseek-harness` |
| Oh My Pi | 自定义命令 | 调 `/v1/pet/event` |
| WorkBuddy | MCP / Skill | 调 `/v1/pet/event`，桌宠可播放返回音频 |
| Antigravity | 包装 `agy` 命令 | 开始/结束事件发给 `/v1/pet/event` |
| GitHub Copilot CLI | 包装命令 / MCP | 调 `/v1/pet/event` |
| Trae 宠物 | Skill / OpenAI TTS | 能填 TTS 地址时直接用 `/v1` |
| VPet | OpenAI TTS | VPetTTS 的 BaseUrl 填 `http://127.0.0.1:8765/v1` |
| AIRI | OpenAI TTS | OpenAI 兼容地址 `/v1` |
| 通用脚本 / 桌宠 | HTTP / CLI | 调 `/v1/pet/event` 或 `voiceforge hook` |

`support` 字段含义：

- `native`：官方提供 Hook / notify / TTS 配置，可稳定接入。
- `conditional`：有 Hook、插件、MCP 或自定义命令，具体以该工具当前版本为准。
- `generic`：只能通过 HTTP 或命令行包装。

Voiceforge 不修改这些工具本体，也不假设它们存在未公开的宠物 API。

## 4. 快速接入

### Claude Code

`~/.claude/settings.json` 或项目 `.claude/settings.json`：

```json
{
  "hooks": {
    "Stop": [
      {
        "hooks": [
          {
            "type": "command",
            "command": "curl.exe -s -X POST \"http://127.0.0.1:8765/v1/pet/hook/claude-code?play=1\" -H \"Content-Type: application/json\" --data-binary @-"
          }
        ]
      }
    ],
    "Notification": [
      {
        "hooks": [
          {
            "type": "command",
            "command": "curl.exe -s -X POST \"http://127.0.0.1:8765/v1/pet/hook/claude-code?play=1\" -H \"Content-Type: application/json\" --data-binary @-"
          }
        ]
      }
    ]
  }
}
```

服务端设了 token 时，在 URL 后加 `&token=你的token`。

### Codex

`~/.codex/config.toml`：

```toml
notify = ["voiceforge", "hook", "codex"]
```

如果 Codex 把 JSON 作为参数而不是 stdin 传入：

```toml
notify = ["voiceforge", "hook", "codex", "--payload", "{}"]
```

更通用的写法是让 notify 调 curl：

```toml
notify = ["curl.exe", "-s", "-X", "POST", "http://127.0.0.1:8765/v1/pet/hook/codex?play=1", "-H", "Content-Type: application/json", "--data-binary", "@-"]
```

### OpenCode 插件

```js
// 在 session.idle / session.error 事件里
await fetch("http://127.0.0.1:8765/v1/pet/event", {
  method: "POST",
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify({ tool: "opencode", event: "done", play: true })
});
```

### 任意脚本

```powershell
# 只要台词，不合成
curl.exe -X POST http://127.0.0.1:8765/v1/pet/event `
  -H "Content-Type: application/json" `
  -d '{\"tool\":\"mine\",\"event\":\"done\",\"speak\":false}'

# 合成并返回 base64 音频
curl.exe -X POST http://127.0.0.1:8765/v1/pet/event `
  -H "Content-Type: application/json" `
  -d '{\"tool\":\"mine\",\"event\":\"error\",\"audio\":true}'

# 命令行桥接：stdin JSON → 本机播放
'{"hook_event_name":"Notification","message":"需要确认"}' | voiceforge hook claude-code
```

## 5. 参数

`POST /v1/pet/event` 与 `/v1/pet/hook/{tool}` 都支持：

| 字段 | 说明 |
|---|---|
| `tool` | 工具 id，如 `claude-code`、`codex`、`opencode`（hook 路径里已带） |
| `event` | 覆盖自动识别的事件 |
| `text` | 覆盖默认台词，可直接带 `[joy]` 等标记 |
| `voice` | 音色 id，留空用默认音色 |
| `speak` | 是否合成，默认 true |
| `play` | 是否在本机播放；不传时跟随该接入方式的「语音输出」开关（见第 6 节），hook 默认 true |
| `audio` | 是否在 JSON 里返回 `audio_base64` |

响应示例：

```json
{
  "ok": true,
  "tool": "codex",
  "event": "done",
  "text": "[joy]搞定啦！[laugh]要不要检查一下？",
  "emotion": "joy",
  "voice": "桌宠助理-晓晓",
  "backend": "edge",
  "format": "wav",
  "bytes": 120834,
  "played": true,
  "segments": 1,
  "words": 12,
  "hook": "codex"
}
```

## 6. 开启语音输出（按键）

第三方桌宠自身通常没有可编程的语音开关，因此按键由 voiceforge 的接入页提供，点一下即作用于对应的桌宠/插件。接入插件后不需要再改配置：

1. 打开 `http://127.0.0.1:8765/ui`，切到「接入 AI 宠物」；
2. 找到刚接入的方式（Trae / VPet / 通用 OpenAI / CC Switch / 通用 HTTP / Coopanion），点卡片底部的「开启语音输出」；
3. 按钮变为「语音输出已开启（点击关闭）」，服务会立即合成并播放一句示例，确认这条链路能出声；试播失败时开关不会打开，接口返回失败原因；服务端放不出声时接口会附 `audio_base64`，页面自动改用浏览器播放，插件也可请求 `audio=1` 自行播放；
4. 之后该接入方式收到的事件不传 `play` 时默认播放；再点一次按钮关闭，恢复默认静默。

`play` 的优先级：请求显式传参 > 该接入方式的语音输出开关 > 接口默认值（event 静默、hook 播放）。

开关按接入方式保存在 `data/pet_speech.json`，重启服务后保持。脚本里等价切换：

```powershell
# 查看当前开关
curl.exe http://127.0.0.1:8765/v1/pet/speech

# 开启 CC Switch 工具的语音输出
curl.exe -X POST http://127.0.0.1:8765/v1/pet/speech `
  -H "Content-Type: application/json" `
  -d '{\"adapter\":\"cc-switch\",\"enabled\":true}'
```

`adapter` 可选：`openai`、`trae`、`vpet`、`cc-switch`、`generic`、`coopanion`。Hook 里的工具名会自动归到对应接入方式，例如 `claude-code`、`codex` 都归 `cc-switch`。

## 7. 注意

- 播放发生在**运行服务的那台机器**；如果服务跑在远端，用 `audio=1` 取回音频自行播放。
- Hook 默认 `play=true`，测试或静默场景用 `?play=0`。
- 事件正文会截断到 140 字，避免把整段代码念出来。
- 服务默认只监听 `127.0.0.1`；局域网共享时设置 `server.token`，并在 Hook URL 里带 `token`。
- 各工具的 Hook/插件字段可能随版本变化，以 `/v1/pet/tools` 返回的 `how` 和该工具官方文档为准。
- 桌宠的「听」是否可用，用 `GET /v1/asr` 自查：返回 `enabled`、`reachable`、`guide`、日志路径和启用命令，插件可把它当 STT 健康检查。
