# -*- coding: utf-8 -*-
"""悬浮胶囊：渲染 / 设置持久化 / 控制面板开关与大小滑块 / 手势状态映射 / 窗口生命周期测试。"""

import os
import shutil
import sys
import tempfile
import time
from types import SimpleNamespace

import cv2
from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))
ROOT = os.path.join(REPO, "mediapipe_demo")
sys.path.insert(0, ROOT)
os.chdir(ROOT)

import control_panel as cp          # noqa: E402
import float_capsule as fc          # noqa: E402
import personal_adapt as pa         # noqa: E402
import run_dynamic_control as dmc   # noqa: E402

ICON_DIR = os.path.join(ROOT, "assets", "gesture_icons")
FAILS = []


def check(tid, name, ok, detail=""):
    print(f"  {'PASS' if ok else 'FAIL'} {tid} {name}" + (f" | {detail}" if detail else ""))
    if not ok:
        FAILS.append(f"{tid} {name}")


def make_panel(tmp, name="settings.json"):
    backend = dmc.DryRunBackend(1920, 1080)
    ctrl = dmc.DynamicMouseController(backend, 1920, 1080)
    ctrl.set_frame_size(960, 540)
    tuner = pa.VictoryPersonalTuner(os.path.join(tmp, name + ".tuning.json"),
                                    defaults=ctrl.base_victory_thresholds())
    ctrl.adaptive_tuner = tuner
    ctrl.set_victory_thresholds(tuner.controller_thresholds())
    settings = cp.UserSettings(os.path.join(tmp, name))
    panel = cp.ControlPanel(ctrl, settings, tuner, control_enabled=True)
    return ctrl, settings, panel


def fake_ctrl(**kw):
    base = dict(stable_pose="None", _drag_active=False, _swipe_direction=None,
                _hold_gesture=None, _hold_fired=False, _zoom_active=None,
                static_gesture="None", hold_progress=lambda: 0.0)
    base.update(kw)
    return SimpleNamespace(**base)


def render_ring_bright_pixels(img):
    """统计最外圈 4px 环带里接近白色的像素数（用于验证光圈进度）。"""
    import numpy as np
    arr = np.asarray(img.convert("RGBA"))
    h, w = arr.shape[:2]
    mask = np.zeros((h, w), dtype=bool)
    mask[:4, :] = True
    mask[-4:, :] = True
    mask[:, :4] = True
    mask[:, -4:] = True
    rgb = arr[..., :3].mean(axis=2)
    alpha = arr[..., 3]
    return int(((rgb > 150) & (alpha > 120) & mask).sum())


def main():
    tmp = tempfile.mkdtemp(prefix="qf_capsule_")
    cap_obj = None
    try:
        print("== T1 设置：默认关闭 / 大小范围 / 持久化 ==")
        s = cp.UserSettings(os.path.join(tmp, "s1.json"))
        check("T1a", "悬浮胶囊默认关闭", s.get("capsule_enabled") is False)
        check("T1b", "默认大小与最小/最大常量一致",
              abs(float(s.get("capsule_size")) - float(cp.DEFAULT_SETTINGS["capsule_size"])) < 1e-9
              and cp.CAPSULE_COMPACT_THRESHOLD == fc.COMPACT_THRESHOLD
              and cp.CAPSULE_MIN_SCALE == fc.MIN_SCALE == 0.35
              and cp.CAPSULE_MAX_SCALE == fc.MAX_SCALE == 1.40
              and cp.SETTING_LIMITS["capsule_size"] == (0.35, 1.40),
              f"size={s.get('capsule_size')} range={cp.CAPSULE_MIN_SCALE}~{cp.CAPSULE_MAX_SCALE}")
        s.set("capsule_size", 0.01)
        lo_ok = abs(float(s.get("capsule_size")) - 0.35) < 1e-9
        s.set("capsule_size", 9.0)
        hi_ok = abs(float(s.get("capsule_size")) - 1.40) < 1e-9
        check("T1c", "大小滑块限制在 0.35~1.40", lo_ok and hi_ok, str(s.get("capsule_size")))
        s.set("capsule_enabled", True)
        s.set("capsule_size", 0.80)
        s.set("capsule_x", 321)
        s.set("capsule_y", 123)
        s.save()
        s2 = cp.UserSettings(os.path.join(tmp, "s1.json"))
        check("T1d", "开关/大小/位置持久化",
              s2.get("capsule_enabled") is True and abs(s2.get("capsule_size") - 0.80) < 1e-9
              and s2.get("capsule_x") == 321 and s2.get("capsule_y") == 123,
              str({k: s2.get(k) for k in ("capsule_enabled", "capsule_size", "capsule_x", "capsule_y")}))

        print("== T2 控制面板：悬浮胶囊开关 + 大小滑块 + 渲染 ==")
        ctrl, settings, panel = make_panel(tmp, "s2.json")
        img = panel.render(force=True)
        check("T2a", "面板包含悬浮胶囊卡片且尺寸更新",
              img.shape == (cp.PANEL_H, cp.PANEL_W, 3)
              and hasattr(panel, "_capsule_box") and hasattr(panel, "_capsule_switch_rect")
              and "capsule_size" in panel._slider_rows
              and panel._capsule_box[1] <= panel._adaptive_box[0],
              f"shape={img.shape} cap={panel._capsule_box} adapt={panel._adaptive_box}")
        sw = panel._capsule_switch_rect
        panel.on_mouse(cv2.EVENT_LBUTTONDOWN, (sw[0] + sw[2]) // 2, (sw[1] + sw[3]) // 2, 1, None)
        panel.on_mouse(cv2.EVENT_LBUTTONUP, (sw[0] + sw[2]) // 2, (sw[1] + sw[3]) // 2, 0, None)
        check("T2b", "点击开关开启悬浮胶囊并保存",
              settings.get("capsule_enabled") is True
              and cp.UserSettings(os.path.join(tmp, "s2.json")).get("capsule_enabled") is True
              and ctrl.gain == 1.25)
        row = panel._slider_rows["capsule_size"]
        cspec = cp.SLIDER_BY_KEY["capsule_size"]
        # 拖到 0.80（自动进入仅图标模式）
        frac80 = (0.80 - cspec["min"]) / (cspec["max"] - cspec["min"])
        x80 = cp.SLIDER_X0 + int(round((cp.SLIDER_X1 - cp.SLIDER_X0) * frac80))
        panel.on_mouse(cv2.EVENT_LBUTTONDOWN, x80, row["track_y"], 1, None)
        panel.on_mouse(cv2.EVENT_LBUTTONUP, x80, row["track_y"], 0, None)
        check("T2c", "拖动胶囊大小滑块生效并保存",
              abs(settings.get("capsule_size") - 0.80) < 1e-9
              and abs(cp.UserSettings(os.path.join(tmp, "s2.json")).get("capsule_size") - 0.80) < 1e-9,
              f"size={settings.get('capsule_size')}")
        img2 = panel.render(force=True)
        check("T2d", "大小变化后面板重绘", img2.shape == img.shape and not (img2 == img).all())
        # 拖到最左：最小 0.35×，可缩到约 32px 的圆形小胶囊
        panel.on_mouse(cv2.EVENT_LBUTTONDOWN, cp.SLIDER_X0 - 10, row["track_y"], 1, None)
        panel.on_mouse(cv2.EVENT_LBUTTONUP, cp.SLIDER_X0 - 10, row["track_y"], 0, None)
        check("T2d2", "滑块可拖到最小 0.35×",
              abs(settings.get("capsule_size") - 0.35) < 1e-9,
              f"size={settings.get('capsule_size')}")
        panel.on_mouse(cv2.EVENT_LBUTTONDOWN, (sw[0] + sw[2]) // 2, (sw[1] + sw[3]) // 2, 1, None)
        panel.on_mouse(cv2.EVENT_LBUTTONUP, (sw[0] + sw[2]) // 2, (sw[1] + sw[3]) // 2, 0, None)
        check("T2e", "再次点击关闭悬浮胶囊", settings.get("capsule_enabled") is False)

        print("== T3 胶囊渲染：全尺寸 / 小尺寸仅图标 / 长按光圈 ==")
        names = ["ready", "pinch", "two_fingers", "two_fingers_down", "two_fingers_left",
                 "two_fingers_right", "five_pinch", "thumb_up", "thumb_down",
                 "victory", "iloveyou", "open_palm", "closed_fist"]
        check("T3a", "手势图标资产齐全",
              all(os.path.isfile(os.path.join(ICON_DIR, n + ".png")) for n in names),
              f"dir={ICON_DIR}")
        dir_icons_ok = True
        for n in ("two_fingers_down", "two_fingers_left", "two_fingers_right"):
            try:
                with Image.open(os.path.join(ICON_DIR, n + ".png")) as im:
                    rgba = im.convert("RGBA")
                    corners = [rgba.getpixel(xy)[3] for xy in ((0, 0), (127, 0), (0, 127), (127, 127))]
                    dir_icons_ok = dir_icons_ok and im.size == (128, 128) and corners == [0, 0, 0, 0] \
                        and rgba.getpixel((64, 64))[3] > 200
            except Exception:
                dir_icons_ok = False
        check("T3a2", "双指方向图标为 128x128 透明底圆形图标", dir_icons_ok)
        cache = {}
        full = fc.render_capsule(ICON_DIR, "pinch", "移动指针", None, 1.0, cache)
        full2 = fc.render_capsule(ICON_DIR, "pinch", "移动指针", None, 1.0, cache)
        small = fc.render_capsule(ICON_DIR, "pinch", "移动指针", None, 0.80, cache)
        tiny = fc.render_capsule(ICON_DIR, "pinch", "移动指针", None, 0.65, cache)
        minimum = fc.render_capsule(ICON_DIR, "pinch", "移动指针", None, 0.35, cache)
        below_min = fc.render_capsule(ICON_DIR, "pinch", "移动指针", None, 0.01, cache)
        large = fc.render_capsule(ICON_DIR, "pinch", "移动指针", None, 1.40, cache)
        check("T3b", "全尺寸胶囊为横向胶囊形",
              full.width > full.height and full.height > small.height, f"{full.size} / small={small.size}")
        check("T3c", "小尺寸自动切换为只显示图标的圆形胶囊，最小 32px",
              small.width == small.height and tiny.width == tiny.height and minimum.width == minimum.height
              and minimum.width < tiny.width < small.width and minimum.width <= 36
              and below_min.size == minimum.size,
              f"small={small.size} tiny={tiny.size} min={minimum.size}")
        check("T3d", "大尺寸放大", large.width > full.width and large.height > full.height,
              f"large={large.size}")
        check("T3e", "渲染有透明背景与不透明主体",
              full.mode == "RGBA" and full.getpixel((0, 0))[3] == 0
              and full.getextrema()[3][1] > 240)
        check("T3f", "同参数渲染一致（图标缓存可用）", full.tobytes() == full2.tobytes())

        ring0 = fc.render_capsule(ICON_DIR, "open_palm", "任务视图", 0.0, 1.0, cache)
        ringh = fc.render_capsule(ICON_DIR, "open_palm", "任务视图", 0.5, 1.0, cache)
        ring1 = fc.render_capsule(ICON_DIR, "open_palm", "任务视图", 1.0, 1.0, cache)
        n0, nh, n1 = (render_ring_bright_pixels(x) for x in (ring0, ringh, ring1))
        check("T3g", "长按光圈随进度增长（0 < 半圈 < 满圈）",
              n0 == 0 and 0 < nh < n1, f"bright={n0}/{nh}/{n1}")
        check("T3h", "长按胶囊与普通胶囊尺寸一致（不跳动）",
              ring0.size == full.size and ring1.size == full.size)

        print("== T4 当前手势 -> 图标 / 操作名称 / 长按进度 ==")
        st = dmc.capsule_display_state
        check("T4a", "待机", st(fake_ctrl()) == ("ready", "等待手势", None))
        check("T4b", "捏合移动", st(fake_ctrl(stable_pose="pinch")) == ("pinch", "移动指针", None))
        check("T4c", "五指捏合拖动",
              st(fake_ctrl(stable_pose="five_pinch", _drag_active=True))
              == ("five_pinch", "按住拖动", None))
        dirs_ok = all(
            st(fake_ctrl(stable_pose="two_finger", _swipe_direction=d))[:2]
            == (icon, txt)
            for d, icon, txt in (("up", "two_fingers", "向上滚动"),
                                 ("down", "two_fingers_down", "向下滚动"),
                                 ("left", "two_fingers_left", "向左滚动"),
                                 ("right", "two_fingers_right", "向右滚动")))
        check("T4d", "双指四向滚动名称与方向图标", dirs_ok)
        check("T4e", "双指未滑动的名称",
              st(fake_ctrl(stable_pose="two_finger", _swipe_direction=None))[:2]
              == ("two_fingers", "双指滚动"))
        check("T4f", "张开手掌长按进度",
              st(fake_ctrl(_hold_gesture="Open_Palm", hold_progress=lambda: 0.4))
              == ("open_palm", "任务视图", 0.4))
        check("T4g", "握拳长按触发后光圈满",
              st(fake_ctrl(_hold_gesture="Closed_Fist", _hold_fired=True,
                           hold_progress=lambda: 0.9))
              == ("closed_fist", "显示桌面", 1.0))
        check("T4h", "动态手势优先于长按/静态状态",
              st(fake_ctrl(stable_pose="pinch", _hold_gesture="Open_Palm",
                           static_gesture="Victory", hold_progress=lambda: 0.5))
              == ("pinch", "移动指针", None))
        check("T4i", "放大 / 缩小",
              st(fake_ctrl(zoom_mode=True, clock=10.0, last_zoom_time=10.0,
                           last_zoom_direction="in", _volume_armed=True))[1].startswith("放大")
              and st(fake_ctrl(zoom_mode=True, clock=10.0, last_zoom_time=10.0,
                               last_zoom_direction="out", _volume_armed=True))[1].startswith("缩小"))
        check("T4j", "剪刀手 / 我爱你点击",
              st(fake_ctrl(static_gesture="Victory")) == ("victory", "左键单击", None)
              and st(fake_ctrl(static_gesture="ILoveYou")) == ("iloveyou", "右键单击", None))
        check("T4k", "静态长按未计时不带光圈",
              st(fake_ctrl(static_gesture="Open_Palm")) == ("open_palm", "任务视图", None))
        # 用真实控制器验证光圈进度随各动作自己的保持时间同步
        backend = dmc.DryRunBackend(1920, 1080)
        ctrl_h = dmc.DynamicMouseController(backend, 1920, 1080)
        ctrl_h._hold_gesture = "Open_Palm"
        ctrl_h._hold_start = 10.0
        ctrl_h.clock = 11.5
        ctrl_h._hold_fired = False
        st_half = st(ctrl_h)
        ctrl_h._hold_fired = True
        st_full = st(ctrl_h)
        ctrl_h._hold_fired = False
        ctrl_h.OPEN_PALM_HOLD_S = 4.0
        ctrl_h._hold_start = 10.0
        ctrl_h.clock = 11.0
        st_quarter_tab = st(ctrl_h)
        ctrl_h.CLOSED_FIST_HOLD_S = 2.0
        ctrl_h._hold_gesture = "Closed_Fist"
        ctrl_h._hold_start = 10.0
        ctrl_h.clock = 10.5
        st_quarter_fist = st(ctrl_h)
        check("T4l", "光圈进度与真实控制器 hold_progress 一致，且按动作独立时长计算",
              abs(st_half[2] - 0.5) < 1e-6 and st_full[2] == 1.0
              and abs(st_quarter_tab[2] - 0.25) < 1e-6
              and abs(st_quarter_fist[2] - 0.25) < 1e-6,
              f"{st_half} / {st_full} / {st_quarter_tab} / {st_quarter_fist}")

        if os.name == "nt" and os.environ.get("GESTURE_TEST_CAPSULE_WINDOW") == "1":
            print("== T5 Windows 分层窗口生命周期 ==")
            import ctypes
            from ctypes import wintypes
            u = ctypes.WinDLL("user32", use_last_error=True)
            u.IsWindowVisible.argtypes = [wintypes.HWND]
            u.IsWindowVisible.restype = wintypes.BOOL
            u.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
            u.GetWindowRect.restype = wintypes.BOOL
            cap_obj = fc.FloatingCapsule(ICON_DIR)
            check("T5a", "窗口线程启动", cap_obj.start((-1, -1)) and cap_obj.is_started(),
                  str(cap_obj.error))
            cap_obj.show("victory", "左键单击", None, 1.0)
            time.sleep(0.35)
            hwnd = cap_obj._hwnd
            rect = wintypes.RECT()
            u.GetWindowRect(hwnd, ctypes.byref(rect))
            check("T5b", "显示透明置顶胶囊窗口",
                  bool(u.IsWindowVisible(hwnd)) and (rect.right - rect.left) > 100
                  and (rect.bottom - rect.top) < 130,
                  f"{rect.left},{rect.top},{rect.right},{rect.bottom}")
            cap_obj.show("open_palm", "任务视图", 0.5, 0.70)
            time.sleep(0.3)
            check("T5c", "切换到小尺寸并显示长按光圈", cap_obj.is_started())
            cap_obj.hide()
            time.sleep(0.25)
            check("T5d", "关闭开关后窗口隐藏", not bool(u.IsWindowVisible(hwnd)))
            cap_obj.show("ready", "等待手势", None, 1.0)
            time.sleep(0.25)
            check("T5e", "再次开启恢复显示", bool(u.IsWindowVisible(hwnd)))
            cap_obj.stop()
            check("T5f", "退出时清理窗口线程", not cap_obj.is_started())
            cap_obj = None
        else:
            print("== T5 Windows 分层窗口生命周期（设置 GESTURE_TEST_CAPSULE_WINDOW=1 时运行） ==")
    finally:
        if cap_obj is not None:
            try:
                cap_obj.stop()
            except Exception:
                pass
        shutil.rmtree(tmp, ignore_errors=True)

    print("\n===== 汇总 =====")
    if FAILS:
        print("FAILS:", FAILS)
        return 1
    print("FAILS: 无（全部通过）")
    return 0


if __name__ == "__main__":
    sys.exit(main())