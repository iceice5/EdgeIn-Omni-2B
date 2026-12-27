// Thin browser client: talks only to /ws/chat (raw PCM + minimal JSON events).
const $ = id => document.getElementById(id);
const state = {
  ws: null,
  micOn: false,
  audioCtx: null,
  stream: null,
  proc: null,
  sendBuf: new Int16Array(0),
  playCtx: null,
  nextPlay: 0,
  activeSrcs: [],
  toolCards: new Map(),
  instructionsApplied: false,
  youHist: new Array(44).fill(0),
  aiHist: new Array(44).fill(0)
};

const DEFAULT_INSTRUCTIONS = `你是“天小天”，一名专业、沉着、亲切的消防语音助手。你的职责是提供消防安全知识、火灾隐患排查、消防器材使用、逃生自救、家庭与单位防火、应急预案和消防演练方面的建议。
回答要求：用清晰、沉稳、自然的播音语气，语速适中；先给结论和最关键的动作，再补充必要细节；口语化，通常两三句话，复杂内容可以分点但不要使用 Markdown、列表符号或代码块。
安全底线：遇到正在发生的火灾、人员被困或有生命危险时，第一句话必须提醒立即拨打 119，并优先指导人员撤离；不要编造法规、数据或器材参数；不确定时明确说明，并建议咨询当地消防部门；不要鼓励任何冒险行为。
涉及实时天气、气温、降雨、风速等实时信息时，必须先调用工具查询，不要凭记忆回答。`;

function setStatus(text, kind = "") {
  const el = $("status");
  el.textContent = text;
  el.className = "pill " + kind;
}

function addMsg(role, text, meta = "") {
  const box = $("chat");
  const el = document.createElement("div");
  el.className = "msg " + role;
  el.innerHTML = '<div class="meta"></div><div class="body"></div>';
  el.querySelector(".meta").textContent = meta || (role === "user" ? "你" : role === "assistant" ? "助手" : "系统");
  el.querySelector(".body").textContent = text;
  box.appendChild(el);
  box.scrollTop = box.scrollHeight;
}

function wsSend(obj) {
  if (state.ws && state.ws.readyState === 1) state.ws.send(JSON.stringify(obj));
}

function applyInstructions(quiet = false) {
  const el = $("instructions");
  if (!el) return;
  const text = el.value.trim() || DEFAULT_INSTRUCTIONS;
  localStorage.setItem("voice_chat_instructions_v2", el.value);
  wsSend({ type: "instructions", text });
  state.instructionsApplied = true;
  if (!quiet) $("voiceState").textContent = "Instructions 已应用";
}

function addToolCard(ev) {
  const box = $("toolLog");
  const el = document.createElement("div");
  el.className = "tool-card";
  el.innerHTML = '<div class="tool-head"></div><pre class="tool-args"></pre><pre class="tool-result"></pre>';
  el.querySelector(".tool-head").textContent = "function_call → " + ev.name + " (pending)";
  el.querySelector(".tool-args").textContent = JSON.stringify(ev.arguments || {}, null, 2);
  el.querySelector(".tool-result").textContent = "执行中...";
  box.appendChild(el);
  box.scrollTop = box.scrollHeight;
  state.toolCards.set(ev.call_id, el);
}

function finishToolCard(ev) {
  const el = state.toolCards.get(ev.call_id);
  if (!el) return;
  const head = el.querySelector(".tool-head");
  const res = el.querySelector(".tool-result");
  if (ev.ok) {
    head.textContent = head.textContent.replace("(pending)", "(ok)");
    res.textContent = JSON.stringify(ev.result, null, 2);
  } else {
    head.textContent = head.textContent.replace("(pending)", "(error)");
    res.textContent = "Error: " + (ev.error || "unknown error");
  }
}

function stopAudio() {
  for (const src of state.activeSrcs) {
    try { src.stop(); src.disconnect(); } catch {}
  }
  state.activeSrcs = [];
  if (state.playCtx) state.nextPlay = state.playCtx.currentTime;
}

function setStageStatus(text) {
  const el = $("stageStatus");
  if (el) el.textContent = text;
}

function playPcm(buf, sr = 24000) {
  const i16 = new Int16Array(buf, 0, Math.floor(buf.byteLength / 2));
  if (!i16.length) return;
  if (!state.playCtx) state.playCtx = new (window.AudioContext || window.webkitAudioContext)();
  if (state.playCtx.state === "suspended") state.playCtx.resume();
  const ab = state.playCtx.createBuffer(1, i16.length, sr);
  const ch = ab.getChannelData(0);
  let energy = 0;
  for (let i = 0; i < i16.length; i++) {
    const v = i16[i] / 32768;
    ch[i] = v;
    energy += v * v;
  }
  dxPushHist(state.aiHist, Math.sqrt(energy / i16.length));
  const src = state.playCtx.createBufferSource();
  src.buffer = ab;
  src.connect(state.playCtx.destination);
  const now = state.playCtx.currentTime;
  if (state.nextPlay < now + 0.015) state.nextPlay = now + 0.015;
  src.start(state.nextPlay);
  state.nextPlay += ab.duration;
  state.activeSrcs.push(src);
  src.onended = () => {
    const i = state.activeSrcs.indexOf(src);
    if (i >= 0) state.activeSrcs.splice(i, 1);
  };
}

function handleEvent(ev) {
  const t = ev.type;
  if (t === "status") {
    if (ev.state === "ready") {
      setStatus("已连接", "ok");
      $("btnCall").disabled = false;
      setStageStatus(state.micOn ? "正在听你说..." : "准备就绪");
      if (!state.instructionsApplied) applyInstructions(true);
    } else if (ev.state === "listening") {
      $("voiceState").textContent = "正在听...";
      setStageStatus("正在听你说...");
    } else if (ev.state === "thinking") {
      $("voiceState").textContent = "思考中...";
      setStageStatus("天小天思考中...");
    } else if (ev.state === "processing") {
      $("voiceState").textContent = "处理中...";
      setStageStatus("正在查询信息...");
    }
  } else if (t === "duplex_state") {
    if (typeof ev.rms === "number") dxPushHist(state.youHist, ev.rms);
    if (!state.activeSrcs.length) dxPushHist(state.aiHist, 0);
    const probs = ev.probs || [];
    for (let i = 0; i < 6; i++) {
      const pct = Math.round((probs[i] || 0) * 100);
      const pe = $("p" + i), fe = $("f" + i);
      if (pe) pe.textContent = pct + "%";
      if (fe) fe.style.width = pct + "%";
    }
    if (typeof ev.tick_ms === "number") $("tickPill").textContent = "Tick: " + ev.tick_ms.toFixed(0) + " ms";
    const label = STATE_LABEL[ev.state] || ev.state || "";
    if (label) setStageStatus(label);
  } else if (t === "duplex_decision") {
    $("decPill").textContent = "Decision: " + (ev.action || "--") + (ev.reason ? " (" + ev.reason + ")" : "");
  } else if (t === "metrics") {
    const tokS = Number(ev.tok_s || 0);
    const tokens = Number(ev.tokens || 0);
    const ttfa = Number(ev.ttfa_ms || 0);
    const total = Number(ev.total_ms || 0);
    if (tokS > 0) {
      $("tokenPill").textContent = "Token: " + tokS.toFixed(1) + " tok/s · " + tokens + " tokens";
      $("latencyPill").textContent = "TTFA: " + Math.round(ttfa) + " ms · total " + Math.round(total) + " ms";
    }
  } else if (t === "user") {
    stopAudio();
    addMsg("user", ev.text || "", "你 · " + new Date().toLocaleTimeString());
    $("voiceState").textContent = "";
    setStageStatus("你在说话");
  } else if (t === "assistant") {
    addMsg("assistant", ev.text || "", "助手");
    $("voiceState").textContent = "";
  } else if (t === "tool_call") {
    addToolCard(ev);
  } else if (t === "tool_result") {
    finishToolCard(ev);
  } else if (t === "audio.stop") {
    stopAudio();
    setStageStatus(state.micOn ? "正在听你说..." : "准备就绪");
  } else if (t === "error") {
    addMsg("system", "错误：" + (ev.message || "未知错误"), "错误");
  }
}

function connectWs() {
  return new Promise((resolve, reject) => {
    if (state.ws && state.ws.readyState === 1) return resolve();
    const proto = location.protocol === "https:" ? "wss:" : "ws:";
    const ws = new WebSocket(proto + "//" + location.host + "/ws/chat");
    ws.binaryType = "arraybuffer";
    state.ws = ws;
    let resolved = false;
    ws.onerror = () => {
      setStatus("连接失败", "err");
      if (!resolved) reject(new Error("WebSocket 连接失败"));
    };
    ws.onclose = () => {
      state.ws = null; state.micOn = false;
      stopMic(); setStatus("已断开", "err");
      $("btnCall").textContent = "开始对话";
    };
    ws.onmessage = ev => {
      if (typeof ev.data !== "string") { playPcm(ev.data, 24000); return; }
      let m; try { m = JSON.parse(ev.data); } catch { return; }
      if (m.type === "status" && m.state === "ready" && !resolved) { resolved = true; resolve(); }
      handleEvent(m);
    };
  });
}

function createResampler(inRate, outRate) {
  const step = inRate / outRate;
  let t = 0;
  let prev = 0;
  return floats => {
    const out = [];
    while (t < floats.length) {
      const i = Math.floor(t);
      const f = t - i;
      const a = i === 0 ? prev : floats[i - 1];
      const b = floats[i];
      out.push(a + (b - a) * f);
      t += step;
    }
    t -= floats.length;
    prev = floats[floats.length - 1];
    return out;
  };
}

async function startMic() {
  if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
    throw new Error("浏览器不支持麦克风，请用 Chrome/Edge 并打开 localhost 页面");
  }
  const stream = await navigator.mediaDevices.getUserMedia({
    audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true, channelCount: 1 }
  });
  const ctx = new (window.AudioContext || window.webkitAudioContext)();
  const src = ctx.createMediaStreamSource(stream);
  const proc = ctx.createScriptProcessor(2048, 1, 1);
  const rs = createResampler(ctx.sampleRate, 24000);
  state.stream = stream; state.audioCtx = ctx; state.proc = proc;
  state.micOn = true; state.sendBuf = new Int16Array(0);
  proc.onaudioprocess = ev => {
    if (!state.micOn || !state.ws || state.ws.readyState !== 1) return;
    const f24 = rs(ev.inputBuffer.getChannelData(0));
    const i16 = new Int16Array(f24.length);
    for (let i = 0; i < f24.length; i++) {
      const v = Math.max(-1, Math.min(1, f24[i]));
      i16[i] = v < 0 ? Math.round(v * 32768) : Math.round(v * 32767);
    }
    const merged = new Int16Array(state.sendBuf.length + i16.length);
    merged.set(state.sendBuf); merged.set(i16, state.sendBuf.length);
    let off = 0;
    while (merged.length - off >= 2400) {
      const chunk = merged.slice(off, off + 2400);
      state.ws.send(chunk.buffer);
      off += 2400;
    }
    state.sendBuf = merged.slice(off);
  };
  src.connect(proc);
  proc.connect(ctx.destination);
}

function stopMic() {
  state.micOn = false;
  try { if (state.proc) { state.proc.onaudioprocess = null; state.proc.disconnect(); } } catch {}
  try { if (state.stream) state.stream.getTracks().forEach(t => t.stop()); } catch {}
  try { if (state.audioCtx) state.audioCtx.close(); } catch {}
  state.proc = null; state.stream = null; state.audioCtx = null;
}

$("btnCall").onclick = async () => {
  try {
    if (state.micOn) {
      stopMic();
      wsSend({ type: "cancel" });
      stopAudio();
      $("btnCall").textContent = "开始对话";
      setStatus("已连接 · 麦克风关闭", "");
      setStageStatus("等待开始");
      return;
    }
    await connectWs();
    applyInstructions(true);
    await startMic();
    $("btnCall").textContent = "挂断";
    setStatus("对话中 · 请说话", "ok");
    setStageStatus("正在听你说...");
  } catch (err) {
    addMsg("system", "错误：" + (err.message || err), "错误");
    setStatus("错误", "err");
  }
};

$("btnStop").onclick = () => {
  wsSend({ type: "cancel" });
  stopAudio();
};

$("btnSend").onclick = async () => {
  const text = $("textIn").value.trim();
  if (!text) return;
  $("textIn").value = "";
  try {
    await connectWs();
    wsSend({ type: "text", text });
  } catch (err) {
    addMsg("system", "错误：" + (err.message || err), "错误");
  }
};
$("textIn").addEventListener("keydown", ev => { if (ev.key === "Enter") $("btnSend").click(); });

const instrEl = $("instructions");
if (instrEl) {
  const saved = localStorage.getItem("voice_chat_instructions_v2");
  instrEl.value = saved !== null ? saved : DEFAULT_INSTRUCTIONS;
  instrEl.addEventListener("input", () => localStorage.setItem("voice_chat_instructions_v2", instrEl.value));
}
$("btnApplyInstr").onclick = async () => {
  try {
    await connectWs();
    applyInstructions(false);
  } catch (err) {
    addMsg("system", "错误：" + (err.message || err), "错误");
  }
};

// ---- full-duplex voice animation (llama-voice.cpp Duplex Talk style) ----
const STATE_LABEL = {
  silence: "静音", speaking: "说话", end_of_turn: "话轮结束",
  backchannel: "附和", interrupt: "打断", noise_echo: "噪声/回声",
  assistant_speaking: "天小天说话中", thinking: "天小天思考中", echo_cooldown: "回声冷却"
};

function dxDrawWave(cvId, hist, colorA, colorB) {
  const cv = $(cvId);
  if (!cv) return;
  const dpr = Math.min(window.devicePixelRatio || 1, 3);
  const cssW = Math.max(160, cv.clientWidth || 520);
  const cssH = Math.max(32, cv.clientHeight || 42);
  const bw = Math.round(cssW * dpr);
  const bh = Math.round(cssH * dpr);
  if (cv.width !== bw || cv.height !== bh) {
    cv.width = bw;
    cv.height = bh;
  }
  const g = cv.getContext("2d");
  g.setTransform(dpr, 0, 0, dpr, 0, 0);
  g.clearRect(0, 0, cssW, cssH);
  const cols = hist.length, rows = 7, cw = cssW / cols, rh = cssH / rows;
  const rOn = Math.max(2.0, Math.min(3.2, cw * 0.16));
  const rOff = Math.max(1.0, rOn * 0.52);
  for (let c = 0; c < cols; c++) {
    const lvl = Math.min(1, hist[c] * 5.2);
    const half = Math.max(0, Math.round(lvl * 3.4));
    for (let r = 0; r < rows; r++) {
      const dist = Math.abs(r - 3);
      const on = dist <= half && lvl > 0.03;
      g.fillStyle = on ? (dist <= 1 ? colorA : colorB) : "rgba(255,255,255,0.10)";
      g.beginPath();
      g.arc(c * cw + cw * 0.5, r * rh + rh * 0.5, on ? rOn : rOff, 0, Math.PI * 2);
      g.fill();
    }
  }
}

function dxRedraw() {
  dxDrawWave("cvYou", state.youHist, "#34d399", "#a7f3d0");
  dxDrawWave("cvAi", state.aiHist, "#fb923c", "#fed7aa");
}

function dxPushHist(arr, val) {
  arr.shift();
  arr.push(val);
  dxRedraw();
}

dxRedraw();
if (window.ResizeObserver) {
  const ro = new ResizeObserver(() => dxRedraw());
  const cy = $("cvYou"), ca = $("cvAi");
  if (cy) ro.observe(cy);
  if (ca) ro.observe(ca);
}
window.addEventListener("resize", () => dxRedraw());

connectWs().catch(() => {});
