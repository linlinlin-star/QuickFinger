# -*- coding: utf-8 -*-
"""控制面板全量交互测试：11 个滑块 / 4 个开关 / 校准与重置按钮 / 更新按钮 / 独立长按时长 / 持久化 / 布局。

全部使用临时设置文件与 DryRunBackend，不会改动真实 outputs，也不会注入系统鼠标事件。
"""
import os
import sys
import tempfile

import cv2

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))
ROOT = os.path.join(REPO, "mediapipe_demo")
sys.path.insert(0, ROOT)
os.chdir(ROOT)

import control_panel as cp          # noqa: E402
import personal_adapt as pa         # noqa: E402
import run_dynamic_control as dmc   # noqa: E402

FAILS = []


def check(tid, name, ok, detail=""):
    print(f"  {'PASS' if ok else 'FAIL'} {tid} {name}" + (f" | {detail}" if detail else ""))
    if not ok:
        FAILS.append(f"{tid} {name}")


def make_panel(tmp, name="s.json", updater=None):
    backend = dmc.DryRunBackend(1920, 1080)
    ctrl = dmc.DynamicMouseController(backend, 1920, 1080)
    ctrl.set_frame_size(960, 540)
    tuner = pa.VictoryPersonalTuner(os.path.join(tmp, name + ".tuning.json"),
                                    defaults=ctrl.base_victory_thresholds())
    ctrl.adaptive_tuner = tuner
    ctrl.set_victory_thresholds(tuner.controller_thresholds())
    settings = cp.UserSettings(os.path.join(tmp, name))
    panel = cp.ControlPanel(ctrl, settings, tuner, control_enabled=True, updater=updater)
    return ctrl, settings, tuner, panel


def expected_value(spec, x):
    t = max(0.0, min(1.0, (x - cp.SLIDER_X0) / float(cp.SLIDER_X1 - cp.SLIDER_X0)))
    raw = spec["min"] + t * (spec["max"] - spec["min"])
    val = spec["min"] + round((raw - spec["min"]) / spec["step"]) * spec["step"]
    val = max(spec["min"], min(spec["max"], val))
    if spec["key"] in cp.INT_KEYS:
        val = int(round(val))
    else:
        val = round(val, spec["decimals"])
    return val


def x_for(spec, val):
    frac = (val - spec["min"]) / float(spec["max"] - spec["min"])
    return int(round(cp.SLIDER_X0 + max(0.0, min(1.0, frac)) * (cp.SLIDER_X1 - cp.SLIDER_X0)))


def main():
    tmp = tempfile.mkdtemp(prefix="qf_panel_")
    ctrl, settings, tuner, panel = make_panel(tmp, "s.json")
    path = os.path.join(tmp, "s.json")

    def disk(key):
        return cp.UserSettings(path).get(key)

    print("== T1 全部 11 个滑块：点击、拖动、边界、即时生效与保存 ==")
    attr_map = {
        "gain": lambda c: c.gain,
        "smooth": lambda c: c.smooth,
        "deadzone": lambda c: c.deadzone,
        "swipe_steps": lambda c: c.swipe_steps,
        "swipe_repeat_s": lambda c: c.swipe_repeat_s,
        "swipe_min_dist": lambda c: c.swipe_min_dist,
        "click_cooldown_s": lambda c: c.CLICK_COOLDOWN_S,
        "zoom_repeat_s": lambda c: c.ZOOM_REPEAT_S,
        "win_tab_hold_s": lambda c: c.hold_duration_s("Open_Palm"),
        "win_d_hold_s": lambda c: c.hold_duration_s("Closed_Fist"),
    }
    for idx, spec in enumerate(cp.SLIDERS):
        key = spec["key"]
        row = panel._slider_rows[key]
        y = row["track_y"]
        lo_x, hi_x = cp.SLIDER_X0, cp.SLIDER_X1
        mid_val = round((spec["min"] + spec["max"]) / 2.0, spec["decimals"])
        if key in cp.INT_KEYS:
            mid_val = int(round(mid_val))
        # 点击左端（命中行内、轨道外）-> 最小值
        panel.on_mouse(cv2.EVENT_LBUTTONDOWN, lo_x - 5, y, 1, None)
        panel.on_mouse(cv2.EVENT_LBUTTONUP, lo_x - 5, y, 0, None)
        exp_min = expected_value(spec, lo_x - 5)
        exp_max = expected_value(spec, hi_x + 20)
        ok_min = (settings.get(key) == exp_min and disk(key) == exp_min
                  and (key not in attr_map or abs(float(attr_map[key](ctrl)) - float(exp_min)) < 1e-9))
        # 按下 -> 拖到中间（尚未松开时已实时生效）-> 拖到右端松开
        panel.on_mouse(cv2.EVENT_LBUTTONDOWN, lo_x, y, 1, None)
        xm = x_for(spec, mid_val)
        panel.on_mouse(cv2.EVENT_MOUSEMOVE, xm, y, 1, None)
        exp_mid = expected_value(spec, xm)
        ok_realtime = (settings.get(key) == exp_mid
                       and (key not in attr_map or abs(float(attr_map[key](ctrl)) - float(exp_mid)) < 1e-9))
        # 未按左键的移动不改变数值
        panel.on_mouse(cv2.EVENT_MOUSEMOVE, hi_x, y, 0, None)
        no_drag_same = settings.get(key) == exp_mid
        panel.on_mouse(cv2.EVENT_MOUSEMOVE, hi_x + 20, y, 1, None)
        panel.on_mouse(cv2.EVENT_LBUTTONUP, hi_x + 20, y, 0, None)
        ok_max = (settings.get(key) == exp_max and disk(key) == exp_max
                  and (key not in attr_map or abs(float(attr_map[key](ctrl)) - float(exp_max)) < 1e-9))
        check(f"T1.{idx + 1}", f"滑块 [{spec['label']}] 最小/实时拖动/最大/保存",
              ok_min and ok_realtime and ok_max and no_drag_same,
              f"min={exp_min} mid={exp_mid} max={exp_max}")
    check("T1.12", "滑动触发距离同步更新水平阈值",
          abs(ctrl.swipe_min_dist_h - max(ctrl.SWIPE_MIN_DIST_H, ctrl.swipe_min_dist * 1.6)) < 1e-9,
          f"min={ctrl.swipe_min_dist} h={ctrl.swipe_min_dist_h}")

    print("== T2 滑块修改影响控制器实际计算 ==")

    def move_delta(gain, smooth, deadzone=0.0003, dx=0.05):
        b = dmc.DryRunBackend(1920, 1080)
        c = dmc.DynamicMouseController(b, 1920, 1080)
        c.set_frame_size(960, 540)
        c.gain, c.smooth, c.deadzone = gain, smooth, deadzone
        c.x, c.y = 500.0, 300.0
        c._pinch_smooth = None
        c._pinch_applied = None
        c._follow_pointer(0.50, 0.50, "_pinch")
        c._follow_pointer(0.50 + dx, 0.50, "_pinch")
        return c.x - 500.0

    d_low, d_high = move_delta(1.0, 0.5), move_delta(2.0, 0.5)
    check("T2a", "移动灵敏度增大 -> 同样手部位移指针位移更大",
          d_high > d_low * 1.8 and d_low > 0, f"gain1={d_low:.2f}px gain2={d_high:.2f}px")
    d_s1, d_s2 = move_delta(1.5, 0.2), move_delta(1.5, 0.8)
    check("T2b", "平滑系数增大 -> 单帧响应位移更大",
          d_s2 > d_s1 * 2.0, f"smooth0.2={d_s1:.2f}px smooth0.8={d_s2:.2f}px")
    d_dz = move_delta(1.5, 0.8, deadzone=0.002, dx=0.002)
    check("T2c", "死区增大 -> 小于死区的微小位移被过滤", d_dz == 0.0, f"delta={d_dz}px")
    row = panel._slider_rows["swipe_steps"]
    x7 = x_for(cp.SLIDER_BY_KEY["swipe_steps"], 7)
    panel.on_mouse(cv2.EVENT_LBUTTONDOWN, x7, row["track_y"], 1, None)
    panel.on_mouse(cv2.EVENT_LBUTTONUP, x7, row["track_y"], 0, None)
    ctrl._fire_swipe("up", 1.0)
    check("T2d", "滚动步数滑块修改后实际滚动传入新格数",
          settings.get("swipe_steps") == 7 and ctrl.backend.scroll_log[-1]["ticks"] == 7,
          f"steps={settings.get('swipe_steps')} log={ctrl.backend.scroll_log[-1]}")
    row = panel._slider_rows["win_tab_hold_s"]
    xh = x_for(cp.SLIDER_BY_KEY["win_tab_hold_s"], 4.0)
    panel.on_mouse(cv2.EVENT_LBUTTONDOWN, xh, row["track_y"], 1, None)
    panel.on_mouse(cv2.EVENT_LBUTTONUP, xh, row["track_y"], 0, None)
    row = panel._slider_rows["win_d_hold_s"]
    xf = x_for(cp.SLIDER_BY_KEY["win_d_hold_s"], 1.5)
    panel.on_mouse(cv2.EVENT_LBUTTONDOWN, xf, row["track_y"], 1, None)
    panel.on_mouse(cv2.EVENT_LBUTTONUP, xf, row["track_y"], 0, None)
    ctrl._hold_gesture = "Open_Palm"
    ctrl._hold_start = 0.0
    ctrl.clock = 1.0
    hp_tab = ctrl.hold_progress()
    ctrl._hold_gesture = "Closed_Fist"
    ctrl._hold_start = 0.0
    ctrl.clock = 0.75
    hp_fist = ctrl.hold_progress()
    check("T2e", "两个长按动作的保持时间分别生效（互不影响）",
          abs(settings.get("win_tab_hold_s") - 4.0) < 1e-9
          and abs(settings.get("win_d_hold_s") - 1.5) < 1e-9
          and abs(ctrl.hold_duration_s("Open_Palm") - 4.0) < 1e-9
          and abs(ctrl.hold_duration_s("Closed_Fist") - 1.5) < 1e-9
          and abs(hp_tab - 0.25) < 1e-9 and abs(hp_fist - 0.5) < 1e-9,
          f"Open_Palm={ctrl.hold_duration_s('Open_Palm')}s@{hp_tab:.2f} "
          f"Closed_Fist={ctrl.hold_duration_s('Closed_Fist')}s@{hp_fist:.2f}")
    # 实际状态机：Open_Palm 按住 3.2s 未触发 / 4.2s 触发；Closed_Fist 按住 1.0s 未触发 / 1.6s 触发
    seq_backend = dmc.DryRunBackend(1920, 1080)
    seq_ctrl = dmc.DynamicMouseController(seq_backend, 1920, 1080)
    seq_ctrl.set_frame_size(960, 540)
    seq_ctrl.OPEN_PALM_HOLD_S = 4.0
    seq_ctrl.CLOSED_FIST_HOLD_S = 1.5

    def feed_seq(ctrl_obj, gesture, seconds):
        for _ in range(int(round(seconds * 30.0))):
            ctrl_obj.update({"gesture": gesture, "score": 0.9, "landmarks": None},
                            int(round(feed_seq.t * 1000)))
            feed_seq.t += 1.0 / 30.0

    feed_seq.t = 0.0
    feed_seq(seq_ctrl, "None", 0.2)
    feed_seq(seq_ctrl, "Open_Palm", 3.2)
    ok_tab_wait = int(seq_backend.counts.get("win_tab", 0)) == 0
    feed_seq(seq_ctrl, "Open_Palm", 1.0)
    ok_tab_fire = int(seq_backend.counts.get("win_tab", 0)) == 1
    feed_seq(seq_ctrl, "None", 0.2)
    feed_seq(seq_ctrl, "Closed_Fist", 1.0)
    ok_fist_wait = int(seq_backend.counts.get("win_d", 0)) == 0
    feed_seq(seq_ctrl, "Closed_Fist", 0.6)
    ok_fist_fire = int(seq_backend.counts.get("win_d", 0)) == 1
    check("T2f", "状态机按各自保持时间触发（4s 展示任务 / 1.5s 显示桌面）",
          ok_tab_wait and ok_tab_fire and ok_fist_wait and ok_fist_fire,
          f"tab={seq_backend.counts.get('win_tab', 0)} fist={seq_backend.counts.get('win_d', 0)}")
    ctrl._hold_gesture = None

    print("== T3 五指捏合开关：点击切换、控制器生效、中止进行中动作、持久化 ==")
    key = "five_pinch_enabled"
    r = panel._toggle_rects[key]
    cx, cy = (r[0] + r[2]) // 2, (r[1] + r[3]) // 2
    before = settings.get(key)
    panel.on_mouse(cv2.EVENT_LBUTTONDOWN, cx, cy, 1, None)
    panel.on_mouse(cv2.EVENT_LBUTTONUP, cx, cy, 0, None)
    ok_off = (settings.get(key) is (not before) and bool(ctrl.FIVE_PINCH_ENABLED) is (not before)
              and disk(key) is (not before))
    panel.on_mouse(cv2.EVENT_LBUTTONDOWN, cx, cy, 1, None)
    panel.on_mouse(cv2.EVENT_LBUTTONUP, cx, cy, 0, None)
    ok_on = (settings.get(key) is before and bool(ctrl.FIVE_PINCH_ENABLED) is before
             and disk(key) is before)
    check("T3." + key, f"开关 [{key}] 点击切换并同步控制器+磁盘", ok_off and ok_on,
          f"{before}->{not before}")
    # 关闭五指捏合时释放正在进行的拖动
    stopped = []
    ctrl._drag_active = True
    orig_stop_drag = ctrl._stop_drag
    ctrl._stop_drag = lambda clock, reason="": stopped.append(("drag", reason))
    r = panel._toggle_rects["five_pinch_enabled"]
    panel.on_mouse(cv2.EVENT_LBUTTONDOWN, (r[0] + r[2]) // 2, (r[1] + r[3]) // 2, 1, None)
    panel.on_mouse(cv2.EVENT_LBUTTONUP, (r[0] + r[2]) // 2, (r[1] + r[3]) // 2, 0, None)
    ctrl._stop_drag = orig_stop_drag
    ctrl._drag_active = False
    check("T3c", "关闭五指捏合时中止进行中的拖动", bool(stopped), str(stopped))
    panel.on_mouse(cv2.EVENT_LBUTTONDOWN, (r[0] + r[2]) // 2, (r[1] + r[3]) // 2, 1, None)
    panel.on_mouse(cv2.EVENT_LBUTTONUP, (r[0] + r[2]) // 2, (r[1] + r[3]) // 2, 0, None)
    # 胶囊开关
    r = panel._capsule_switch_rect
    cx, cy = (r[0] + r[2]) // 2, (r[1] + r[3]) // 2
    b0 = settings.get("capsule_enabled")
    panel.on_mouse(cv2.EVENT_LBUTTONDOWN, cx, cy, 1, None)
    panel.on_mouse(cv2.EVENT_LBUTTONUP, cx, cy, 0, None)
    ok_cap = settings.get("capsule_enabled") is (not b0) and disk("capsule_enabled") is (not b0)
    panel.on_mouse(cv2.EVENT_LBUTTONDOWN, cx, cy, 1, None)
    panel.on_mouse(cv2.EVENT_LBUTTONUP, cx, cy, 0, None)
    ok_cap2 = settings.get("capsule_enabled") is b0 and disk("capsule_enabled") is b0
    check("T3e", "悬浮胶囊开关点击切换并持久化", ok_cap and ok_cap2, f"{b0}->{not b0}")
    # 个人化自适应开关
    r = panel._adaptive_switch_rect
    cx, cy = (r[0] + r[2]) // 2, (r[1] + r[3]) // 2
    b0 = tuner.enabled
    tpath = os.path.join(tmp, "s.json.tuning.json")
    panel.on_mouse(cv2.EVENT_LBUTTONDOWN, cx, cy, 1, None)
    panel.on_mouse(cv2.EVENT_LBUTTONUP, cx, cy, 0, None)
    tuner_off = pa.VictoryPersonalTuner(tpath, defaults=ctrl.base_victory_thresholds())
    ok_ad = tuner.enabled is (not b0) and tuner_off.enabled is (not b0)
    panel.on_mouse(cv2.EVENT_LBUTTONDOWN, cx, cy, 1, None)
    panel.on_mouse(cv2.EVENT_LBUTTONUP, cx, cy, 0, None)
    tuner_on = pa.VictoryPersonalTuner(tpath, defaults=ctrl.base_victory_thresholds())
    ok_ad2 = tuner.enabled is b0 and tuner_on.enabled is b0
    check("T3f", "个人化自适应开关点击切换并写入调参文件", ok_ad and ok_ad2, f"{b0}->{not b0}")

    print("== T4 自适应按钮与更新按钮 ==")
    rc = panel._button_rects["calibrate"]
    cx, cy = (rc[0] + rc[2]) // 2, (rc[1] + rc[3]) // 2
    img0 = panel.render(force=True)
    panel.on_mouse(cv2.EVENT_LBUTTONDOWN, cx, cy, 1, None)
    panel.on_mouse(cv2.EVENT_LBUTTONUP, cx, cy, 0, None)
    img1 = panel.render(force=True)
    ok_start = tuner.calibrating is True and not (img0 == img1).all()
    panel.on_mouse(cv2.EVENT_LBUTTONDOWN, cx, cy, 1, None)
    panel.on_mouse(cv2.EVENT_LBUTTONUP, cx, cy, 0, None)
    ok_cancel = tuner.calibrating is False
    check("T4a", "开始/取消个人校准按钮", ok_start and ok_cancel,
          f"calibrating={tuner.calibrating}")
    tuner.thresholds["r8_min"] = 9.9
    tuner.samples.append({"r8": 1.0})
    rr = panel._button_rects["reset_adaptive"]
    panel.on_mouse(cv2.EVENT_LBUTTONDOWN, (rr[0] + rr[2]) // 2, (rr[1] + rr[3]) // 2, 1, None)
    panel.on_mouse(cv2.EVENT_LBUTTONUP, (rr[0] + rr[2]) // 2, (rr[1] + rr[3]) // 2, 0, None)
    check("T4b", "重置默认按钮恢复默认阈值并清空样本",
          abs(tuner.thresholds["r8_min"] - ctrl.base_victory_thresholds()["r8_min"]) < 1e-9
          and len(tuner.samples) == 0 and tuner.enabled is True,
          f"r8={tuner.thresholds['r8_min']} samples={len(tuner.samples)}")

    class FakeUpdater:
        def __init__(self):
            self.calls = []

        def snapshot(self):
            return {"state": "idle", "current_version": "0.1.0", "latest_version": None,
                    "progress_pct": 0, "message": "", "primary_label": "检查更新",
                    "primary_action": "check", "error": None, "busy": False}

        def primary_action(self):
            self.calls.append("primary")

        def open_release_page(self):
            self.calls.append("release")

    fake = FakeUpdater()
    panel.updater = fake
    panel.render(force=True)
    ru = panel._button_rects["update_primary"]
    panel.on_mouse(cv2.EVENT_LBUTTONDOWN, (ru[0] + ru[2]) // 2, (ru[1] + ru[3]) // 2, 1, None)
    panel.on_mouse(cv2.EVENT_LBUTTONUP, (ru[0] + ru[2]) // 2, (ru[1] + ru[3]) // 2, 0, None)
    rb = panel._button_rects["open_release"]
    panel.on_mouse(cv2.EVENT_LBUTTONDOWN, (rb[0] + rb[2]) // 2, (rb[1] + rb[3]) // 2, 1, None)
    panel.on_mouse(cv2.EVENT_LBUTTONUP, (rb[0] + rb[2]) // 2, (rb[1] + rb[3]) // 2, 0, None)
    check("T4c", "更新主按钮/打开发布页按钮回调", fake.calls == ["primary", "release"],
          str(fake.calls))
    panel.updater = None

    print("== T5 重绘与重启后设置持久化 ==")
    row = panel._slider_rows["gain"]
    xg = x_for(cp.SLIDER_BY_KEY["gain"], 2.05)
    img_a = panel.render(force=True)
    panel.on_mouse(cv2.EVENT_LBUTTONDOWN, xg, row["track_y"], 1, None)
    panel.on_mouse(cv2.EVENT_LBUTTONUP, xg, row["track_y"], 0, None)
    img_b = panel.render()
    check("T5a", "滑块变化后立即重绘（缓存失效）",
          not (img_a == img_b).all() and abs(settings.get("gain") - 2.05) < 1e-9,
          f"gain={settings.get('gain')}")
    ctrl2, settings2, tuner2, panel2 = make_panel(tmp, "s.json")
    keys_match = all(settings2.get(k) == settings.get(k) for k in cp.DEFAULT_SETTINGS)
    applied = (abs(ctrl2.gain - settings.get("gain")) < 1e-9
               and abs(ctrl2.smooth - settings.get("smooth")) < 1e-9
               and abs(ctrl2.deadzone - settings.get("deadzone")) < 1e-9
               and ctrl2.swipe_steps == settings.get("swipe_steps")
               and abs(ctrl2.swipe_repeat_s - settings.get("swipe_repeat_s")) < 1e-9
               and abs(ctrl2.swipe_min_dist - settings.get("swipe_min_dist")) < 1e-9
               and abs(ctrl2.CLICK_COOLDOWN_S - settings.get("click_cooldown_s")) < 1e-9
               and abs(ctrl2.OPEN_PALM_HOLD_S - settings.get("win_tab_hold_s")) < 1e-9
               and abs(ctrl2.CLOSED_FIST_HOLD_S - settings.get("win_d_hold_s")) < 1e-9
               and abs(ctrl2.FOUR_FINGERS_HOLD_S - settings.get("voice_hold_s")) < 1e-9
               and ctrl2.FIVE_PINCH_ENABLED == settings.get("five_pinch_enabled"))
    check("T5b", "重建面板后所有设置从磁盘恢复并应用到控制器",
          keys_match and applied, f"gain={ctrl2.gain}")

    # 旧版单一 hold_seconds 配置自动迁移到两个动作
    legacy_path = os.path.join(tmp, "legacy.json")
    import json
    with open(legacy_path, "w", encoding="utf-8") as f:
        json.dump({"version": 1, "settings": {"hold_seconds": 2.25, "gain": 1.7}},
                  f, ensure_ascii=False, indent=2)
    legacy = cp.UserSettings(legacy_path)
    check("T5c", "旧版 hold_seconds 自动迁移为两个动作各自保持时间",
          abs(legacy.get("win_tab_hold_s") - 2.25) < 1e-9
          and abs(legacy.get("win_d_hold_s") - 2.25) < 1e-9
          and abs(legacy.get("gain") - 1.7) < 1e-9,
          f"tab={legacy.get('win_tab_hold_s')} fist={legacy.get('win_d_hold_s')}")

    print("== T6 布局完整性与命中区域不重叠 ==")
    all_ok = True
    details = []
    rects = []
    for key, row in panel._slider_rows.items():
        r = row["rect"]
        rects.append(("slider:" + key, r))
    for k, r in panel._toggle_rects.items():
        rects.append(("toggle:" + k, panel._pad_rect(r, 6)))
    rects.append(("capsule", panel._pad_rect(panel._capsule_switch_rect, 6)))
    rects.append(("adaptive", panel._pad_rect(panel._adaptive_switch_rect, 6)))
    rects.append(("volume_invert", panel._pad_rect(panel._volume_switch_rect, 6)))
    for k, r in panel._button_rects.items():
        rects.append(("button:" + k, panel._pad_rect(r, 4)))
    for name, r in rects:
        if not (0 <= r[0] < r[2] <= cp.PANEL_W and 0 <= r[1] < r[3] <= cp.PANEL_H):
            all_ok = False
            details.append(f"{name} out {r}")
    for i in range(len(rects)):
        for j in range(i + 1, len(rects)):
            a, b = rects[i][1], rects[j][1]
            if not (a[2] < b[0] or b[2] < a[0] or a[3] < b[1] or b[3] < a[1]):
                all_ok = False
                details.append(f"overlap {rects[i][0]} {rects[j][0]}")
    check("T6a", "所有控件矩形均在面板内且命中区不重叠", all_ok, "; ".join(details[:5]))
    img = panel2.render(force=True)
    check("T6b", "面板默认渲染尺寸匹配常量", img.shape == (cp.PANEL_H, cp.PANEL_W, 3), str(img.shape))

    print("== T7 窗口缩放、滚轮滚动与坐标映射 ==")
    panel.set_view_size(400, 480)
    img_small = panel.render(force=True)
    panel._scroll_y = 0.0
    check("T7a", "缩小窗口后渲染尺寸跟随视口",
          img_small.shape == (480, 400, 3) and panel._max_scroll() > 0, str(img_small.shape))
    panel._scroll_y = 0.0
    panel.on_mouse(cv2.EVENT_MOUSEWHEEL, 200, 200, (-120 << 16), None)
    check("T7b", "向下滚轮向下翻页", panel._scroll_y > 0, f"scroll={panel._scroll_y:.1f}")
    row_g = panel._slider_rows["gain"]
    panel._scroll_y = 0.0
    target_lx = cp.SLIDER_X0 + ((2.05 - 0.4) / (3.0 - 0.4)) * (cp.SLIDER_X1 - cp.SLIDER_X0)
    cx, cy = panel.to_client_point(target_lx, row_g["track_y"])
    panel.on_mouse(cv2.EVENT_LBUTTONDOWN, cx, cy, 1, None)
    panel.on_mouse(cv2.EVENT_LBUTTONUP, cx, cy, 0, None)
    check("T7c", "小窗口下点击坐标映射正确",
          abs(panel.settings.get("gain") - 2.05) < 1e-6, f"gain={panel.settings.get('gain')}")
    panel.set_view_size(900, 700)
    img_wide = panel.render(force=True)
    check("T7d", "拉大窗口后渲染尺寸跟随视口",
          img_wide.shape == (700, 900, 3), str(img_wide.shape))
    panel.set_view_size(cp.PANEL_W, cp.PANEL_H)
    panel._scroll_y = 0.0

    print("\n===== 汇总 =====")
    print("FAILS:", "无（全部通过）" if not FAILS else FAILS)
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())