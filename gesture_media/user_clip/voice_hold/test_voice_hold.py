# -*- coding: utf-8 -*-
"""四指语音输入「触发时间」状态机 + 控制面板滑块测试（DryRunBackend，不注入系统事件）。

- 触发时间 = 0（默认）：四指手势确认当帧立即发 Win+H 开启语音输入；
- 触发时间 > 0：连续保持满设定秒数才发 Win+H（0~3 秒，控制面板「语音输入」滑块）；
- 松开约 FOUR_FINGERS_RELEASE_S 后自动再发一次 Win+H 停止；
- 滑块默认 0、范围 0~3、持久化、应用到 controller.FOUR_FINGERS_HOLD_S。
"""
import os
import sys
import json
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))
ROOT = os.path.join(REPO, "mediapipe_demo")
sys.path.insert(0, ROOT)
os.chdir(ROOT)

import control_panel as cp          # noqa: E402
import run_dynamic_control as dmc   # noqa: E402

FPS = 30.0
FAILS = []


def check(name, ok, detail=""):
    print(f"  {'PASS' if ok else 'FAIL'} {name}" + (f" | {detail}" if detail else ""))
    if not ok:
        FAILS.append(name)


def make_ctrl(hold=None):
    """只做四指语音分支：几何直接放行四指，其余手势几何全关。"""
    be = dmc.DryRunBackend(2560, 1440)
    c = dmc.DynamicMouseController(be, 2560, 1440)
    c.set_frame_size(960, 540)
    if hold is not None:
        c.FOUR_FINGERS_HOLD_S = hold
    c._four_fingers_geometry = lambda lms, m: lms is not None
    c._victory_geometry = lambda m: False
    c._thumb_up_geometry = lambda lms, m, g: False
    c._thumb_down_geometry = lambda lms, m, g: False
    c._horns_gestures = lambda lms, m: (False, False)
    c._pointing_geometry = lambda lms, m, allowed=True: False
    c._middle_up_geometry = lambda lms, m, allowed=True: False
    c._six_up_geometry = lambda lms, m, allowed=True: False
    c.adaptive_tuner = None
    return be, c


LM = [(0.5, 0.5, 0.0)] * 21
LM_NONE = None


def feed(c, gesture_lm, t):
    c.update({"gesture": "None", "score": 0.0, "landmarks": gesture_lm}, int(round(t * 1000)))


def first_start_time(hold, max_s=3.2):
    """返回（首次 voice_input_active 的时间, 该帧 static_gesture, win_h 次数）。"""
    be, c = make_ctrl(hold)
    t = 0.0
    n = int(max_s * FPS) + 2
    for _ in range(n):
        feed(c, LM, t)
        if c.voice_input_active:
            return t, c.static_gesture, int(be.counts.get("win_h", 0))
        t += 1.0 / FPS
    return None, c.static_gesture, int(be.counts.get("win_h", 0))


def main():
    print("== V1 默认值 / 滑块规格 ==")
    check("V1a 控制器默认 FOUR_FINGERS_HOLD_S == 0.0（立即触发）",
          dmc.DynamicMouseController.FOUR_FINGERS_HOLD_S == 0.0,
          f"default={dmc.DynamicMouseController.FOUR_FINGERS_HOLD_S}")
    spec = cp.SLIDER_BY_KEY.get("voice_hold_s")
    check("V1b 控制面板有「语音输入」滑块，0~3 秒、默认 0.00、步长 0.05",
          spec is not None and spec["label"] == "语音输入"
          and spec["min"] == 0.0 and spec["max"] == 3.0 and spec["step"] == 0.05
          and cp.DEFAULT_SETTINGS.get("voice_hold_s") == 0.0
          and cp.SETTING_LIMITS.get("voice_hold_s") == (0.0, 3.0),
          str(spec))
    check("V1c 滑块在「长按与冷却」分组内，英文文案为 Voice input",
          "voice_hold_s" in [k for t, ks in cp.SECTIONS if t == "长按与冷却" for k in ks]
          and cp.tr("语音输入", "en") == "Voice input",
          f"label_en={cp.tr('语音输入', 'en')}")

    print("== V2 触发时间 0（默认）：四指手势确认当帧立即开启，只发一次 Win+H ==")
    t0, sg, wh = first_start_time(0.0)
    check("V2a hold=0 当帧触发（≤ 2 帧去抖确认时间）",
          t0 is not None and t0 <= 0.07 and wh == 1 and sg == "Four_Fingers",
          f"first_active_t={t0} static={sg} win_h={wh}")
    be, c = make_ctrl(0.0)
    t = 0.0
    for _ in range(int(1.0 * FPS)):
        feed(c, LM, t)
        t += 1.0 / FPS
    check("V2b 持续保持手势不重复发 Win+H", int(be.counts.get("win_h", 0)) == 1
          and c.voice_input_counts["start"] == 1,
          f"win_h={int(be.counts.get('win_h', 0))} start={c.voice_input_counts['start']}")

    print("== V3 触发时间 1.0 秒：需连续保持满 1 秒 ==")
    t1, sg1, wh1 = first_start_time(1.0)
    check("V3a hold=1.0 在 1.0~1.10 秒之间触发",
          t1 is not None and 1.0 <= t1 <= 1.10 and wh1 == 1,
          f"first_active_t={t1} win_h={wh1}")

    print("== V4 上限 3.0 秒 ==")
    t3, _, wh3 = first_start_time(3.0)
    check("V4a hold=3.0 在 3.0~3.10 秒之间触发（2.5 秒时不触发）",
          t3 is not None and 3.0 <= t3 <= 3.10 and wh3 == 1,
          f"first_active_t={t3} win_h={wh3}")

    print("== V5 松开后自动停止 ==")
    be, c = make_ctrl(0.0)
    t = 0.0
    for _ in range(6):
        feed(c, LM, t)
        t += 1.0 / FPS
    check("V5a 触发后 voice_input_active=True", c.voice_input_active is True)
    # 手势消失（喂无手帧）：FOUR_FINGERS_RELEASE_S=0.30s 后才停止
    stopped_at = None
    for _ in range(int(0.6 * FPS)):
        feed(c, LM_NONE, t)
        if not c.voice_input_active:
            stopped_at = t
            break
        t += 1.0 / FPS
    check("V5b 松开约 0.3 秒后停止（再发一次 Win+H）",
          stopped_at is not None and int(be.counts.get("win_h", 0)) == 2
          and c.voice_input_counts["stop"] == 1,
          f"stopped_at={stopped_at} win_h={int(be.counts.get('win_h', 0))}")

    print("== V6 滑块 → 控制器 → 持久化 ==")
    with tempfile.TemporaryDirectory() as tmp:
        be2 = dmc.DryRunBackend(1920, 1080)
        c2 = dmc.DynamicMouseController(be2, 1920, 1080)
        path = os.path.join(tmp, "settings.json")
        st = cp.UserSettings(path)
        panel = cp.ControlPanel(c2, st, None)
        panel.apply_all()
        check("V6a 面板初始应用后 controller.FOUR_FINGERS_HOLD_S == 0.0",
              c2.FOUR_FINGERS_HOLD_S == 0.0, f"val={c2.FOUR_FINGERS_HOLD_S}")
        panel.apply_key("voice_hold_s", 1.25)
        check("V6b apply_key 把滑块值写到控制器", abs(c2.FOUR_FINGERS_HOLD_S - 1.25) < 1e-9,
              f"val={c2.FOUR_FINGERS_HOLD_S}")
        st.set("voice_hold_s", 1.25)
        st.save()
        st2 = cp.UserSettings(path)
        check("V6c 重启后从磁盘恢复 voice_hold_s=1.25",
              abs(st2.get("voice_hold_s") - 1.25) < 1e-9,
              f"val={st2.get('voice_hold_s')}")
        st2.set("voice_hold_s", 9.0)
        ok_hi = st2.get("voice_hold_s") == 3.0
        st2.set("voice_hold_s", -2.0)
        ok_lo = st2.get("voice_hold_s") == 0.0
        check("V6d 超范围自动钳制（9→3.0，-2→0.0）", ok_hi and ok_lo,
              f"hi→3.0? {ok_hi} lo→0.0? {ok_lo}")
        check("V6e 新滑块在面板布局中且默认视口能完整容纳（PANEL_H）",
              "voice_hold_s" in panel._slider_rows
              and panel._content_h <= cp.PANEL_H,
              f"content_h={panel._content_h} PANEL_H={cp.PANEL_H}")

    print("\n===== 汇总 =====")
    print("FAILS:", FAILS if FAILS else "无（全部通过）")
    with open(os.path.join(HERE, "test_voice_hold_result.json"), "w", encoding="utf-8") as f:
        json.dump({"fails": FAILS}, f, ensure_ascii=False, indent=2)
    sys.exit(1 if FAILS else 0)


if __name__ == "__main__":
    main()