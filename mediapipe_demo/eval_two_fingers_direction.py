# -*- coding: utf-8 -*-
"""用 two_fingers_more 的实拍双指图片合成「上/下/左/右」四向滑动测试，量化方向识别准确度。

做法与 make_dynamic_stream_input.py 相同（把双指图片在原背景上按缓动曲线平移）：
  1280x720@30fps，每段 61 帧：6 帧静止 -> 38 帧平移 -> 6 帧到位保持 -> 11 帧静止
  纵向移动 240px（0.333 画高），横向移动 260px（0.361 画高）
然后走与线上一致的 LIVE_STREAM + DynamicMouseController.update() 链路，
判定每段测试第一次触发 swipe 的方向是否 == 期望方向。

输出 outputs/two_fingers_direction_eval.json
用法： .\\.venv\\Scripts\\python.exe eval_two_fingers_direction.py [--height 430] [--tag ""]
"""
import argparse
import json
import math
import os
import sys
import time

import cv2
import numpy as np
import mediapipe as mp

import eval_gesture_media as egm
import run_dynamic_control as dmc

ROOT = os.path.dirname(os.path.abspath(__file__))
IMAGES = os.path.normpath(os.path.join(ROOT, "..", "gesture_media", "two_fingers_more", "images"))
OUTPUTS = os.path.join(ROOT, "outputs")
W, H, FPS = 1280, 720, 30
DIRS = ("up", "down", "left", "right")


def load_rgba(path, target_h):
    img = cv2.imread(path)
    h, w = img.shape[:2]
    tw = int(round(w * target_h / h))
    img = cv2.resize(img, (tw, target_h), interpolation=cv2.INTER_AREA)
    bg = cv2.resize(img, (W, H), interpolation=cv2.INTER_LINEAR)
    bg = cv2.GaussianBlur(bg, (0, 0), 35)
    bg = cv2.convertScaleAbs(bg, alpha=0.82, beta=8)
    a = np.full((target_h, tw), 255, np.uint8)
    border = min(34, max(4, min(target_h, tw) // 8))
    ramp = np.linspace(0, 255, border, dtype=np.uint8)
    a[:border, :] = np.minimum(a[:border, :], ramp[:, None])
    a[-border:, :] = np.minimum(a[-border:, :], ramp[::-1][:, None])
    a[:, :border] = np.minimum(a[:, :border], ramp[None, :])
    a[:, -border:] = np.minimum(a[:, -border:], ramp[::-1][None, :])
    return img, a, bg


def paste(canvas, img, alpha, cx, cy):
    h, w = img.shape[:2]
    x0 = int(round(cx - w / 2)); y0 = int(round(cy - h / 2))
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


def build_clip(img, a, bg, direction):
    if direction == "up":
        sx, sy, ex, ey = 640, 485, 640, 245
    elif direction == "down":
        sx, sy, ex, ey = 640, 245, 640, 485
    elif direction == "left":
        sx, sy, ex, ey = 800, 360, 540, 360
    else:
        sx, sy, ex, ey = 480, 360, 740, 360
    frames = []
    for _ in range(6):
        frames.append(paste(bg.copy(), img, a, sx, sy))
    n = 38
    for i in range(n):
        t = ease(i / (n - 1))
        frames.append(paste(bg.copy(), img, a, sx + (ex - sx) * t, sy + (ey - sy) * t))
    for _ in range(6):
        frames.append(paste(bg.copy(), img, a, ex, ey))
    for _ in range(11):
        frames.append(bg.copy())
    return frames


def run_clip(live, state, ctrl, frames, ts_start):
    ts = ts_start
    events = []
    states = []
    for f in frames:
        rgb = np.ascontiguousarray(cv2.cvtColor(f, cv2.COLOR_BGR2RGB))
        mp_img = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb)
        with state.cond:
            state.sent_at[ts] = time.perf_counter()
        live.recognize_async(mp_img, ts)
        deadline = time.perf_counter() + 2.0
        with state.cond:
            while ts not in state.results:
                rem = deadline - time.perf_counter()
                if rem <= 0:
                    break
                state.cond.wait(rem)
            info = state.results.pop(ts, None)
        before = len(ctrl.action_log)
        ctrl.update(info, ts)
        for e in ctrl.action_log[before:]:
            if e.get("action", "").startswith("swipe_"):
                events.append(e["action"].replace("swipe_", ""))
        states.append(ctrl.stable_pose or "None")
        ts += 1000 // FPS
    return events, states, ts


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--height", type=int, default=430)
    p.add_argument("--tag", default="")
    args = p.parse_args()
    tag = ("_" + args.tag) if args.tag else ""
    os.makedirs(OUTPUTS, exist_ok=True)

    names = egm.__dict__ and sorted(f for f in os.listdir(IMAGES) if f.lower().endswith((".jpg", ".jpeg", ".png")))
    state = egm._LiveState()
    live = egm.make_live_recognizer(state)
    ts = 0
    results = {}
    total = passed = 0
    for name in names:
        img, a, bg = load_rgba(os.path.join(IMAGES, name), args.height)
        per = {}
        for d in DIRS:
            frames = build_clip(img, a, bg, d)
            ctrl = dmc.DynamicMouseController(dmc.DryRunBackend(1920, 1080), 1920, 1080)
            ctrl.set_frame_size(W, H)
            events, states, ts = run_clip(live, state, ctrl, frames, ts)
            ts += 5000
            first = events[0] if events else None
            ok = (first == d)
            two_ratio = round(sum(1 for s in states if s == "two_finger") / len(states), 2)
            per[d] = {"first_swipe": first, "swipe_counts": {x: events.count(x) for x in DIRS},
                      "swipe_n": len(events), "two_stable_ratio": two_ratio, "pass": ok}
            total += 1
            passed += int(ok)
        results[name] = per
        marks = " ".join(f"{d}:{'OK' if per[d]['pass'] else 'X(' + str(per[d]['first_swipe']) + ')'}" for d in DIRS)
        print(f"[dir] {name:<46} {marks}", flush=True)

    by_dir = {d: {"total": 0, "pass": 0} for d in DIRS}
    for name, per in results.items():
        for d in DIRS:
            by_dir[d]["total"] += 1
            by_dir[d]["pass"] += int(per[d]["pass"])
    print(f"\nTOTAL {passed}/{total} ({100.0 * passed / max(1, total):.1f}%)  by_dir: " +
          "  ".join(f"{d} {by_dir[d]['pass']}/{by_dir[d]['total']}" for d in DIRS), flush=True)
    out = {"height": args.height, "trials": total, "pass": passed, "by_dir": by_dir, "results": results}
    path = os.path.join(OUTPUTS, f"two_fingers_direction_eval{tag}.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print("JSON ->", path)
    sys.stdout.flush(); sys.stderr.flush()
    os._exit(0)


if __name__ == "__main__":
    main()