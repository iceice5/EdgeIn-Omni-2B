# EdgeIn-Omni-2B 语音助手架构文档

> 本文档记录当前部署环境、硬件/软件版本、部署方式、项目架构细节与遇到的技术问题。UI 视觉/布局调整不在此记录。

## 1. 系统概览

本系统是一个本地部署的全双工语音对话助手：

- 语音模型：**EdgeIn-Omni-2B**（GGUF 量化，4 个分片，约 1.63 GiB）
- 推理引擎：**llama-voice.cpp v0.7.3**（C++20 + ggml，CUDA 后端）
- 应用层：**voice-chat**（Python 3.12 + FastAPI + uv 锁定依赖）
- 对外协议：**OpenAI Realtime API 兼容 WebSocket**（`WS /v1/realtime`）
- 前端：浏览器通过极简 `WS /ws/chat` 连接 Python 后端，不直接接触 Realtime/工具细节
- 工具调用：**Tool Bridge** 可扩展工具桥，已接入 `get_weather`（Open-Meteo）与 `get_time`（zoneinfo）

数据流：

```text
浏览器（麦克风 PCM 24k / 音频播放 / 对话气泡 / 工具日志）
        │  WS /ws/chat（原始 PCM16 二进制 + 最小 JSON 事件）
        ▼
voice-chat Python 后端（FastAPI）
  ├─ RealtimeClient（作为标准 OpenAI Realtime 客户端）
  ├─ ToolBridge（function calling 规划、执行、格式化）
  └─ 最小前端事件转发（tool_call/tool_result/duplex_state/duplex_decision/metrics）
        │  WS /v1/realtime（OpenAI Realtime API 兼容服务端）
        ▼
RealtimeSession（协议转换、音频重采样、响应生命周期、取消/打断）
        │  WS /v1/realtime/edgein（llama-voice.cpp 原生 EdgeIn 协议）
        ▼
llama-voice-server（CUDA0，RTX 5060 Ti）
        │
        ▼
EdgeIn-Omni-2B GGUF（Thinker Q4_K + Audio Q5_0 + Duplex Q5_0 + Decoder 12Hz Q8_0）
        │
        └─ 工具执行：Open-Meteo HTTP API / Python zoneinfo
```

## 2. 当前硬件与运行环境

### 2.1 硬件

| 项目 | 当前值 |
| :--- | :--- |
| 宿主机环境 | Windows WSL2（Linux kernel `6.18.58.1-microsoft-standard-WSL2`） |
| 操作系统 | Ubuntu 24.04.5 LTS（x86_64） |
| CPU | Intel(R) Core(TM) Ultra 7 270K Plus，24 核 / 24 线程（WSL 视图） |
| 内存 | 15 GiB（当前运行两个服务后仍有约 9 GiB 可用） |
| GPU | NVIDIA GeForce RTX 5060 Ti，16311 MiB VRAM，Driver 621.24，Compute Capability 12.0（sm_120） |
| 系统盘 | WSL 虚拟磁盘 `/dev/sdd`，1007G 总量，约 885G 可用；llama-voice advisor 报告其为 rotational HDD（冷加载可能较慢） |

### 2.2 软件与工具链

| 软件 | 版本 |
| :--- | :--- |
| g++ | 13.3.0（Ubuntu 13.3.0-6ubuntu2~24.04.2） |
| CMake | 3.28.3 |
| Ninja | 已安装 |
| CUDA Toolkit / nvcc | 13.5（V13.5.79） |
| glibc | 2.39（Ubuntu 24.04） |
| Python | 3.12.3 |
| uv | 0.13.13 |
| Node.js | v22.20.0（仅开发/校验辅助） |
| Git | 已安装 |
| Docker | 已安装，但拉取 `ghcr.io/arifilabs/llama-voice.cpp:v0.7.3` 返回 registry denied |

### 2.3 模型文件

位置：`models/EdgeIn-Omni-2B/`

| 文件 | 大小 | 作用 |
| :--- | ---: | :--- |
| `edgein-omni-2b-thinker-q4_k.gguf` | 1022 MiB | 多模态 Thinker LLM（Q4_K） |
| `edgein-omni-2b-audio-q5_0.gguf` | 262 MiB | 流式音频编码器（Q5_0） |
| `edgein-omni-2b-duplex-q5_0.gguf` | 192 MiB | Talker + 160ms StateHead/DecisionHead（Q5_0） |
| `edgein-omni-2b-decoder-12hz-q8_0.gguf` | 191 MiB | 12.5Hz → 24kHz CodecStream 解码器（Q8_0） |

- 全部通过 `SHA256SUMS.txt` 校验。
- 许可：模型权重 CC-BY-NC-SA-4.0（非商用）；llama-voice.cpp 运行时 MITNC-1.0。

## 3. 部署

### 3.1 目录结构

```text
EdgeIn-Omni-2B/                      # 项目根目录
├── ARCHITECTURE.md                  # 本文档
├── README.md                        # 项目说明
├── run.sh                           # 启动 llama-voice-server (10208)
├── patches/
│   └── llama-voice.cpp.patch        # 上游 llama-voice.cpp 本地补丁
├── models/EdgeIn-Omni-2B/           # 4 个 GGUF + SHA256SUMS.txt（不纳入 git）
├── llama-voice.cpp/                 # 本地克隆并打补丁的 llama-voice.cpp v0.7.3（不纳入 git）
│   ├── src/                         # 含 EdgeIn CUDA 后端补丁与指标补丁
│   ├── third_party/llama.cpp/ggml/  # ArifiLabs/llama.cpp ggml v1.3.0-b13203
│   └── build/                       # CUDA 构建产物（llama-voice-server 等）
├── output/                          # 早期自测音频（不纳入 git）
└── voice-chat/                      # Python 应用（uv 项目）
    ├── pyproject.toml
    ├── uv.lock
    ├── run.sh                       # 启动 voice-chat (8770)
    ├── README.md
    ├── docs/
    │   ├── CONFIGURATION.md         # 配置项记录
    │   ├── demo.gif / demo_qa.json  # README 演示
    │   └── make_demo_gif.py
    └── src/voice_chat/
        ├── main.py                  # FastAPI 路由 + /ws/chat
        ├── realtime.py              # OpenAI Realtime API 服务端实现
        ├── realtime_client.py       # Python 后端 Realtime 客户端
        ├── defaults.py              # 默认 instructions（天小天）
        ├── edgein.py                # EdgeIn 连接常量
        ├── tools/
        │   ├── bridge.py            # ToolBridge 注册/规划/执行/格式化
        │   ├── weather.py           # get_weather
        │   ├── time_tool.py         # get_time
        │   └── __init__.py
        └── static/
            ├── index.html
            └── app.js
```

### 3.2 服务与端口

| 服务 | 命令 | 端口 | 说明 |
| :--- | :--- | ---: | :--- |
| llama-voice-server | `./run.sh`（项目根目录） | 10208 | EdgeIn WS：`ws://127.0.0.1:10208/v1/realtime/edgein`，CUDA0，当前 RSS 约 1.0 GiB，模型权重约 1.6 GiB VRAM |
| voice-chat | `cd voice-chat && ./run.sh` | 8770 | FastAPI：`http://127.0.0.1:8770/`，`WS /v1/realtime`，`WS /ws/chat` |

> Vulkan 状态：当前构建参数为 `LLAMA_VOICE_VULKAN=OFF`，运行时只链接 `libggml-cuda` / `libggml-cpu`；未使用的预编译 Vulkan 包与 `test_ggml_vulkan` 构建产物已删除。

健康检查：

```bash
curl -s http://127.0.0.1:10208/health   # {"status":"ok","backend":"CUDA0",...}
curl -s http://127.0.0.1:8770/health    # {"status":"ok","model":"edgein-omni-2b",...}
```

voice-chat 环境变量：

- `EDGEIN_WS_URL`（默认 `ws://127.0.0.1:10208/v1/realtime/edgein`）
- `EDGEIN_MODEL`（默认 `edgein-omni-2b`）
- `VOICE_CHAT_HOST` / `VOICE_CHAT_PORT`（默认 `127.0.0.1` / `8770`）
- `REALTIME_WS_URL`（默认 `ws://127.0.0.1:{VOICE_CHAT_PORT}/v1/realtime?model=edgein-omni-2b`）

### 3.3 构建步骤（从源码）

1. 获取源码并应用补丁：
   - `git clone https://github.com/ArifiLabs/llama-voice.cpp.git`
   - `cd llama-voice.cpp && git checkout 52b79923021829145cdb7ae883acda298eb8e5d7`（v0.7.3）
   - `git apply ../patches/llama-voice.cpp.patch`（包含 EdgeIn CUDA 后端、打断逻辑、中文转写与指标补丁）
   - `git clone --depth 1 --branch v1.3.0-b13203 --filter=blob:none --sparse https://github.com/ArifiLabs/llama.cpp.git third_party/llama.cpp` 并 `git -C third_party/llama.cpp sparse-checkout set ggml`
2. CMake 构建：
   ```bash
   cmake -B build -G Ninja -DCMAKE_BUILD_TYPE=Release \
     -DCMAKE_CUDA_COMPILER=/usr/local/cuda/bin/nvcc \
     -DCMAKE_CUDA_ARCHITECTURES=120 \
     -DLLAMA_VOICE_GGML_DIR="$PWD/third_party/llama.cpp/ggml" \
     -DLLAMA_VOICE_GGML_BUILD_FROM_SOURCE=ON \
     -DLLAMA_VOICE_CUDA=ON -DLLAMA_VOICE_VULKAN=OFF \
     -DLLAMA_VOICE_BUILD_TESTS=ON -DLLAMA_VOICE_PORTABLE_RELEASE=ON
   cmake --build build -j$(nproc)
   ```
3. Python 应用：`cd voice-chat && uv sync && uv run voice-chat`（依赖锁定在 `uv.lock`）。

## 4. 项目架构细节

### 4.1 llama-voice.cpp / EdgeIn 推理层

- **模型输入/输出**：EdgeIn WS 接收 16 kHz PCM16 二进制音频（每 160 ms 一个 tick）；输出 24 kHz PCM16 音频包，二进制头为 `[uint32 sample_rate][uint32 gen_id][int16 pcm...]`。
- **全双工状态机**：每个 160 ms tick 计算 `StateHead`（6 类：silence / speaking / end_of_turn / backchannel / interrupt / noise_echo）与 `DecisionHead`（播放中：yield / continue / ignore；静默时：answer / listen / ignore）。
- **会话配置**（`session.config`）：`voice`、`brain`、`system_prompt`、`echo_guard`。
- **EdgeIn 事件**：`session.ready`、`session.configured`、`turn.user`、`turn.assistant.delta`、`turn.assistant.done`、`duplex.state`、`duplex.decision`、`audio.stop`、`error`。
- **生成参数（当前硬编码）**：`max_new_tokens=96`、`temperature=0.3`、`stream_chunk_f=4`、`normalize_spoken_text=true`；ASR prompt 为按原语言逐字转写；EdgeIn 对中文 instructions 遵循更稳定。
- **打断逻辑**：
  - 播放期间：StateHead speaking/interrupt + DecisionHead yield；关闭 echo_guard 时增加 RMS 兜底（阈值 0.015，连续 2 个 160ms tick）。
  - 生成锁被占用时：同样支持关闭 echo_guard 下的 RMS 兜底。
  - 打断触发 `stop_active_turn("barge_in")` → 发送 `audio.stop`，取消当前生成并记录用户语音。
- **当前性能**（RTX 5060 Ti CUDA0）：
  - 模型加载约 1.6 s，权重 1599.7 MiB
  - TTFA 约 35–60 ms（文本/工具后回答），Token 速度约 90–132 tok/s（实测示例：47 tokens / 390 ms decode = 120.5 tok/s；35 tokens / 271 ms = 129.3 tok/s）
  - 早期 CPU 回退对比：ASR enc 41 ms、S2S 438 ms、RSS 2.3 GB；CUDA 下 ASR enc 14.7 ms、S2S 105.8 ms、RSS 约 0.8–1.0 GB
- **日志/监控**：`server.log`；`/health` 返回 backend、loaded_engines、RSS 等。

### 4.2 voice-chat 应用层

#### 路由（`main.py`）

| 路由 | 说明 |
| :--- | :--- |
| `GET /` | 单页前端 |
| `GET /health` | 健康检查 |
| `GET /v1/models`、`GET /v1/models/{id}` | OpenAI 兼容模型列表 |
| `WS /v1/realtime` | OpenAI Realtime API 兼容端点（对外） |
| `WS /ws/chat` | 前端极简 WebSocket（后端 RealtimeClient 编排） |

已移除：`POST /v1/chat/completions`、`WS /ws/voice`、`/api/tools*`、`/api/weather`。

#### OpenAI Realtime 服务端（`realtime.py`）

- 支持客户端事件：
  - `session.update`（instructions、voice、input/output_audio_format、turn_detection、tools；其中 instructions 与 tools 实际生效，其余字段当前仅保存/回显，详见 `CONFIGURATION.md`）
  - `input_audio_buffer.append`（base64 PCM16 24 kHz，内部 `Downsampler` 线性重采样为 16 kHz 送入 EdgeIn）
  - `input_audio_buffer.commit` / `clear`
  - `conversation.item.create`（user message / `function_call_output`）
  - `response.create` / `response.cancel`
- 支持服务端事件：
  - `session.created` / `session.updated`
  - `input_audio_buffer.speech_started/stopped/committed/cleared`
  - `conversation.item.created`、`conversation.item.input_audio_transcription.completed`
  - `response.created`、`response.output_item.added/done`、`response.content_part.added/done`
  - `response.function_call_arguments.delta/done`
  - `response.audio.delta`（base64 PCM16 24 kHz）、`response.audio_transcript.delta/done`
  - `response.done`（含 `usage` 与 `metrics`）、`output_audio_buffer.cleared`、`error`
- 扩展遥测事件：`duplex.state`、`duplex.decision`（供后端/前端动画使用）。
- **Function Calling 流程**：
  1. EdgeIn 转写 `turn.user` → `ToolBridge.plan()` 生成工具调用
  2. 发送 `turn.cancel` 取消 EdgeIn 原生回答
  3. 返回 `function_call` item（`call_id` / `name` / `arguments`）
  4. 客户端执行工具并发送 `conversation.item.create(function_call_output)`
  5. 客户端发送 `response.create`
  6. 服务端用工具结果构造 prompt → EdgeIn `turn.text` 生成最终回答与音频
- **打断/取消**：维护 `cancelled_gids` 丢弃已取消代次的迟到音频；响应已完成但浏览器仍在播放时，收到 EdgeIn `audio.stop` 会补发 `output_audio_buffer.cleared`。

#### Python 后端 Realtime 客户端（`realtime_client.py`）

- 连接 `/v1/realtime`，收到 `session.created` 后发送 `session.update`（instructions、PCM16、server_vad、`ToolBridge.schemas()` 展平后的 tools）。
- 浏览器音频以 100 ms 块 base64 编码为 `input_audio_buffer.append`；文本发送 `conversation.item.create` + `response.create`。
- 收到 `response.done` 中 `function_call` 时在**服务端**调用 `ToolBridge.execute()`，回传 `function_call_output` 并再次 `response.create`；工具日志写后端 stdout。
- 向前端发送最小事件：`audio`（二进制）、`status`、`user`、`assistant`、`tool_call`、`tool_result`、`duplex_state`、`duplex_decision`、`metrics`、`audio.stop`、`error`。

#### 前端通道 `/ws/chat`

- 上行：原始 PCM16 24 kHz 二进制；JSON `{"type":"text","text":"..."}`、`{"type":"cancel"}`、`{"type":"instructions","text":"..."}`。
- 下行：原始 PCM16 24 kHz 音频 + 上述最小 JSON 事件。
- 前端不接触 Tool Schema、Realtime 协议细节；工具调用日志通过 `tool_call/tool_result` 展示。

#### Tool Bridge（`tools/`）

- `ToolSpec`：name、description、parameters（JSON Schema）、async handler、可选 planner / formatter / prompt_builder。
- `ToolContext`：language、last_city、data。
- `ToolBridge`：
  - `register()` / `@bridge.tool(...)`
  - `schemas(allowed=...)` 导出 OpenAI 工具定义
  - `plan(text, allowed=..., context=...)` 意图规划为 `ToolCall`
  - `execute(call, context)` 参数必填校验、异步执行、异常封装为 `ToolResult`
  - `format_result()` / `build_prompt()` / `build_error_prompt()`
- 已注册工具：
  - `get_weather(city)`：Open-Meteo geocoding + forecast；中英文城市提取；无 API Key
  - `get_time(timezone)`：Python `zoneinfo`；支持城市名/IANA 时区；过滤中文语气词并校验时区，无法识别回退 `Asia/Shanghai`
- 新增工具只需在 `tools/` 注册 `ToolSpec` 并在 `tools/__init__.py` 导入，Realtime 链路自动生效。

#### 默认 instructions（`defaults.py`）

默认角色为“天小天”消防语音助手：提供消防安全知识、隐患排查、器材使用、逃生自救、应急预案等建议；清晰沉稳、先结论后细节；遇到正在发生的火灾/人员被困/生命危险第一句提醒拨打 119 并优先撤离；不编造法规/数据/器材参数；实时天气必须先调用工具。页面可编辑 Instructions 并通过 `/ws/chat` 下发到 EdgeIn `system_prompt`。

#### 配置项

详见 `voice-chat/docs/CONFIGURATION.md`：当前生效项、Realtime 字段中固定/未映射项（voice、音频格式、turn_detection 阈值、temperature、max tokens、tool_choice 等）、模型硬编码参数及后续建议开放的配置。

## 5. 遇到的技术问题与处理

1. **预编译 Vulkan 包无法运行**：要求 GLIBC 2.43，而 Ubuntu 24.04 为 GLIBC 2.39 → 改为从源码编译，最终未使用 Vulkan（`LLAMA_VOICE_VULKAN=OFF`），并删除未使用的 Vulkan 预编译包与测试产物。
2. **EdgeIn 上游无 CUDA 后端**：`edgein_omni.cpp` 仅实现 Vulkan/CPU，且 WSL 无 NVIDIA Vulkan ICD → 在 `init_edgein_backend()` 增加 `ggml_backend_cuda_init()`，CMake 使用 CUDA 13.5 / sm_120 重新编译；CMake 找不到 nvcc 时显式指定 `-DCMAKE_CUDA_COMPILER=/usr/local/cuda/bin/nvcc`。
3. **Docker 镜像不可用**：`ghcr.io/arifilabs/llama-voice.cpp:v0.7.3` 拉取被 registry denied → 采用本地源码编译。
4. **Duplex Talk 麦克风报错**：默认选择 Room mic tap 但未配置 `--mic-tap-url` → 默认改为浏览器麦克风，并在未配置 tap 时自动回退。
5. **无法打断**：
   - Room Speaker Echo Guard 默认开启且未加载说话人声纹，导致打断被 `speaker echo guard` 拦截 → 浏览器麦克风模式默认关闭 echo guard。
   - 生成期间锁被占用时阈值过高（RMS 0.045、3 tick）且缺少兜底 → 降低到 0.015、2 tick，并增加 RMS 兜底。
   - EdgeIn 生成速度远快于播放，响应已完成时浏览器仍在排队播放；`audio.stop` 因 gen_id 递增（old+1）未匹配活跃响应且响应已出栈 → 取消所有活跃响应、记录 `cancelled_gids` 丢弃迟到音频、补发 `output_audio_buffer.cleared`，前端收到新用户输入时也停止旧音频。
6. **中文被转写成英文**：ASR prompt 硬编码为英文逐字转写，导致翻译/英文输出；且有效性判断只统计 ASCII 字母数字，中文被误判无效 → 改为按用户原语言转写，并接受 UTF-8 非 ASCII 字节。
7. **系统指令遵循差异**：EdgeIn 对中文 system prompt 遵循明显更稳定（英文指令可能被忽略）；工具回答 prompt 会按工具结果与用户语言生成，可能覆盖通用 instructions。
8. **`get_time` 时区解析错误**：语音转写含语气词“啦”时被当作时区 → 增加语气词过滤与时区合法性校验，回退 `Asia/Shanghai`。
9. **HTTP 代理依赖**：环境使用 SOCKS 代理，httpx 报缺少 socksio → 在 uv 依赖中使用 `httpx[socks]`。
10. **Token 速度指标缺失与 JSON 转义**：EdgeIn 原始 `turn.assistant.done` 无 token 统计 → 在 llama-voice.cpp 增加 `tokens/decode_ms/tok_s`；补丁过程中一度因字符串转义缺失导致 JSON 解析失败，修正后已通过端到端验证。
11. **浏览器缓存导致前端更新不生效**：静态资源被缓存 → FastAPI 中间件加 `Cache-Control: no-store`，前端脚本加版本查询参数。
12. **模型能力边界**：2B 模型可能出现格式/语言不严格遵循（如 instructions 要求不使用列表但偶发编号列表）、时间读数误差；关键数据通过工具注入，默认 instructions 明确安全底线；长回答可能超过播放时间导致打断时机需考虑浏览器队列（已修复）。
13. **磁盘告警**：llama-voice advisor 将 WSL 虚拟盘识别为旋转 HDD，提示冷加载/休眠唤醒可能较慢；当前模型常驻，运行正常。
14. **并发与资源**：EdgeIn 推理使用全局互斥锁串行处理请求；当前为单用户本地场景。CUDA 下 RSS 约 0.8–1.0 GiB、VRAM 约 1.6 GiB，显著优于 CPU 回退（RSS 约 2.3 GiB）。

## 6. 验证与运维

- EdgeIn 自测：`./llama-voice.cpp/build/test_edgein_omni --dir ./models/EdgeIn-Omni-2B --out-dir ./output`（CUDA 自测日志：`edgein_test_cuda.log`）
- Realtime API 验证：文本与语音输入均可触发 `get_weather` / `get_time` function_call，执行后生成语音与 transcript，并返回 `metrics`
- 前端验证：`http://127.0.0.1:8770/`，支持 Instructions 配置、对话、打断、工具日志、全双工状态动画与 Token 速度显示
- 重启方式：分别执行根目录 `./run.sh` 与 `voice-chat/run.sh`

## 7. 许可与归属

- EdgeIn-Omni-2B 权重：CC-BY-NC-SA-4.0（仅限非商业用途）
- llama-voice.cpp 运行时：MITNC-1.0
- 天气数据：Open-Meteo（免 API Key）
