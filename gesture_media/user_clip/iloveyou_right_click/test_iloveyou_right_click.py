# -*- coding: utf-8 -*-
"""我爱你手势（ILoveYou）= 右键单击：状态机仿真测试（DryRunBackend，不注入真实鼠标事件）。"""
import os, sys, json
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))
ROOT = os.path.join(REPO, "mediapipe_demo")
TWO_IMG = os.path.join(REPO, "gesture_media", "images", "two_fingers.jpg")
FIXTURE = os.path.join(REPO, "gesture_media", "user_clip", "fixtures", "landmarks.json")
sys.path.insert(0, ROOT)
os.chdir(ROOT)
import run_dynamic_control as dmc

FPS = 30.0


class Seq:
    def __init__(self):
        self.backend = dmc.DryRunBackend(2560, 1440)
        self.ctrl = dmc.DynamicMouseController(self.backend, 2560, 1440)
        self.ctrl.set_frame_size(960, 540)
        self.t = 0.0

    def feed(self, gesture, n=1, score=0.9, lms=None):
        for _ in range(n):
            info = {"gesture": gesture, "score": score, "landmarks": lms}
            self.ctrl.update(info, int(round(self.t * 1000)))
            self.t += 1.0 / FPS

    def c(self, k):
        return int(self.backend.counts.get(k, 0))


fails = []


def check(name, cond, detail=""):
    print(("  PASS " if cond else "  FAIL ") + name + (" | " + detail if detail else ""))
    if not cond:
        fails.append(name)


# T1 我爱你手势按住 12 帧 → 只触发 1 次右键单击（不连点），不触发左键
s = Seq()
s.feed("None", 3)
s.feed("ILoveYou", 12)
acts = [a for a in s.ctrl.action_log if a["action"] in ("left_click", "right_click")]
check("T1 ILoveYou 按住 → 右键单击 1 次", s.c("right_click") == 1 and s.c("left_click") == 0
      and len(acts) == 1 and acts[0]["action"] == "right_click" and acts[0]["gesture"] == "ILoveYou",
      f"right={s.c('right_click')} left={s.c('left_click')} acts={acts} click_counts={dict(s.ctrl.click_counts)}")
check("T1b static_gesture=ILoveYou / last_clicked_gesture=ILoveYou",
      s.ctrl.static_gesture == "ILoveYou" and s.ctrl.last_clicked_gesture == "ILoveYou",
      f"static={s.ctrl.static_gesture} last={s.ctrl.last_clicked_gesture}")

# T2 切回 None 再切 Victory → 左键单击 1 次（右键计数不变）
s.feed("None", 4)
s.feed("Victory", 8)
check("T2 Victory → 左键单击 1 次（右键不变）", s.c("left_click") == 1 and s.c("right_click") == 1
      and s.ctrl.last_clicked_gesture == "Victory",
      f"right={s.c('right_click')} left={s.c('left_click')} last={s.ctrl.last_clicked_gesture}")

# T3 冷却期内（0.35s）从 Victory 立刻切 ILoveYou → 不触发右键
s.feed("None", 3)
s.feed("Victory", 4)       # 这次 Victory 因冷却/或首次?
t_before = s.c("right_click")
s.feed("ILoveYou", 4)      # 与上一次点击间隔 < 0.35s
check("T3 冷却期内切换手势不连点（右键未增加）", s.c("right_click") == t_before,
      f"right {t_before} -> {s.c('right_click')}")

# T4 动态手势占用（双指并拢稳定中，内置标签却给 ILoveYou）时不触发右键
if os.environ.get("GESTURE_USE_LANDMARK_FIXTURE") or not os.path.isfile(TWO_IMG):
    with open(FIXTURE, encoding="utf-8") as f:
        TWO_LM = [tuple(p) for p in json.load(f)["raw"]["two_fingers"]]
else:
    import cv2
    import mediapipe as mp
    from mediapipe.tasks import python as mp_tasks
    from mediapipe.tasks.python import vision
    _opts = vision.GestureRecognizerOptions(
        base_options=mp_tasks.BaseOptions(model_asset_path=os.path.join(ROOT, "assets", "gesture_recognizer.task")),
        running_mode=vision.RunningMode.IMAGE, num_hands=1,
        min_hand_detection_confidence=0.5, min_hand_presence_confidence=0.5)
    _rec = vision.GestureRecognizer.create_from_options(_opts)
    _img = cv2.imread(TWO_IMG)
    _res = _rec.recognize(mp.Image(image_format=mp.ImageFormat.SRGB, data=cv2.cvtColor(_img, cv2.COLOR_BGR2RGB)))
    TWO_LM = [(float(p.x), float(p.y), float(p.z)) for p in _res.hand_landmarks[0]]
s2 = Seq()
s2.feed("None", 3)
s2.feed("ILoveYou", 12, lms=TWO_LM)
check("T4 动态手势占用时不触发右键", s2.c("right_click") == 0 and s2.ctrl.stable_pose != "ILoveYou",
      f"right={s2.c('right_click')} stable={s2.ctrl.stable_pose}")

# T5 只闪 1 帧 ILoveYou（去抖 2 帧）不触发
s3 = Seq()
s3.feed("None", 3)
s3.feed("ILoveYou", 1)
s3.feed("None", 4)
check("T5 单帧闪现 ILoveYou 不触发", s3.c("right_click") == 0, f"right={s3.c('right_click')}")

# T6 ILoveYou 只触发 right_click，backend 没有 left 动作、没有按下残留
check("T6 无左键动作 / 无按下残留", s.c("left_down") == 0 and s.c("left_up") == 0
      and not s.backend.left_down_active,
      f"left_down={s.c('left_down')} left_up={s.c('left_up')}")

print("\n===== 汇总 =====")
print("FAILS:", fails if fails else "无（全部通过）")
json.dump({"fails": fails}, open(os.path.join(HERE, "test_iloveyou_right_click_result.json"), "w",
                                  encoding="utf-8"), ensure_ascii=False)
sys.exit(1 if fails else 0)