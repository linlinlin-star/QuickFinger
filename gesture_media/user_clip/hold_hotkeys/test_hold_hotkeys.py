# -*- coding: utf-8 -*-
"""静态手势长按 3 秒 → 系统快捷键（Open_Palm=Win+Tab，Closed_Fist=Win+D）状态机仿真测试（DryRunBackend）。"""
import os, sys, json
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))
ROOT = os.path.join(REPO, "mediapipe_demo")
TWO_IMG = os.path.join(REPO, "gesture_media", "images", "two_fingers.jpg")
FIXTURE = os.path.join(REPO, "gesture_media", "user_clip", "fixtures", "landmarks.json")
sys.path.insert(0, ROOT)
os.chdir(ROOT)
import cv2
import mediapipe as mp
from mediapipe.tasks import python as mp_tasks
from mediapipe.tasks.python import vision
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

    def sec(self, s):
        return int(round(s * FPS))

    def c(self, k):
        return int(self.backend.counts.get(k, 0))


fails = []


def check(name, cond, detail=""):
    print(("  PASS " if cond else "  FAIL ") + name + (" | " + detail if detail else ""))
    if not cond:
        fails.append(name)


# H1/H2: Open_Palm 按 2.5s 不触发；继续按到 3.2s 触发 1 次 Win+Tab；继续按住 2s 不重复
s = Seq()
s.feed("None", 3)
s.feed("Open_Palm", s.sec(2.5))
check("H1 Open_Palm 按 2.5s 不触发", s.c("win_tab") == 0 and s.ctrl._hold_gesture == "Open_Palm"
      and not s.ctrl._hold_fired, f"win_tab={s.c('win_tab')} hold={s.ctrl._hold_gesture} prog={s.ctrl.hold_progress():.2f}")
p_mid = s.ctrl.hold_progress()
check("H1b 2.5s 时进度 ≈ 2.5/3（0.8~0.92）", 0.80 <= p_mid <= 0.92, f"progress={p_mid:.3f}")
s.feed("Open_Palm", s.sec(0.7))
check("H2 按满 3s 触发 1 次 Win+Tab", s.c("win_tab") == 1 and s.c("win_d") == 0
      and s.ctrl.last_hold_fire_gesture == "Open_Palm", f"win_tab={s.c('win_tab')} win_d={s.c('win_d')}")
s.feed("Open_Palm", s.sec(2.0))
check("H2b 触发后继续按住不重复触发", s.c("win_tab") == 1, f"win_tab={s.c('win_tab')}")
acts = [a for a in s.ctrl.action_log if a["action"] == "win_tab"]
check("H2c 动作日志 win_tab（gesture=Open_Palm）", len(acts) == 1 and acts[0].get("gesture") == "Open_Palm", str(acts))

# H3: 松开后重新按 3.2s → 第 2 次触发
s.feed("None", 5)
s.feed("Open_Palm", s.sec(3.2))
check("H3 松开后重新长按 → 第 2 次 Win+Tab", s.c("win_tab") == 2, f"win_tab={s.c('win_tab')}")

# H4: Closed_Fist 按 2.9s 不触发，松开取消；再按 3.2s → Win+D 1 次
s2 = Seq()
s2.feed("None", 3)
s2.feed("Closed_Fist", s2.sec(2.9))
check("H4 Closed_Fist 按 2.9s 不触发 Win+D", s2.c("win_d") == 0, f"win_d={s2.c('win_d')} prog={s2.ctrl.hold_progress():.2f}")
s2.feed("None", 5)
check("H4b 松开即取消计时（_hold_gesture=None, 进度 0）", s2.ctrl._hold_gesture is None and s2.ctrl.hold_progress() == 0.0,
      f"hold={s2.ctrl._hold_gesture}")
s2.feed("Closed_Fist", s2.sec(3.2))
check("H4c 重新长按 3s → Win+D 1 次（且不触发 Win+Tab）", s2.c("win_d") == 1 and s2.c("win_tab") == 0,
      f"win_d={s2.c('win_d')} win_tab={s2.c('win_tab')}")
s2.feed("Closed_Fist", s2.sec(1.5))
check("H4d 触发后继续按住不重复 Win+D", s2.c("win_d") == 1, f"win_d={s2.c('win_d')}")

# H5: 中途 2 帧 None 闪烁（去抖 3 帧才退出）不打断计时
s3 = Seq()
s3.feed("None", 3)
s3.feed("Open_Palm", s3.sec(1.5))
s3.feed("None", 2)
s3.feed("Open_Palm", s3.sec(1.6))
check("H5 中途 2 帧 None 闪烁不重置计时", s3.c("win_tab") == 1, f"win_tab={s3.c('win_tab')} hold={s3.ctrl._hold_gesture}")

# H6: 动态手势占用（双指）期间不计时；回到空闲后需重新按满 3s
if os.environ.get("GESTURE_USE_LANDMARK_FIXTURE") or not os.path.isfile(TWO_IMG):
    with open(FIXTURE, encoding="utf-8") as f:
        TWO_LM = [tuple(p) for p in json.load(f)["raw"]["two_fingers"]]
else:
    opts = vision.GestureRecognizerOptions(
        base_options=mp_tasks.BaseOptions(model_asset_path=os.path.join(ROOT, "assets", "gesture_recognizer.task")),
        running_mode=vision.RunningMode.IMAGE, num_hands=1,
        min_hand_detection_confidence=0.5, min_hand_presence_confidence=0.5)
    rec = vision.GestureRecognizer.create_from_options(opts)
    img = cv2.imread(TWO_IMG)
    res = rec.recognize(mp.Image(image_format=mp.ImageFormat.SRGB, data=cv2.cvtColor(img, cv2.COLOR_BGR2RGB)))
    TWO_LM = [(float(p.x), float(p.y), float(p.z)) for p in res.hand_landmarks[0]]
s4 = Seq()
s4.feed("None", 3)
s4.feed("Open_Palm", s4.sec(2.0))
s4.feed("Open_Palm", 10, lms=TWO_LM)      # 双指并拢关键点 → 动态手势占用
check("H6 动态手势占用 → 长按计时清零", s4.ctrl._hold_gesture is None and s4.c("win_tab") == 0
      and s4.ctrl.stable_pose == "two_finger", f"hold={s4.ctrl._hold_gesture} stable={s4.ctrl.stable_pose} win_tab={s4.c('win_tab')}")
s4.feed("Open_Palm", s4.sec(1.5))          # 回到空闲后重新按 1.5s（不够 3s）
check("H6b 回到空闲后 1.5s 不触发（重新计时）", s4.c("win_tab") == 0, f"win_tab={s4.c('win_tab')} hold={s4.ctrl._hold_gesture}")
s4.feed("Open_Palm", s4.sec(1.8))
check("H6c 再按满 3s → 触发 Win+Tab", s4.c("win_tab") == 1, f"win_tab={s4.c('win_tab')}")

# H7: 直接切换长按手势（Open_Palm → Closed_Fist）：计时从头算，不会把之前时间算给 Closed_Fist
s5 = Seq()
s5.feed("None", 3)
s5.feed("Open_Palm", s5.sec(2.0))
s5.feed("Closed_Fist", s5.sec(2.0))
check("H7 Open_Palm 2s 后切 Closed_Fist 2s → 都没触发", s5.c("win_tab") == 0 and s5.c("win_d") == 0,
      f"win_tab={s5.c('win_tab')} win_d={s5.c('win_d')} hold={s5.ctrl._hold_gesture}")
s5.feed("Closed_Fist", s5.sec(1.3))
check("H7b 继续按 Closed_Fist 满 3s → 只触发 Win+D", s5.c("win_d") == 1 and s5.c("win_tab") == 0,
      f"win_tab={s5.c('win_tab')} win_d={s5.c('win_d')}")

# H8: 其它静态手势（点赞 / 剪刀手 / 我爱你）不会触发长按快捷键
s6 = Seq()
s6.feed("None", 3)
for g in ("Thumb_Up", "Victory", "ILoveYou"):
    s6.feed(g, s6.sec(1.0))
    s6.feed("None", 5)
check("H8 其它静态手势不触发 win_tab/win_d", s6.c("win_tab") == 0 and s6.c("win_d") == 0,
      f"win_tab={s6.c('win_tab')} win_d={s6.c('win_d')}")

# H9: 后端接线检查（WinMouseBackend 有 win_tab/win_d + VK 常量，不实际发送按键）
ok = (hasattr(dmc.WinMouseBackend, "win_tab") and hasattr(dmc.WinMouseBackend, "win_d")
      and dmc.WinMouseBackend.VK_LWIN == 0x5B and dmc.WinMouseBackend.VK_TAB == 0x09
      and dmc.WinMouseBackend.VK_D == 0x44
      and dmc.DynamicMouseController.STATIC_HOLD_S == 3.0)
check("H9 WinMouseBackend win_tab/win_d + VK_LWIN/TAB/D 常量就位", ok, "ok" if ok else "missing")

# H10: 两个长按动作各自独立的保持时间（Open_Palm=4s、Closed_Fist=1.5s）
s7 = Seq()
s7.ctrl.OPEN_PALM_HOLD_S = 4.0
s7.ctrl.CLOSED_FIST_HOLD_S = 1.5
s7.feed("None", 3)
s7.feed("Open_Palm", s7.sec(3.3))
p_tab = s7.ctrl.hold_progress()
check("H10a Open_Palm 3.3s 未满 4s 不触发", s7.c("win_tab") == 0 and 0.75 <= p_tab <= 0.90,
      f"win_tab={s7.c('win_tab')} progress={p_tab:.3f}")
s7.feed("Open_Palm", s7.sec(0.9))
check("H10b Open_Palm 满 4s 触发 Win+Tab", s7.c("win_tab") == 1, f"win_tab={s7.c('win_tab')}")
s7.feed("None", 5)
s7.feed("Closed_Fist", s7.sec(1.2))
p_fist = s7.ctrl.hold_progress()
check("H10c Closed_Fist 1.2s 未满 1.5s 不触发", s7.c("win_d") == 0 and p_fist > 0.65,
      f"win_d={s7.c('win_d')} progress={p_fist:.3f}")
s7.feed("Closed_Fist", s7.sec(0.5))
check("H10d Closed_Fist 满 1.5s 触发 Win+D 且不影响 Win+Tab 计数",
      s7.c("win_d") == 1 and s7.c("win_tab") == 1,
      f"win_d={s7.c('win_d')} win_tab={s7.c('win_tab')}")

print("\n===== 汇总 =====")
print("FAILS:", fails if fails else "无（全部通过）")
json.dump({"fails": fails}, open(os.path.join(HERE, "test_hold_hotkeys_result.json"), "w", encoding="utf-8"),
          ensure_ascii=False)
sys.exit(1 if fails else 0)