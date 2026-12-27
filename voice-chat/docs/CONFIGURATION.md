# 配置项记录（后续考虑）

本文档记录当前 EdgeIn Voice Chat / EdgeIn-Omni-2B / llama-voice.cpp 的可配置项，以及尚未开放、后续可考虑的配置。当前页面已支持配置 **instructions**。

## 1. 当前已生效的配置

| 配置 | 位置 / 方式 | 说明 |
| :--- | :--- | :--- |
| `instructions` | 默认值见 `src/voice_chat/defaults.py`（“天小天”消防语音助手）；页面右侧 Instructions 输入框 → `WS /ws/chat` 的 `{"type":"instructions","text":"..."}` → `RealtimeClient.set_instructions()` → `session.update` → EdgeIn `system_prompt` | 控制回答语言、语气、长度、角色设定等；页面会保存到 localStorage。注意：EdgeIn 对中文 instructions 遵循更稳定；工具调用后的播报 prompt 会按工具结果生成 |
| `tools` | `ToolBridge` 自动导出 `get_weather` / `get_time` | 工具注册表在 `src/voice_chat/tools/` |
| `echo_guard` | 当前固定 `false` | 浏览器自带回声消除；开启后无说话人声纹时打断会被拦截 |
| EdgeIn `session.config` | `voice`（固定 `edgein`）、`brain`（固定 `edgein`）、`system_prompt`、`echo_guard` | 由 `realtime.py` 下发到 llama-voice |
| llama-voice 启动参数 | `--edgein-dir`、`--http-port`、`--idle-sleep-s`、`--tts-proxy-url`、`--agent-sock`、`--llm-url`、`--mic-tap-url`、`--device`、`--threads`、`--audio-filter-model` 等 | 见根目录 `run.sh` / `llama-voice.cpp` 启动帮助 |

## 2. Realtime 协议字段：已接收但当前固定/未完整映射

| 字段 | 当前行为 | 后续可考虑 |
| :--- | :--- | :--- |
| `voice` | 固定 EdgeIn 内置音色；`realtime.py` 下发 `voice=edgein` | 配置 `--tts-proxy-url` 后切换克隆音色 |
| `input_audio_format` | 固定 PCM16，前端 24 kHz 输入 | 支持 16 kHz / g711 等格式 |
| `output_audio_format` | 固定 PCM16 24 kHz 输出 | 支持其他输出格式 |
| `turn_detection` | 固定使用 EdgeIn 服务端 VAD；`threshold` / `silence_duration_ms` 未透传 | 映射到 EdgeIn/服务端 VAD 参数 |
| `temperature` | EdgeIn Path1 固定 `0.3`（`llama-voice.cpp/src/server/main.cpp:10230`） | 开放为 session 参数 / 环境变量 |
| `max_response_output_tokens` | 固定 `max_new_tokens = 96`（`main.cpp:10229`） | 开放为 session 参数 |
| `modalities` | 固定 `audio + text` | 支持纯文本/纯音频模式 |
| `tool_choice` | 固定 `auto` | 支持 `none` / `required` / 指定工具 |
| `seed` / `top_p` / `max_seq_len` | 未暴露 | 按需开放 |

## 3. 模型级硬编码参数（需改代码）

- EdgeIn 生成参数：`max_new_tokens=96`、`temperature=0.3`、`stream_chunk_f=4`、`normalize_spoken_text=true`（`llama-voice.cpp/src/server/main.cpp:10229-10233`）
- 全双工打断参数：RMS 阈值 `0.015`、连续 2 tick（约 320 ms）、backchannel 阈值、StateHead/DecisionHead 阈值（`main.cpp` 中 `process_tick_160ms` 附近）
- ASR prompt：当前固定为按用户原语言（中文或英文）逐字转写、不翻译
- EdgeIn 加载参数：服务端 `max_seq_len=1536`（`test_edgein_omni` 自测为 1024）、`cpu_threads`（`--threads`）、`gpu_device`（`--device`）
- 语音输出：24 kHz PCM16，~200 ms 分片

## 4. 工具侧可配置项（Tool Bridge）

- 工具注册：`src/voice_chat/tools/` 下使用 `@bridge.tool(...)` 或 `bridge.register(ToolSpec(...))`
- 工具 `planner`：意图识别与参数提取（关键词、城市/时区映射）
- 工具 `formatter` / `prompt_builder`：结果摘要与最终回答 prompt
- `ToolContext`：`language`、`last_city`、`data` 等会话级状态
- 工具列表过滤：Realtime `session.update` 的 `tools` 字段决定允许调用的工具

## 5. 后续建议开放的配置

可通过环境变量或页面设置开放：

- `VOICE_CHAT_INSTRUCTIONS`（页面已支持，可再加后端默认值环境变量）
- `VOICE_CHAT_TEMPERATURE`
- `VOICE_CHAT_MAX_TOKENS`
- `VOICE_CHAT_VOICE`
- `VOICE_CHAT_TOOLS`
- `VOICE_CHAT_VAD_SILENCE_MS`
- `VOICE_CHAT_LANGUAGE` / 固定回复语言
