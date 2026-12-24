# -*- coding: utf-8 -*-
"""剪刀手（Victory）灵敏度修复：状态机仿真测试（DryRunBackend，不注入真实鼠标事件）。

背景（实机 25 分钟日志）：
  - 内置分类器做 V 手势时约 2/3 帧标签是 None（Victory 225 帧 vs V 几何 681 帧）；
  - 旧逻辑只看标签跳变那一帧是否 allowed：跳变帧若处于双指宽限（allowed=False）或冷却中，
    这次点击会被永久吞掉（41 个 V 保持段里 21 个没点）。
修复：
  1) 标签 None + V 关键点几何成立 → 按 Victory 参与去抖/点击；
  2) 双指占位豁免（VICTORY_TRUST_LABEL）：内置标签明确是 Victory 且 V 几何通过时，即使动态层还占着
     two_finger（滚完直接换 V，稳定态 KEEP 门限 2.05 把 1.8~2.0 张角的剪刀手算成双指），也允许左键单击；
     只靠 None+V 几何不豁免（双指滚动保持段也满足 V 几何，会误点）；
  3) 点击“待发锁存”：跳变帧条件不满足先挂起，allowed 恢复且过冷却立即点；一次按住只点一次，
     连续无 V 证据 ≥ CLICK_REARM_S 后可再次触发。
"""
import os, sys, json
import cv2
import mediapipe as mp
from mediapipe.tasks import python as mp_tasks
from mediapipe.tasks.python import vision

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))
ROOT = os.path.join(REPO, "mediapipe_demo")
IMG_DIR = os.path.join(REPO, "gesture_media", "images")
FIXTURE = os.path.join(REPO, "gesture_media", "user_clip", "fixtures", "landmarks.json")
sys.path.insert(0, ROOT)
os.chdir(ROOT)
import run_dynamic_control as dmc

FPS = 30.0
NAMES = ("victory", "two_fingers", "open_palm", "closed_fist", "pointing_up",
         "iloveyou", "thumb_up", "thumb_down", "pinch")


def load_landmarks():
    """优先从本地图片提取关键点；图片不存在（如 CI）时用仓库内 fixture。"""
    paths = {n: os.path.join(IMG_DIR, n + ".jpg") for n in NAMES}
    use_fixture = bool(os.environ.get("GESTURE_USE_LANDMARK_FIXTURE")) or not all(
        os.path.isfile(p) for p in paths.values())
    if not use_fixture:
        opts = vision.GestureRecognizerOptions(
            base_options=mp_tasks.BaseOptions(model_asset_path=os.path.join(ROOT, "assets", "gesture_recognizer.task")),
            running_mode=vision.RunningMode.IMAGE, num_hands=1,
            min_hand_detection_confidence=0.5, min_hand_presence_confidence=0.5)
        rec = vision.GestureRecognizer.create_from_options(opts)
        lms, builtin = {}, {}
        for name in NAMES:
            img = cv2.imread(paths[name])
            res = rec.recognize(mp.Image(image_format=mp.ImageFormat.SRGB, data=cv2.cvtColor(img, cv2.COLOR_BGR2RGB)))
            lms[name] = [(float(p.x), float(p.y), float(p.z)) for p in res.hand_landmarks[0]]
            builtin[name] = res.gestures[0][0].category_name if res.gestures else "None"
        return lms, builtin
    with open(FIXTURE, encoding="utf-8") as f:
        data = json.load(f)
    lms = {n: [tuple(p) for p in data["raw"][n]] for n in NAMES}
    builtin = {n: data["builtin"].get(n, "None") for n in NAMES}
    return lms, builtin


LMS, BUILTIN = load_landmarks()

V_LM = LMS["victory"]
TWO_LM = LMS["two_fingers"]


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


print("素材内置标签:", BUILTIN)

# T1 标签 None + victory 关键点（真实 V 几何）→ 几何补位 Victory，左键单击 1 次
s = Seq()
s.feed("None", 3)
s.feed("None", 12, lms=V_LM)
acts = [a for a in s.ctrl.action_log if a["action"] in ("left_click", "right_click")]
check("T1 标签 None + V 几何 → 左键单击 1 次",
      s.c("left_click") == 1 and s.c("right_click") == 0 and s.ctrl.static_gesture == "Victory"
      and len(acts) == 1 and acts[0].get("gesture") == "Victory",
      f"left={s.c('left_click')} right={s.c('right_click')} static={s.ctrl.static_gesture} acts={acts}")

# T2 同样的 V 几何持续按住 40 帧（1.33s）→ 只点一次，不连点
s = Seq()
s.feed("None", 3)
s.feed("None", 40, lms=V_LM)
check("T2 V 几何按住 40 帧 → 只点 1 次", s.c("left_click") == 1,
      f"left={s.c('left_click')} static={s.ctrl.static_gesture}")

# T3 其它非 V 手势的关键点（标签 None）不应误触左键；iloveyou 几何补位只右键（设计行为，见手背漏标签补位）
s = Seq()
s.feed("None", 3)
other_left = 0
other_right = 0
for nm in ("open_palm", "closed_fist", "pointing_up", "thumb_up", "thumb_down",
           "two_fingers", "pinch"):
    l0, r0 = s.c("left_click"), s.c("right_click")
    s.feed("None", 10, lms=LMS[nm])
    s.feed("None", 14)  # 松开，让状态回 None 并超过重武装窗口
    other_left += s.c("left_click") - l0
    other_right += s.c("right_click") - r0
l0, r0 = s.c("left_click"), s.c("right_click")
s.feed("None", 12, lms=LMS["iloveyou"])
s.feed("None", 14)
il_left = s.c("left_click") - l0
il_right = s.c("right_click") - r0
check("T3 非 V 非我爱你手势不误触点击；iloveyou 标签 None 时几何补位只右键 1 次、不误点左键",
      other_left == 0 and other_right == 0 and il_left == 0 and il_right == 1
      and s.c("left_click") == 0 and s.c("right_click") == 1,
      f"other_l/r={other_left}/{other_right} il_l/r={il_left}/{il_right} static={s.ctrl.static_gesture}")

# T4 连续两次剪刀手：V 6 帧 → 松手（无手）10 帧 → V 6 帧 → 左键 2 次
s = Seq()
s.feed("None", 3)
s.feed("None", 6, lms=V_LM)
s.feed("None", 10, lms=None)
s.feed("None", 6, lms=V_LM)
check("T4 连续两次剪刀手（中间松手 0.33s）→ 左键 2 次", s.c("left_click") == 2,
      f"left={s.c('left_click')} acts={[a['action'] for a in s.ctrl.action_log if 'click' in a['action']]}")

# T5 修复“跳变帧被吞”：先双指并拢稳定（two_finger 宽限 10 帧内 allowed=False），
#    同时切到 Victory 标签 + V 关键点 → 旧逻辑会丢点击，新逻辑应在宽限结束后补点 1 次
s = Seq()
s.feed("None", 3)
s.feed("None", 8, lms=TWO_LM)      # 双指稳定
stable_before = s.ctrl.stable_pose
s.feed("Victory", 16, lms=V_LM)    # 前 ~10 帧处于 two_finger 宽限期（allowed=False）
check("T5 双指宽限期内的 Victory 跳变不丢点击（延后补点 1 次）",
      stable_before == "two_finger" and s.c("left_click") == 1 and s.c("right_click") == 0,
      f"stable_before={stable_before} left={s.c('left_click')} right={s.c('right_click')} "
      f"stable_now={s.ctrl.stable_pose}")

# T6 动态手势仍在占用（stable=two_finger 且 raw=two_finger）时不点
s = Seq()
s.feed("None", 3)
s.feed("ILoveYou", 12, lms=TWO_LM)
check("T6 双指占用期间不触发右键/左键", s.c("right_click") == 0 and s.c("left_click") == 0,
      f"right={s.c('right_click')} left={s.c('left_click')} stable={s.ctrl.stable_pose}")

# T7 仅内置标签 Victory（无关键点，兼容旧测试/无手帧）仍点 1 次
s = Seq()
s.feed("None", 3)
s.feed("Victory", 8, lms=None)
check("T7 仅 Victory 标签（无关键点）仍左键 1 次", s.c("left_click") == 1,
      f"left={s.c('left_click')}")

# T8 我爱你手势（ILoveYou 标签 + 关键点几何）仍为右键 1 次、不会变左键；无关键点时被几何门限拦截
s = Seq()
s.feed("None", 3)
s.feed("ILoveYou", 12, lms=LMS["iloveyou"])
s_gate = Seq()
s_gate.feed("None", 3)
s_gate.feed("ILoveYou", 12, lms=None)
check("T8 ILoveYou 带几何仍右键 1 次，无几何标签误报被拦截",
      s.c("right_click") == 1 and s.c("left_click") == 0
      and s_gate.c("right_click") == 0 and s_gate.c("left_click") == 0,
      f"right={s.c('right_click')} left={s.c('left_click')} gate_right={s_gate.c('right_click')}")

# T9 几何阈值自检：victory 样图 9 项全过；其余 8 张图 0 项通过
ctrl = dmc.DynamicMouseController(dmc.DryRunBackend(1920, 1080), 1920, 1080)
ctrl.set_frame_size(960, 540)
res = {}
for nm, lms in LMS.items():
    raw, m = ctrl.detect_pose(lms)
    res[nm] = (ctrl._victory_geometry(m), raw)
other_pass = [nm for nm in res if nm != "victory" and res[nm][0]]
check("T9 V 几何：victory 通过，其余 8 张图 0 通过",
      res["victory"][0] and not other_pass,
      f"victory={res['victory']} others_pass={other_pass} raw={ {k: v[1] for k, v in res.items()} }")

# T10 关闭补位开关（VICTORY_GATE_ENABLED=False）→ 标签 None + V 几何不触发（可回退）
s = Seq()
s.ctrl.VICTORY_GATE_ENABLED = False
s.feed("None", 3)
s.feed("None", 12, lms=V_LM)
check("T10 关闭 VICTORY_GATE_ENABLED 后几何补位不生效", s.c("left_click") == 0,
      f"left={s.c('left_click')} static={s.ctrl.static_gesture}")

# ==== 双指占位豁免（VICTORY_TRUST_LABEL）：宽张角剪刀手（落进 two_finger KEEP 门限 1.75~2.05） ====
# 用真实 victory 关键点把食/中指指尖朝中点收拢到 k=0.60（sepR≈1.87）：稳定态 None 时 raw=None，
# 已进入 two_finger 稳定态时（KEEP 2.05）raw=two_finger —— 正是实机 722.0~722.7 段 16 帧 Victory 被挡的场景
_k = 0.60
_mid = ((V_LM[8][0] + V_LM[12][0]) / 2, (V_LM[8][1] + V_LM[12][1]) / 2, (V_LM[8][2] + V_LM[12][2]) / 2)
V_KEEP_LM = list(V_LM)
for _i in (8, 12):
    V_KEEP_LM[_i] = tuple(_mid[j] + (V_LM[_i][j] - _mid[j]) * _k for j in range(3))
_probe = dmc.DynamicMouseController(dmc.DryRunBackend(1920, 1080), 1920, 1080)
_probe.set_frame_size(960, 540)
_probe.stable_pose = "two_finger"
_raw_keep, _m_keep = _probe.detect_pose(V_KEEP_LM)
_probe.stable_pose = "None"
_raw_idle, _ = _probe.detect_pose(V_KEEP_LM)
print("宽张角 V：sepR=%.2f raw(空闲)=%s raw(双指稳定态)=%s vgeo=%s" % (
    _m_keep["sep_ratio"], _raw_idle, _raw_keep, _probe._victory_geometry(_m_keep)))

# T11 双指稳定态 + Victory 标签 + V 几何（raw 仍为 two_finger、allowed=False）→ 豁免左键 1 次
s = Seq()
s.feed("None", 3)
s.feed("None", 8, lms=TWO_LM)               # 先进入 two_finger 稳定态
assert s.ctrl.stable_pose == "two_finger"
s.feed("Victory", 14, lms=V_KEEP_LM)        # 滚完直接换 V：stable 仍 two_finger（KEEP 2.05）
check("T11 双指占位 + Victory 标签 + V 几何 → 豁免左键 1 次",
      _raw_keep == "two_finger" and s.ctrl.stable_pose == "two_finger"
      and s.c("left_click") == 1 and s.c("right_click") == 0,
      f"left={s.c('left_click')} stable={s.ctrl.stable_pose} static={s.ctrl.static_gesture}")

# T12 同上但关闭 VICTORY_TRUST_LABEL → 不点（对照，确认开关可回退）
s = Seq()
s.ctrl.VICTORY_TRUST_LABEL = False
s.feed("None", 3)
s.feed("None", 8, lms=TWO_LM)
s.feed("Victory", 14, lms=V_KEEP_LM)
check("T12 关闭 VICTORY_TRUST_LABEL 后双指占位不豁免（不点）", s.c("left_click") == 0,
      f"left={s.c('left_click')} stable={s.ctrl.stable_pose}")

# T13 双指占位时只有“None + V 几何”（没有 Victory 标签）→ 不豁免（避免双指滚动保持段误点）
s = Seq()
s.feed("None", 3)
s.feed("None", 8, lms=TWO_LM)
s.feed("None", 14, lms=V_KEEP_LM)
check("T13 双指占位 + 仅 None+V 几何 → 不误点左键", s.c("left_click") == 0,
      f"left={s.c('left_click')} stable={s.ctrl.stable_pose} static={s.ctrl.static_gesture}")

print("\n===== 汇总 =====")
print("FAILS:", fails if fails else "无（全部通过）")
json.dump({"fails": fails, "builtin": BUILTIN,
           "victory_geo": {k: bool(v[0]) for k, v in res.items()}},
          open(os.path.join(HERE, "test_victory_sensitivity_result.json"), "w", encoding="utf-8"),
          ensure_ascii=False, indent=1)
sys.exit(1 if fails else 0)