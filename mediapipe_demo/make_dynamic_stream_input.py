"""合成动态手势测试视频：捏合移动 + 双指并拢四向滑动。

素材为 assets/pinch.jpg 与 assets/two_fingers.jpg（AI 生成的示意手部照片），
通过平移/淡入淡出合成为 1280x720@30fps 视频，用于离线跑通
run_dynamic_control.py 的完整 LIVE_STREAM 流程与 HUD 演示。
"""
import math
import os

import cv2
import numpy as np

ROOT = os.path.dirname(os.path.abspath(__file__))
ASSETS = os.path.join(ROOT, "assets")
OUT = os.path.join(ASSETS, "dynamic_stream_input.mp4")
W, H, FPS = 1280, 720, 30


def load_rgba(name, target_h):
    img = cv2.imread(os.path.join(ASSETS, name))
    h, w = img.shape[:2]
    tw = int(round(w * target_h / h))
    img = cv2.resize(img, (tw, target_h), interpolation=cv2.INTER_AREA)

    # 背景：同一张图放大铺满 + 强模糊，保证墙面颜色一致
    bg = cv2.resize(img, (W, H), interpolation=cv2.INTER_LINEAR)
    bg = cv2.GaussianBlur(bg, (0, 0), 35)
    bg = cv2.convertScaleAbs(bg, alpha=0.82, beta=8)

    # 前景羽化 alpha 蒙版（避开边缘硬切）
    a = np.full((target_h, tw), 255, np.uint8)
    border = 34
    ramp = np.linspace(0, 255, border, dtype=np.uint8)
    a[:border, :] = np.minimum(a[:border, :], ramp[:, None])
    a[-border:, :] = np.minimum(a[-border:, :], ramp[::-1][:, None])
    a[:, :border] = np.minimum(a[:, :border], ramp[None, :])
    a[:, -border:] = np.minimum(a[:, -border:], ramp[::-1][None, :])
    return img, a, bg


def paste(canvas, img, alpha, cx, cy):
    h, w = img.shape[:2]
    x0 = int(round(cx - w / 2))
    y0 = int(round(cy - h / 2))
    x1, y1 = x0 + w, y0 + h
    sx0, sy0 = max(0, -x0), max(0, -y0)
    sx1, sy1 = w - max(0, x1 - W), h - max(0, y1 - H)
    dx0, dy0 = max(0, x0), max(0, y0)
    dx1, dy1 = min(W, x1), min(H, y1)
    if dx1 <= dx0 or dy1 <= dy0:
        return canvas
    roi = canvas[dy0:dy1, dx0:dx1]
    fg = img[sy0:sy1, sx0:sx1].astype(np.float32)
    a = (alpha[sy0:sy1, sx0:sx1].astype(np.float32) / 255.0)[..., None]
    canvas[dy0:dy1, dx0:dx1] = (fg * a + roi.astype(np.float32) * (1 - a)).astype(np.uint8)
    return canvas


def ease(t):
    return 0.5 - 0.5 * math.cos(math.pi * max(0.0, min(1.0, t)))


def build():
    frames = []

    blank_bg = load_rgba("pinch.jpg", 420)[2].copy()

    def idle(n, bg=None):
        for _ in range(n):
            frames.append((bg if bg is not None else blank_bg).copy())

    # 1) 捏合移动：手从左向右平移 400px
    img_p, a_p, bg_p = load_rgba("pinch.jpg", 430)
    idle(24)
    rest = 8
    move_n = 80
    tail = 14
    x_start, x_end, y = 440, 840, 360
    for i in range(rest):
        c = paste(bg_p.copy(), img_p, a_p, x_start, y)
        frames.append(c)
    for i in range(move_n):
        t = ease(i / (move_n - 1))
        c = paste(bg_p.copy(), img_p, a_p, x_start + (x_end - x_start) * t, y)
        frames.append(c)
    for i in range(tail):
        frames.append(paste(bg_p.copy(), img_p, a_p, x_end, y))
    idle(22, bg_p)

    # 2) 双指并拢四向滑动
    img_t, a_t, bg_t = load_rgba("two_fingers.jpg", 430)

    def swipe(name):
        idle(2, bg_t)
        if name == "up":
            sx, sy, ex, ey = 640, 485, 640, 245
        elif name == "down":
            sx, sy, ex, ey = 640, 245, 640, 485
        elif name == "left":
            sx, sy, ex, ey = 800, 360, 540, 360
        else:
            sx, sy, ex, ey = 480, 360, 740, 360
        for _ in range(6):
            frames.append(paste(bg_t.copy(), img_t, a_t, sx, sy))
        n = 38
        for i in range(n):
            t = ease(i / (n - 1))
            o = paste(bg_t.copy(), img_t, a_t, sx + (ex - sx) * t, sy + (ey - sy) * t)
            frames.append(o)
        for _ in range(6):
            frames.append(paste(bg_t.copy(), img_t, a_t, ex, ey))
        idle(24, bg_t)

    for name in ["up", "down", "left", "right"]:
        swipe(name)

    idle(18, bg_t)

    print(f"frames={len(frames)} duration={len(frames)/FPS:.2f}s")
    return frames


def main():
    frames = build()
    vw = cv2.VideoWriter(OUT, cv2.VideoWriter_fourcc(*"mp4v"), FPS, (W, H))
    if not vw.isOpened():
        raise RuntimeError("VideoWriter 打开失败")
    for f in frames:
        vw.write(f)
    vw.release()
    print("OUTPUT ->", OUT)


if __name__ == "__main__":
    main()