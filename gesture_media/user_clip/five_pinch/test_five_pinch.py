# -*- coding: utf-8 -*-
"""五指捏合（five_pinch = 左键按住拖动）状态机仿真测试。

用真实图片手部关键点（gesture_media/images/*.jpg，经 IMAGE 识别器取 landmarks）拼时间序列，
喂给 DynamicMouseController.update()，验证：
  T1 张开手掌 / T2 握拳       → 不触发拖动
  T3 五指捏合                  → 左键按下（drag_start / left_down=1），稳定进入 five_pinch
  T4 按住并移动手              → 光标跟手移动（右移）
  T5 拖动中抖动 2 帧 / 恢复     → 不抬键、不重复按下（宽限）
  T5b 松开（张开手掌 6 帧）     → 宽限后抬键（left_up=1，drag_end released）
  T6 快速捏一下松开             → 按下+抬起 = 一次单击
  T7 手离开画面                 → 立即抬键（不依赖宽限）
  T8 --no-five-pinch            → 五指捏合不再触发拖动（pinch.jpg 回到旧行为 raw=pinch）
  T9 拖动中换成握拳             → 经宽限后抬键，握拳本身不触发拖动
"""
import os, sys, json

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))
ROOT = os.path.join(REPO, "mediapipe_demo")
sys.path.insert(0, ROOT)
os.chdir(ROOT)

import cv2
import numpy as np
import mediapipe as mp
from mediapipe.tasks import python as mp_tasks
from mediapipe.tasks.python import vision

import run_dynamic_control as dmc

MEDIA_IMG = os.path.join(REPO, "gesture_media", "images")
FIXTURE = os.path.join(REPO, "gesture_media", "user_clip", "fixtures", "landmarks.json")
MODEL = os.path.join(ROOT, "assets", "gesture_recognizer.task")
FPS = 30.0
W, H = 960, 540
SW, SH = 2560, 1440
IMG_NAMES = ("pinch", "closed_fist", "open_palm", "victory", "two_fingers", "thumb_up")


def letterbox(img):
    """等比缩放到高度 540 后居中贴到 960x540 画布（保持几何比例，与真实帧坐标系一致）。"""
    h0, w0 = img.shape[:2]
    scale = min(W / w0, H / h0)
    nw, nh = int(round(w0 * scale)), int(round(h0 * scale))
    resized = cv2.resize(img, (nw, nh), interpolation=cv2.INTER_AREA)
    canvas = np.zeros((H, W, 3), dtype=resized.dtype)
    ox, oy = (W - nw) // 2, (H - nh) // 2
    canvas[oy:oy + nh, ox:ox + nw] = resized
    return canvas


def load_images():
    """优先从本地图片提取关键点；图片不存在（如 CI）时用仓库内 fixture。"""
    paths = {n: os.path.join(MEDIA_IMG, n + ".jpg") for n in IMG_NAMES}
    use_fixture = bool(os.environ.get("GESTURE_USE_LANDMARK_FIXTURE")) or not all(
        os.path.isfile(p) for p in paths.values())
    if use_fixture:
        with open(FIXTURE, encoding="utf-8") as f:
            data = json.load(f)["letterbox_960x540"]
        return {n: [tuple(p) for p in data[n]] for n in IMG_NAMES}
    opts = vision.GestureRecognizerOptions(
        base_options=mp_tasks.BaseOptions(model_asset_path=MODEL),
        running_mode=vision.RunningMode.IMAGE, num_hands=1,
        min_hand_detection_confidence=0.5, min_hand_presence_confidence=0.5)
    rec = vision.GestureRecognizer.create_from_options(opts)
    out = {}
    for name in IMG_NAMES:
        img = cv2.imread(paths[name])
        img = letterbox(img)
        rgb = cv2.cvtColor(img, cv2.COLOR_BGR2RGB)
        res = rec.recognize(mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb))
        assert res.hand_landmarks, name
        out[name] = [(float(p.x), float(p.y), float(p.z)) for p in res.hand_landmarks[0]]
    try:
        rec.close()
    except Exception:
        pass
    return out


class Seq:
    def __init__(self, five_pinch=True):
        self.backend = dmc.DryRunBackend(SW, SH)
        self.ctrl = dmc.DynamicMouseController(self.backend, SW, SH)
        self.ctrl.FIVE_PINCH_ENABLED = five_pinch
        self.ctrl.set_frame_size(W, H)
        self.t = 0.0
        self.log = []

    def feed(self, lms, n=1, dx=0.0, dy=0.0, gesture="None"):
        """连续喂 n 帧；dx/dy 为每帧累计平移（第 i 帧平移 i*dx）。"""
        for i in range(1, n + 1):
            lm = ([(x + dx * i, y + dy * i, z) for x, y, z in lms] if lms is not None else None)
            info = {"gesture": gesture, "score": 0.0, "landmarks": lm}
            self.ctrl.update(info, int(round(self.t * 1000)))
            self.log.append({"t": round(self.t, 3), "raw": self.ctrl.raw_pose,
                             "stable": self.ctrl.stable_pose, "drag": self.ctrl._drag_active,
                             "x": round(self.ctrl.x, 1), "y": round(self.ctrl.y, 1)})
            self.t += 1.0 / FPS

    def dcount(self, k):
        return int(self.backend.counts.get(k, 0))


def acts(ctrl, name):
    return [a for a in ctrl.action_log if a["action"] == name]


fails = []


def check(name, cond, detail=""):
    print(("  PASS " if cond else "  FAIL ") + name + (" | " + detail if detail else ""))
    if not cond:
        fails.append(name)


def main():
    LM = load_images()

    # ---- T1: 张开手掌不触发 ----
    s = Seq(); s.feed(LM["open_palm"], 15)
    check("T1 open_palm 不触发拖动", s.dcount("left_down") == 0 and not s.ctrl._drag_active,
          f"raw_dist={sorted(set(r['raw'] for r in s.log))}")
    # ---- T2: 握拳不触发 ----
    s = Seq(); s.feed(LM["closed_fist"], 15)
    check("T2 closed_fist 不触发拖动", s.dcount("left_down") == 0 and not s.ctrl._drag_active,
          f"raw_dist={sorted(set(r['raw'] for r in s.log))}")

    # ---- T3/T4/T5: 捏合 → 拖动 → 移动 → 抖动宽限 → 松开 ----
    s = Seq()
    s.feed(LM["open_palm"], 8)
    s.feed(LM["pinch"], 10)
    st = s.ctrl.stable_pose
    check("T3 五指捏合稳定进入 + 左键按下", st == "five_pinch" and s.dcount("left_down") == 1
          and s.ctrl._drag_active, f"stable={st} left_down={s.dcount('left_down')}")
    x0, y0 = s.ctrl.x, s.ctrl.y
    s.feed(LM["pinch"], 12, dx=0.012)
    moved = s.ctrl.x - x0
    check("T4 拖动中光标跟手右移", moved > 100 and abs(s.ctrl.y - y0) < 1.0,
          f"dx={moved:.1f}px (y变化={s.ctrl.y - y0:.1f})")
    # 抖动：张开手掌 2 帧（宽限内），再恢复
    s.feed(LM["open_palm"], 2)
    still = s.ctrl._drag_active and s.dcount("left_up") == 0
    s.feed(LM["pinch"], 2)
    check("T5 抖动 2 帧不抬键、恢复后不重复按下", still and s.ctrl._drag_active
          and s.dcount("left_down") == 1 and s.dcount("left_up") == 0,
          f"active={s.ctrl._drag_active} down={s.dcount('left_down')} up={s.dcount('left_up')}")
    # 松开
    s.feed(LM["open_palm"], 6)
    check("T5b 松开（张开手掌）后抬键", (not s.ctrl._drag_active) and s.dcount("left_up") == 1
          and s.dcount("left_down") == 1, f"stable={s.ctrl.stable_pose} up={s.dcount('left_up')}")
    de = acts(s.ctrl, "drag_end")
    check("T5c drag_end 记录 reason=released", len(de) == 1 and de[0].get("reason") == "released",
          str(de))

    # ---- T6: 快速捏一下 = 按下+抬起（单击） ----
    s = Seq()
    s.feed(LM["open_palm"], 6)
    s.feed(LM["pinch"], 2)
    s.feed(LM["open_palm"], 8)
    check("T6 快速捏一下 = 按下+抬起", s.dcount("left_down") == 1 and s.dcount("left_up") == 1
          and (not s.ctrl._drag_active),
          f"down={s.dcount('left_down')} up={s.dcount('left_up')} move={s.backend.move_count}")

    # ---- T7: 拖动中手离开画面（lms=None）→ 立即抬键 ----
    s = Seq()
    s.feed(LM["pinch"], 8)
    assert s.ctrl._drag_active
    s.feed(None, 4)
    check("T7 手离开画面 → 抬键", (not s.ctrl._drag_active) and s.dcount("left_up") == 1,
          f"up={s.dcount('left_up')} stable={s.ctrl.stable_pose}")

    # ---- T8: FIVE_PINCH_ENABLED=False 保留旧行为 ----
    s = Seq(five_pinch=False)
    s.feed(LM["pinch"], 12)
    raws = sorted(set(r["raw"] for r in s.log))
    check("T8 --no-five-pinch 不触发拖动（旧行为 raw=pinch）", s.dcount("left_down") == 0
          and "five_pinch" not in raws, f"raws={raws} stable={s.ctrl.stable_pose}")

    # ---- T9: 拖动中换成握拳 → 宽限后抬键；握拳不触发新拖动 ----
    s = Seq()
    s.feed(LM["pinch"], 8)
    assert s.ctrl._drag_active
    s.feed(LM["closed_fist"], 15)
    check("T9 拖动中换握拳 → 抬键且不新起拖动", (not s.ctrl._drag_active) and s.dcount("left_up") == 1
          and s.dcount("left_down") == 1, f"down={s.dcount('left_down')} up={s.dcount('left_up')}")

    # ---- T10: 拖动中不会触发捏合移动（两路互斥） ----
    s = Seq()
    s.feed(LM["pinch"], 8, dx=0.01)
    check("T10 五指捏合期间不进入 pinch 指针移动", s.ctrl._pinch_smooth is None
          and all(r["stable"] != "pinch" for r in s.log), f"stable={s.ctrl.stable_pose}")

    print("\n===== 汇总 =====")
    for k in ("T1 open_palm 不触发拖动",):
        pass
    print("FAILS:", fails if fails else "无（全部通过）")
    json.dump({"fails": fails}, open(os.path.join(HERE,
                                                  "test_five_pinch_result.json"), "w", encoding="utf-8"),
              ensure_ascii=False)
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()