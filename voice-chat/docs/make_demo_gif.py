#!/usr/bin/env python3
"""Render docs/demo.gif from real Q&A captured via /ws/chat.

Requires Pillow. Run from voice-chat/: python3 docs/make_demo_gif.py
"""
from __future__ import annotations

import json
import math
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent
QA_PATH = ROOT / "demo_qa.json"
OUT = ROOT / "demo.gif"

W, H = 1120, 720
FPS = 12
DURATION = 11.0
FONT_PATH = "/usr/share/fonts/truetype/droid/DroidSansFallbackFull.ttf"

BG1 = (11, 18, 34)
BG2 = (15, 27, 51)
CARD = (17, 28, 52)
LINE = (36, 49, 77)
FG = (229, 237, 248)
MUTED = (142, 160, 189)
GREEN = (52, 211, 153)
GREEN_L = (167, 243, 208)
ORANGE = (251, 146, 60)
ORANGE_L = (254, 215, 170)
BLUE = (56, 189, 248)
DOT_OFF = (34, 48, 77)


def font(size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(FONT_PATH, size)


F22, F15, F13, F12, F11, F10 = font(21), font(15), font(13), font(12), font(11), font(10)


def wrap(text: str, fnt: ImageFont.FreeTypeFont, max_w: float, draw: ImageDraw.ImageDraw) -> list[str]:
    lines: list[str] = []
    for para in (text or "").splitlines() or [""]:
        cur = ""
        for ch in para:
            if draw.textlength(cur + ch, font=fnt) <= max_w:
                cur += ch
            else:
                if cur:
                    lines.append(cur)
                cur = ch
        lines.append(cur)
    return lines


def rrect(draw: ImageDraw.ImageDraw, box, r, fill, outline=None, width=1):
    draw.rounded_rectangle(box, radius=r, fill=fill, outline=outline, width=width)


def draw_dot_wave(draw: ImageDraw.ImageDraw, x: int, y: int, w: int, h: int, hist, cA, cB):
    cols, rows = len(hist), 7
    cw, rh = w / cols, h / rows
    for c in range(cols):
        lvl = min(1.0, hist[c] * 5.2)
        half = max(0, round(lvl * 3.4))
        for rr in range(rows):
            dist = abs(rr - 3)
            on = dist <= half and lvl > 0.03
            col = (cA if dist <= 1 else cB) if on else DOT_OFF
            cx = x + c * cw + cw * 0.5
            cy = y + rr * rh + rh * 0.5
            rad = 1.75 if on else 0.95
            draw.ellipse((cx - rad, cy - rad, cx + rad, cy + rad), fill=col)


def make_bg() -> Image.Image:
    img = Image.new("RGB", (W, H), BG1)
    px = img.load()
    for y in range(H):
        t = y / H
        r = int(BG1[0] + (BG2[0] - BG1[0]) * t)
        g = int(BG1[1] + (BG2[1] - BG1[1]) * t)
        b = int(BG1[2] + (BG2[2] - BG1[2]) * t)
        for x in range(W):
            px[x, y] = (r, g, b)
    return img


def main():
    qa = json.loads(QA_PATH.read_text())
    q1, q2, q3 = qa[0], qa[1], qa[2]

    # Timeline
    timeline = [
        {"start": 0.4, "user_speak": (0.4, 1.9), "think": (1.9, 2.2), "reveal": (2.2, 3.6), "metrics_at": 3.6, "qa": q1},
        {"start": 4.2, "user_speak": (4.2, 5.6), "think": (5.6, 5.9), "reveal": (5.9, 7.2), "metrics_at": 7.2, "qa": q2,
         "tool_pending": 4.9, "tool_ok": 5.4},
        {"start": 7.8, "user_speak": (7.8, 9.0), "think": (9.0, 9.2), "reveal": (9.2, 10.3), "metrics_at": 10.3, "qa": q3},
    ]

    # Layout
    left_x, left_w = 16, 720
    right_x, right_w = 748, 356
    stage_y, stage_h = 54, 214
    chat_y, chat_h = 280, 424
    instr_y, instr_h = 54, 178
    tool_y, tool_h = 244, 460

    you_hist = [0.0] * 44
    ai_hist = [0.0] * 44
    frames: list[Image.Image] = []

    base = make_bg()
    n_frames = int(DURATION * FPS)

    for fi in range(n_frames):
        t = fi / FPS
        img = base.copy()
        d = ImageDraw.Draw(img)

        # Header
        d.text((left_x + 4, 14), "EdgeIn Voice Chat", font=F22, fill=FG)
        d.text((left_x + 240, 22), "天小天 · 消防语音助手 · OpenAI Realtime API", font=F12, fill=MUTED)

        # Determine active state
        state_label = "准备就绪"
        decision = "--"
        tick_ms = 26.0
        tok_s, tokens, ttfa, total = 0.0, 0, 0.0, 0.0
        user_active = False
        ai_active = False
        thinking = False
        for item in timeline:
            qa_i = item["qa"]
            if t >= item["start"]:
                state_label = "静音"
                decision = "listen"
            if item["user_speak"][0] <= t <= item["user_speak"][1]:
                user_active = True
                state_label = "正在听你说..."
                decision = "listen"
            if item["think"][0] <= t < item["think"][1]:
                thinking = True
                state_label = "天小天思考中..."
                decision = "answer"
            if item["reveal"][0] <= t <= item["reveal"][1]:
                ai_active = True
                state_label = "天小天说话中"
                decision = "answer"
            if t >= item["metrics_at"]:
                m = qa_i["metrics"]
                tok_s, tokens = m["tok_s"], m["tokens"]
                ttfa, total = m["ttfa_ms"], m["total_ms"]

        # Animated histories
        if user_active:
            base_lvl = 0.09 + 0.07 * abs(math.sin(t * 7.5)) + 0.03 * abs(math.sin(t * 13.0))
            you_hist.append(min(1.0, base_lvl))
        else:
            you_hist.append(0.02 + 0.015 * abs(math.sin(t * 2.0)))
        you_hist.pop(0)
        if ai_active:
            base_ai = 0.10 + 0.08 * abs(math.sin(t * 8.0)) + 0.035 * abs(math.sin(t * 15.0))
            ai_hist.append(min(1.0, base_ai))
        else:
            ai_hist.append(0.015)
        ai_hist.pop(0)

        # Left column: voice stage
        rrect(d, (left_x, stage_y, left_x + left_w, stage_y + stage_h), 14, CARD, LINE)
        # Track YOU
        ty = stage_y + 10
        rrect(d, (left_x + 10, ty, left_x + left_w - 10, ty + 46), 11, (24, 36, 62), (42, 56, 84))
        orb_r = 19 if user_active else 17
        ox, oy = left_x + 14 + 18, ty + 23
        d.ellipse((ox - orb_r, oy - orb_r, ox + orb_r, oy + orb_r), fill=(5, 150, 105) if user_active else (6, 120, 90))
        d.text((ox - 7, oy - 8), "你", font=F12, fill=(255, 255, 255))
        draw_dot_wave(d, left_x + 78, ty + 7, left_w - 96, 32, you_hist, GREEN, GREEN_L)
        # Track AI
        ty2 = ty + 52
        rrect(d, (left_x + 10, ty2, left_x + left_w - 10, ty2 + 46), 11, (24, 36, 62), (42, 56, 84))
        orb_r2 = 19 if ai_active else 17
        ax, ay = left_x + 14 + 18, ty2 + 23
        d.ellipse((ax - orb_r2, ay - orb_r2, ax + orb_r2, ay + orb_r2), fill=(234, 88, 12) if ai_active else (170, 70, 20))
        d.text((ax - 14, ay - 8), "天小天", font=F10, fill=(255, 255, 255))
        draw_dot_wave(d, left_x + 78, ty2 + 7, left_w - 96, 32, ai_hist, ORANGE, ORANGE_L)

        # Stage pills
        py = stage_y + 118
        pills = [
            (state_label, BLUE),
            (f"Tick: {tick_ms:.0f} ms", MUTED),
            (f"Decision: {decision}", MUTED),
            (f"Token: {tok_s:.1f} tok/s · {tokens} tokens" if tok_s > 0 else "Token: -- tok/s", ORANGE_L),
            (f"TTFA: {ttfa:.0f} ms · total {total:.0f} ms" if ttfa > 0 else "TTFA: -- ms", MUTED),
        ]
        px = left_x + 14
        for txt, col in pills:
            tw = d.textlength(txt, font=F10) + 16
            rrect(d, (px, py, px + tw, py + 20), 10, (27, 41, 66))
            d.text((px + 8, py + 4), txt, font=F10, fill=col)
            px += tw + 6

        # 6 probability bars
        if user_active:
            probs = [0.03, 0.86 + 0.08 * abs(math.sin(t * 6)), 0.05, 0.02, 0.01, 0.03]
        elif ai_active:
            probs = [0.90, 0.04, 0.03, 0.01, 0.01, 0.01]
        elif thinking:
            probs = [0.08, 0.72, 0.12, 0.02, 0.02, 0.04]
        else:
            probs = [0.95, 0.02, 0.01, 0.01, 0.0, 0.01]
        names = ["静音 Silence", "说话 Speaking", "话轮结束 End of Turn", "附和 Backchannel", "打断 Interrupt", "噪声/回声 Noise"]
        colors = [(56, 189, 248), (16, 185, 129), (56, 189, 248), (167, 139, 250), (249, 115, 22), (100, 116, 139)]
        bw = (left_w - 28 - 10) / 3
        for i in range(6):
            bx = left_x + 14 + (i % 3) * (bw + 5)
            by = stage_y + 146 + (i // 3) * 30
            rrect(d, (bx, by, bx + bw, by + 26), 7, (24, 36, 62), (38, 52, 80))
            d.text((bx + 6, by + 2), names[i], font=F10, fill=MUTED)
            d.text((bx + 6, by + 12), f"{round(probs[i] * 100)}%", font=F10, fill=FG)
            d.rectangle((bx + 6, by + 22, bx + bw - 6, by + 24), fill=(35, 48, 74))
            fw = (bw - 12) * max(0.0, min(1.0, probs[i]))
            if fw > 0.5:
                d.rectangle((bx + 6, by + 22, bx + 6 + fw, by + 24), fill=colors[i])

        # Left column: chat card
        rrect(d, (left_x, chat_y, left_x + left_w, chat_y + chat_h), 14, CARD, LINE)
        d.text((left_x + 14, chat_y + 9), "对话", font=F11, fill=MUTED)
        chat_img = Image.new("RGB", (left_w - 24, chat_h - 36), CARD)
        cd = ImageDraw.Draw(chat_img)
        # Build visible messages
        msgs = []
        for item in timeline:
            qa_i = item["qa"]
            if t >= item["start"]:
                msgs.append(("user", qa_i["question"], "你 · 12:0%d" % (len(msgs) // 2 + 1)))
            rev0, rev1 = item["reveal"]
            if t >= rev0:
                frac = 1.0 if t >= rev1 else (t - rev0) / max(1e-6, rev1 - rev0)
                full = qa_i["assistant"]
                cut = max(1, int(len(full) * frac))
                msgs.append(("assistant", full[:cut], "助手"))
        # layout bubbles bottom-up for scroll
        max_bw = int((left_w - 24) * 0.82)
        layouts = []
        for role, text, meta in msgs:
            lines = wrap(text, F13, max_bw - 20, cd)
            bh = 20 + len(lines) * 19 + 10
            layouts.append((role, lines, meta, bh))
        total_h = sum(b[3] + 8 for b in layouts)
        area_h = chat_h - 36
        offset = max(0, total_h - area_h)
        y = -offset + 4
        for role, lines, meta, bh in layouts:
            x = 8 if role == "assistant" else (chat_img.width - 8 - max_bw)
            wbox = max_bw
            bg = (16, 48, 58) if role == "assistant" else (14, 52, 42)
            bd = (30, 90, 110) if role == "assistant" else (22, 100, 78)
            rrect(cd, (x, y, x + wbox, y + bh), 10, bg, bd)
            cd.text((x + 10, y + 5), meta, font=F10, fill=MUTED)
            for li, line in enumerate(lines):
                cd.text((x + 10, y + 19 + li * 19), line, font=F13, fill=FG)
            y += bh + 8
        img.paste(chat_img, (left_x + 12, chat_y + 30))

        # Right: Instructions card
        rrect(d, (right_x, instr_y, right_x + right_w, instr_y + instr_h), 14, CARD, LINE)
        d.text((right_x + 14, instr_y + 9), "Instructions", font=F11, fill=MUTED)
        instr_preview = (
            "你是“天小天”，一名专业、沉着、亲切的消防语音助手。\n"
            "职责：消防安全知识、隐患排查、器材使用、逃生自救、应急预案。\n"
            "要求：清晰沉稳，先给结论和关键动作，通常两三句话。\n"
            "底线：遇到火灾或人员被困，第一句必须提醒拨打 119 并优先撤离。"
        )
        iy = instr_y + 30
        for line in wrap(instr_preview, F11, right_w - 28, d)[:8]:
            d.text((right_x + 14, iy), line, font=F11, fill=FG)
            iy += 17

        # Right: Tool log card
        rrect(d, (right_x, tool_y, right_x + right_w, tool_y + tool_h), 14, CARD, LINE)
        d.text((right_x + 14, tool_y + 9), "Function Calling 日志", font=F11, fill=MUTED)
        tl_y = tool_y + 32
        for item in timeline:
            if "tool_pending" not in item or t < item["tool_pending"]:
                continue
            qa_i = item["qa"]
            call = qa_i["tool_calls"][0]
            ok = t >= item["tool_ok"]
            rrect(d, (right_x + 12, tl_y, right_x + right_w - 12, tl_y + (138 if ok else 62)), 10, (12, 22, 44), LINE)
            status = "(ok)" if ok else "(pending)"
            d.text((right_x + 22, tl_y + 8), f"function_call → {call['name']} {status}", font=F12, fill=(251, 191, 36))
            args_txt = json.dumps(call["arguments"], ensure_ascii=False)
            d.text((right_x + 22, tl_y + 28), "args: " + args_txt, font=F11, fill=(196, 181, 253))
            if ok:
                res = call["result"]
                if call["name"] == "get_weather":
                    lines = [
                        f"city: {res.get('city')} · {res.get('weather_zh')}",
                        f"temp: {res.get('temperature_c')}°C · feels {res.get('apparent_c')}°C",
                        f"humidity: {res.get('humidity_pct')}% · wind {res.get('wind_kmh')} km/h",
                        f"today: {res.get('today_min_c')}~{res.get('today_max_c')}°C",
                    ]
                else:
                    lines = [json.dumps(res, ensure_ascii=False)[:60]]
                for li, line in enumerate(lines):
                    d.text((right_x + 22, tl_y + 48 + li * 19), line, font=F11, fill=(147, 197, 253))
            tl_y += (150 if ok else 72)

        frames.append(img)

    # Quantize and save
    pal_frames = [f.quantize(colors=32, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE) for f in frames]
    pal_frames[0].save(
        OUT,
        save_all=True,
        append_images=pal_frames[1:],
        duration=int(1000 / FPS),
        loop=0,
        optimize=True,
        disposal=2,
    )
    print(f"wrote {OUT} ({OUT.stat().st_size / 1024:.0f} KiB, {len(frames)} frames)")


if __name__ == "__main__":
    main()
