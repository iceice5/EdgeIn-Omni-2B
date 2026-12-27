# EdgeIn-Omni-2B 本地全双工语音助手

基于 **EdgeIn-Omni-2B** GGUF 模型与 **llama-voice.cpp** 的本地全双工语音对话项目：浏览器麦克风实时输入，模型边听边说，支持打断、中文语音转写、工具调用（天气/时间）和可编辑 Instructions。

![EdgeIn Voice Chat demo](voice-chat/docs/demo.gif)

> 演示对话：家里油锅起火了怎么办？ / 北京今天天气怎么样？（function calling） / 火灾逃生时可以坐电梯吗？

## 仓库内容

- `voice-chat/`：Python（FastAPI + uv）应用
  - OpenAI Realtime API 兼容 WebSocket（`WS /v1/realtime`）
  - 后端 Realtime 客户端 + Tool Bridge（`get_weather`、`get_time`）
  - 极简浏览器前端 `WS /ws/chat`（全双工波形动画、工具调用日志、Token 速度）
- `patches/llama-voice.cpp.patch`：对上游 llama-voice.cpp 的本地补丁
  - EdgeIn 推理后端接入 CUDA（上游仅 Vulkan/CPU）
  - 浏览器麦克风默认配置与打断（barge-in）逻辑修复
  - 中文按原语言转写（不翻译为英文）
  - `turn.assistant.done` 增加 token 速度指标
- `ARCHITECTURE.md`：硬件/软件环境、部署步骤、项目架构与遇到的技术问题
- `run.sh`：启动 llama-voice-server（端口 10208）

> 模型权重（约 1.6 GB）与上游引擎源码/构建产物不纳入本仓库，按下方步骤获取。

## 快速开始

### 1. 准备模型权重

从 Hugging Face 的 `ArifiLabs/EdgeIn-Omni-2B-GGUF` 下载 4 个 GGUF 文件与 `SHA256SUMS.txt`，放到 `models/EdgeIn-Omni-2B/`，然后校验：

```bash
cd models/EdgeIn-Omni-2B && sha256sum -c SHA256SUMS.txt
```

### 2. 构建 llama-voice.cpp（CUDA）

```bash
# 获取上游源码并切换到补丁基线
git clone https://github.com/ArifiLabs/llama-voice.cpp.git
cd llama-voice.cpp
git checkout 52b79923021829145cdb7ae883acda298eb8e5d7

# 应用本地补丁（CUDA 后端 / 打断 / 中文转写 / 指标）
git apply ../patches/llama-voice.cpp.patch

# 获取 ggml 依赖
git clone --depth 1 --branch v1.3.0-b13203 --filter=blob:none --sparse \
  https://github.com/ArifiLabs/llama.cpp.git third_party/llama.cpp
git -C third_party/llama.cpp sparse-checkout set ggml

# 构建（CUDA 13.5 / sm_120，关闭 Vulkan）
cmake -B build -G Ninja -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_CUDA_COMPILER=/usr/local/cuda/bin/nvcc \
  -DCMAKE_CUDA_ARCHITECTURES=120 \
  -DLLAMA_VOICE_GGML_DIR="$PWD/third_party/llama.cpp/ggml" \
  -DLLAMA_VOICE_GGML_BUILD_FROM_SOURCE=ON \
  -DLLAMA_VOICE_CUDA=ON -DLLAMA_VOICE_VULKAN=OFF \
  -DLLAMA_VOICE_BUILD_TESTS=ON -DLLAMA_VOICE_PORTABLE_RELEASE=ON
cmake --build build -j"$(nproc)"
cd ..
```

### 3. 启动服务

```bash
# 终端 1：语音引擎（CUDA0，端口 10208）
./run.sh

# 终端 2：voice-chat 应用（端口 8770，自动 uv sync）
cd voice-chat && ./run.sh
```

打开 <http://127.0.0.1:8770/> 即可对话。

## 接口

- 浏览器应用：<http://127.0.0.1:8770/>
- OpenAI Realtime 兼容：`ws://127.0.0.1:8770/v1/realtime?model=edgein-omni-2b`
- 前端极简通道：`ws://127.0.0.1:8770/ws/chat`
- 引擎原生 EdgeIn：`ws://127.0.0.1:10208/v1/realtime/edgein`
- 健康检查：`GET http://127.0.0.1:8770/health`、`GET http://127.0.0.1:10208/health`

更多细节见 [`voice-chat/README.md`](voice-chat/README.md) 与 [`voice-chat/docs/CONFIGURATION.md`](voice-chat/docs/CONFIGURATION.md)。

## 许可与归属

- EdgeIn-Omni-2B 权重：CC-BY-NC-SA-4.0（仅限非商业用途）
- llama-voice.cpp 运行时：MITNC-1.0
- 天气数据：Open-Meteo（免 API Key）
