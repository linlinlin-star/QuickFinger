# -*- coding: utf-8 -*-
"""“双指朝下”专项评测（gesture_media/user_clip/down_poses 的 3 张用户截图）。

背景：用户反馈“双指朝下”的向下动作识别不好（3 张截图：手背朝镜头×2、掌心侧×1）。
实测根因是 MediaPipe 手掌检测对“手背朝镜头+指尖朝下”姿态频繁漏检：
把截图贴到 960×540 真实背景上（手部尺寸 140~520px），主通路（conf 0.5/0.5）检出率只有 22%，
漏检帧会打断双指状态并清空滑动原点 → “向下滑不动”。

本脚本两项检查：
  A. 静态：3 张原图（+ rot180 / flipH）经主通路应判 raw=two_finger；
  B. 合成“向下滑动”片段 × 3 尺寸（200/260/320px）：
       - base     : 只有主通路（IMAGE 识别器，conf 0.5/0.5，逐帧等价于 LIVE_STREAM 主检测）
       - fallback : 主通路漏检时走 FallbackHandDetector（低阈值 0.15/0.15 + 旋转帧，仅接受 two_finger）
     对比“检出帧数 / raw=two_finger 帧数 / swipe_down 触发次数”。

输出：outputs/down_poses_eval.json（可用 --tag 加后缀）
用法：.\\.venv\\Scripts\\python.exe eval_down_poses.py [--no-fallback] [--tag ""]
"""
import argparse
import json
import os
import sys
import collections

import cv2
import numpy as np
import mediapipe as mp
from mediapipe.tasks import python as mp_tasks
from mediapipe.tasks.python import vision

import run_dynamic_control as dmc

ROOT = os.path.dirname(os.path.abspath(__file__))
MEDIA = os.path.normpath(os.path.join(ROOT, "..", "gesture_media", "user_clip", "down_poses"))
USER_VIDEO = os.path.normpath(os.path.join(ROOT, "..", "gesture_media", "user_clip", "videos",
                                           "user_two_fingers_20261222.mp4"))
OUTPUTS = os.path.join(ROOT, "outputs")
MODEL = os.path.join(ROOT, "assets", "gesture_recognizer.task")

FRAME_W, FRAME_H = 960, 540
N_FRAMES = 60
Y0, Y1, CX = 100.0, 330.0, 480.0
SIDES = (200, 260, 320)
TS_STEP_MS = 33


def make_image_recognizer(det=0.5, pres=0.5):
    opts = vision.GestureRecognizerOptions(
        base_options=mp_tasks.BaseOptions(model_asset_path=MODEL),
        running_mode=vision.RunningMode.IMAGE,
        num_hands=1,
        min_hand_detection_confidence=det,
        min_hand_presence_confidence=pres,
    )
    return vision.GestureRecognizer.create_from_options(opts)


def parse_image(rec, bgr):
    """IMAGE 模式识别一帧，返回 (landmarks 或 None, builtin gesture, score)。"""
    rgb = np.ascontiguousarray(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB))
    res = rec.recognize(mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb))
    if not res.hand_landmarks:
        return None, "None", 0.0
    lms = [(float(p.x), float(p.y), float(p.z)) for p in res.hand_landmarks[0]]
    g = res.gestures[0][0].category_name if (res.gestures and res.gestures[0]) else "None"
    sc = float(res.gestures[0][0].score) if (res.gestures and res.gestures[0]) else 0.0
    return lms, (g or "None"), sc


def load_bg():
    """背景帧：用户自拍视频第 35 帧（该时段手不在画面里），缩到 960×540。"""
    cap = cv2.VideoCapture(USER_VIDEO)
    bg = None
    for i in range(40):
        ok, fr = cap.read()
        if not ok:
            break
        if i == 35:
            bg = fr
    cap.release()
    if bg is None:
        raise RuntimeError("无法读取背景帧：" + USER_VIDEO)
    return cv2.resize(bg, (FRAME_W, FRAME_H), interpolation=cv2.INTER_AREA)


def make_clip(img, side, bg):
    """把图案贴到背景上并做“向下滑动”动画：0–7 帧停在 y0，8–37 帧线性下移到 y1，38–59 帧停在 y1。"""
    h, w = img.shape[:2]
    k = side / float(max(h, w))
    iw, ih = max(1, int(round(w * k))), max(1, int(round(h * k)))
    interp = cv2.INTER_CUBIC if k > 1 else cv2.INTER_AREA
    im2 = cv2.resize(img, (iw, ih), interpolation=interp)
    frames = []
    for i in range(N_FRAMES):
        if i < 8:
            cy = Y0
        elif i < 38:
            cy = Y0 + (Y1 - Y0) * (i - 8) / 30.0
        else:
            cy = Y1
        canvas = bg.copy()
        x0, y0i = int(round(CX - iw / 2)), int(round(cy - ih / 2))
        x1, y1i = x0 + iw, y0i + ih
        sx0, sy0 = max(0, -x0), max(0, -y0i)
        dx0, dy0 = max(0, x0), max(0, y0i)
        dx1, dy1 = min(FRAME_W, x1), min(FRAME_H, y1i)
        canvas[dy0:dy1, dx0:dx1] = im2[sy0:sy0 + (dy1 - dy0), sx0:sx0 + (dx1 - dx0)]
        frames.append(canvas)
    return frames


def replay(frames, infos):
    be = dmc.DryRunBackend(1920, 1080)
    ctl = dmc.DynamicMouseController(be, 1920, 1080)
    ctl.set_frame_size(FRAME_W, FRAME_H)
    ctl.STATIC_GESTURES_ENABLED = False
    rawc = collections.Counter()
    det = 0
    for i, (fr, info) in enumerate(zip(frames, infos)):
        if info is not None:
            det += 1
        ctl.update(info, i * TS_STEP_MS)
        rawc[ctl.raw_pose] += 1
    return {
        "detected_frames": det,
        "raw_two_frames": int(rawc.get("two_finger", 0)),
        "raw_pinch_frames": int(rawc.get("pinch", 0)),
        "swipe_counts": dict(ctl.swipe_counts),
    }


def main():
    p = argparse.ArgumentParser(description="双指朝下专项评测")
    p.add_argument("--tag", default="")
    p.add_argument("--no-fallback", action="store_true", help="只跑主通路（不实例化回退检测器）")
    args = p.parse_args()

    tag = ("_" + args.tag) if args.tag else ""
    # 只取 3 张姿态截图（目录里后来还放了 eval_compare.png 对比图，不能它算进素材）
    images = sorted(f for f in os.listdir(MEDIA)
                    if f.startswith("down_") and f.lower().endswith((".png", ".jpg", ".jpeg")))
    if not images:
        raise RuntimeError("没有找到截图：" + MEDIA)

    std = make_image_recognizer(0.5, 0.5)
    judge = dmc.DynamicMouseController(dmc.DryRunBackend(4, 4), 4, 4)

    out = {"media": MEDIA, "user_video": USER_VIDEO, "sides": list(SIDES),
           "n_frames": N_FRAMES, "static": {}, "clips": {}}

    # ---- A. 静态检查 ----
    print("== A. 静态（原图 / rot180 / flipH） ==", flush=True)
    for name in images:
        bgr = cv2.imread(os.path.join(MEDIA, name))
        if bgr is None:
            out["static"][name] = {"error": "unreadable"}
            continue
        h0, w0 = bgr.shape[:2]
        if w0 > 960:
            bgr = cv2.resize(bgr, (960, int(round(h0 * 960 / w0))), interpolation=cv2.INTER_AREA)
        item = {"width": int(w0), "height": int(h0), "variants": {}}
        for vname, img in (("orig", bgr), ("rot180", cv2.rotate(bgr, cv2.ROTATE_180)), ("flipH", cv2.flip(bgr, 1))):
            lms, g, sc = parse_image(std, img)
            raw, m = judge.detect_pose(lms)
            m = m or {}
            item["variants"][vname] = {
                "hand": bool(lms), "builtin": g, "score": round(sc, 3), "raw_pose": raw,
                "metrics": {k: round(float(m.get(k, 0.0)), 3) for k in
                            ("r8", "r12", "r16", "r20", "d48", "sep_ratio", "ring_ratio")},
            }
        item["pass_two_finger"] = all(v["raw_pose"] == "two_finger" for v in item["variants"].values())
        out["static"][name] = item
        vs = "  ".join(f"{k}={v['raw_pose']}" for k, v in item["variants"].items())
        print(f"  {name:<32} {w0}x{h0:<4} {vs}  -> {'PASS' if item['pass_two_finger'] else 'FAIL'}", flush=True)

    # ---- B. 合成向下滑动片段 ----
    print("== B. 合成“向下滑动”片段（960x540 真实背景，60 帧/段） ==", flush=True)
    bg = load_bg()
    fb = None if args.no_fallback else dmc.FallbackHandDetector(MODEL)
    modes = ["base"] + ([] if fb is None else ["fallback"])
    totals = {m: {"detected_frames": 0, "raw_two_frames": 0, "swipe_down": 0, "swipe_other": 0, "frames": 0}
              for m in modes}
    for name in images:
        img = cv2.imread(os.path.join(MEDIA, name))
        if img is None:
            continue
        key = os.path.splitext(name)[0]
        out["clips"][key] = {}
        for side in SIDES:
            frames = make_clip(img, side, bg)
            main_infos = []
            for fr in frames:
                lms, g, sc = parse_image(std, fr)
                main_infos.append(None if lms is None else
                                  {"landmarks": lms, "gesture": g, "score": sc})
            fb_infos = list(main_infos)
            if fb is not None:
                for i, (fr, mi) in enumerate(zip(frames, main_infos)):
                    if mi is None:
                        hit = fb.detect(fr, i * TS_STEP_MS)
                        if hit is not None:
                            fb_infos[i] = hit
            res = {}
            info_by_mode = {"base": main_infos, "fallback": fb_infos}
            for m in modes:
                r = replay(frames, info_by_mode[m])
                r["swipe_down"] = int(r["swipe_counts"].get("down", 0))
                res[m] = r
                t = totals[m]
                t["frames"] += N_FRAMES
                t["detected_frames"] += r["detected_frames"]
                t["raw_two_frames"] += r["raw_two_frames"]
                t["swipe_down"] += r["swipe_down"]
                t["swipe_other"] += sum(v for k, v in r["swipe_counts"].items() if k != "down")
            out["clips"][key][str(side)] = res
            cells = " | ".join(
                f"{m}: det={res[m]['detected_frames']:2d}/{N_FRAMES} two={res[m]['raw_two_frames']:2d} "
                f"down={res[m]['swipe_down']} swipe={res[m]['swipe_counts']}" for m in modes)
            print(f"  {key:<26} side={side:<3} {cells}", flush=True)

    out["totals"] = totals
    if fb is not None:
        out["fallback_summary"] = fb.summary()
    out["summary"] = {}
    for m in modes:
        t = totals[m]
        out["summary"][m] = {
            "detect_rate": round(t["detected_frames"] / max(1, t["frames"]), 3),
            "raw_two_rate": round(t["raw_two_frames"] / max(1, t["frames"]), 3),
            "swipe_down_total": t["swipe_down"],
        }
    if "fallback" in out["summary"]:
        out["improvement"] = {
            "detect_rate": f"{out['summary']['base']['detect_rate']:.1%} -> {out['summary']['fallback']['detect_rate']:.1%}",
            "swipe_down_total": f"{out['summary']['base']['swipe_down_total']} -> {out['summary']['fallback']['swipe_down_total']}",
        }

    os.makedirs(OUTPUTS, exist_ok=True)
    path = os.path.join(OUTPUTS, f"down_poses_eval{tag}.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print("== 汇总 ==", flush=True)
    for m in modes:
        print(f"  {m:<9}: detect={out['summary'][m]['detect_rate']:.1%} "
              f"raw_two={out['summary'][m]['raw_two_rate']:.1%} "
              f"swipe_down_total={out['summary'][m]['swipe_down_total']}", flush=True)
    if "improvement" in out:
        print("  提升   :", out["improvement"], flush=True)
    print("JSON ->", path, flush=True)
    sys.stdout.flush()
    os._exit(0)


if __name__ == "__main__":
    main()