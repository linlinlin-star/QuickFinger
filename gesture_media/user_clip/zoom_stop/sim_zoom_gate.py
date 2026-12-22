# -*- coding: utf-8 -*-
"""“点赞/倒赞缩放停不下来”修复的离线仿真对比：旧逻辑 vs 新逻辑（标签+几何校验）。

用 gesture_media 视频里真实的 21 点关键点拼出 7 个场景，逐帧调用 DynamicMouseController.update()：
  S1 按住点赞后停手，但分类器残留 Thumb_Up 标签（关键点已是张开手）
  S2 按住点赞后停手，分类器在 Thumb_Up / None 之间逐帧闪烁（关键点都是张开手）
  S3 按住点赞后手离开画面（info=None）
  S4 按住点赞后换成另一只手型（标签 None，非拇指）
  S5 点赞直接切换倒赞
  S6 按住期间分类器偶发 1 帧 None（手型没变）→ 应继续，不应中断/重触发
  S7 按住倒赞后停手，残留 Thumb_Down 标签
"""
import os, sys, types

ROOT = r"D:\Dwork\quickefiger\mediapipe_demo"
MEDIA = r"D:\Dwork\quickefiger\gesture_media\videos"
sys.path.insert(0, ROOT)

import cv2
import mediapipe as mp
from mediapipe.tasks import python as mp_tasks
from mediapipe.tasks.python import vision

import run_dynamic_control as dmc

MODEL = os.path.join(ROOT, "assets", "gesture_recognizer.task")
FPS = 30.0


def make_rec():
    opts = vision.GestureRecognizerOptions(
        base_options=mp_tasks.BaseOptions(model_asset_path=MODEL),
        running_mode=vision.RunningMode.IMAGE, num_hands=1,
        min_hand_detection_confidence=0.5, min_hand_presence_confidence=0.5)
    return vision.GestureRecognizer.create_from_options(opts)


def _probe_ctrl():
    return dmc.DynamicMouseController(dmc.DryRunBackend(2560, 1440), 2560, 1440)


def grab(rec, video, want_label, need_gate=False, need_pose_none=True, max_frames=400):
    """从视频里找一帧满足条件的关键点，返回 (landmarks, label, score, frame_idx)。"""
    cap = cv2.VideoCapture(os.path.join(MEDIA, video))
    i = 0
    while i < max_frames:
        ok, frame = cap.read()
        if not ok:
            break
        h, w = frame.shape[:2]
        if w > 960:
            frame = cv2.resize(frame, (960, int(round(h * 960 / w))), interpolation=cv2.INTER_AREA)
        rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        res = rec.recognize(mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb))
        if res.hand_landmarks:
            g = res.gestures[0][0].category_name if (res.gestures and res.gestures[0]) else "None"
            sc = float(res.gestures[0][0].score) if (res.gestures and res.gestures[0]) else 0.0
            lms = [(float(l.x), float(l.y), float(l.z)) for l in res.hand_landmarks[0]]
            if g == want_label:
                c = _probe_ctrl()
                raw, _ = c.detect_pose(lms)
                if need_pose_none and raw != "None":
                    i += 1
                    continue
                if need_gate and not c._thumb_geometry(lms, g)[0]:
                    i += 1
                    continue
                cap.release()
                return lms, g, sc, i
        i += 1
    cap.release()
    raise RuntimeError(f"no frame in {video} with label {want_label}")


def info_of(lms, g, sc=0.9):
    if lms is None:
        return None
    return {"gesture": g, "score": sc, "landmarks": lms, "hands": 1}


# ---------- 旧逻辑（改动前的 _update_static 复刻） ----------
def update_static_old(ctrl, info, clock, allowed):
    g = (info.get("gesture", "None") if info else "None") or "None"
    ctrl.static_score = float(info.get("score", 0.0)) if info else 0.0
    if g == ctrl._static_last_raw:
        ctrl._static_raw_count += 1
    else:
        ctrl._static_last_raw = g
        ctrl._static_raw_count = 1
    need = 3 if g == "None" else 2
    if ctrl._static_raw_count >= need and ctrl.static_gesture != g:
        ctrl.static_gesture = g
        if g in ctrl.STATIC_CLICK and allowed:
            if clock - ctrl.last_click_time >= ctrl.CLICK_COOLDOWN_S:
                ctrl.backend.left_click()
                ctrl.click_counts["left"] += 1
                ctrl.last_click_time = clock
    desired = ctrl.STATIC_ZOOM.get(ctrl.static_gesture) if allowed else None
    if desired != ctrl._zoom_active:
        ctrl._zoom_active = desired
        if desired is not None:
            ctrl._fire_zoom(desired, clock)
            ctrl._zoom_next_fire = clock + ctrl.ZOOM_FIRST_DELAY_S
    elif desired is not None and clock >= ctrl._zoom_next_fire:
        ctrl._fire_zoom(desired, clock)
        ctrl._zoom_next_fire = clock + ctrl.ZOOM_REPEAT_S


def simulate(frames, old=False):
    backend = dmc.DryRunBackend(2560, 1440)
    ctl = dmc.DynamicMouseController(backend, 2560, 1440)
    if old:
        ctl._update_static = types.MethodType(
            lambda self, info, clock, allowed: update_static_old(self, info, clock, allowed), ctl)
    for i, info in enumerate(frames):
        ctl.update(info, int(round(i * 1000.0 / FPS)))
    z = ctl.zoom_counts
    ends = [e["t"] for e in ctl.action_log if e.get("action") == "zoom_end"]
    return z.get("in", 0) + z.get("out", 0), ends, ctl


def main():
    rec = make_rec()
    up = grab(rec, "thumb_up.mp4", "Thumb_Up", need_gate=True)
    down = grab(rec, "thumb_down.mp4", "Thumb_Down", need_gate=True)
    print("thumb_up  frame", up[3], "score", round(up[2], 3), "gate ok")
    print("thumb_down frame", down[3], "score", round(down[2], 3), "gate ok")
    palm_info = grab(rec, "open_palm.mp4", "Open_Palm")
    point_info = grab(rec, "pointing_up.mp4", "None")
    print("open_palm frame", palm_info[3], "label", palm_info[1])
    print("pointing  frame", point_info[3], "label", point_info[1])
    c = _probe_ctrl()
    for nm, tup in (("open_palm", palm_info), ("pointing", point_info)):
        print(f"  gate({nm} 误标 Thumb_Up) = {c._thumb_geometry(tup[0], 'Thumb_Up')[0]}"
              f"  (误标 Thumb_Down) = {c._thumb_geometry(tup[0], 'Thumb_Down')[0]}")

    UP = info_of(up[0], "Thumb_Up", up[2])
    DN = info_of(down[0], "Thumb_Down", down[2])
    PALM_AS_UP = info_of(palm_info[0], "Thumb_Up", 0.62)
    PALM_AS_DOWN = info_of(palm_info[0], "Thumb_Down", 0.62)
    PALM_NONE = info_of(palm_info[0], "None", 0.55)
    POINT_NONE = info_of(point_info[0], "None", 0.7)
    NONE = None

    def seg(info, n):
        return [info] * n

    scenarios = [
        ("S1 点赞→停手(残留 Thumb_Up 标签, 张开手关键点)", seg(UP, 30) + seg(PALM_AS_UP, 90)),
        ("S2 点赞→停手(Thumb_Up/None 逐帧交替闪烁, 张开手)", seg(UP, 30) + [(PALM_AS_UP if i % 2 == 0 else PALM_NONE) for i in range(90)]),
        ("S3 点赞→手离开画面(info=None)", seg(UP, 30) + seg(NONE, 90)),
        ("S4 点赞→换成向上指手型(标签 None)", seg(UP, 30) + seg(POINT_NONE, 90)),
        ("S5 点赞 1s → 直接切倒赞 2s", seg(UP, 30) + seg(DN, 60)),
        ("S6 点赞中途偶发 1 帧 None(手型不变)", seg(UP, 30) + seg(info_of(up[0], "None", 0.5), 1) + seg(UP, 60)),
        ("S7 倒赞→停手(残留 Thumb_Down 标签, 张开手)", seg(DN, 30) + seg(PALM_AS_DOWN, 90)),
    ]
    print("\n%-52s %16s %16s" % ("场景", "旧逻辑 total(in+out)", "新逻辑 total(in+out)"))
    print("-" * 90)
    for name, frames in scenarios:
        tot_o, ends_o, ctl_o = simulate(frames, old=True)
        tot_n, ends_n, ctl_n = simulate(frames, old=False)
        print("%-52s %16s %16s" % (name, f"{tot_o}  in={ctl_o.zoom_counts.get('in',0)} out={ctl_o.zoom_counts.get('out',0)}",
                                   f"{tot_n}  in={ctl_n.zoom_counts.get('in',0)} out={ctl_n.zoom_counts.get('out',0)}"))
        after_o = sum(1 for e in ctl_o.action_log if e.get("action") in ("zoom_in", "zoom_out") and e["t"] >= 1.0)
        after_n = sum(1 for e in ctl_n.action_log if e.get("action") in ("zoom_in", "zoom_out") and e["t"] >= 1.0)
        print(f"      停手后(t>=1.0s)触发次数: 旧={after_o}  新={after_n}    新 zoom_end t={[round(t,2) for t in ends_n]}")


if __name__ == "__main__":
    main()