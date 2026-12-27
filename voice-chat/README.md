# EdgeIn Voice Chat (Python + uv + OpenAI Realtime API)

基于 Python (FastAPI) 的语音对话应用，由 **uv** 锁定依赖（`pyproject.toml` + `uv.lock`），对外暴露 **OpenAI Realtime API 兼容 WebSocket**，并通过 WebSocket 连接本地 `llama-voice.cpp` 的 `/v1/realtime/edgein`（EdgeIn-Omni-2B，CUDA0）。

![EdgeIn Voice Chat demo](docs/demo.gif)

> 演示对话：
> 1. 家里油锅起火了怎么办？
> 2. 北京今天天气怎么样？（function calling: `get_weather`）
> 3. 火灾逃生时可以坐电梯吗？


## 功能

- **OpenAI Realtime API（WebSocket 全双工）**
  - `WS /v1/realtime?model=edgein-omni-2b`（对外 OpenAI Realtime 兼容接口）
  - 支持 `session.update`、`input_audio_buffer.append/commit/clear`（base64 PCM16 24 kHz）、`conversation.item.create`、`response.create`、`response.cancel`
  - 推送 `session.created/updated`、`input_audio_buffer.*`、`conversation.item.*`、`response.audio.delta`、`response.audio_transcript.*`、`response.function_call_arguments.*`、`response.done`、`output_audio_buffer.cleared`、`error`
- **后端 Realtime 客户端**
  - `realtime_client.py` 作为标准 Realtime 客户端连接 `/v1/realtime`
  - Function Calling 在 Python 后端完成：执行 `ToolBridge` 工具、回传 `function_call_output`、再 `response.create`
  - 工具调用细节在后端执行并写日志；前端仅接收 `tool_call` / `tool_result` 事件用于展示调用日志（不暴露 Tool Schema）
- **极简前端 WebSocket**
  - 页面 `http://127.0.0.1:8770/` 只连接 `WS /ws/chat`
  - 上行：原始 PCM16 24 kHz 二进制 / `{"type":"text","text":...}` / `{"type":"cancel"}` / `{"type":"instructions","text":...}`
  - 下行：原始 PCM16 24 kHz 音频 + 最小 JSON 事件（`status` / `user` / `assistant` / `tool_call` / `tool_result` / `duplex_state` / `duplex_decision` / `metrics` / `audio.stop` / `error`）
- **Tool Bridge（可扩展工具桥）**
  - 统一注册表：Schema / planner / async handler / formatter / prompt_builder
  - 已注册：`get_weather(city)`（Open-Meteo）、`get_time(timezone)`（zoneinfo）
  - 新增工具只需在 `tools/` 下注册 `ToolSpec`，Realtime 链路自动生效

## 运行

```bash
# 1. 语音引擎（在项目根目录；需已运行在 CUDA0）
./run.sh

# 2. 启动本应用（在项目根目录）
cd voice-chat && ./run.sh
# 等价于: uv sync && uv run voice-chat
```

环境变量：`EDGEIN_WS_URL`（默认 `ws://127.0.0.1:10208/v1/realtime/edgein`）、`EDGEIN_MODEL`（默认 `edgein-omni-2b`）、`VOICE_CHAT_HOST`、`VOICE_CHAT_PORT`、`REALTIME_WS_URL`（默认 `ws://127.0.0.1:{VOICE_CHAT_PORT}/v1/realtime?model=edgein-omni-2b`）。

## Realtime API 示例

连接 `ws://127.0.0.1:8770/v1/realtime?model=edgein-omni-2b`：

```json
{"type":"session.update","session":{
  "modalities":["audio","text"],
  "voice":"alloy",
  "input_audio_format":"pcm16",
  "output_audio_format":"pcm16",
  "turn_detection":{"type":"server_vad"},
  "tools":[{"type":"function","name":"get_weather","description":"查询城市天气",
    "parameters":{"type":"object","properties":{"city":{"type":"string"}},"required":["city"]}}]
}}
```

- 语音输入：`input_audio_buffer.append`（base64 PCM16 24 kHz）
- 文本输入：`conversation.item.create` + `response.create`
- 收到 `function_call` 后由客户端执行工具，再发送 `function_call_output` + `response.create`（本应用后端已自动完成）

## 项目结构

```
voice-chat/
├── pyproject.toml        # uv 依赖定义
├── uv.lock               # 锁定版本
├── run.sh
└── src/voice_chat/
    ├── main.py           # FastAPI：/v1/realtime + /ws/chat 极简前端通道
    ├── realtime.py       # OpenAI Realtime API 服务端协议实现
    ├── realtime_client.py # Python 后端 Realtime 客户端 + 服务端工具执行
    ├── edgein.py         # EdgeIn 连接配置常量（EDGEIN_WS_URL / EDGEIN_MODEL）
    ├── defaults.py       # 默认 instructions（天小天消防语音助手）
    ├── tools/
    │   ├── bridge.py     # ToolBridge / ToolSpec / ToolContext 统一注册与执行
    │   ├── weather.py    # get_weather 工具（Open-Meteo）
    │   ├── time_tool.py  # get_time 工具（zoneinfo）
    │   └── __init__.py   # 创建全局 bridge 并注册内置工具
    └── static/           # index.html + app.js（极简前端 + 全双工动画）
```

## 接入新 Tool

在 `src/voice_chat/tools/` 新建模块，使用 `@bridge.tool(...)` 注册，然后在 `tools/__init__.py` 导入即可：

```python
from .bridge import bridge, ToolContext

@bridge.tool(
    name="get_time",
    description="查询指定时区的当前时间",
    parameters={
        "type": "object",
        "properties": {"timezone": {"type": "string"}},
        "required": ["timezone"],
    },
    planner=lambda text, ctx: {"timezone": "Asia/Shanghai"} if "几点" in text else None,
)
async def get_time(args, ctx: ToolContext):
    return {"time": "..."}
```

`ToolBridge` 会自动负责：Realtime `session.update` 的 `tools` 导出、意图规划、参数必填校验、异常封装、结果格式化与最终回答 prompt 生成。

## 配置说明

页面已支持配置 `instructions`（保存到浏览器 localStorage 并实时下发到 EdgeIn `system_prompt`）。
全部配置项记录与后续规划见 [`docs/CONFIGURATION.md`](docs/CONFIGURATION.md)。

## 架构文档

完整系统架构与部署记录见 [`../ARCHITECTURE.md`](../ARCHITECTURE.md)。
