# -*- coding: utf-8 -*-
"""MediaPipe 手势识别演示（Gesture Recognizer）

只保留手势识别功能：使用官方 pip 包 mediapipe 的 Gesture Recognizer 任务，
识别图片中的手势类别（Thumb_Up / Victory / Closed_Fist / Pointing_Up 等），
同时输出手部 21 个关键点，生成 2×2 汇总展示图。

用法：
    .venv\\Scripts\\python.exe run_demo.py
"""

from __future__ import annotations

import json
import os
import time

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont
import mediapipe as mp
from mediapipe.tasks import python as mp_tasks
from mediapipe.tasks.python import vision

ROOT = os.path.dirname(os.path.abspath(__file__))
ASSETS = os.path.join(ROOT, "assets")
OUTPUTS = os.path.join(ROOT, "outputs")
os.makedirs(OUTPUTS, exist_ok=True)

FONT_BOLD = r"C:\Windows\Fonts\msyhbd.ttc"
FONT_REG = r"C:\Windows\Fonts\msyh.ttc"

CYAN = (0, 229, 255)      # RGB
AMBER = (255, 196, 61)    # RGB
ROSE = (255, 77, 141)     # RGB
MINT = (52, 235, 170)     # RGB

GESTURE_CN = {
    "Thumb_Up": "点赞",
    "Thumb_Down": "倒赞",
    "Victory": "胜利 / 剪刀手",
    "Pointing_Up": "向上指",
    "Closed_Fist": "握拳",
    "Open_Palm": "张开手掌",
    "ILoveYou": "我爱你",
    "None": "未识别",
}

HAND_CONNECTIONS = [
    (0, 1), (1, 2), (2, 3), (3, 4),
    (0, 5), (5, 6), (6, 7), (7, 8),
    (5, 9), (9, 10), (10, 11), (11, 12),
    (9, 13), (13, 14), (14, 15), (15, 16),
    (13, 17), (0, 17), (17, 18), (18, 19), (19, 20),
]

# (图片文件, 期望手势, 强调色)
CASES = [
    ("thumb_up.jpg", "Thumb_Up", CYAN),
    ("victory.jpg", "Victory", AMBER),
    ("fist.jpg", "Closed_Fist", ROSE),
    ("pointing_up.jpg", "Pointing_Up", MINT),
]

CELL = 620
PAD = 24
GAP = 20
HEADER_H = 132
FOOTER_H = 52


def bgr_of(rgb):
    return (rgb[2], rgb[1], rgb[0])


def rounded_mask(size, radius):
    mask = Image.new("L", size, 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, size[0] - 1, size[1] - 1], radius=radius, fill=255)
    return mask


def draw_skeleton(img_bgr: np.ndarray, landmarks, accent_rgb, scale_x: float, scale_y: float):
    pts = [(int(round(lm.x * scale_x)), int(round(lm.y * scale_y))) for lm in landmarks]
    c = bgr_of(accent_rgb)

    glow = np.zeros_like(img_bgr)
    for a, b in HAND_CONNECTIONS:
        cv2.line(glow, pts[a], pts[b], c, 10, cv2.LINE_AA)
    glow = cv2.GaussianBlur(glow, (0, 0), 7)
    out = cv2.addWeighted(img_bgr, 1.0, glow, 0.55, 0)

    for a, b in HAND_CONNECTIONS:
        cv2.line(out, pts[a], pts[b], (10, 14, 20), 8, cv2.LINE_AA)
    for a, b in HAND_CONNECTIONS:
        cv2.line(out, pts[a], pts[b], c, 4, cv2.LINE_AA)

    tips = {0, 4, 8, 12, 16, 20}
    for j, p in enumerate(pts):
        r = 6 if j in tips else 4
        fill = (255, 255, 255) if j in tips else c
        cv2.circle(out, p, r + 3, (10, 14, 20), -1, cv2.LINE_AA)
        cv2.circle(out, p, r, fill, -1, cv2.LINE_AA)
    return out


def make_panel(bgr: np.ndarray, landmarks, gesture: str, score: float, ms: float, accent_rgb):
    h, w = bgr.shape[:2]

    # 背景：原图 cover 裁切 + 高斯模糊 + 压暗
    s_cover = max(CELL / w, CELL / h)
    cw, ch = int(round(w * s_cover)), int(round(h * s_cover))
    cover = cv2.resize(bgr, (cw, ch), interpolation=cv2.INTER_CUBIC)
    x0, y0 = (cw - CELL) // 2, (ch - CELL) // 2
    cover = cover[y0:y0 + CELL, x0:x0 + CELL]
    cover = cv2.GaussianBlur(cover, (0, 0), 28).astype(np.float32)
    bg_color = np.array([38, 26, 16], dtype=np.float32)  # BGR 深蓝底
    bg = np.clip(cover * 0.30 + bg_color * 0.70, 0, 255).astype(np.uint8)

    # 前景：按比例缩放到 CELL 内居中
    scale = CELL / max(w, h)
    nw, nh = int(round(w * scale)), int(round(h * scale))
    fitted = cv2.resize(bgr, (nw, nh), interpolation=cv2.INTER_CUBIC)
    if landmarks:
        fitted = draw_skeleton(fitted, landmarks, accent_rgb, nw, nh)

    panel = Image.fromarray(cv2.cvtColor(bg, cv2.COLOR_BGR2RGB)).convert("RGBA")
    fit_rgba = Image.fromarray(cv2.cvtColor(fitted, cv2.COLOR_BGR2RGB)).convert("RGBA")
    px, py = (CELL - nw) // 2, (CELL - nh) // 2
    panel.paste(fit_rgba, (px, py), rounded_mask((nw, nh), 22))

    # 底部渐变压暗，保证文字清晰
    grad = np.zeros((CELL, CELL, 4), dtype=np.uint8)
    start = CELL - 190
    for y in range(start, CELL):
        t = (y - start) / (CELL - start)
        grad[y, :, :] = (8, 12, 18, int(225 * (t ** 1.25)))
    panel = Image.alpha_composite(panel, Image.fromarray(grad, "RGBA"))

    d = ImageDraw.Draw(panel)
    f_cn = ImageFont.truetype(FONT_BOLD, 46)
    f_sub = ImageFont.truetype(FONT_BOLD, 22)
    f_ms = ImageFont.truetype(FONT_REG, 18)

    cn = GESTURE_CN.get(gesture, gesture)
    d.text((34, CELL - 122), cn, font=f_cn, fill=(255, 255, 255, 255))
    d.text((36, CELL - 62), f"{gesture}   ·   置信度 {score:.0%}", font=f_sub, fill=(*accent_rgb, 255))

    ms_text = f"推理 {ms:.1f} ms"
    tb = d.textbbox((0, 0), ms_text, font=f_ms)
    d.text((CELL - 36 - (tb[2] - tb[0]), CELL - 50), ms_text, font=f_ms, fill=(196, 212, 228, 235))

    # 强调色描边
    d.rounded_rectangle([1, 1, CELL - 2, CELL - 2], radius=22, outline=(*accent_rgb, 220), width=3)
    return panel.convert("RGB")


def main():
    print(f"mediapipe {mp.__version__}  |  numpy {np.__version__}  |  OpenCV {cv2.__version__}")

    options = vision.GestureRecognizerOptions(
        base_options=mp_tasks.BaseOptions(
            model_asset_path=os.path.join(ASSETS, "gesture_recognizer.task")
        ),
        running_mode=vision.RunningMode.IMAGE,
        num_hands=1,
        min_hand_detection_confidence=0.5,
        min_hand_presence_confidence=0.5,
    )

    panels = []
    results = []
    with vision.GestureRecognizer.create_from_options(options) as recognizer:
        for filename, expected, accent in CASES:
            path = os.path.join(ASSETS, filename)
            bgr = cv2.imread(path, cv2.IMREAD_COLOR)
            if bgr is None:
                raise FileNotFoundError(path)
            rgb = np.ascontiguousarray(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB))
            mp_img = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb)

            t0 = time.perf_counter()
            result = recognizer.recognize(mp_img)
            ms = (time.perf_counter() - t0) * 1000.0

            gesture, score = "None", 0.0
            if result.gestures and result.gestures[0]:
                top = result.gestures[0][0]
                gesture, score = top.category_name or "None", float(top.score)
            landmarks = result.hand_landmarks[0] if result.hand_landmarks else None
            top3 = []
            if result.gestures and result.gestures[0]:
                top3 = [{"name": c.category_name, "score": round(float(c.score), 4)}
                        for c in result.gestures[0][:3]]

            panel = make_panel(bgr, landmarks, gesture, score, ms, accent)
            panels.append(panel)

            info = {
                "image": filename,
                "expected": expected,
                "gesture": gesture,
                "gesture_cn": GESTURE_CN.get(gesture, gesture),
                "score": round(score, 4),
                "match": gesture == expected,
                "hands": len(result.hand_landmarks),
                "landmarks": len(landmarks) if landmarks else 0,
                "top3": top3,
                "ms": round(ms, 2),
            }
            results.append(info)
            print(json.dumps(info, ensure_ascii=False))

    # ---------- 拼 2×2 汇总图 ----------
    W = PAD * 2 + CELL * 2 + GAP
    H = HEADER_H + CELL * 2 + GAP + FOOTER_H + PAD
    poster = Image.new("RGB", (W, H), (10, 15, 24))
    d = ImageDraw.Draw(poster)

    # 顶部标题
    accent = CYAN
    d.rounded_rectangle([PAD, 34, PAD + 7, 96], radius=3, fill=accent)
    f_title = ImageFont.truetype(FONT_BOLD, 42)
    f_sub = ImageFont.truetype(FONT_REG, 19)
    f_tag = ImageFont.truetype(FONT_BOLD, 18)
    d.text((PAD + 24, 26), "MediaPipe 手势识别", font=f_title, fill=(255, 255, 255))
    hit = sum(1 for r in results if r["match"])
    d.text((PAD + 26, 86),
           f"Gesture Recognizer · 识别手势类别 + 手部 21 个关键点 · 示例图 {hit}/{len(results)} 命中 · CPU 单帧推理",
           font=f_sub, fill=(176, 198, 218))

    # 右上角小标签
    tag = f"mediapipe {mp.__version__}"
    tb = d.textbbox((0, 0), tag, font=f_tag)
    tw = tb[2] - tb[0]
    tx = W - PAD - tw - 28
    d.rounded_rectangle([tx - 14, 40, W - PAD, 82], radius=21,
                        fill=(18, 30, 44), outline=(*accent, 200), width=2)
    d.text((tx, 48), tag, font=f_tag, fill=(*accent, 255))

    # 2×2 面板
    for i, panel in enumerate(panels):
        col, row = i % 2, i // 2
        x = PAD + col * (CELL + GAP)
        y = HEADER_H + row * (CELL + GAP)
        poster.paste(panel, (x, y))

    # 底部说明
    f_foot = ImageFont.truetype(FONT_REG, 16)
    foot = "模型：gesture_recognizer.task  ·  检测到的手势：Thumb_Up / Victory / Closed_Fist / Pointing_Up  ·  仅保留手势识别功能"
    d.text((PAD, H - FOOTER_H + 8), foot, font=f_foot, fill=(132, 152, 172))

    out_path = os.path.join(OUTPUTS, "gesture_result.jpg")
    poster.save(out_path, quality=95)

    with open(os.path.join(OUTPUTS, "gesture_summary.json"), "w", encoding="utf-8") as f:
        json.dump({"mediapipe": mp.__version__, "model": "gesture_recognizer.task",
                   "results": results, "output": out_path}, f, ensure_ascii=False, indent=2)
    print("OUTPUT ->", out_path)


if __name__ == "__main__":
    main()