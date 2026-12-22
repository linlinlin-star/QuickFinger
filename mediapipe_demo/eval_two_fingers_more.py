# -*- coding: utf-8 -*-
"""评测 gesture_media/two_fingers_more（补充的双指并拢素材）。

口径与 eval_gesture_media.py 一致：
- 图片：GestureRecognizer IMAGE 模式单帧 + DynamicMouseController.detect_pose；
- 视频：GestureRecognizer LIVE_STREAM 逐帧（num_hands=1、conf 0.5/0.5、宽<=960），
  按时间顺序喂给 DynamicMouseController.update()，复现 2 帧去抖 / 保持阈值 / 宽限帧，
  统计手部检出、双指并拢命中率，以及双指滑动触发情况（上/下/左/右次数与时刻）。

输出：
  outputs/two_fingers_more_eval.json    汇总
  outputs/two_fingers_more_frames.csv   视频逐帧明细

用法：
  .\\.venv\\Scripts\\python.exe eval_two_fingers_more.py [--stride 1] [--tag ""]
"""
import argparse
import csv
import json
import os
import sys
import time

import cv2
import numpy as np
import mediapipe as mp

import eval_gesture_media as egm
import run_dynamic_control as dmc

ROOT = os.path.dirname(os.path.abspath(__file__))
MEDIA = os.path.normpath(os.path.join(ROOT, "..", "gesture_media", "two_fingers_more"))
OUTPUTS = os.path.join(ROOT, "outputs")

CSV_FIELDS = [
    "item", "frame", "t", "hand", "builtin",
    "raw_pose", "stable_pose", "r8", "r12", "r16", "r20",
    "d48", "sep", "sep_ratio", "ring_ratio",
]


def _img_files(d):
    exts = (".jpg", ".jpeg", ".png", ".webp")
    return sorted(f for f in os.listdir(d) if os.path.splitext(f)[1].lower() in exts)


def _vid_files(d):
    exts = (".mp4", ".mov", ".avi", ".mkv")
    return sorted(f for f in os.listdir(d) if os.path.splitext(f)[1].lower() in exts)


def eval_images(media_dir, max_width):
    out = {}
    rec = egm.make_image_recognizer()
    for name in _img_files(os.path.join(media_dir, "images")):
        path = os.path.join(media_dir, "images", name)
        bgr = cv2.imread(path, cv2.IMREAD_COLOR)
        if bgr is None:
            out[name] = {"error": "unreadable"}
            continue
        h0, w0 = bgr.shape[:2]
        bgr = egm._resize_max_width(bgr, max_width) if max_width > 0 else bgr
        rgb = np.ascontiguousarray(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB))
        res = rec.recognize(mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb))
        gesture, score = "None", 0.0
        if res.gestures and res.gestures[0]:
            gesture = res.gestures[0][0].category_name or "None"
            score = float(res.gestures[0][0].score)
        lms = None
        if res.hand_landmarks:
            lms = [(float(l.x), float(l.y), float(l.z)) for l in res.hand_landmarks[0]]
        ctrl = dmc.DynamicMouseController(dmc.DryRunBackend(1920, 1080), 1920, 1080)
        ctrl.set_frame_size(bgr.shape[1], bgr.shape[0])
        raw, m = ctrl.detect_pose(lms)
        m = m or {}
        out[name] = {
            "width": int(w0), "height": int(h0),
            "hand": bool(lms), "builtin": gesture, "score": round(score, 3),
            "raw_pose": raw, "pass_two_finger": raw == "two_finger",
            "metrics": {k: egm._fmt(m.get(k), 3) for k in
                        ("r8", "r12", "r16", "r20", "d48", "sep", "sep_ratio", "ring_ratio")},
        }
        print(f"[image] {name:<46} {w0}x{h0:<5} hand={int(bool(lms))} raw={raw:<10} "
              f"r8={m.get('r8', 0):.2f} ring={m.get('ring_ratio', 0):.2f} sep={m.get('sep_ratio', 0):.2f}",
              flush=True)
    return out


def eval_videos(media_dir, max_width, stride):
    out = {}
    rows = []
    state = egm._LiveState()
    live = egm.make_live_recognizer(state)
    ts_base = 0
    for name in _vid_files(os.path.join(media_dir, "videos")):
        path = os.path.join(media_dir, "videos", name)
        cap = cv2.VideoCapture(path)
        if not cap.isOpened():
            out[name] = {"error": "unreadable"}
            continue
        fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
        if fps <= 1 or fps > 240:
            fps = 30.0
        ctrl = dmc.DynamicMouseController(dmc.DryRunBackend(1920, 1080), 1920, 1080)
        action_seen = 0
        swipe_events = []
        frame_idx = 0
        n_used = 0
        last_local_ts = -1
        hand_n = raw_two_n = stable_two_n = 0
        t_start = time.perf_counter()
        item_rows = []
        while True:
            ok, frame = cap.read()
            if not ok:
                break
            if frame_idx % stride != 0:
                frame_idx += 1
                continue
            frame = egm._resize_max_width(frame, max_width)
            ctrl.set_frame_size(frame.shape[1], frame.shape[0])
            ts_local = int(round(frame_idx * 1000.0 / fps))
            if ts_local <= last_local_ts:
                ts_local = last_local_ts + 1
            last_local_ts = ts_local
            ts = ts_base + ts_local
            rgb = np.ascontiguousarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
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
                swipe_events.append({"t": round(ts_local / 1000.0, 2), "action": e.get("action")})
            m = ctrl.metrics or {}
            hand = bool(info and info.get("landmarks"))
            raw_pose = ctrl.raw_pose or "None"
            stable_pose = ctrl.stable_pose or "None"
            hand_n += int(hand)
            raw_two_n += int(raw_pose == "two_finger")
            stable_two_n += int(stable_pose == "two_finger")
            n_used += 1
            item_rows.append({
                "item": name, "frame": frame_idx, "t": round(ts_local / 1000.0, 2),
                "hand": int(hand), "builtin": (info.get("gesture", "None") if info else "None"),
                "raw_pose": raw_pose, "stable_pose": stable_pose,
                "r8": egm._fmt(m.get("r8")), "r12": egm._fmt(m.get("r12")),
                "r16": egm._fmt(m.get("r16")), "r20": egm._fmt(m.get("r20")),
                "d48": egm._fmt(m.get("d48")), "sep": egm._fmt(m.get("sep")),
                "sep_ratio": egm._fmt(m.get("sep_ratio")), "ring_ratio": egm._fmt(m.get("ring_ratio")),
            })
            frame_idx += 1
        cap.release()
        ts_base += last_local_ts + 1000
        elapsed = time.perf_counter() - t_start
        counts = {"up": 0, "down": 0, "left": 0, "right": 0}
        for e in swipe_events:
            d = e["action"].replace("swipe_", "")
            if d in counts:
                counts[d] += 1
        out[name] = {
            "frames": n_used, "fps": round(fps, 2), "duration_s": round(n_used / fps, 1),
            "hand_frames": hand_n, "hand_rate": round(hand_n / max(1, n_used), 3),
            "raw_two_frames": raw_two_n, "raw_two_rate": round(raw_two_n / max(1, n_used), 3),
            "stable_two_frames": stable_two_n, "stable_two_rate": round(stable_two_n / max(1, n_used), 3),
            "swipe_counts": counts, "swipe_events": swipe_events,
            "elapsed_s": round(elapsed, 1),
        }
        rows.extend(item_rows)
        print(f"[video] {name:<58} frames={n_used:<5} hand={100*hand_n/max(1,n_used):5.1f}% "
              f"raw_two={100*raw_two_n/max(1,n_used):5.1f}% stable_two={100*stable_two_n/max(1,n_used):5.1f}% "
              f"swipe={counts} ({elapsed:.0f}s)", flush=True)
    # 注：LIVE_STREAM recognizer 的 close() 在 Windows 上会阻塞约 40s，收尾交给 os._exit(0)
    return out, rows


def main():
    p = argparse.ArgumentParser(description="评测 two_fingers_more 补充素材")
    p.add_argument("--media", default=MEDIA)
    p.add_argument("--tag", default="")
    p.add_argument("--max-width", type=int, default=960)
    p.add_argument("--stride", type=int, default=1)
    p.add_argument("--no-images", action="store_true")
    p.add_argument("--no-videos", action="store_true")
    args = p.parse_args()

    tag = ("_" + args.tag) if args.tag else ""
    os.makedirs(OUTPUTS, exist_ok=True)
    data = {"media": args.media, "max_width": args.max_width, "stride": args.stride}
    if not args.no_images:
        data["images"] = eval_images(args.media, args.max_width)
        ok = sum(1 for v in data["images"].values() if v.get("pass_two_finger"))
        data["images_summary"] = {"total": len(data["images"]), "two_finger_pass": ok}
    if not args.no_videos:
        vids, rows = eval_videos(args.media, args.max_width, args.stride)
        data["videos"] = vids
        csv_path = os.path.join(OUTPUTS, f"two_fingers_more_frames{tag}.csv")
        with open(csv_path, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=CSV_FIELDS)
            w.writeheader()
            w.writerows(rows)
        print("CSV ->", csv_path, f"({len(rows)} rows)")
    json_path = os.path.join(OUTPUTS, f"two_fingers_more_eval{tag}.json")
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    print("JSON ->", json_path)
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(0)


if __name__ == "__main__":
    main()