# -*- coding: utf-8 -*-
"""手势素材评测（gesture_media → 现有识别链路）

对 D:\\Dwork\\quickefiger\\gesture_media 里的 9 张手势图片 + 9 段手势视频，逐帧跑完整链路：
  1) MediaPipe Gesture Recognizer
     - 图片：IMAGE 单帧推理（与 run_demo.py 一致）
     - 视频：LIVE_STREAM 逐帧推理（num_hands=1、检测/存在置信度 0.5、宽 ≤960，与
       run_dynamic_control.py / run_stream.py / test_field.py 一致）
  2) DynamicMouseController.detect_pose 几何规则（捏合 pinch / 双指并拢 two_finger）
     - 视频按时间顺序调用 controller.update()，连同 2 帧去抖、双指宽限帧一起复现状态机
  3) 合成预测：几何规则优先（pinch / two_finger），否则取内置分类结果（与 test_field 一致）

输出（outputs/）：
  gesture_media_frames[_tag].csv   逐帧明细
  gesture_media_eval[_tag].json    汇总指标

用法：
  .venv\\Scripts\\python.exe eval_gesture_media.py
  .venv\\Scripts\\python.exe eval_gesture_media.py --tag baseline
  .venv\\Scripts\\python.exe eval_gesture_media.py --tag candidate --set TWO_SEP=1.9
  .venv\\Scripts\\python.exe eval_gesture_media.py --only pinch,two_fingers --no-videos
"""

from __future__ import annotations

import argparse
import collections
import csv
import json
import os
import statistics
import sys
import threading
import time

import cv2
import numpy as np
import mediapipe as mp
from mediapipe.tasks import python as mp_tasks
from mediapipe.tasks.python import vision

import run_stream as rs
import run_dynamic_control as dmc

ROOT = os.path.dirname(os.path.abspath(__file__))
MEDIA = os.path.normpath(os.path.join(ROOT, "..", "gesture_media"))
OUTPUTS = os.path.join(ROOT, "outputs")
MODEL = os.path.join(ROOT, "assets", "gesture_recognizer.task")
os.makedirs(OUTPUTS, exist_ok=True)

# 素材 key -> (期望的链路输出, 类型)
#   builtin = 7 个 MediaPipe 内置手势类；geo = 2 个几何规则手势
ITEMS = [
    ("pinch", "pinch", "geo"),
    ("two_fingers", "two_finger", "geo"),
    ("thumb_up", "Thumb_Up", "builtin"),
    ("thumb_down", "Thumb_Down", "builtin"),
    ("closed_fist", "Closed_Fist", "builtin"),
    ("victory", "Victory", "builtin"),
    ("pointing_up", "Pointing_Up", "builtin"),
    ("open_palm", "Open_Palm", "builtin"),
    ("iloveyou", "ILoveYou", "builtin"),
]
ITEM_SET = {k for k, _, _ in ITEMS}

CSV_FIELDS = [
    "kind", "item", "expected", "frame", "t", "hand",
    "builtin", "score", "builtin2", "score2",
    "r8", "r12", "r16", "r20", "d48", "d48_iso", "sep", "sep_ratio",
    "ga_t_spread", "ga_t_rad", "ga_d4max", "ga_reach", "ga_t2m",
    "raw_pose", "stable_pose", "pred", "correct", "latency_ms",
]

TWO_STRONG = {"pinch", "two_finger", "five_pinch"}  # 几何手型
# 静态图期望覆写：images/pinch.jpg 那张样图实际是“五指指尖聚拢”，启用五指捏合后应判 five_pinch
IMAGE_EXPECTED_OVERRIDE = {"pinch": "five_pinch"}


def _fmt(v, nd=4):
    if v is None:
        return ""
    return round(float(v), nd)


def combine_pred(raw_pose: str, builtin: str) -> str:
    """与 test_field.StaticGestureActions.allowed 一致：几何手型优先，其次内置分类。"""
    if raw_pose in TWO_STRONG:
        return raw_pose
    return builtin or "None"


def make_image_recognizer():
    options = vision.GestureRecognizerOptions(
        base_options=mp_tasks.BaseOptions(model_asset_path=MODEL),
        running_mode=vision.RunningMode.IMAGE,
        num_hands=1,
        min_hand_detection_confidence=0.5,
        min_hand_presence_confidence=0.5,
    )
    return vision.GestureRecognizer.create_from_options(options)


class _LiveState:
    def __init__(self):
        self.cond = threading.Condition()
        self.results = {}
        self.sent_at = {}
        self.callbacks = 0
        self.latencies = []

    def callback(self, result, output_image, timestamp_ms: int):
        now = time.perf_counter()
        info = rs.parse_result(result, timestamp_ms, now)
        with self.cond:
            self.callbacks += 1
            sent = self.sent_at.pop(timestamp_ms, None)
            if sent is not None:
                self.latencies.append((now - sent) * 1000.0)
            self.results[timestamp_ms] = info
            self.cond.notify_all()


def make_live_recognizer(state: _LiveState):
    options = vision.GestureRecognizerOptions(
        base_options=mp_tasks.BaseOptions(model_asset_path=MODEL),
        running_mode=vision.RunningMode.LIVE_STREAM,
        num_hands=1,
        min_hand_detection_confidence=0.5,
        min_hand_presence_confidence=0.5,
        result_callback=state.callback,
    )
    return vision.GestureRecognizer.create_from_options(options)


def _resize_max_width(frame, max_width: int):
    h0, w0 = frame.shape[:2]
    if w0 <= max_width:
        return frame
    nh = int(round(h0 * max_width / w0))
    return cv2.resize(frame, (max_width, nh), interpolation=cv2.INTER_AREA)


def _row_from_info(info, controller, kind, item, expected, frame_idx, t):
    lms = info.get("landmarks") if info else None
    hand = bool(lms)
    builtin = info.get("gesture", "None") if info else "None"
    score = float(info.get("score", 0.0)) if info else 0.0
    top3 = info.get("top3") or [] if info else []
    alt = top3[1] if len(top3) > 1 else None
    m = controller.metrics or {}
    g = m.get("gather") or {}
    raw_pose = controller.raw_pose
    stable_pose = controller.stable_pose
    pred = combine_pred(raw_pose, builtin)
    return {
        "kind": kind, "item": item, "expected": expected,
        "frame": frame_idx, "t": _fmt(t, 3), "hand": int(hand),
        "builtin": builtin if hand else "None", "score": _fmt(score, 4),
        "builtin2": (alt["name"] if alt else ""), "score2": (alt["score"] if alt else ""),
        "r8": _fmt(m.get("r8")), "r12": _fmt(m.get("r12")), "r16": _fmt(m.get("r16")),
        "r20": _fmt(m.get("r20")), "d48": _fmt(m.get("d48")),
        "d48_iso": _fmt(m.get("d48_iso")), "sep": _fmt(m.get("sep")),
        "sep_ratio": _fmt(m.get("sep_ratio")),
        "ga_t_spread": _fmt(g.get("t_spread")), "ga_t_rad": _fmt(g.get("t_rad")),
        "ga_d4max": _fmt(g.get("d4max")), "ga_reach": _fmt(g.get("reach")), "ga_t2m": _fmt(g.get("t2m")),
        "raw_pose": raw_pose, "stable_pose": stable_pose,
        "pred": pred, "correct": int(pred == expected),
        "latency_ms": "",
    }


def eval_images(items, max_width: int, media_dir: str):
    rows = []
    recognizer = make_image_recognizer()
    try:
        for item, expected, _kind in items:
            path = os.path.join(media_dir, "images", item + ".jpg")
            if not os.path.exists(path):
                print(f"[skip] missing image: {path}")
                continue
            bgr = cv2.imread(path, cv2.IMREAD_COLOR)
            if bgr is None:
                print(f"[skip] unreadable image: {path}")
                continue
            bgr = _resize_max_width(bgr, max_width) if max_width > 0 else bgr
            rgb = np.ascontiguousarray(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB))
            mp_img = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb)
            t0 = time.perf_counter()
            result = recognizer.recognize(mp_img)
            ms = (time.perf_counter() - t0) * 1000.0

            gesture, score, top3 = "None", 0.0, []
            if result.gestures and result.gestures[0]:
                cats = result.gestures[0]
                gesture = cats[0].category_name or "None"
                score = float(cats[0].score)
                top3 = [{"name": c.category_name, "score": round(float(c.score), 3)} for c in cats[:3]]
            landmarks = None
            if result.hand_landmarks:
                landmarks = [(float(l.x), float(l.y), float(l.z)) for l in result.hand_landmarks[0]]
            info = {"gesture": gesture, "score": score, "top3": top3, "landmarks": landmarks}

            h, w = bgr.shape[:2]
            ctrl = dmc.DynamicMouseController(dmc.DryRunBackend(1920, 1080), 1920, 1080)
            ctrl.set_frame_size(w, h)
            raw_pose, _metrics = ctrl.detect_pose(landmarks)
            ctrl.raw_pose = raw_pose
            ctrl.metrics = _metrics
            row = _row_from_info(info, ctrl, "image", item, expected, 0, 0.0)
            if item in IMAGE_EXPECTED_OVERRIDE and expected == "pinch":
                row["expected"] = IMAGE_EXPECTED_OVERRIDE[item]
                row["correct"] = int(row["pred"] == row["expected"])
            row["latency_ms"] = _fmt(ms, 2)
            rows.append(row)
            print(f"[image] {item:<12} hand={int(bool(landmarks))} builtin={row['builtin']:<12} "
                  f"{row['score']:.2f} raw={raw_pose:<10} pred={row['pred']:<12} "
                  f"{'OK' if row['correct'] else 'MISS'}  ({ms:.0f}ms)")
    finally:
        try:
            recognizer.close()
        except Exception:
            pass
    return rows


def eval_videos(items, max_width: int, stride: int, live_recognizer, live_state, media_dir: str):
    rows = []
    # LIVE_STREAM 要求整个 recognizer 生命周期内时间戳严格递增，多段视频之间用 ts_base 错开
    ts_base = {"v": 0}
    for item, expected, _kind in items:
        path = os.path.join(media_dir, "videos", item + ".mp4")
        if not os.path.exists(path):
            print(f"[skip] missing video: {path}")
            continue
        cap = cv2.VideoCapture(path)
        if not cap.isOpened():
            print(f"[skip] unreadable video: {path}")
            continue
        fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
        if fps <= 1 or fps > 240:
            fps = 30.0
        ctrl = dmc.DynamicMouseController(dmc.DryRunBackend(1920, 1080), 1920, 1080)
        frame_idx = 0
        last_local_ts = -1
        n_used = 0
        item_rows = []
        t_start = time.perf_counter()
        while True:
            ok, frame = cap.read()
            if not ok:
                break
            if frame_idx % stride != 0:
                frame_idx += 1
                continue
            frame = _resize_max_width(frame, max_width)
            ctrl.set_frame_size(frame.shape[1], frame.shape[0])

            ts_local = int(round(frame_idx * 1000.0 / fps))
            if ts_local <= last_local_ts:
                ts_local = last_local_ts + 1
            last_local_ts = ts_local
            ts = ts_base["v"] + ts_local

            rgb = np.ascontiguousarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
            mp_img = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb)
            with live_state.cond:
                live_state.sent_at[ts] = time.perf_counter()
            live_recognizer.recognize_async(mp_img, ts)

            info = None
            deadline = time.perf_counter() + 2.0
            with live_state.cond:
                while ts not in live_state.results:
                    rem = deadline - time.perf_counter()
                    if rem <= 0:
                        break
                    live_state.cond.wait(rem)
                info = live_state.results.pop(ts, None)

            ctrl.update(info, ts)
            row = _row_from_info(info, ctrl, "video", item, expected, frame_idx,
                                 ts_local / 1000.0)
            item_rows.append(row)
            n_used += 1
            frame_idx += 1
        cap.release()
        ts_base["v"] = ts_base["v"] + last_local_ts + 1000
        elapsed = time.perf_counter() - t_start
        rows.extend(item_rows)
        hand_n = sum(r["hand"] for r in item_rows)
        corr = sum(r["correct"] for r in item_rows)
        corr_hand = sum(r["correct"] for r in item_rows if r["hand"])
        hand_txt = f"{corr_hand}/{hand_n} ({100.0 * corr_hand / hand_n:.1f}%)" if hand_n else "-"
        print(f"[video] {item:<12} frames={n_used:<4} hand={hand_n:<4} "
              f"pred={corr}/{n_used} ({100.0 * corr / max(1, n_used):.1f}%) "
              f"hand-acc={hand_txt}  ({elapsed:.1f}s)")
    return rows


def _dist(counter):
    total = sum(counter.values())
    if total == 0:
        return {}
    return {k: round(v / total, 3) for k, v in sorted(counter.items(), key=lambda kv: -kv[1])}


def summarize(rows):
    by_item = collections.OrderedDict()
    for r in rows:
        by_item.setdefault((r["kind"], r["item"]), []).append(r)

    items_sum = []
    for item, expected, kind in ITEMS:
        kinds = sorted({k for (k, it) in by_item.keys() if it == item})
        for k in kinds:
            rs_rows = by_item.get((k, item), [])
            if not rs_rows:
                continue
            # 期望值以行内为准（静态图可被 IMAGE_EXPECTED_OVERRIDE 覆写）
            expected = rs_rows[0].get("expected") or expected
            n = len(rs_rows)
            hand_rows = [r for r in rs_rows if r["hand"]]
            preds = collections.Counter(r["pred"] for r in rs_rows)
            raws = collections.Counter(r["raw_pose"] for r in rs_rows)
            stables = collections.Counter(r["stable_pose"] for r in rs_rows)
            builtins = collections.Counter(r["builtin"] for r in rs_rows)
            entry = {
                "item": item, "expected": expected, "type": kind,
                "kind": k,
                "frames": n,
                "hand_frames": len(hand_rows),
                "hand_rate": round(len(hand_rows) / n, 3),
                "pred_dist": _dist(preds),
                "raw_pose_dist": _dist(raws),
                "stable_pose_dist": _dist(stables),
                "builtin_dist": _dist(builtins),
                "pipeline_acc": round(sum(r["correct"] for r in rs_rows) / n, 3),
                "pipeline_acc_hand": (round(sum(r["correct"] for r in hand_rows) / len(hand_rows), 3)
                                       if hand_rows else None),
            }
            if kind == "builtin":
                entry["builtin_hit_hand"] = (round(sum(1 for r in hand_rows if r["builtin"] == expected) / len(hand_rows), 3)
                                              if hand_rows else None)
                if hand_rows:
                    entry["score_mean"] = round(statistics.mean(float(r["score"]) for r in hand_rows), 3)
            else:
                entry["geo_raw_hit_hand"] = (round(sum(1 for r in hand_rows if r["raw_pose"] == expected) / len(hand_rows), 3)
                                              if hand_rows else None)
                entry["geo_stable_hit_all"] = (round(sum(1 for r in rs_rows if r["stable_pose"] == expected) / n, 3)
                                                if k == "video" else None)
            # 最长连续命中
            best = cur = 0
            for r in rs_rows:
                if r["correct"]:
                    cur += 1
                    best = max(best, cur)
                else:
                    cur = 0
            entry["longest_correct_run"] = best
            items_sum.append(entry)

    summary = {"items": items_sum}
    for k in ("image", "video"):
        sub = [e for e in items_sum if e["kind"] == k]
        if sub:
            summary[k] = {
                "items": len(sub),
                "frames": sum(e["frames"] for e in sub),
                "pipeline_acc": round(sum(e["pipeline_acc"] * e["frames"] for e in sub)
                                       / max(1, sum(e["frames"] for e in sub)), 3),
                "macro_acc": round(statistics.mean(e["pipeline_acc"] for e in sub), 3),
                "items_all_correct": sum(1 for e in sub if e["pipeline_acc"] == 1.0),
            }
    return summary


def apply_overrides(overrides):
    applied = {}
    for kv in overrides or []:
        if "=" not in kv:
            raise SystemExit(f"--set 需要 KEY=VAL，收到: {kv}")
        key, val = kv.split("=", 1)
        key = key.strip()
        if not hasattr(dmc.DynamicMouseController, key):
            raise SystemExit(f"DynamicMouseController 没有常量: {key}")
        old = getattr(dmc.DynamicMouseController, key)
        new = type(old)(float(val)) if isinstance(old, (int, float)) else float(val)
        setattr(dmc.DynamicMouseController, key, new)
        applied[key] = [old, new]
    return applied


def main():
    p = argparse.ArgumentParser(description="手势素材评测（gesture_media）")
    p.add_argument("--media", default=MEDIA)
    p.add_argument("--tag", default="", help="输出文件后缀：outputs/gesture_media_eval_<tag>.json")
    p.add_argument("--max-width", type=int, default=960)
    p.add_argument("--stride", type=int, default=1, help="视频抽帧间隔（1=全部帧）")
    p.add_argument("--only", default="", help="只评测指定 key，逗号分隔")
    p.add_argument("--no-images", action="store_true")
    p.add_argument("--no-videos", action="store_true")
    p.add_argument("--set", action="append", default=[], metavar="KEY=VAL",
                   help="临时覆盖 DynamicMouseController 的阈值常量（不改源码）")
    args = p.parse_args()

    overrides = apply_overrides(args.set)

    items = ITEMS
    if args.only:
        keep = {s.strip() for s in args.only.split(",") if s.strip()}
        items = [it for it in ITEMS if it[0] in keep]
        bad = keep - ITEM_SET
        if bad:
            raise SystemExit(f"--only 含未知 key: {sorted(bad)}")

    rows = []
    if not args.no_images:
        rows.extend(eval_images(items, args.max_width, args.media))
    live_state = None
    if not args.no_videos:
        live_state = _LiveState()
        live_recognizer = make_live_recognizer(live_state)
        rows.extend(eval_videos(items, args.max_width, max(1, args.stride), live_recognizer, live_state, args.media))

    summary = summarize(rows)
    tag_suffix = ("_" + args.tag) if args.tag else ""
    csv_path = os.path.join(OUTPUTS, f"gesture_media_frames{tag_suffix}.csv")
    json_path = os.path.join(OUTPUTS, f"gesture_media_eval{tag_suffix}.json")

    with open(csv_path, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=CSV_FIELDS)
        w.writeheader()
        for r in rows:
            w.writerow(r)

    doc = {
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "media_dir": args.media,
        "max_width": args.max_width,
        "stride": args.stride,
        "thresholds": {
            key: getattr(dmc.DynamicMouseController, key)
            for key in ("PINCH_RATIO_ON", "PINCH_RATIO_OFF", "PINCH_REACH_ON", "PINCH_REACH_OFF",
                        "TWO_REACH", "TWO_REACH_KEEP", "TWO_SEP", "TWO_SEP_KEEP",
                        "TWO_RING_RATIO", "TWO_STRONG_REACH", "TWO_STRONG_SEP", "TWO_GRACE_FRAMES",
                        "FIVE_PINCH_ENABLED", "GATHER_SPREAD_ON", "GATHER_SPREAD_KEEP",
                        "GATHER_D4MAX_ON", "GATHER_D4MAX_KEEP", "GATHER_REACH_ON", "GATHER_REACH_KEEP",
                        "GATHER_T2M_ON", "GATHER_T2M_KEEP", "FIVE_GRACE_FRAMES")
        },
        "overrides": {k: {"from": v[0], "to": v[1]} for k, v in overrides.items()},
        "mediapipe": mp.__version__,
        "summary": summary,
        "csv": csv_path,
    }
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=2)

    print("\n===== 汇总 =====")
    for k in ("image", "video"):
        s = summary.get(k)
        if s:
            print(f"[{k}] frames={s['frames']} items={s['items']} "
                  f"pipeline_acc={s['pipeline_acc'] * 100:.1f}% "
                  f"macro_acc={s['macro_acc'] * 100:.1f}% "
                  f"perfect_items={s['items_all_correct']}/{s['items']}")
    print("JSON ->", json_path)
    print("CSV  ->", csv_path)
    sys.stdout.flush()
    sys.stderr.flush()
    # mediapipe 1.5.0 的 LIVE_STREAM recognizer.close() 在 Windows 上会阻塞约 42 秒，
    # 与 run_stream.py / run_dynamic_control.py 一致：结果写完直接退出进程。
    os._exit(0)


if __name__ == "__main__":
    main()