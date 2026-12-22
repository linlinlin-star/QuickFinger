# -*- coding: utf-8 -*-
"""MediaPipe 手势识别 · 鼠标/缩放流式控制（LIVE_STREAM）

用手势操控 Windows 鼠标指针、点击、拖拽、滚轮与缩放：
    Pointing_Up  食指竖起        移动鼠标指针（食指尖映射屏幕坐标）
    Closed_Fist  握拳            左键单击
    Victory      剪刀手          右键单击
    Pinch        拇指+食指捏合   按住左键拖拽 / 轻捏=单击（自定义关键点判定）
    Thumb_Up     大拇指朝上      按住持续放大（Ctrl + 滚轮上）
    Thumb_Down   大拇指朝下      按住持续缩小（Ctrl + 滚轮下）
    Open_Palm    张开手掌        按住持续向上滚动
    ILoveYou     我爱你手势      按住持续向下滚动

用法：
    # 摄像头实时控制（会接管鼠标，按 q / ESC 退出）
    .venv\\Scripts\\python.exe run_mouse_control.py --source 0 --control

    # 只预览不注入鼠标事件（安全模拟 / 视频回放）
    .venv\\Scripts\\python.exe run_mouse_control.py --source assets\\gesture_stream_input.mp4 --no-show --save outputs\\mouse_control_demo.mp4 --fast

    # 摄像头预览但不接管鼠标（先熟悉手势）
    .venv\\Scripts\\python.exe run_mouse_control.py --source 0 --no-save
"""

from __future__ import annotations

import argparse
import collections
import ctypes
import json
import math
import os
import statistics
import threading
import time
from ctypes import wintypes

import cv2
import numpy as np
from PIL import Image, ImageDraw
import imageio_ffmpeg
import mediapipe as mp
from mediapipe.tasks import python as mp_tasks
from mediapipe.tasks.python import vision

import run_stream as rs
import custom_gestures as cg

ROOT = os.path.dirname(os.path.abspath(__file__))
ASSETS = os.path.join(ROOT, "assets")
OUTPUTS = os.path.join(ROOT, "outputs")
os.makedirs(OUTPUTS, exist_ok=True)

CYAN = rs.CYAN
AMBER = rs.AMBER
ROSE = rs.ROSE
MINT = rs.MINT
VIOLET = rs.VIOLET
GRAY = rs.GRAY
ORANGE = (255, 130, 80)
PINK = (255, 120, 200)

# (key, 中文手势名, 鼠标功能, 强调色)
CONTROL_ROWS = [
    ("Pointing_Up", "食指竖起", "移动鼠标指针", CYAN),
    ("Closed_Fist", "握拳", "左键单击", CYAN),
    ("Victory", "剪刀手", "右键单击", AMBER),
    ("Pinch", "拇指+食指捏合", "按住左键拖拽", ROSE),
    ("Thumb_Up", "大拇指朝上", "按住放大", MINT),
    ("Thumb_Down", "大拇指朝下", "按住缩小", ORANGE),
    ("Open_Palm", "张开手掌", "按住向上滚动", VIOLET),
    ("ILoveYou", "我爱你手势", "按住向下滚动", PINK),
]

CONTINUOUS_GESTURE = {
    "Thumb_Up": "zoom_in",
    "Thumb_Down": "zoom_out",
    "Open_Palm": "scroll_up",
    "ILoveYou": "scroll_down",
}

CONTINUOUS_COLOR = {
    "zoom_in": MINT,
    "zoom_out": ORANGE,
    "scroll_up": VIOLET,
    "scroll_down": PINK,
}

CONTINUOUS_MSG = {
    "zoom_in": "放大  (Ctrl + 滚轮↑)",
    "zoom_out": "缩小  (Ctrl + 滚轮↓)",
    "scroll_up": "滚轮向上滚动",
    "scroll_down": "滚轮向下滚动",
}

CONTINUOUS_INTERVAL = {
    "zoom_in": 0.16,
    "zoom_out": 0.16,
    "scroll_up": 0.09,
    "scroll_down": 0.09,
}


# ---------------------------------------------------------------------------
# 鼠标/键盘后端
# ---------------------------------------------------------------------------

class DryRunBackend:
    """模拟后端：不注入任何系统事件，只统计动作，便于测试。"""

    def __init__(self, screen_w: int, screen_h: int):
        self.screen_w, self.screen_h = int(screen_w), int(screen_h)
        self.x, self.y = self.screen_w // 2, self.screen_h // 2
        self.move_count = 0
        self.counts = collections.Counter()
        self.left_down = False

    def move(self, x, y):
        self.x, self.y = int(x), int(y)
        self.move_count += 1

    def left_click(self):
        self.counts["left_click"] += 1

    def right_click(self):
        self.counts["right_click"] += 1

    def double_click(self):
        self.counts["double_click"] += 1

    def middle_click(self):
        self.counts["middle_click"] += 1

    def hotkey(self, combo: str):
        combo = combo.strip().lower()
        self.counts["hotkey:" + combo] += 1

    def mouse_down(self):
        self.left_down = True
        self.counts["mouse_down"] += 1

    def mouse_up(self):
        if self.left_down:
            self.left_down = False
            self.counts["mouse_up"] += 1

    def wheel(self, delta: int):
        self.counts["wheel_up" if delta > 0 else "wheel_down"] += 1

    def zoom(self, direction: int):
        self.counts["zoom_in" if direction > 0 else "zoom_out"] += 1

    def cleanup(self):
        self.mouse_up()


class WinMouseBackend:
    """Win32 后端：SetCursorPos + mouse_event + keybd_event(Ctrl)。"""

    MOUSEEVENTF_LEFTDOWN = 0x0002
    MOUSEEVENTF_LEFTUP = 0x0004
    MOUSEEVENTF_RIGHTDOWN = 0x0008
    MOUSEEVENTF_RIGHTUP = 0x0010
    MOUSEEVENTF_MIDDLEDOWN = 0x0020
    MOUSEEVENTF_MIDDLEUP = 0x0040
    MOUSEEVENTF_WHEEL = 0x0800
    KEYEVENTF_EXTENDEDKEY = 0x0001
    KEYEVENTF_KEYUP = 0x0002
    VK_CONTROL = 0x11

    # 快捷键名称 -> Windows 虚拟键码
    VK_MAP = {
        "ctrl": 0x11, "control": 0x11, "shift": 0x10, "alt": 0x12, "win": 0x5B, "cmd": 0x5B,
        "tab": 0x09, "esc": 0x1B, "escape": 0x1B, "enter": 0x0D, "space": 0x20,
        "backspace": 0x08, "insert": 0x2D, "delete": 0x2E, "del": 0x2E,
        "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28,
        "home": 0x24, "end": 0x23, "pageup": 0x21, "pagedown": 0x22,
        "volumeup": 0xAF, "volumedown": 0xAE, "volumemute": 0xAD,
        "playpause": 0xB3, "nexttrack": 0xB0, "prevtrack": 0xB1,
        "f1": 0x70, "f2": 0x71, "f3": 0x72, "f4": 0x73, "f5": 0x74, "f6": 0x75,
        "f7": 0x76, "f8": 0x77, "f9": 0x78, "f10": 0x79, "f11": 0x7A, "f12": 0x7B,
    }
    EXTENDED_VKS = frozenset({0x5B, 0x25, 0x26, 0x27, 0x28, 0x2D, 0x2E, 0x24, 0x23,
                              0x21, 0x22, 0xAF, 0xAE, 0xAD, 0xB3, 0xB0, 0xB1})

    def __init__(self):
        self.user32 = ctypes.windll.user32
        self.user32.SetProcessDPIAware()
        self.screen_w = int(self.user32.GetSystemMetrics(0))
        self.screen_h = int(self.user32.GetSystemMetrics(1))

        self.user32.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
        self.user32.SetCursorPos.restype = wintypes.BOOL
        self.user32.mouse_event.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
                                            wintypes.DWORD, ctypes.c_void_p]
        self.user32.mouse_event.restype = None
        self.user32.keybd_event.argtypes = [wintypes.BYTE, wintypes.BYTE, wintypes.DWORD,
                                            ctypes.c_void_p]
        self.user32.keybd_event.restype = None

        pt = wintypes.POINT()
        self.user32.GetCursorPos(ctypes.byref(pt))
        self.x, self.y = int(pt.x), int(pt.y)
        self.left_down = False
        self.move_count = 0
        self.counts = collections.Counter()

    def move(self, x, y):
        x = max(0, min(self.screen_w - 1, int(x)))
        y = max(0, min(self.screen_h - 1, int(y)))
        self.x, self.y = x, y
        self.user32.SetCursorPos(x, y)
        self.move_count += 1

    def left_click(self):
        self.user32.mouse_event(self.MOUSEEVENTF_LEFTDOWN, 0, 0, 0, None)
        self.user32.mouse_event(self.MOUSEEVENTF_LEFTUP, 0, 0, 0, None)
        self.counts["left_click"] += 1

    def right_click(self):
        self.user32.mouse_event(self.MOUSEEVENTF_RIGHTDOWN, 0, 0, 0, None)
        self.user32.mouse_event(self.MOUSEEVENTF_RIGHTUP, 0, 0, 0, None)
        self.counts["right_click"] += 1

    def mouse_down(self):
        if not self.left_down:
            self.user32.mouse_event(self.MOUSEEVENTF_LEFTDOWN, 0, 0, 0, None)
            self.left_down = True
            self.counts["mouse_down"] += 1

    def mouse_up(self):
        if self.left_down:
            self.user32.mouse_event(self.MOUSEEVENTF_LEFTUP, 0, 0, 0, None)
            self.left_down = False
            self.counts["mouse_up"] += 1

    def double_click(self):
        for _ in range(2):
            self.user32.mouse_event(self.MOUSEEVENTF_LEFTDOWN, 0, 0, 0, None)
            self.user32.mouse_event(self.MOUSEEVENTF_LEFTUP, 0, 0, 0, None)
            time.sleep(0.04)
        self.counts["double_click"] += 1

    def middle_click(self):
        self.user32.mouse_event(self.MOUSEEVENTF_MIDDLEDOWN, 0, 0, 0, None)
        self.user32.mouse_event(self.MOUSEEVENTF_MIDDLEUP, 0, 0, 0, None)
        self.counts["middle_click"] += 1

    @classmethod
    def parse_hotkey(cls, combo: str) -> list[int]:
        tokens = [t.strip().lower() for t in combo.split("+") if t.strip()]
        if not tokens:
            raise ValueError("快捷键为空")
        vks = []
        for t in tokens:
            if len(t) == 1 and t.isalpha():
                vks.append(ord(t.upper()))
            elif len(t) == 1 and t.isdigit():
                vks.append(ord(t))
            elif t in cls.VK_MAP:
                vks.append(cls.VK_MAP[t])
            else:
                raise ValueError(f"不支持的按键：{t}")
        return vks

    def _key_event(self, vk: int, up: bool):
        flags = (self.KEYEVENTF_KEYUP if up else 0)
        if vk in self.EXTENDED_VKS:
            flags |= self.KEYEVENTF_EXTENDEDKEY
        self.user32.keybd_event(vk, 0, flags, None)

    def hotkey(self, combo: str):
        vks = self.parse_hotkey(combo)
        for vk in vks:
            self._key_event(vk, False)
            time.sleep(0.005)
        time.sleep(0.01)
        for vk in reversed(vks):
            self._key_event(vk, True)
            time.sleep(0.005)
        self.counts["hotkey:" + combo.strip().lower()] += 1

    def wheel(self, delta: int):
        self.user32.mouse_event(self.MOUSEEVENTF_WHEEL, 0, 0, int(delta) & 0xFFFFFFFF, None)
        self.counts["wheel_up" if delta > 0 else "wheel_down"] += 1

    def zoom(self, direction: int):
        delta = 120 if direction > 0 else -120
        self.user32.keybd_event(self.VK_CONTROL, 0, 0, None)
        self.user32.mouse_event(self.MOUSEEVENTF_WHEEL, 0, 0, delta & 0xFFFFFFFF, None)
        self.user32.keybd_event(self.VK_CONTROL, 0, self.KEYEVENTF_KEYUP, None)
        self.counts["zoom_in" if direction > 0 else "zoom_out"] += 1

    def cleanup(self):
        self.mouse_up()


def get_screen_size():
    try:
        u = ctypes.windll.user32
        return int(u.GetSystemMetrics(0)), int(u.GetSystemMetrics(1))
    except Exception:
        return 1920, 1080


# ---------------------------------------------------------------------------
# 手势 -> 鼠标控制状态机
# ---------------------------------------------------------------------------

def _clamp01(v: float) -> float:
    return 0.0 if v < 0.0 else 1.0 if v > 1.0 else v


class GestureMouseController:
    # 指尖活动区域（映射到整个屏幕）：x/y 在画面中的归一化范围
    ACTIVE_X0, ACTIVE_X1 = 0.12, 0.88
    ACTIVE_Y0, ACTIVE_Y1 = 0.10, 0.85

    def __init__(self, backend, screen_w: int, screen_h: int,
                 pinch_enabled: bool = True, smooth: bool = True, custom_matcher=None):
        self.backend = backend
        self.screen_w, self.screen_h = int(screen_w), int(screen_h)
        self.x = float(backend.x)
        self.y = float(backend.y)
        self.pinch_enabled = pinch_enabled
        self.smooth = smooth

        # 自定义手势模板（Matcher，可为 None）
        self.custom_matcher = custom_matcher
        self._custom_by_key = {}
        self.rows = list(CONTROL_ROWS)
        palette = [ROSE, MINT, ORANGE, VIOLET, PINK, CYAN, AMBER, (130, 200, 255)]
        if custom_matcher is not None:
            for i, g in enumerate(custom_matcher.store.gestures):
                key = "custom:" + g["name"]
                self._custom_by_key[key] = g
                self.rows.append((key, g["name"], cg.action_label(g["action"]),
                                  palette[i % len(palette)]))
        self.custom_match = None
        self.last_custom_click = -99.0
        self.move_key = "Pointing_Up"

        # 手势去抖
        self._last_raw = None
        self._raw_count = 0
        self.stable = "None"

        # 捏合拖拽
        self._pinch_shape = False
        self._pinch_on = 0
        self._pinch_off = 0
        self.dragging = False

        # 连续动作
        self.continuous = None
        self.continuous_gesture = None
        self.next_fire = 0.0

        # 离散动作
        self.last_left_click = -99.0
        self.last_right_click = -99.0

        # HUD / 日志
        self.active_row_key = None
        self.move_active = False
        self.pointer_norm = None
        self.toast_msg = ""
        self.toast_color = CYAN
        self.toast_time = -99.0
        self.action_log = []
        self.clock = 0.0

    @staticmethod
    def _dist(a, b):
        return math.hypot(a[0] - b[0], a[1] - b[1])

    def _log(self, clock, action, **kw):
        entry = {"t": round(clock, 2), "action": action}
        entry.update(kw)
        self.action_log.append(entry)

    def _toast(self, msg, color, clock):
        self.toast_msg = msg
        self.toast_color = color
        self.toast_time = clock

    def _on_stable_change(self, prev, new, clock):
        # 捏合 / 拖拽过程中忽略握拳、剪刀手等点击手势，避免误触发
        if self.dragging or self._pinch_shape:
            return
        # ---- 自定义手势：离散动作（点击 / 快捷键） ----
        if new.startswith("custom:"):
            g = self._custom_by_key.get(new)
            if not g:
                return
            action = g["action"]
            name = g["name"]
            label = cg.action_label(action)
            if action in cg.DISCRETE_CLICK_ACTIONS:
                if clock - self.last_custom_click < 0.35:
                    return
                if action == "left_click":
                    self.backend.left_click()
                elif action == "right_click":
                    self.backend.right_click()
                elif action == "double_click":
                    self.backend.double_click()
                elif action == "middle_click":
                    self.backend.middle_click()
                self.last_custom_click = clock
                self._toast(f"{name} · {label}", CYAN, clock)
                self._log(clock, "custom_" + action, gesture=new,
                          x=int(round(self.x)), y=int(round(self.y)))
            elif action.startswith("hotkey:"):
                if clock - self.last_custom_click < 0.35:
                    return
                combo = action.split(":", 1)[1].strip()
                try:
                    self.backend.hotkey(combo)
                except Exception as exc:
                    self._toast(f"{name} · 快捷键失败", ROSE, clock)
                    self._log(clock, "custom_hotkey_error", gesture=new, error=str(exc))
                    return
                self.last_custom_click = clock
                self._toast(f"{name} · 快捷键 {combo.upper()}", VIOLET, clock)
                self._log(clock, "custom_hotkey", gesture=new, combo=combo)
            return
        if new == "Closed_Fist":
            if clock - self.last_left_click >= 0.35:
                self.backend.left_click()
                self.last_left_click = clock
                self._toast("左键单击", CYAN, clock)
                self._log(clock, "left_click", x=int(round(self.x)), y=int(round(self.y)))
        elif new == "Victory":
            if clock - self.last_right_click >= 0.35:
                self.backend.right_click()
                self.last_right_click = clock
                self._toast("右键单击", AMBER, clock)
                self._log(clock, "right_click", x=int(round(self.x)), y=int(round(self.y)))

    def _fire_continuous(self, clock):
        action = self.continuous
        if action == "zoom_in":
            self.backend.zoom(+1)
        elif action == "zoom_out":
            self.backend.zoom(-1)
        elif action == "scroll_up":
            self.backend.wheel(+120)
        elif action == "scroll_down":
            self.backend.wheel(-120)
        else:
            return
        msg = CONTINUOUS_MSG[action]
        if self.continuous_gesture and self.continuous_gesture.startswith("custom:"):
            g = self._custom_by_key.get(self.continuous_gesture)
            if g:
                msg = f"{g['name']} · {msg}"
        self._toast(msg, CONTINUOUS_COLOR[action], clock)
        self._log(clock, action, x=int(round(self.x)), y=int(round(self.y)))

    def _stop_continuous(self, clock):
        if self.continuous is not None:
            self._log(clock, "stop_" + self.continuous)
            self.continuous = None
            self.continuous_gesture = None

    def _move_pointer(self, fx, fy, clock):
        nx = _clamp01((fx - self.ACTIVE_X0) / (self.ACTIVE_X1 - self.ACTIVE_X0))
        ny = _clamp01((fy - self.ACTIVE_Y0) / (self.ACTIVE_Y1 - self.ACTIVE_Y0))
        tx = nx * (self.screen_w - 1)
        ty = ny * (self.screen_h - 1)
        dx, dy = tx - self.x, ty - self.y
        dist = math.hypot(dx, dy)
        if self.smooth:
            if dist > 220:
                alpha = 0.55
            elif dist > 60:
                alpha = 0.30
            else:
                alpha = 0.14
        else:
            alpha = 1.0
        self.x += dx * alpha
        self.y += dy * alpha
        ix, iy = int(round(self.x)), int(round(self.y))
        if ix != self.backend.x or iy != self.backend.y:
            self.backend.move(ix, iy)

    def update(self, info, ts_ms: int):
        clock = ts_ms / 1000.0
        self.clock = clock
        lms = info["landmarks"] if info else None

        # ---- 0. 自定义手势匹配（优先于内置手势，命中后覆盖内置映射） ----
        custom = None
        if self.custom_matcher is not None and lms:
            custom = self.custom_matcher.match(lms)
        self.custom_match = custom
        if custom is not None:
            raw = custom["key"]
        else:
            raw = info["gesture"] if info else "None"

        # ---- 1. 捏合几何判定（自定义，独立于预置手势分类） ----
        self._pinch_shape = False
        if self.pinch_enabled and lms and custom is None:
            palm = self._dist(lms[0], lms[9])
            if palm > 1e-5:
                ratio = self._dist(lms[4], lms[8]) / palm      # 拇指尖-食指尖距离 / 掌长
                reach = self._dist(lms[0], lms[8]) / palm      # 手腕-食指尖距离 / 掌长
                if self.dragging:
                    self._pinch_shape = (ratio < 0.46 and reach > 1.08)
                else:
                    self._pinch_shape = (ratio < 0.38 and reach > 1.20)

        # ---- 2. 去抖得到稳定手势 ----
        if raw == self._last_raw:
            self._raw_count += 1
        else:
            self._last_raw = raw
            self._raw_count = 1
        need = 3 if raw == "None" else 2
        if self._raw_count >= need and self.stable != raw:
            prev = self.stable
            self.stable = raw
            self._on_stable_change(prev, raw, clock)

        # ---- 3. 捏合拖拽状态机 ----
        if self.pinch_enabled:
            if self._pinch_shape:
                self._pinch_on += 1
                self._pinch_off = 0
            else:
                self._pinch_off += 1
                self._pinch_on = 0

            if not self.dragging and self._pinch_shape and self._pinch_on >= 2:
                self.dragging = True
                if self.continuous is not None:
                    self._stop_continuous(clock)
                self.backend.mouse_down()
                self._toast("按住左键 · 拖拽", ROSE, clock)
                self._log(clock, "drag_start", x=int(round(self.x)), y=int(round(self.y)))
            elif self.dragging and (lms is None or (not self._pinch_shape and self._pinch_off >= 2)):
                self.dragging = False
                self.backend.mouse_up()
                self._toast("松开左键 · 结束拖拽", ROSE, clock)
                self._log(clock, "drag_end", x=int(round(self.x)), y=int(round(self.y)))

        # ---- 4. 连续动作（放大 / 缩小 / 滚轮滚动） ----
        desired = None
        if not self.dragging:
            if self.stable.startswith("custom:"):
                g = self._custom_by_key.get(self.stable)
                act = g["action"] if g else None
                desired = act if act in cg.CONTINUOUS_ACTIONS else None
            else:
                desired = CONTINUOUS_GESTURE.get(self.stable)

        if desired != self.continuous:
            if desired is None:
                self._stop_continuous(clock)
            else:
                self.continuous = desired
                self.continuous_gesture = self.stable
                self._fire_continuous(clock)
                self._log(clock, desired + "_start")
                self.next_fire = clock + 0.30
        elif desired is not None and clock >= self.next_fire:
            self._fire_continuous(clock)
            self.next_fire = clock + CONTINUOUS_INTERVAL[desired]

        # ---- 5. 指针移动 ----
        self.move_active = False
        self.pointer_norm = None
        self.move_key = "Pointing_Up"
        custom_move_key = None
        if custom is not None and custom["action"] == "move":
            custom_move_key = custom["key"]
        elif self.stable.startswith("custom:"):
            g = self._custom_by_key.get(self.stable)
            if g and g["action"] == "move":
                custom_move_key = self.stable
        if lms is not None:
            if self.dragging:
                fx = (lms[4][0] + lms[8][0]) / 2.0
                fy = (lms[4][1] + lms[8][1]) / 2.0
                self.pointer_norm = (fx, fy)
                self._move_pointer(fx, fy, clock)
                self.move_active = True
            elif custom_move_key is not None:
                fx, fy = lms[8][0], lms[8][1]
                self.pointer_norm = (fx, fy)
                self._move_pointer(fx, fy, clock)
                self.move_active = True
                self.move_key = custom_move_key
            elif raw == "Pointing_Up" or self.stable == "Pointing_Up":
                fx, fy = lms[8][0], lms[8][1]
                self.pointer_norm = (fx, fy)
                self._move_pointer(fx, fy, clock)
                self.move_active = True

        # ---- 6. HUD 高亮行 ----
        if self.dragging:
            self.active_row_key = "Pinch"
        elif self.continuous is not None:
            self.active_row_key = self.continuous_gesture
        elif self.move_active:
            self.active_row_key = self.move_key
        elif self.stable.startswith("custom:"):
            g = self._custom_by_key.get(self.stable)
            self.active_row_key = self.stable if (g and g["action"] == "none") else None
        else:
            self.active_row_key = None

        return self.active_row_key

    def summary(self):
        b = self.backend
        counts = dict(b.counts)
        summary = {
            "cursor": {"x": int(round(self.x)), "y": int(round(self.y)),
                       "screen_w": self.screen_w, "screen_h": self.screen_h},
            "move_events": int(b.move_count),
            "counts": counts,
            "action_log_size": len(self.action_log),
        }
        if self.custom_matcher is not None:
            summary["custom_gestures"] = self.custom_matcher.store.summary()
        return summary


# ---------------------------------------------------------------------------
# 控制 HUD 叠加
# ---------------------------------------------------------------------------

def draw_control_hud(frame: np.ndarray, controller: GestureMouseController,
                     control_enabled: bool) -> np.ndarray:
    h, w = frame.shape[:2]
    s = min(w / 960.0, h / 720.0)
    out = frame

    # 指尖定位环
    if controller.pointer_norm is not None:
        fx, fy = controller.pointer_norm
        px, py = int(round(fx * w)), int(round(fy * h))
        col_rgb = ROSE if controller.dragging else CYAN
        c = rs.bgr_of(col_rgb)
        r = int(28 * s)
        cv2.circle(out, (px, py), r + 3, (10, 14, 20), max(3, int(5 * s)), cv2.LINE_AA)
        cv2.circle(out, (px, py), r, c, max(2, int(3 * s)), cv2.LINE_AA)
        cv2.circle(out, (px, py), max(3, int(4 * s)), (255, 255, 255), -1, cv2.LINE_AA)
        for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            cv2.line(out, (px + int(dx * (r - 9 * s)), py + int(dy * (r - 9 * s))),
                     (px + int(dx * (r + 10 * s)), py + int(dy * (r + 10 * s))),
                     c, max(2, int(3 * s)), cv2.LINE_AA)

    pil = Image.fromarray(cv2.cvtColor(out, cv2.COLOR_BGR2RGB)).convert("RGBA")
    ov = Image.new("RGBA", pil.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(ov)

    # 右侧：手势映射面板（内置手势 + 自定义手势）
    rows = getattr(controller, "rows", CONTROL_ROWS)
    panel_w = int(296 * s)
    base_row_h = int(28 * s)
    header_h = int(44 * s)
    x0 = w - int(18 * s) - panel_w
    y0 = int(98 * s)
    avail_h = max(0, (h - int(190 * s)) - y0 - header_h - int(12 * s))
    if len(rows) * base_row_h <= avail_h:
        row_h = base_row_h
        rows_show = rows
    else:
        row_h = max(int(18 * s), avail_h // max(1, len(rows)))
        rows_show = rows[:max(1, avail_h // max(1, row_h))]
    row_k = row_h / float(base_row_h) if base_row_h else 1.0
    panel_h = header_h + len(rows_show) * row_h + int(12 * s)
    d.rounded_rectangle([x0, y0, x0 + panel_w, y0 + panel_h], radius=int(14 * s),
                        fill=(8, 14, 22, 200), outline=(*CYAN, 190), width=max(1, int(2 * s)))
    d.text((x0 + int(16 * s), y0 + int(9 * s)), "手势操控 · 鼠标",
           font=rs.font(rs.FONT_BOLD, 18 * s), fill=(255, 255, 255, 255))

    status = "鼠标已接管" if control_enabled else "模拟模式"
    status_color = ORANGE if control_enabled else (150, 172, 194)
    sf = rs.font(rs.FONT_BOLD, 11.5 * s)
    stb = d.textbbox((0, 0), status, font=sf)
    stw = stb[2] - stb[0]
    sw = stw + int(18 * s)
    sx1 = x0 + panel_w - int(10 * s)
    sx0 = sx1 - sw
    d.rounded_rectangle([sx0, y0 + int(11 * s), sx1, y0 + int(35 * s)], radius=int(12 * s),
                        fill=(*status_color, 45), outline=(*status_color, 210), width=max(1, int(1.4 * s)))
    d.text((sx0 + int(9 * s), y0 + int(14 * s)), status, font=sf, fill=(*status_color, 255))

    for i, (key, name_cn, desc, color) in enumerate(rows_show):
        ry = y0 + header_h + i * row_h
        active = (controller.active_row_key == key)
        if active:
            d.rounded_rectangle([x0 + int(8 * s), ry, x0 + panel_w - int(8 * s),
                                 ry + row_h - max(2, int(4 * s * row_k))],
                                radius=int(8 * s), fill=(*color, 68),
                                outline=(*color, 235), width=max(1, int(1.6 * s)))
        dot_col = color if active else tuple(int(v * 0.72) for v in color)
        cy = ry + row_h // 2 - int(2 * s * row_k)
        rr = max(3, int(4.5 * s * row_k))
        dx0 = x0 + int(17 * s)
        d.ellipse([dx0 - rr, cy - rr, dx0 + rr, cy + rr], fill=(*dot_col, 255))

        nf = rs.font(rs.FONT_BOLD if active else rs.FONT_REG, max(9.0, 13.5 * s * row_k))
        d.text((x0 + int(30 * s), ry + int(4 * s * row_k)), name_cn, font=nf,
               fill=(255, 255, 255, 255) if active else (208, 222, 236, 245))

        df = rs.font(rs.FONT_BOLD if active else rs.FONT_REG, max(8.0, 12.0 * s * row_k))
        dtb = d.textbbox((0, 0), desc, font=df)
        dtw = dtb[2] - dtb[0]
        d.text((x0 + panel_w - int(16 * s) - dtw, ry + int(6 * s * row_k)), desc, font=df,
               fill=(*color, 255) if active else (148, 170, 192, 235))

    # 右下角：动作提示 toast
    age = controller.clock - controller.toast_time
    if controller.toast_msg and 0.0 <= age <= 0.85:
        alpha = int(255 * min(1.0, max(0.0, (0.85 - age) / 0.30)))
        tf = rs.font(rs.FONT_BOLD, 18 * s)
        tb = d.textbbox((0, 0), controller.toast_msg, font=tf)
        tw, th = tb[2] - tb[0], tb[3] - tb[1]
        tx1 = w - int(18 * s)
        tx0 = tx1 - tw - int(30 * s)
        ty0 = h - int(176 * s) - th - int(20 * s)
        d.rounded_rectangle([tx0, ty0, tx1, ty0 + th + int(20 * s)], radius=int(14 * s),
                            fill=(8, 14, 22, int(alpha * 0.88)),
                            outline=(*controller.toast_color, alpha), width=max(1, int(2 * s)))
        d.text((tx0 + int(15 * s), ty0 + int(8 * s)), controller.toast_msg, font=tf,
               fill=(255, 255, 255, alpha))

    pil = Image.alpha_composite(pil, ov).convert("RGB")
    return cv2.cvtColor(np.array(pil), cv2.COLOR_RGB2BGR)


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

    if args.control:
        backend = WinMouseBackend()
    else:
        sw, sh = get_screen_size()
        backend = DryRunBackend(sw, sh)

    custom_matcher = None
    if not args.no_custom:
        custom_path = args.custom_config
        if not os.path.isabs(custom_path):
            custom_path = os.path.join(ROOT, custom_path)
        custom_store = cg.CustomGestureStore(custom_path)
        if custom_store.gestures:
            custom_matcher = cg.CustomGestureMatcher(custom_store)

    controller = GestureMouseController(
        backend, backend.screen_w, backend.screen_h,
        pinch_enabled=not args.no_pinch, smooth=not args.no_smooth,
        custom_matcher=custom_matcher,
    )
    custom_desc = "none"
    if custom_matcher is not None:
        custom_desc = ", ".join(f"{g['name']}->{g['action']}" for g in custom_matcher.store.gestures)

    model_path = args.model if os.path.isabs(args.model) else os.path.join(ROOT, args.model)
    state = rs.StreamState()
    options = vision.GestureRecognizerOptions(
        base_options=mp_tasks.BaseOptions(model_asset_path=model_path),
        running_mode=vision.RunningMode.LIVE_STREAM,
        num_hands=args.max_hands,
        min_hand_detection_confidence=0.5,
        min_hand_presence_confidence=0.5,
        result_callback=rs.make_callback(state),
    )

    save_path = None
    raw_path = None
    if args.save and not args.no_save:
        save_path = args.save if os.path.isabs(args.save) else os.path.join(ROOT, args.save)
        os.makedirs(os.path.dirname(save_path), exist_ok=True)
        raw_path = save_path + ".raw.mp4"
    out_fps = src_fps if not is_camera else 30.0

    writer = None
    out_size = None
    show = not args.no_show
    history = collections.deque(maxlen=300)
    frame_idx = 0
    last_ts = -1
    last_latency = 0.0
    fps_ema = src_fps
    last_wall = time.perf_counter()
    start = time.perf_counter()
    latest_info = None

    print(f"LIVE_STREAM MOUSE | source={src} | control={'ON' if args.control else 'DRY-RUN'} | "
          f"screen={backend.screen_w}x{backend.screen_h} | fps={out_fps:.1f} | save={save_path} | "
          f"custom=[{custom_desc}]")

    t_loop0 = None
    t_loop1 = None
    # 注：mediapipe 1.5.0 的 LIVE_STREAM recognizer.close() 在 Windows 上会阻塞约 42 秒，
    # 因此这里不使用 with / close()，在保存完结果后用 os._exit(0) 直接退出进程。
    recognizer = vision.GestureRecognizer.create_from_options(options)
    t_loop0 = time.perf_counter()
    try:
        while True:
            ok, frame = cap.read()
            if not ok:
                break
            # 镜像画面：用户右手向右移动 -> 指针向右移动（符合照镜子直觉）
            frame = cv2.flip(frame, 1)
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

            # 手势 -> 鼠标动作
            controller.update(latest_info, ts)

            gesture = latest_info["gesture"] if latest_info else "None"
            history.append(rs.GESTURE_COLOR.get(gesture, GRAY) if gesture != "None" else None)

            frame_out = rs.annotate(frame, latest_info, frame_idx, fps_ema, last_latency, history)
            frame_out = draw_control_hud(frame_out, controller, args.control)

            if raw_path:
                if writer is None:
                    writer = cv2.VideoWriter(raw_path, cv2.VideoWriter_fourcc(*"mp4v"),
                                             out_fps, out_size)
                    if not writer.isOpened():
                        raise RuntimeError("VideoWriter 打开失败")
                writer.write(frame_out)

            if show:
                cv2.imshow("MediaPipe Gesture Mouse Control (LIVE_STREAM)", frame_out)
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
    finally:
        backend.cleanup()
        cap.release()
        if writer is not None:
            writer.release()
        if show:
            cv2.destroyAllWindows()
    t_loop1 = time.perf_counter()

    elapsed = time.perf_counter() - start
    t_transcode0 = time.perf_counter()
    if raw_path and os.path.exists(raw_path):
        rs.transcode_h264(raw_path, save_path)
        os.remove(raw_path)
    t_transcode1 = time.perf_counter()

    lat = list(state.latencies)
    lat_sorted = sorted(lat)
    p95 = lat_sorted[min(len(lat_sorted) - 1, int(round(0.95 * (len(lat_sorted) - 1))))] if lat else 0.0
    summary = {
        "mode": "LIVE_STREAM",
        "control": "ON" if args.control else "DRY_RUN",
        "mediapipe": mp.__version__,
        "model": "gesture_recognizer.task",
        "source": src,
        "camera": is_camera,
        "frames": frame_idx,
        "callbacks": state.callbacks,
        "duration_s": round(elapsed, 2),
        "fps": round(out_fps, 2),
        "timing_s": {
            "setup": round(t_loop0 - start, 2) if t_loop0 else None,
            "loop": round(t_loop1 - t_loop0, 2) if t_loop0 and t_loop1 else None,
            "transcode": round(t_transcode1 - t_transcode0, 2),
        },
        "latency_ms": {
            "mean": round(statistics.mean(lat), 2) if lat else None,
            "p95": round(p95, 2) if lat else None,
            "max": round(max(lat), 2) if lat else None,
        },
        "controller": controller.summary(),
        "action_log": controller.action_log,
        "output": save_path,
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))

    stats_path = os.path.join(OUTPUTS, "mouse_control_stats.json")
    with open(stats_path, "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)
    print("STATS  ->", stats_path)
    if save_path:
        print("OUTPUT ->", save_path)
    import sys
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(0)


def main():
    p = argparse.ArgumentParser(description="MediaPipe 手势操控鼠标（LIVE_STREAM）")
    p.add_argument("--source", default="0", help="摄像头编号（如 0）或视频文件路径")
    p.add_argument("--model", default=os.path.join("assets", "gesture_recognizer.task"))
    p.add_argument("--max-hands", type=int, default=1)
    p.add_argument("--max-width", type=int, default=960)
    p.add_argument("--duration", type=float, default=0.0, help="摄像头模式下运行秒数，0 表示不限")
    p.add_argument("--control", action="store_true",
                   help="真正接管 Windows 鼠标/键盘（不传则只做模拟预览，不注入系统事件）")
    p.add_argument("--no-pinch", action="store_true", help="关闭捏合拖拽")
    p.add_argument("--no-smooth", action="store_true", help="关闭指针平滑滤波")
    p.add_argument("--custom-config", default=os.path.join("assets", "custom_gestures.json"),
                   help="自定义手势模板 JSON（默认 assets\\custom_gestures.json，可用 gesture_lab.py 录制）")
    p.add_argument("--no-custom", action="store_true", help="忽略自定义手势，只用内置手势")
    p.add_argument("--save", default=None, help="保存标注后的视频路径（如 outputs\\mouse_control_demo.mp4）")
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
