# -*- coding: utf-8 -*-
"""我爱你手势（ILoveYou）= 右键单击：状态机仿真测试（DryRunBackend，不注入真实鼠标事件）。"""
import os, sys, json
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))
ROOT = os.path.join(REPO, "mediapipe_demo")
IMG_DIR = os.path.join(REPO, "gesture_media", "images")
FIXTURE = os.path.join(REPO, "gesture_media", "user_clip", "fixtures", "landmarks.json")
sys.path.insert(0, ROOT)
os.chdir(ROOT)
import run_dynamic_control as dmc

FPS = 30.0
NAMES = ("victory", "two_fingers", "iloveyou")


def load_samples():
    """加载 iloveyou / victory / two_fingers 的真实关键点（图片缺失或指定 fixture 时用仓库内 fixture）。"""
    paths = {n: os.path.join(IMG_DIR, n + ".jpg") for n in NAMES}
    use_fixture = bool(os.environ.get("GESTURE_USE_LANDMARK_FIXTURE")) or not all(
        os.path.isfile(p) for p in paths.values())
    if not use_fixture:
        import cv2
        import mediapipe as mp
        from mediapipe.tasks import python as mp_tasks
        from mediapipe.tasks.python import vision
        opts = vision.GestureRecognizerOptions(
            base_options=mp_tasks.BaseOptions(model_asset_path=os.path.join(ROOT, "assets", "gesture_recognizer.task")),
            running_mode=vision.RunningMode.IMAGE, num_hands=1,
            min_hand_detection_confidence=0.5, min_hand_presence_confidence=0.5)
        rec = vision.GestureRecognizer.create_from_options(opts)
        out = {}
        for name in NAMES:
            img = cv2.imread(paths[name])
            res = rec.recognize(mp.Image(image_format=mp.ImageFormat.SRGB, data=cv2.cvtColor(img, cv2.COLOR_BGR2RGB)))
            out[name] = [(float(p.x), float(p.y), float(p.z)) for p in res.hand_landmarks[0]]
        return out
    with open(FIXTURE, encoding="utf-8") as f:
        data = json.load(f)
    return {n: [tuple(p) for p in data["raw"][n]] for n in NAMES}


SAMPLES = load_samples()
IL_LM = SAMPLES["iloveyou"]
V_LM = SAMPLES["victory"]
TWO_LM = SAMPLES["two_fingers"]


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


# T1 我爱你手势（标签 + 真实关键点几何）按住 12 帧 → 只触发 1 次右键单击（不连点），不触发左键
s = Seq()
s.feed("None", 3)
s.feed("ILoveYou", 12, lms=IL_LM)
acts = [a for a in s.ctrl.action_log if a["action"] in ("left_click", "right_click")]
check("T1 ILoveYou 按住 → 右键单击 1 次", s.c("right_click") == 1 and s.c("left_click") == 0
      and len(acts) == 1 and acts[0]["action"] == "right_click" and acts[0]["gesture"] == "ILoveYou",
      f"right={s.c('right_click')} left={s.c('left_click')} acts={acts} click_counts={dict(s.ctrl.click_counts)}")
check("T1b static_gesture=ILoveYou / last_clicked_gesture=ILoveYou",
      s.ctrl.static_gesture == "ILoveYou" and s.ctrl.last_clicked_gesture == "ILoveYou",
      f"static={s.ctrl.static_gesture} last={s.ctrl.last_clicked_gesture}")

# T2 切回 None 再切 Victory → 左键单击 1 次（右键计数不变）
s.feed("None", 10)
s.feed("Victory", 10, lms=V_LM)
check("T2 Victory → 左键单击 1 次（右键不变）", s.c("left_click") == 1 and s.c("right_click") == 1
      and s.ctrl.last_clicked_gesture == "Victory",
      f"right={s.c('right_click')} left={s.c('left_click')} last={s.ctrl.last_clicked_gesture}")

# T3 冷却期内（0.35s）从 Victory 立刻切 ILoveYou → 不触发右键（冷却过后再切回一次仍能正常点，证明是冷却拦截而非漏检）
s_cd = Seq()
s_cd.feed("None", 4)
s_cd.feed("Victory", 3, lms=V_LM)   # Victory 去抖 2 帧：第 2 帧即触发左键，点击后仅过去 1 帧
t_before = s_cd.c("right_click")
l_before = s_cd.c("left_click")
s_cd.feed("ILoveYou", 5, lms=IL_LM)   # 距上次左键点击仅 ~0.2s（< 0.35s 冷却）
check("T3 冷却期内切换手势不连点（右键未增加）",
      s_cd.c("right_click") == t_before and l_before == 1 and s_cd.c("left_click") == 1,
      f"right {t_before} -> {s_cd.c('right_click')} left={s_cd.c('left_click')}")
s_cd.feed("None", 14)                # 松开超过重武装窗口且超过冷却
s_cd.feed("ILoveYou", 6, lms=IL_LM)
check("T3b 冷却结束后再切 ILoveYou 正常右键 1 次",
      s_cd.c("right_click") == 1 and s_cd.c("left_click") == 1,
      f"right={s_cd.c('right_click')} left={s_cd.c('left_click')}")

# T4 动态手势占用（双指并拢稳定中，内置标签却给 ILoveYou）时不触发右键
s2 = Seq()
s2.feed("None", 3)
s2.feed("ILoveYou", 12, lms=TWO_LM)
check("T4 动态手势占用时不触发右键", s2.c("right_click") == 0 and s2.ctrl.stable_pose != "ILoveYou",
      f"right={s2.c('right_click')} stable={s2.ctrl.stable_pose}")

# T5 只闪 1 帧 ILoveYou（去抖 2 帧）不触发
s3 = Seq()
s3.feed("None", 3)
s3.feed("ILoveYou", 1, lms=IL_LM)
s3.feed("None", 4)
check("T5 单帧闪现 ILoveYou 不触发", s3.c("right_click") == 0, f"right={s3.c('right_click')}")

# T6 ILoveYou 只触发 right_click，backend 没有 left 动作、没有按下残留
check("T6 无左键动作 / 无按下残留", s.c("left_down") == 0 and s.c("left_up") == 0
      and not s.backend.left_down_active,
      f"left_down={s.c('left_down')} left_up={s.c('left_up')}")

# T7 几何门限：ILoveYou 标签但无关键点或关键点是其它手型时，不误触右键（防手背/误标签误点）
s_g1 = Seq()
s_g1.feed("None", 4)
s_g1.feed("ILoveYou", 12, lms=None)
s_g2 = Seq()
s_g2.feed("None", 4)
s_g2.feed("ILoveYou", 12, lms=V_LM)
check("T7 ILoveYou 标签无匹配几何（无关键点 / 剪刀手关键点）→ 被门限拦截不点右键",
      s_g1.c("right_click") == 0 and s_g2.c("right_click") == 0
      and s_g1.c("left_click") == 0 and s_g2.c("left_click") == 0,
      f"no_lms_right={s_g1.c('right_click')} wrong_lms_right={s_g2.c('right_click')}")

# T8 手背朝镜头导致内置标签漏成 None，但 ILoveYou 几何明确 → 几何补位仍只右键 1 次
s_bf = Seq()
s_bf.feed("None", 4)
s_bf.feed("None", 12, lms=IL_LM)
check("T8 标签 None + ILoveYou 几何 → 几何补位右键 1 次（不点左键）",
      s_bf.c("right_click") == 1 and s_bf.c("left_click") == 0,
      f"right={s_bf.c('right_click')} left={s_bf.c('left_click')}")

print("\n===== 汇总 =====")
print("FAILS:", fails if fails else "无（全部通过）")
json.dump({"fails": fails}, open(os.path.join(HERE, "test_iloveyou_right_click_result.json"), "w",
                                  encoding="utf-8"), ensure_ascii=False)
sys.exit(1 if fails else 0)
