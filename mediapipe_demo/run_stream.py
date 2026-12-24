# -*- coding: utf-8 -*-
"""MediaPipe 手势识别 · 流式识别（LIVE_STREAM）

使用 Gesture Recognizer 的 LIVE_STREAM 模式 + 异步回调（recognize_async），
支持摄像头实时画面或视频文件输入，并可将带标注的结果保存为 H.264 视频。

用法：
    # 摄像头实时识别（默认摄像头 0，会弹出预览窗口，按 q / ESC 退出）
    .venv\\Scripts\\python.exe run_stream.py --source 0

    # 视频文件流式识别并保存标注后的视频
    .venv\\Scripts\\python.exe run_stream.py --source assets\\gesture_stream_input.mp4 --save outputs\\gesture_stream.mp4 --no-show
"""

from __future__ import annotations

import argparse
import collections
import json
import os
import statistics
import subprocess
import threading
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

CYAN = (0, 229, 255)
AMBER = (255, 196, 61)
ROSE = (255, 77, 141)
MINT = (52, 235, 170)
VIOLET = (168, 130, 255)
GRAY = (132, 152, 172)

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

GESTURE_COLOR = {
    "Thumb_Up": CYAN,
    "Victory": AMBER,
    "Closed_Fist": ROSE,
    "Pointing_Up": MINT,
    "Open_Palm": VIOLET,
    "Thumb_Down": (255, 130, 80),
    "ILoveYou": (255, 120, 200),
    "None": GRAY,
}

HAND_CONNECTIONS = [
    (0, 1), (1, 2), (2, 3), (3, 4),
    (0, 5), (5, 6), (6, 7), (7, 8),
    (5, 9), (9, 10), (10, 11), (11, 12),
    (9, 13), (13, 14), (14, 15), (15, 16),
    (13, 17), (0, 17), (17, 18), (18, 19), (19, 20),
]

_fonts: dict[tuple[str, int], ImageFont.FreeTypeFont] = {}


def font(path: str, size: float):
    key = (path, int(round(size)))
    if key not in _fonts:
        _fonts[key] = ImageFont.truetype(path, key[1])
    return _fonts[key]


def bgr_of(rgb):
    return (rgb[2], rgb[1], rgb[0])


# ---------------------------------------------------------------------------
# 异步回调与线程共享状态
# ---------------------------------------------------------------------------

class StreamState:
    def __init__(self):
        self.cond = threading.Condition()
        self.latest = None
        self.results_by_ts = {}
        self.sent_at = {}
        self.latencies = []
        self.callbacks = 0


def parse_result(result, timestamp_ms: int, recv_time: float):
    gesture, score, top3 = "None", 0.0, []
    if result.gestures and result.gestures[0]:
        cats = result.gestures[0]
        gesture = cats[0].category_name or "None"
        score = float(cats[0].score)
        top3 = [{"name": c.category_name, "score": round(float(c.score), 3)} for c in cats[:3]]
    landmarks = None
    if result.hand_landmarks:
        landmarks = [(float(l.x), float(l.y), float(l.z)) for l in result.hand_landmarks[0]]
    handedness, hand_score = "", 0.0
    if result.handedness and result.handedness[0]:
        handedness = result.handedness[0][0].category_name or ""
        hand_score = float(result.handedness[0][0].score)
    return {
        "ts": timestamp_ms,
        "recv_time": recv_time,
        "gesture": gesture,
        "gesture_cn": GESTURE_CN.get(gesture, gesture),
        "score": round(score, 4),
        "top3": top3,
        "landmarks": landmarks,
        "hands": len(result.hand_landmarks),
        "handedness": handedness,
        "hand_score": round(hand_score, 4),
    }


def make_callback(state: StreamState):
    def on_result(result, output_image, timestamp_ms: int):
        now = time.perf_counter()
        info = parse_result(result, timestamp_ms, now)
        with state.cond:
            state.callbacks += 1
            sent = state.sent_at.pop(timestamp_ms, None)
            if sent is not None:
                state.latencies.append((now - sent) * 1000.0)
            state.latest = info
            state.results_by_ts[timestamp_ms] = info
            # 只保留最近的结果，避免摄像头丢帧时字典无限增长
            if len(state.results_by_ts) > 16:
                for k in sorted(state.results_by_ts.keys())[:-12]:
                    state.results_by_ts.pop(k, None)
            state.cond.notify_all()

    return on_result


# ---------------------------------------------------------------------------
# 画面标注
# ---------------------------------------------------------------------------

def annotate(frame: np.ndarray, info, frame_idx: int, fps_val: float,
             latency_ms: float, history: collections.deque) -> np.ndarray:
    h, w = frame.shape[:2]
    s = min(w / 960.0, h / 720.0)
    out = frame

    gesture = info["gesture"] if info else "None"
    score = float(info["score"]) if info else 0.0
    accent = GESTURE_COLOR.get(gesture, GRAY)
    if info is None:
        cn = "等待识别..."
    elif gesture == "None":
        cn = "未识别"
    else:
        cn = GESTURE_CN.get(gesture, gesture)

    # ---- 手部骨架 ----
    if info and info.get("landmarks"):
        pts = [(int(round(x * w)), int(round(y * h))) for x, y, _ in info["landmarks"]]
        c = bgr_of(accent)
        glow = np.zeros_like(out)
        for a, b in HAND_CONNECTIONS:
            cv2.line(glow, pts[a], pts[b], c, max(4, int(round(11 * s))), cv2.LINE_AA)
        glow = cv2.GaussianBlur(glow, (0, 0), max(1.0, 7 * s))
        out = cv2.addWeighted(out, 1.0, glow, 0.52, 0)
        for a, b in HAND_CONNECTIONS:
            cv2.line(out, pts[a], pts[b], (10, 14, 20), max(3, int(round(8 * s))), cv2.LINE_AA)
        for a, b in HAND_CONNECTIONS:
            cv2.line(out, pts[a], pts[b], c, max(2, int(round(4 * s))), cv2.LINE_AA)
        tips = {0, 4, 8, 12, 16, 20}
        for j, p in enumerate(pts):
            r = max(2, int(round((6 if j in tips else 4) * s)))
            fill = (255, 255, 255) if j in tips else c
            cv2.circle(out, p, r + max(2, int(round(3 * s))), (10, 14, 20), -1, cv2.LINE_AA)
            cv2.circle(out, p, r, fill, -1, cv2.LINE_AA)

    # ---- PIL HUD ----
    pil = Image.fromarray(cv2.cvtColor(out, cv2.COLOR_BGR2RGB)).convert("RGBA")
    ov = Image.new("RGBA", pil.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(ov)

    # 左上：状态卡
    x0, y0 = int(18 * s), int(16 * s)
    cw, ch = int(568 * s), int(78 * s)
    d.rounded_rectangle([x0, y0, x0 + cw, y0 + ch], radius=int(14 * s),
                        fill=(8, 14, 22, 196), outline=(*CYAN, 220), width=max(1, int(2 * s)))
    d.rounded_rectangle([x0 + int(12 * s), y0 + int(14 * s), x0 + int(16 * s), y0 + ch - int(14 * s)],
                        radius=max(1, int(2 * s)), fill=(*CYAN, 255))
    d.text((x0 + int(28 * s), y0 + int(10 * s)), "手势识别 · LIVE_STREAM",
           font=font(FONT_BOLD, 24 * s), fill=(255, 255, 255, 255))
    sub = f"frame {frame_idx:04d}  ·  {fps_val:.1f} FPS  ·  回调延迟 {latency_ms:.1f} ms"
    d.text((x0 + int(29 * s), y0 + int(47 * s)), sub,
           font=font(FONT_REG, 14 * s), fill=(176, 200, 220, 255))

    # 右上：LIVE 呼吸指示
    pulse = 0.55 + 0.45 * abs(np.sin(frame_idx * 0.18))
    lw, lh = int(96 * s), int(34 * s)
    lx, ly = w - int(18 * s) - lw, int(18 * s)
    d.rounded_rectangle([lx, ly, lx + lw, ly + lh], radius=int(17 * s),
                        fill=(64, 14, 24, 205), outline=(255, 86, 108, 230), width=max(1, int(2 * s)))
    r = max(3, int(5 * s))
    cx, cy = lx + int(22 * s), ly + lh // 2
    d.ellipse([cx - r - int(3 * s), cy - r - int(3 * s), cx + r + int(3 * s), cy + r + int(3 * s)],
              fill=(255, 80, 100, int(80 * pulse)))
    d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=(255, 86, 108, int(255 * (0.55 + 0.45 * pulse))))
    d.text((cx + int(16 * s), ly + int(6 * s)), "LIVE",
           font=font(FONT_BOLD, 17 * s), fill=(255, 225, 230, 255))

    # 左下：当前手势卡片
    gw, gh = int(400 * s), int(142 * s)
    gx, gy = int(18 * s), h - int(22 * s) - gh - int(14 * s)
    d.rounded_rectangle([gx, gy, gx + gw, gy + gh], radius=int(16 * s),
                        fill=(8, 14, 22, 205), outline=(*accent, 235), width=max(2, int(3 * s)))
    d.text((gx + int(20 * s), gy + int(11 * s)), "当前手势 · CURRENT GESTURE",
           font=font(FONT_REG, 12.5 * s), fill=(166, 190, 212, 255))
    d.text((gx + int(20 * s), gy + int(30 * s)), cn,
           font=font(FONT_BOLD, 40 * s), fill=(255, 255, 255, 255))
    en = f"{gesture}  ·  置信度 {score:.0%}" if (info and gesture != "None") else (
        "None  ·  置信度 0%" if info else "等待模型回调...")
    d.text((gx + int(21 * s), gy + int(86 * s)), en,
           font=font(FONT_BOLD, 18 * s), fill=(*accent, 255))

    # 置信度条
    bx0, bx1 = gx + int(20 * s), gx + gw - int(20 * s)
    by0, by1 = gy + gh - int(24 * s), gy + gh - int(16 * s)
    d.rounded_rectangle([bx0, by0, bx1, by1], radius=int(4 * s), fill=(38, 52, 68, 230))
    fill_w = int((bx1 - bx0) * max(0.0, min(1.0, score)))
    if fill_w > 0:
        d.rounded_rectangle([bx0, by0, bx0 + max(fill_w, int(6 * s)), by1],
                            radius=int(4 * s), fill=(*accent, 255))

    # 底部：最近手势时间线（颜色条）
    tl_x0, tl_x1 = int(18 * s), w - int(18 * s)
    tl_y0, tl_y1 = h - int(12 * s), h - int(7 * s)
    d.rounded_rectangle([tl_x0, tl_y0, tl_x1, tl_y1], radius=int(2 * s), fill=(28, 40, 56, 190))
    maxlen = history.maxlen or 300
    seg_w = (tl_x1 - tl_x0) / maxlen
    hist = list(history)
    start_x = tl_x1 - len(hist) * seg_w
    for i, col in enumerate(hist):
        if col is None:
            continue
        sx0 = int(round(start_x + i * seg_w))
        sx1 = int(round(start_x + (i + 1) * seg_w))
        if sx1 > sx0:
            d.rectangle([sx0, tl_y0 + int(1 * s), sx1, tl_y1 - int(1 * s)], fill=(*col, 240))

    pil = Image.alpha_composite(pil, ov).convert("RGB")
    return cv2.cvtColor(np.array(pil), cv2.COLOR_RGB2BGR)


# ---------------------------------------------------------------------------
# 视频编码
# ---------------------------------------------------------------------------

def transcode_h264(raw_path: str, out_path: str):
    # 懒加载：imageio_ffmpeg 自带多平台 ffmpeg 二进制（约 100MB），仅保存标注视频时才需要；
    # 主程序仅用本模块的 StreamState / make_callback / 标注渲染，避免顶层导入把二进制包拖入打包产物。
    import imageio_ffmpeg
    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    cmd = [ffmpeg, "-y", "-loglevel", "error", "-i", raw_path,
           "-c:v", "libx264", "-preset", "medium", "-crf", "20",
           "-pix_fmt", "yuv420p", "-movflags", "+faststart", "-an", out_path]
    subprocess.run(cmd, check=True)


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------

def run(args):
    src = args.source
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

    model_path = args.model if os.path.isabs(args.model) else os.path.join(ROOT, args.model)
    state = StreamState()
    options = vision.GestureRecognizerOptions(
        base_options=mp_tasks.BaseOptions(model_asset_path=model_path),
        running_mode=vision.RunningMode.LIVE_STREAM,
        num_hands=args.max_hands,
        min_hand_detection_confidence=0.5,
        min_hand_presence_confidence=0.5,
        result_callback=make_callback(state),
    )

    save_path = None
    raw_path = None
    if not args.no_save and args.save:
        save_path = args.save if os.path.isabs(args.save) else os.path.join(ROOT, args.save)
        os.makedirs(os.path.dirname(save_path), exist_ok=True)
        raw_path = save_path + ".raw.mp4"
    out_fps = src_fps if not is_camera else 30.0

    writer = None
    out_size = None
    show = not args.no_show
    history = collections.deque(maxlen=300)  # 最近 10 秒（30fps）
    transitions = []
    last_gesture = None
    frame_idx = 0
    last_ts = -1
    last_latency = 0.0
    fps_ema = src_fps
    last_wall = time.perf_counter()
    start = time.perf_counter()
    latest_info = None

    print(f"LIVE_STREAM | source={src} | fps={out_fps:.1f} | camera={is_camera} | save={save_path}")

    # 注：mediapipe 1.5.0 的 LIVE_STREAM recognizer.close() 在 Windows 上会阻塞约 42 秒，
    # 因此不使用 with / close()，保存完结果后用 os._exit(0) 直接退出进程。
    recognizer = vision.GestureRecognizer.create_from_options(options)
    while True:
        ok, frame = cap.read()
        if not ok:
            break
        h0, w0 = frame.shape[:2]
        if w0 > args.max_width:
            nh = int(round(h0 * args.max_width / w0))
            frame = cv2.resize(frame, (args.max_width, nh), interpolation=cv2.INTER_AREA)
        if frame_idx == 0:
            out_size = (frame.shape[1], frame.shape[0])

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

        # 等待本帧的异步回调（摄像头模式超时更短，拿不到就先用上一次结果）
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
        history.append(GESTURE_COLOR.get(gesture, GRAY) if gesture != "None" else None)
        if latest_info and gesture != last_gesture:
            last_gesture = gesture
            transitions.append({
                "t": round(ts / 1000.0, 2),
                "gesture": gesture,
                "gesture_cn": GESTURE_CN.get(gesture, gesture),
                "score": latest_info["score"],
            })

        frame_out = annotate(frame, latest_info, frame_idx, fps_ema, last_latency, history)

        if raw_path:
            if writer is None:
                writer = cv2.VideoWriter(raw_path, cv2.VideoWriter_fourcc(*"mp4v"),
                                         out_fps, out_size)
                if not writer.isOpened():
                    raise RuntimeError("VideoWriter 打开失败")
            writer.write(frame_out)

        if show:
            cv2.imshow("MediaPipe Gesture Stream (LIVE_STREAM)", frame_out)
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

    elapsed = time.perf_counter() - start

    cap.release()
    if writer is not None:
        writer.release()
    if show:
        cv2.destroyAllWindows()

    if raw_path and os.path.exists(raw_path):
        transcode_h264(raw_path, save_path)
        os.remove(raw_path)

    lat = list(state.latencies)
    lat_sorted = sorted(lat)
    p95 = lat_sorted[min(len(lat_sorted) - 1, int(round(0.95 * (len(lat_sorted) - 1))))] if lat else 0.0
    summary = {
        "mode": "LIVE_STREAM",
        "mediapipe": mp.__version__,
        "model": "gesture_recognizer.task",
        "source": src,
        "camera": is_camera,
        "frames": frame_idx,
        "callbacks": state.callbacks,
        "duration_s": round(elapsed, 2),
        "fps": round(out_fps, 2),
        "latency_ms": {
            "mean": round(statistics.mean(lat), 2) if lat else None,
            "p95": round(p95, 2) if lat else None,
            "max": round(max(lat), 2) if lat else None,
        },
        "transitions": transitions,
        "output": save_path,
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))

    if save_path:
        stats_path = os.path.join(OUTPUTS, "gesture_stream_stats.json")
        with open(stats_path, "w", encoding="utf-8") as f:
            json.dump(summary, f, ensure_ascii=False, indent=2)
        print("OUTPUT ->", save_path)
        print("STATS  ->", stats_path)
    import sys
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(0)


def main():
    p = argparse.ArgumentParser(description="MediaPipe 手势识别流式识别（LIVE_STREAM）")
    p.add_argument("--source", default="0", help="摄像头编号（如 0）或视频文件路径")
    p.add_argument("--model", default=os.path.join("assets", "gesture_recognizer.task"))
    p.add_argument("--max-hands", type=int, default=1)
    p.add_argument("--max-width", type=int, default=960, help="输入帧最大宽度（默认 960）")
    p.add_argument("--duration", type=float, default=0.0, help="摄像头模式下运行秒数，0 表示不限")
    p.add_argument("--save", default=os.path.join("outputs", "gesture_stream.mp4"))
    p.add_argument("--no-save", action="store_true")
    p.add_argument("--no-show", action="store_true", help="不弹出预览窗口")
    p.add_argument("--fast", action="store_true", help="视频文件模式不按真实时间节流")
    args = p.parse_args()
    run(args)


if __name__ == "__main__":
    import sys
    import traceback
    try:
        main()
    except Exception:
        traceback.print_exc()
        sys.stdout.flush()
        sys.stderr.flush()
        os._exit(1)
