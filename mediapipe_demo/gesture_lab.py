# -*- coding: utf-8 -*-
"""MediaPipe 手势设计器 · 自己录制 / 测试自定义手势

自定义手势按“手型”匹配（21 个关键点的旋转 / 镜像 / 尺度不变特征）：
    - 不挑剔手腕倾斜角度、左右手、离镜头远近；
    - 每个手势可录多次（最多保留 3 个模板），实时取最小距离；
    - 可用动作：left_click / right_click / double_click / middle_click / move /
      zoom_in / zoom_out / scroll_up / scroll_down / none，
      以及快捷键 hotkey:ctrl+c、hotkey:alt+tab、hotkey:win+d、hotkey:volumeup 等。

用法：
    # 1) 摄像头录制：摆好手势按 SPACE 采集 15 帧，自动保存并退出
    .venv\\Scripts\\python.exe gesture_lab.py record --name "OK" --action left_click --source 0

    # 2) 离线从图片录模板（适合先用照片测试/演示）
    .venv\\Scripts\\python.exe gesture_lab.py record --from-image assets\\victory.jpg --name "胜利" --action double_click

    # 3) 实时测试已保存的自定义手势（不接管鼠标）
    .venv\\Scripts\\python.exe gesture_lab.py test --source 0

    # 4) 离线用视频测试命中情况
    .venv\\Scripts\\python.exe gesture_lab.py test --source assets\\gesture_stream_input.mp4 --no-show --fast

    # 5) 查看 / 删除
    .venv\\Scripts\\python.exe gesture_lab.py list
    .venv\\Scripts\\python.exe gesture_lab.py delete --name "OK"
"""

from __future__ import annotations

import argparse
import collections
import json
import os
import sys
import time
import traceback

import cv2
import numpy as np
from PIL import Image, ImageDraw
import mediapipe as mp
from mediapipe.tasks import python as mp_tasks
from mediapipe.tasks.python import vision

import run_stream as rs
import custom_gestures as cg

ROOT = os.path.dirname(os.path.abspath(__file__))
ACTIONS_HELP = (
    "left_click, right_click, double_click, middle_click, move, zoom_in, zoom_out, "
    "scroll_up, scroll_down, none, hotkey:ctrl+c / hotkey:alt+tab / hotkey:win+d / "
    "hotkey:volumeup 等"
)


def resolve_path(p: str) -> str:
    return p if os.path.isabs(p) else os.path.join(ROOT, p)


def config_path(arg) -> str:
    return cg.DEFAULT_PATH if not arg else resolve_path(arg)


def open_capture(src: str):
    is_camera = src.isdigit()
    if is_camera:
        cap = cv2.VideoCapture(int(src))
        if not cap.isOpened():
            cap = cv2.VideoCapture(int(src), cv2.CAP_DSHOW)
        src_fps = 30.0
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, 1280)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 720)
    else:
        cap = cv2.VideoCapture(src)
        src_fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
        if src_fps <= 1 or src_fps > 240:
            src_fps = 30.0
    if not cap.isOpened():
        raise RuntimeError(f"无法打开输入源：{src}")
    return cap, is_camera, src_fps


# ---------------------------------------------------------------------------
# 设计器 HUD
# ---------------------------------------------------------------------------

def draw_lab_hud(frame, title, target_line, hints, store, live_distances=None,
                 progress=None, msg="", msg_color=rs.MINT):
    h, w = frame.shape[:2]
    s = min(w / 960.0, h / 720.0)
    pil = Image.fromarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)).convert("RGBA")
    ov = Image.new("RGBA", pil.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(ov)

    panel_w = int(316 * s)
    x0 = w - int(18 * s) - panel_w
    y0 = int(98 * s)
    line_h = int(20 * s)
    row_h = int(27 * s)
    header_h = int(46 * s)
    sub_h = int(26 * s)
    prog_h = int(26 * s) if progress is not None else 0
    hints_h = len(hints) * line_h + int(8 * s)
    title_list_h = int(24 * s)
    max_list_h = max(row_h, int(h * 0.72) - y0 - header_h - sub_h - prog_h - hints_h - title_list_h - int(16 * s))
    max_rows = max(1, max_list_h // row_h)
    gestures_show = store.gestures[:max_rows]
    list_h = max(1, len(gestures_show)) * row_h if gestures_show else row_h
    panel_h = header_h + sub_h + prog_h + hints_h + title_list_h + list_h + int(14 * s)

    d.rounded_rectangle([x0, y0, x0 + panel_w, y0 + panel_h], radius=int(14 * s),
                        fill=(8, 14, 22, 210), outline=(*rs.CYAN, 200), width=max(1, int(2 * s)))
    d.text((x0 + int(16 * s), y0 + int(9 * s)), title,
           font=rs.font(rs.FONT_BOLD, 18 * s), fill=(255, 255, 255, 255))
    d.text((x0 + int(16 * s), y0 + header_h - int(4 * s)), target_line,
           font=rs.font(rs.FONT_BOLD, 13 * s), fill=(*rs.MINT, 255))

    y = y0 + header_h + sub_h
    if progress is not None:
        cur, total = progress
        d.text((x0 + int(16 * s), y + int(1 * s)), f"采集中  {cur}/{total} 帧",
               font=rs.font(rs.FONT_BOLD, 11.5 * s), fill=(*rs.CYAN, 255))
        bx0, bx1 = x0 + int(130 * s), x0 + panel_w - int(16 * s)
        by = y + int(8 * s)
        d.rounded_rectangle([bx0, by, bx1, by + int(8 * s)], radius=int(4 * s), fill=(38, 52, 68, 230))
        frac = 0.0 if not total else max(0.0, min(1.0, cur / float(total)))
        if frac > 0:
            d.rounded_rectangle([bx0, by, bx0 + max(int(5 * s), int((bx1 - bx0) * frac)), by + int(8 * s)],
                                radius=int(4 * s), fill=(*rs.CYAN, 255))
        y += prog_h

    for i, line in enumerate(hints):
        d.text((x0 + int(16 * s), y + i * line_h + int(2 * s)), line,
               font=rs.font(rs.FONT_REG, 11.5 * s), fill=(170, 194, 216, 240))
    y += hints_h

    d.text((x0 + int(16 * s), y), f"已保存手势（{len(store.gestures)}）",
           font=rs.font(rs.FONT_BOLD, 11.5 * s), fill=(150, 172, 194, 240))
    y += title_list_h

    live_map = {item["name"]: item for item in (live_distances or [])}
    if not gestures_show:
        d.text((x0 + int(16 * s), y + int(2 * s)), "还没有 · 按 SPACE 录制第一个",
               font=rs.font(rs.FONT_REG, 11.5 * s), fill=(150, 172, 194, 240))
    for i, g in enumerate(gestures_show):
        ry = y + i * row_h
        live = live_map.get(g["name"])
        matched = bool(live and live["matched"])
        active = matched and (progress is None)
        if active:
            d.rounded_rectangle([x0 + int(8 * s), ry + int(1 * s), x0 + panel_w - int(8 * s),
                                 ry + row_h - int(4 * s)],
                                radius=int(7 * s), fill=(*rs.MINT, 58),
                                outline=(*rs.MINT, 220), width=max(1, int(1.3 * s)))
        dot_col = rs.MINT if matched else rs.CYAN
        rr = max(2, int(4 * s))
        dx = x0 + int(18 * s)
        cy = ry + int(10 * s)
        d.ellipse([dx - rr, cy - rr, dx + rr, cy + rr], fill=(*dot_col, 245))
        d.text((x0 + int(30 * s), ry + int(2 * s)), g["name"],
               font=rs.font(rs.FONT_BOLD if matched else rs.FONT_REG, 12.5 * s),
               fill=(255, 255, 255, 255) if matched else (212, 226, 240, 245))
        label = cg.action_label(g["action"])
        df = rs.font(rs.FONT_REG, 11.0 * s)
        dtw = d.textbbox((0, 0), label, font=df)
        d.text((x0 + panel_w - int(16 * s) - (dtw[2] - dtw[0]), ry + int(3 * s)), label,
               font=df, fill=(*rs.MINT, 245) if matched else (150, 172, 194, 235))
        if live is not None:
            # 用底部细线显示距离 / 阈值，命中时变绿（放在文字下方，不压字）
            bx0 = x0 + int(30 * s)
            bx1 = x0 + panel_w - int(16 * s)
            by = ry + row_h - int(6 * s)
            d.rounded_rectangle([bx0, by, bx1, by + max(2, int(2 * s))],
                                radius=int(1 * s), fill=(38, 52, 68, 220))
            frac = max(0.0, min(1.0, live["distance"] / max(1e-6, live["threshold"])))
            if frac > 0:
                d.rounded_rectangle([bx0, by, bx0 + max(2, int((bx1 - bx0) * frac)), by + max(2, int(2 * s))],
                                    radius=int(1 * s), fill=(*rs.MINT, 245) if matched else (110, 140, 168, 220))

    if msg:
        tf = rs.font(rs.FONT_BOLD, 16 * s)
        tb = d.textbbox((0, 0), msg, font=tf)
        tw, th = tb[2] - tb[0], tb[3] - tb[1]
        tx1 = w - int(18 * s)
        tx0 = max(int(18 * s), tx1 - tw - int(30 * s))
        ty0 = h - int(176 * s) - th - int(20 * s)
        d.rounded_rectangle([tx0, ty0, tx1, ty0 + th + int(20 * s)], radius=int(14 * s),
                            fill=(8, 14, 22, 230), outline=(*msg_color, 245), width=max(1, int(2 * s)))
        d.text((tx0 + int(15 * s), ty0 + int(8 * s)), msg, font=tf, fill=(255, 255, 255, 255))

    pil = Image.alpha_composite(pil, ov).convert("RGB")
    return cv2.cvtColor(np.array(pil), cv2.COLOR_RGB2BGR)


# ---------------------------------------------------------------------------
# record：从图片 / 摄像头录制模板
# ---------------------------------------------------------------------------

def record_from_image(args, store: cg.CustomGestureStore):
    img_path = resolve_path(args.from_image)
    img = cv2.imread(img_path)
    if img is None:
        raise RuntimeError(f"无法读取图片：{img_path}")
    h, w = img.shape[:2]
    if w > 1280:
        img = cv2.resize(img, (1280, int(round(h * 1280 / w))), interpolation=cv2.INTER_AREA)
    model_path = resolve_path(args.model)
    options = vision.GestureRecognizerOptions(
        base_options=mp_tasks.BaseOptions(model_asset_path=model_path),
        running_mode=vision.RunningMode.IMAGE,
    )
    recognizer = vision.GestureRecognizer.create_from_options(options)
    rgb = np.ascontiguousarray(cv2.cvtColor(img, cv2.COLOR_BGR2RGB))
    res = recognizer.recognize(mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb))
    if not res.hand_landmarks:
        raise RuntimeError("图片中未检测到手，请换一张手部清晰的照片")
    lms = [(float(l.x), float(l.y), float(l.z)) for l in res.hand_landmarks[0]]
    feat = cg.landmark_features(lms)
    if feat is None:
        raise RuntimeError("手部关键点无效，无法提取特征")
    g = store.add_template(args.name, args.action, feat, replace=args.replace,
                           threshold=args.threshold)
    out = {
        "ok": True,
        "mode": "record_from_image",
        "source": img_path,
        "name": g["name"],
        "action": g["action"],
        "action_label": cg.action_label(g["action"]),
        "templates": len(g["templates"]),
        "threshold": g.get("threshold", store.threshold),
        "config": store.path,
        "std_gesture": res.gestures[0][0].category_name if res.gestures else None,
    }
    print(json.dumps(out, ensure_ascii=False, indent=2))
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(0)


def run_record_live(args, store: cg.CustomGestureStore):
    name = args.name.strip()
    action = cg.validate_action(args.action)
    cap, is_camera, src_fps = open_capture(args.source)
    model_path = resolve_path(args.model)
    state = rs.StreamState()
    options = vision.GestureRecognizerOptions(
        base_options=mp_tasks.BaseOptions(model_asset_path=model_path),
        running_mode=vision.RunningMode.LIVE_STREAM,
        num_hands=1,
        min_hand_detection_confidence=0.5,
        min_hand_presence_confidence=0.5,
        result_callback=rs.make_callback(state),
    )
    recognizer = vision.GestureRecognizer.create_from_options(options)
    matcher = cg.CustomGestureMatcher(store)

    title = "MediaPipe Gesture Lab - Record"
    out_fps = src_fps if not is_camera else 30.0
    history = collections.deque(maxlen=300)
    frame_idx = 0
    last_ts = -1
    last_latency = 0.0
    fps_ema = src_fps
    last_wall = time.perf_counter()
    start = time.perf_counter()
    latest_info = None

    capturing = False
    captured: list[np.ndarray] = []
    saved_at = None
    msg = ""
    msg_color = rs.MINT
    saved_info = None
    samples = max(1, int(args.samples))

    print(f"LAB RECORD | name={name} | action={action} ({cg.action_label(action)}) | "
          f"source={args.source} | samples={samples} | config={store.path}")
    print("摆好手势后按 SPACE 采集，R 清空重采，Q / ESC 退出")

    try:
        while True:
            ok, frame = cap.read()
            if not ok:
                break
            frame = cv2.flip(frame, 1)  # 与鼠标控制一致：镜像画面
            h0, w0 = frame.shape[:2]
            if w0 > args.max_width:
                nh = int(round(h0 * args.max_width / w0))
                frame = cv2.resize(frame, (args.max_width, nh), interpolation=cv2.INTER_AREA)

            now = time.perf_counter()
            dt_wall = now - last_wall
            last_wall = now
            if dt_wall > 1e-4:
                fps_ema = 0.9 * fps_ema + 0.1 * (1.0 / dt_wall)

            if is_camera:
                ts = int((now - start) * 1000.0)
            else:
                ts = int(round(frame_idx * 1000.0 / out_fps))
            if ts <= last_ts:
                ts = last_ts + 1
            last_ts = ts

            rgb = np.ascontiguousarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
            mp_img = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb)
            with state.cond:
                state.sent_at[ts] = time.perf_counter()
            recognizer.recognize_async(mp_img, ts)

            timeout = 0.12 if not is_camera else 0.045
            deadline = time.perf_counter() + timeout
            with state.cond:
                while ts not in state.results_by_ts:
                    rem = deadline - time.perf_counter()
                    if rem <= 0:
                        break
                    state.cond.wait(rem)
                if ts in state.results_by_ts:
                    latest_info = state.results_by_ts.pop(ts)
                elif state.latest is not None:
                    latest_info = state.latest
                if state.latencies:
                    last_latency = state.latencies[-1]

            gesture = latest_info["gesture"] if latest_info else "None"
            history.append(rs.GESTURE_COLOR.get(gesture, rs.GRAY) if gesture != "None" else None)
            lms = latest_info["landmarks"] if latest_info else None

            if capturing and lms:
                feat = cg.landmark_features(lms)
                if feat is not None:
                    captured.append(feat)
                    if len(captured) >= samples:
                        mean = np.mean(np.asarray(captured), axis=0)
                        max_dev = max(cg.feature_distance(f, mean) for f in captured)
                        g = store.add_template(name, action, mean,
                                               replace=(args.replace and saved_info is None),
                                               threshold=args.threshold)
                        saved_info = {
                            "name": g["name"], "action": g["action"],
                            "action_label": cg.action_label(g["action"]),
                            "templates": len(g["templates"]), "samples": len(captured),
                            "max_dev": round(float(max_dev), 4),
                        }
                        if max_dev > max(0.08, 0.6 * (args.threshold or store.threshold)):
                            msg = f"已保存「{name}」 {len(captured)} 帧 · 偏差 {max_dev:.3f}（偏大，可重录）"
                            msg_color = rs.AMBER
                        else:
                            msg = f"已保存「{name}」 {len(captured)} 帧 · 偏差 {max_dev:.3f}"
                            msg_color = rs.MINT
                        capturing = False
                        saved_at = time.perf_counter()
                        print("SAVED " + json.dumps(saved_info, ensure_ascii=False))

            base = rs.annotate(frame, latest_info, frame_idx, fps_ema, last_latency, history)
            dists = matcher.distances(lms) if lms else []
            out = draw_lab_hud(
                base, "手势设计器 · GESTURE LAB",
                f"录制：{name}  →  {cg.action_label(action)}",
                ["SPACE  采集当前手势",
                 "R  清空重新采集",
                 "Q / ESC  退出"],
                store, dists,
                progress=(len(captured), samples) if capturing and saved_at is None else None,
                msg=msg, msg_color=msg_color,
            )
            cv2.imshow(title, out)
            key = cv2.waitKey(1) & 0xFF
            if key in (ord("q"), 27):
                break
            if key == ord(" ") and not capturing and saved_at is None:
                captured = []
                capturing = True
                msg = "采集中… 请保持手势不动"
                msg_color = rs.CYAN
            elif key == ord("r"):
                captured = []
                capturing = False
                saved_at = None
                saved_info = None
                msg = "已重置 · 按 SPACE 重新采集"
                msg_color = rs.CYAN

            if saved_at is not None and (time.perf_counter() - saved_at) >= 1.2:
                break

            frame_idx += 1
            if is_camera and args.duration and (time.perf_counter() - start) >= args.duration:
                break
            if not is_camera and not args.fast:
                target = start + frame_idx / out_fps
                delay = target - time.perf_counter()
                if delay > 0:
                    time.sleep(delay)
    finally:
        cap.release()
        cv2.destroyAllWindows()

    summary = {
        "mode": "record_live" if is_camera else "record_video",
        "source": args.source,
        "saved": saved_info is not None,
        "saved_info": saved_info,
        "config": store.path,
        "gestures": store.summary(),
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(0)


# ---------------------------------------------------------------------------
# test：实时 / 离线测试自定义手势
# ---------------------------------------------------------------------------

def run_test(args, store: cg.CustomGestureStore):
    cap, is_camera, src_fps = open_capture(args.source)
    model_path = resolve_path(args.model)
    matcher = cg.CustomGestureMatcher(store)
    state = rs.StreamState()
    options = vision.GestureRecognizerOptions(
        base_options=mp_tasks.BaseOptions(model_asset_path=model_path),
        running_mode=vision.RunningMode.LIVE_STREAM,
        num_hands=1,
        min_hand_detection_confidence=0.5,
        min_hand_presence_confidence=0.5,
        result_callback=rs.make_callback(state),
    )
    recognizer = vision.GestureRecognizer.create_from_options(options)

    show = not args.no_show
    title = "MediaPipe Gesture Lab - Test"
    out_fps = src_fps if not is_camera else 30.0
    history = collections.deque(maxlen=300)
    frame_idx = 0
    last_ts = -1
    last_latency = 0.0
    fps_ema = src_fps
    last_wall = time.perf_counter()
    start = time.perf_counter()
    latest_info = None

    with_hand = 0
    matched_frames = 0
    counts = collections.Counter()
    transitions = []
    last_key = None

    print(f"LAB TEST | source={args.source} | show={show} | config={store.path} | "
          f"gestures={len(store.gestures)}")

    try:
        while True:
            ok, frame = cap.read()
            if not ok:
                break
            frame = cv2.flip(frame, 1)
            h0, w0 = frame.shape[:2]
            if w0 > args.max_width:
                nh = int(round(h0 * args.max_width / w0))
                frame = cv2.resize(frame, (args.max_width, nh), interpolation=cv2.INTER_AREA)

            now = time.perf_counter()
            dt_wall = now - last_wall
            last_wall = now
            if dt_wall > 1e-4:
                fps_ema = 0.9 * fps_ema + 0.1 * (1.0 / dt_wall)

            if is_camera:
                ts = int((now - start) * 1000.0)
            else:
                ts = int(round(frame_idx * 1000.0 / out_fps))
            if ts <= last_ts:
                ts = last_ts + 1
            last_ts = ts

            rgb = np.ascontiguousarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
            mp_img = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb)
            with state.cond:
                state.sent_at[ts] = time.perf_counter()
            recognizer.recognize_async(mp_img, ts)

            timeout = 0.12 if not is_camera else 0.045
            deadline = time.perf_counter() + timeout
            with state.cond:
                while ts not in state.results_by_ts:
                    rem = deadline - time.perf_counter()
                    if rem <= 0:
                        break
                    state.cond.wait(rem)
                if ts in state.results_by_ts:
                    latest_info = state.results_by_ts.pop(ts)
                elif state.latest is not None:
                    latest_info = state.latest
                if state.latencies:
                    last_latency = state.latencies[-1]

            gesture = latest_info["gesture"] if latest_info else "None"
            history.append(rs.GESTURE_COLOR.get(gesture, rs.GRAY) if gesture != "None" else None)
            lms = latest_info["landmarks"] if latest_info else None

            matched = None
            if lms:
                with_hand += 1
                matched = matcher.match(lms)
                if matched is not None:
                    matched_frames += 1
                    counts[matched["key"]] += 1
                key = matched["key"] if matched else None
                if key != last_key:
                    transitions.append({
                        "t": round(ts / 1000.0, 2),
                        "gesture": matched["name"] if matched else "None",
                        "action": matched["action"] if matched else None,
                        "distance": round(matched["distance"], 4) if matched else None,
                    })
                    last_key = key

            if show:
                base = rs.annotate(frame, latest_info, frame_idx, fps_ema, last_latency, history)
                dists = matcher.distances(lms) if lms else []
                if matched is not None:
                    target = (f"命中：{matched['name']} → {cg.action_label(matched['action'])}"
                              f"  d={matched['distance']:.3f}")
                    msg = f"{matched['name']} · {cg.action_label(matched['action'])}"
                    msg_color = rs.MINT
                else:
                    target = "未匹配到自定义手势"
                    if dists:
                        target += f"  ·  最近 {dists[0]['name']} d={dists[0]['distance']:.3f}"
                    msg = ""
                    msg_color = rs.CYAN
                out = draw_lab_hud(
                    base, "自定义手势测试 · TEST",
                    target,
                    ["把手伸到镜头前摆出已录制的手势",
                     "Q / ESC  退出"],
                    store, dists, progress=None, msg=msg, msg_color=msg_color,
                )
                cv2.imshow(title, out)
                key = cv2.waitKey(1) & 0xFF
                if key in (ord("q"), 27):
                    break

            frame_idx += 1
            if is_camera and args.duration and (time.perf_counter() - start) >= args.duration:
                break
            if not is_camera and not args.fast:
                target = start + frame_idx / out_fps
                delay = target - time.perf_counter()
                if delay > 0:
                    time.sleep(delay)
    finally:
        cap.release()
        if show:
            cv2.destroyAllWindows()

    summary = {
        "mode": "test_live" if is_camera else "test_video",
        "source": args.source,
        "frames": frame_idx,
        "with_hand": with_hand,
        "matched_frames": matched_frames,
        "counts": {k: int(v) for k, v in counts.items()},
        "transitions": transitions,
        "config": store.path,
        "custom_gestures": store.summary(),
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(0)


# ---------------------------------------------------------------------------
# argparse
# ---------------------------------------------------------------------------

def build_parser():
    p = argparse.ArgumentParser(
        description="MediaPipe 手势设计器：录制 / 测试自定义手势",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="可用动作：" + ACTIONS_HELP,
    )
    sub = p.add_subparsers(dest="cmd", required=True)

    pr = sub.add_parser("record", help="录制自定义手势模板（摄像头或图片）")
    pr.add_argument("--name", required=True, help="手势名称，如 OK / 比心 / 三指")
    pr.add_argument("--action", default="left_click", help="绑定的动作（默认 left_click）")
    pr.add_argument("--source", default="0", help="摄像头编号（如 0）或视频文件")
    pr.add_argument("--from-image", default=None, help="从一张静态图片录入，不打开摄像头")
    pr.add_argument("--samples", type=int, default=15, help="从摄像头/视频采集的帧数（默认 15）")
    pr.add_argument("--threshold", type=float, default=None, help="匹配阈值（默认沿用配置的 0.16）")
    pr.add_argument("--replace", action="store_true", help="覆盖该手势已有模板（默认追加，最多 3 个）")
    pr.add_argument("--duration", type=float, default=0.0, help="摄像头模式最长运行秒数，0 表示不限")
    pr.add_argument("--fast", action="store_true", help="视频源不按真实时间节流")
    pr.add_argument("--model", default=os.path.join("assets", "gesture_recognizer.task"))
    pr.add_argument("--config", default=None, help="自定义手势配置文件（默认 assets\\custom_gestures.json）")
    pr.add_argument("--max-width", type=int, default=960)

    pt = sub.add_parser("test", help="测试已保存的自定义手势（实时窗口或离线视频）")
    pt.add_argument("--source", default="0", help="摄像头编号（如 0）或视频文件")
    pt.add_argument("--duration", type=float, default=0.0, help="摄像头模式运行秒数，0 表示不限")
    pt.add_argument("--no-show", action="store_true", help="不弹出预览窗口（配合视频离线测试）")
    pt.add_argument("--fast", action="store_true", help="视频源不按真实时间节流")
    pt.add_argument("--model", default=os.path.join("assets", "gesture_recognizer.task"))
    pt.add_argument("--config", default=None, help="自定义手势配置文件（默认 assets\\custom_gestures.json）")
    pt.add_argument("--max-width", type=int, default=960)

    pl = sub.add_parser("list", help="列出自定义手势")
    pl.add_argument("--config", default=None)

    pd = sub.add_parser("delete", help="删除一个自定义手势")
    pd.add_argument("--name", required=True)
    pd.add_argument("--config", default=None)
    return p


def main():
    parser = build_parser()
    args = parser.parse_args()
    store = cg.CustomGestureStore(config_path(getattr(args, "config", None)))

    if args.cmd == "list":
        print(json.dumps({"config": store.path, "threshold": store.threshold,
                          "gestures": store.summary()}, ensure_ascii=False, indent=2))
        return
    if args.cmd == "delete":
        existed = store.delete(args.name)
        print(json.dumps({"ok": existed, "deleted": args.name, "config": store.path,
                          "gestures": store.summary()}, ensure_ascii=False, indent=2))
        return
    if args.cmd == "record":
        cg.validate_action(args.action)
        if args.from_image:
            record_from_image(args, store)
        else:
            run_record_live(args, store)
        return
    if args.cmd == "test":
        run_test(args, store)
        return


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception:
        traceback.print_exc()
        sys.stdout.flush()
        sys.stderr.flush()
        os._exit(1)