# -*- coding: utf-8 -*-
"""生成手势识别的流式测试输入视频（960×720, 30fps, 约 9.4 秒，H.264）。

把 4 张手势示例图做成带缓慢推近和交叉溶解的连续视频，
用来测试 run_stream.py 的 LIVE_STREAM 流式识别模式。
"""

from __future__ import annotations

import os
import subprocess

import cv2
import numpy as np
import imageio_ffmpeg

ROOT = os.path.dirname(os.path.abspath(__file__))
ASSETS = os.path.join(ROOT, "assets")
OUTPUTS = os.path.join(ROOT, "outputs")
os.makedirs(OUTPUTS, exist_ok=True)

W, H, FPS = 960, 720, 30
SCENE_FRAMES = 60       # 每个手势 2.0 秒
FADE_FRAMES = 14        # 手势之间 0.47 秒交叉溶解
IMAGES = ["thumb_up.jpg", "victory.jpg", "fist.jpg", "pointing_up.jpg"]


def load_fitted(name: str):
    bgr = cv2.imread(os.path.join(ASSETS, name), cv2.IMREAD_COLOR)
    h, w = bgr.shape[:2]
    base = 620.0 / max(w, h)          # 手势区域基础高度
    nw, nh = int(round(w * base)), int(round(h * base))
    return cv2.resize(bgr, (nw, nh), interpolation=cv2.INTER_CUBIC)


def scene_frame(img: np.ndarray, progress: float) -> np.ndarray:
    """暗色背景 + 缓慢推近的手势图。"""
    canvas = np.empty((H, W, 3), dtype=np.uint8)
    # 深蓝渐变底
    for y in range(H):
        t = y / H
        canvas[y, :, :] = (np.array([42, 28, 16]) * (1 - t) + np.array([20, 14, 10]) * t)

    img_h, img_w = img.shape[:2]
    zoom = 1.0 + 0.07 * progress
    dx = int(round((progress - 0.5) * 16))
    dy = int(round((0.5 - progress) * 8)) - 6
    M = cv2.getRotationMatrix2D((img_w / 2.0, img_h / 2.0), 0, zoom)
    M[0, 2] += dx
    M[1, 2] += dy
    zoomed = cv2.warpAffine(img, M, (img_w, img_h), flags=cv2.INTER_LINEAR,
                            borderMode=cv2.BORDER_CONSTANT, borderValue=(0, 0, 0))
    mask = cv2.warpAffine(np.full((img_h, img_w), 255, np.uint8), M, (img_w, img_h),
                          flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT, borderValue=0)

    x0 = (W - img_w) // 2
    y0 = (H - img_h) // 2
    roi = canvas[y0:y0 + img_h, x0:x0 + img_w]
    m = (mask.astype(np.float32) / 255.0)[..., None]
    canvas[y0:y0 + img_h, x0:x0 + img_w] = (roi * (1 - m) + zoomed * m).astype(np.uint8)
    return canvas


def main():
    imgs = [load_fitted(n) for n in IMAGES]
    n_scenes = len(imgs)
    total = n_scenes * SCENE_FRAMES + (n_scenes - 1) * FADE_FRAMES
    raw_path = os.path.join(OUTPUTS, "_stream_input_raw.mp4")
    out_path = os.path.join(ASSETS, "gesture_stream_input.mp4")

    writer = cv2.VideoWriter(raw_path, cv2.VideoWriter_fourcc(*"mp4v"), FPS, (W, H))
    if not writer.isOpened():
        raise RuntimeError("VideoWriter 打开失败")

    for i in range(n_scenes):
        for k in range(SCENE_FRAMES):
            writer.write(scene_frame(imgs[i], k / (SCENE_FRAMES - 1)))
        if i < n_scenes - 1:
            a = imgs[i]
            b = imgs[i + 1]
            for k in range(FADE_FRAMES):
                alpha = (k + 1) / (FADE_FRAMES + 1)
                fa = scene_frame(a, 1.0 + 0.04 * alpha)
                fb = scene_frame(b, 0.04 * (1 - alpha))
                writer.write(cv2.addWeighted(fa, 1 - alpha, fb, alpha, 0))
    writer.release()

    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    cmd = [ffmpeg, "-y", "-loglevel", "error", "-i", raw_path,
           "-c:v", "libx264", "-preset", "medium", "-crf", "20",
           "-pix_fmt", "yuv420p", "-movflags", "+faststart", "-an", out_path]
    subprocess.run(cmd, check=True)
    for p in (raw_path,):
        if os.path.exists(p):
            os.remove(p)
    print(f"input stream -> {out_path}  ({total} frames, {total / FPS:.2f}s)")


if __name__ == "__main__":
    main()