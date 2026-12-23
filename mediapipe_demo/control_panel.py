# -*- coding: utf-8 -*-
"""QuickFinger 黑色控制面板（OpenCV + PIL 自绘）与用户参数持久化。"""

from __future__ import annotations

import json
import os
import time

import cv2
import numpy as np
from PIL import Image, ImageDraw

import run_stream as rs
from updater import display_version, get_current_version

# 注：OpenCV Win32 窗口标题按 ANSI 写入，中文会显示乱码且导致 FindWindowW 匹配失败，
# 因此窗口标题统一用 ASCII；界面内部文字仍为中文。
PANEL_TITLE = "QuickFinger Control Panel"
PANEL_W = 500
PANEL_H = 1200
CARD_X = 12
CARD_W = PANEL_W - 24
SLIDER_X0 = 30
SLIDER_X1 = PANEL_W - 30
SECTION_Y = 94
SECTION_H = 182
SECTION_GAP = 8
ROW_H = 46
CAPSULE_CARD_H = 110
CAPSULE_MIN_SCALE = 0.35
CAPSULE_MAX_SCALE = 1.40
CAPSULE_COMPACT_THRESHOLD = 0.80   # 与 float_capsule.COMPACT_THRESHOLD 保持一致
UPDATE_CARD_H = 136

# 统一单色暗黑主题（RGB）：黑/白/灰，不使用彩色强调色
BG_TOP = (8, 8, 9)
BG_BOT = (2, 2, 3)
CARD_BG = (15, 15, 16)
CARD_BORDER = (46, 46, 49)
CARD_DIVIDER = (210, 210, 214)
TRACK_BG = (52, 52, 56)
TEXT = (245, 245, 246)
TEXT_SOFT = (214, 214, 218)
MUTED = (166, 166, 171)
DIM = (124, 124, 129)
ACCENT = (234, 234, 238)


DEFAULT_SETTINGS = {
    "gain": 1.25,
    "smooth": 0.55,
    "deadzone": 0.0003,
    "swipe_steps": 3,
    "swipe_repeat_s": 0.18,
    "swipe_min_dist": 0.10,
    "click_cooldown_s": 0.35,
    "zoom_repeat_s": 0.16,
    "hold_seconds": 3.0,
    "five_pinch_enabled": True,
    "zoom_gate_enabled": True,
    "capsule_enabled": False,
    "capsule_size": 1.00,
    "capsule_x": -1,
    "capsule_y": -1,
}

SETTING_LIMITS = {
    "gain": (0.4, 3.0),
    "smooth": (0.10, 0.95),
    "deadzone": (0.0001, 0.0020),
    "swipe_steps": (1, 10),
    "swipe_repeat_s": (0.08, 0.40),
    "swipe_min_dist": (0.05, 0.25),
    "click_cooldown_s": (0.15, 1.20),
    "zoom_repeat_s": (0.08, 0.40),
    "hold_seconds": (1.0, 5.0),
    "capsule_size": (CAPSULE_MIN_SCALE, CAPSULE_MAX_SCALE),
}
INT_KEYS = {"swipe_steps"}
BOOL_KEYS = {"five_pinch_enabled", "zoom_gate_enabled", "capsule_enabled"}
POS_KEYS = {"capsule_x", "capsule_y"}   # 悬浮胶囊上次拖动位置（-1 表示自动放在右上角）


def _clamp(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, v))


class UserSettings:
    """控制面板参数持久化（默认 outputs/user_settings.json）。"""

    def __init__(self, path: str):
        self.path = path
        self.values = dict(DEFAULT_SETTINGS)
        self.load()

    def _coerce(self, key: str, value):
        if key in POS_KEYS:
            try:
                return int(round(float(value)))
            except (TypeError, ValueError):
                return int(DEFAULT_SETTINGS[key])
        if key in BOOL_KEYS:
            return bool(value)
        lo, hi = SETTING_LIMITS[key]
        try:
            f = float(value)
        except (TypeError, ValueError):
            return DEFAULT_SETTINGS[key]
        f = _clamp(f, lo, hi)
        if key in INT_KEYS:
            return int(round(f))
        return round(f, 5)

    def load(self):
        if not self.path or not os.path.exists(self.path):
            return
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except Exception:
            return
        if not isinstance(data, dict):
            return
        src = data.get("settings", data)
        if not isinstance(src, dict):
            return
        for key in DEFAULT_SETTINGS:
            if key in src:
                self.values[key] = self._coerce(key, src[key])

    def get(self, key: str):
        return self.values.get(key, DEFAULT_SETTINGS.get(key))

    def set(self, key: str, value):
        if key in DEFAULT_SETTINGS:
            self.values[key] = self._coerce(key, value)

    def reset_defaults(self):
        self.values = dict(DEFAULT_SETTINGS)
        self.save()

    def as_dict(self) -> dict:
        return dict(self.values)

    def save(self):
        parent = os.path.dirname(os.path.abspath(self.path))
        os.makedirs(parent, exist_ok=True)
        payload = {"version": 1, "settings": self.values}
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
        os.replace(tmp, self.path)


# 滑块定义：顺序同时决定界面布局
SLIDERS = [
    {"key": "gain", "label": "移动灵敏度", "min": 0.4, "max": 3.0, "step": 0.05,
     "decimals": 2, "fmt": "{:.2f}×"},
    {"key": "smooth", "label": "平滑系数", "min": 0.10, "max": 0.95, "step": 0.01,
     "decimals": 2, "fmt": "{:.2f}"},
    {"key": "deadzone", "label": "指针死区", "min": 0.0001, "max": 0.0020, "step": 0.0001,
     "decimals": 4, "fmt": "{:.4f}"},
    {"key": "swipe_steps", "label": "滚动步数", "min": 1, "max": 10, "step": 1,
     "decimals": 0, "fmt": "{:.0f} 格"},
    {"key": "swipe_repeat_s", "label": "滚动间隔", "min": 0.08, "max": 0.40, "step": 0.01,
     "decimals": 2, "fmt": "{:.2f} s"},
    {"key": "swipe_min_dist", "label": "滑动触发距离", "min": 0.05, "max": 0.25, "step": 0.005,
     "decimals": 3, "fmt": "{:.3f}"},
    {"key": "click_cooldown_s", "label": "点击冷却", "min": 0.15, "max": 1.20, "step": 0.05,
     "decimals": 2, "fmt": "{:.2f} s"},
    {"key": "zoom_repeat_s", "label": "缩放间隔", "min": 0.08, "max": 0.40, "step": 0.01,
     "decimals": 2, "fmt": "{:.2f} s"},
    {"key": "hold_seconds", "label": "长按触发", "min": 1.0, "max": 5.0, "step": 0.25,
     "decimals": 2, "fmt": "{:.2f} s"},
    {"key": "capsule_size", "label": "胶囊大小", "min": CAPSULE_MIN_SCALE, "max": CAPSULE_MAX_SCALE,
     "step": 0.05, "decimals": 2, "fmt": "{:.2f}×"},
]
SLIDER_BY_KEY = {s["key"]: s for s in SLIDERS}

SECTIONS = [
    ("鼠标指针", ["gain", "smooth", "deadzone"]),
    ("滚动手势", ["swipe_steps", "swipe_repeat_s", "swipe_min_dist"]),
    ("点击与长按", ["click_cooldown_s", "zoom_repeat_s", "hold_seconds"]),
]


class ControlPanel:
    """黑色控制面板：自绘界面 + 鼠标事件交互，实时修改控制器参数。"""

    def __init__(self, controller, settings: UserSettings, tuner, control_enabled: bool = False,
                 updater=None):
        self.controller = controller
        self.settings = settings
        self.tuner = tuner
        self.updater = updater
        self.control_enabled = bool(control_enabled)
        self._dragging = None
        self._cache_img = None
        self._cache_sig = None
        self._cache_t = 0.0
        self._force_render = False
        self._build_layout()
        self.apply_all()

    # ------------------------------------------------------------------ 布局
    def _build_layout(self):
        self._slider_rows = {}
        self._section_boxes = []
        y = SECTION_Y
        for title, keys in SECTIONS:
            self._section_boxes.append((y, y + SECTION_H, title, keys))
            row_y = y + 38
            for key in keys:
                self._slider_rows[key] = {
                    "top": row_y,
                    "bottom": row_y + ROW_H - 2,
                    "track_y": row_y + 31,
                    "rect": (CARD_X + 8, row_y - 3, CARD_X + CARD_W - 8, row_y + ROW_H - 5),
                }
                row_y += ROW_H
            y += SECTION_H + SECTION_GAP

        # 手势开关卡片（y=664..736）
        self._toggles_box = (y, y + 72)
        ty = y + 38
        self._toggle_rects = {
            "five_pinch_enabled": (196, ty, 242, ty + 26),
            "zoom_gate_enabled": (426, ty, 472, ty + 26),
        }
        # 悬浮胶囊卡片（开启开关 + 胶囊大小滑块；小尺寸只显示图标）
        cy = self._toggles_box[1] + SECTION_GAP
        self._capsule_box = (cy, cy + CAPSULE_CARD_H)
        self._capsule_switch_rect = (426, cy + 8, 472, cy + 34)
        row_y = cy + 44
        self._slider_rows["capsule_size"] = {
            "top": row_y,
            "bottom": row_y + ROW_H - 2,
            "track_y": row_y + 31,
            "rect": (CARD_X + 8, row_y - 3, CARD_X + CARD_W - 8, row_y + ROW_H - 5),
        }
        # 个人化自适应卡片
        ay = self._capsule_box[1] + SECTION_GAP
        self._adaptive_box = (ay, ay + 158)
        self._adaptive_switch_rect = (426, ay + 8, 472, ay + 34)
        self._button_rects = {
            "calibrate": (28, ay + 100, 292, ay + 146),
            "reset_adaptive": (304, ay + 100, 472, ay + 146),
        }
        # 软件更新卡片（当前版本 / 状态 / 主操作 + 打开发布页）
        uy = self._adaptive_box[1] + SECTION_GAP
        self._update_box = (uy, uy + UPDATE_CARD_H)
        self._button_rects["update_primary"] = (28, uy + 84, 286, uy + 122)
        self._button_rects["open_release"] = (300, uy + 84, 472, uy + 122)

    # ------------------------------------------------------------------ 参数应用
    def apply_key(self, key: str, value):
        c = self.controller
        if key == "gain":
            c.gain = float(value)
        elif key == "smooth":
            c.smooth = float(value)
        elif key == "deadzone":
            c.deadzone = float(value)
        elif key == "swipe_steps":
            c.swipe_steps = max(1, int(round(float(value))))
        elif key == "swipe_repeat_s":
            c.swipe_repeat_s = max(0.05, float(value))
        elif key == "swipe_min_dist":
            c.swipe_min_dist = float(value)
            c.swipe_min_dist_h = max(c.SWIPE_MIN_DIST_H, c.swipe_min_dist * 1.6)
        elif key == "click_cooldown_s":
            c.CLICK_COOLDOWN_S = float(value)
        elif key == "zoom_repeat_s":
            c.ZOOM_REPEAT_S = float(value)
        elif key == "hold_seconds":
            c.STATIC_HOLD_S = float(value)
        elif key == "five_pinch_enabled":
            c.FIVE_PINCH_ENABLED = bool(value)
            if not c.FIVE_PINCH_ENABLED and getattr(c, "_drag_active", False):
                c._stop_drag(c.clock, "disabled")
        elif key == "zoom_gate_enabled":
            c.STATIC_ZOOM_GATE = bool(value)
            if not c.STATIC_ZOOM_GATE and getattr(c, "_zoom_active", None) is not None:
                c._stop_zoom(c.clock, "disabled")

    def apply_all(self):
        for spec in SLIDERS:
            self.apply_key(spec["key"], self.settings.get(spec["key"]))
        for key in BOOL_KEYS:
            self.apply_key(key, self.settings.get(key))
        if self.tuner is not None:
            self.controller.set_victory_thresholds(self.tuner.controller_thresholds())

    # ------------------------------------------------------------------ 鼠标事件
    @staticmethod
    def _inside(x, y, rect) -> bool:
        return rect[0] <= x <= rect[2] and rect[1] <= y <= rect[3]

    def on_mouse(self, event, x, y, flags, param=None):
        if event == cv2.EVENT_LBUTTONDOWN:
            for key, row in self._slider_rows.items():
                if self._inside(x, y, row["rect"]):
                    self._dragging = key
                    self._set_slider_from_x(key, x, commit=False)
                    return
            for key, rect in self._toggle_rects.items():
                if self._inside(x, y, self._pad_rect(rect, 6)):
                    self._toggle(key)
                    return
            if self._inside(x, y, self._pad_rect(self._capsule_switch_rect, 6)):
                self._toggle("capsule_enabled")
                return
            if self._inside(x, y, self._pad_rect(self._adaptive_switch_rect, 6)):
                self._toggle("adaptive_enabled")
                return
            for name, rect in self._button_rects.items():
                if self._inside(x, y, self._pad_rect(rect, 4)):
                    self._click_button(name)
                    return
        elif event == cv2.EVENT_MOUSEMOVE:
            if self._dragging is not None and (flags & cv2.EVENT_FLAG_LBUTTON):
                self._set_slider_from_x(self._dragging, x, commit=False)
        elif event == cv2.EVENT_LBUTTONUP:
            if self._dragging is not None:
                self._set_slider_from_x(self._dragging, x, commit=True)
                self._dragging = None

    @staticmethod
    def _pad_rect(rect, pad):
        return (rect[0] - pad, rect[1] - pad, rect[2] + pad, rect[3] + pad)

    def _set_slider_from_x(self, key: str, x: int, commit: bool):
        spec = SLIDER_BY_KEY[key]
        t = _clamp((x - SLIDER_X0) / float(SLIDER_X1 - SLIDER_X0), 0.0, 1.0)
        raw = spec["min"] + t * (spec["max"] - spec["min"])
        steps = round((raw - spec["min"]) / spec["step"])
        val = spec["min"] + steps * spec["step"]
        val = _clamp(val, spec["min"], spec["max"])
        if key in INT_KEYS:
            val = int(round(val))
        else:
            val = round(val, spec["decimals"])
        changed = abs(float(self.settings.get(key)) - float(val)) > 1e-12
        if changed:
            self.settings.set(key, val)
            self.apply_key(key, self.settings.get(key))
            self._force_render = True
        if commit:
            self.settings.save()

    def _toggle(self, key: str):
        self._force_render = True
        if key == "adaptive_enabled":
            if self.tuner is None:
                return
            self.controller.set_victory_thresholds(self.tuner.set_enabled(not self.tuner.enabled))
            return
        val = not bool(self.settings.get(key))
        self.settings.set(key, val)
        self.apply_key(key, val)
        self.settings.save()

    def _click_button(self, name: str):
        self._force_render = True
        if name == "update_primary":
            if self.updater is not None:
                self.updater.primary_action()
            return
        if name == "open_release":
            if self.updater is not None:
                self.updater.open_release_page()
            return
        if self.tuner is None:
            return
        if name == "calibrate":
            if self.tuner.calibrating:
                self.tuner.cancel_calibration()
            else:
                self.tuner.begin_calibration(self.controller.clock)
            self.controller.set_victory_thresholds(self.tuner.controller_thresholds())
        elif name == "reset_adaptive":
            self.tuner.reset()
            self.controller.set_victory_thresholds(self.tuner.controller_thresholds())

    # ------------------------------------------------------------------ 绘制辅助
    def _display_value(self, key: str):
        if key == "adaptive_enabled" and self.tuner is not None:
            return bool(self.tuner.enabled)
        return self.settings.get(key)

    @staticmethod
    def _format_value(spec, value) -> str:
        try:
            return spec["fmt"].format(float(value))
        except Exception:
            return str(value)

    @staticmethod
    def _right_text(draw, x_right, y, text, font, fill):
        bb = draw.textbbox((0, 0), text, font=font)
        draw.text((x_right - (bb[2] - bb[0]), y), text, font=font, fill=fill)

    @staticmethod
    def _draw_centered_label(draw, rect, label, font, fill):
        bb = draw.textbbox((0, 0), label, font=font)
        draw.text(((rect[0] + rect[2]) // 2 - (bb[2] - bb[0]) // 2,
                   rect[1] + (rect[3] - rect[1] - (bb[3] - bb[1])) // 2 - bb[1]),
                  label, font=font, fill=fill)

    @staticmethod
    def _fit_text(draw, text, font, max_width):
        """单行文本超宽时截断加省略号（不改变字号，避免出现小字）。"""
        text = str(text)
        if max_width <= 0:
            return ""
        bb = draw.textbbox((0, 0), text, font=font)
        if bb[2] - bb[0] <= max_width:
            return text
        base = text
        while len(base) > 1:
            base = base[:-1]
            trial = base + "…"
            bb = draw.textbbox((0, 0), trial, font=font)
            if bb[2] - bb[0] <= max_width:
                return trial
        return "…"

    @staticmethod
    def _draw_switch(draw, rect, on: bool, accent=None):
        x0, y0, x1, y1 = rect
        radius = (y1 - y0) // 2
        if on:
            draw.rounded_rectangle([x0, y0, x1, y1], radius=radius, fill=ACCENT)
            knob_fill = (22, 22, 24)
        else:
            draw.rounded_rectangle([x0, y0, x1, y1], radius=radius, fill=(58, 58, 62))
            knob_fill = (176, 176, 181)
        r = radius - 4
        cy = (y0 + y1) // 2
        cx = (x1 - radius) if on else (x0 + radius)
        draw.ellipse([cx - r, cy - r, cx + r, cy + r], fill=knob_fill)

    def _draw_slider_control(self, draw, key: str, val):
        """绘制一条滑块的轨道与圆形手柄（标签和值由调用方绘制）。"""
        spec = SLIDER_BY_KEY[key]
        row = self._slider_rows[key]
        ty2 = row["track_y"]
        draw.rounded_rectangle([SLIDER_X0, ty2 - 3, SLIDER_X1, ty2 + 3],
                               radius=3, fill=TRACK_BG)
        frac = _clamp((float(val) - spec["min"]) / float(spec["max"] - spec["min"]), 0.0, 1.0)
        hx = int(round(SLIDER_X0 + frac * (SLIDER_X1 - SLIDER_X0)))
        if hx > SLIDER_X0:
            draw.rounded_rectangle([SLIDER_X0, ty2 - 3, hx, ty2 + 3],
                                   radius=3, fill=ACCENT)
        dragging = self._dragging == key
        r = 10 if dragging else 9
        draw.ellipse([hx - r, ty2 - r, hx + r, ty2 + r], fill=CARD_BG)
        draw.ellipse([hx - r, ty2 - r, hx + r, ty2 + r], outline=ACCENT, width=3)
        draw.ellipse([hx - 3, ty2 - 3, hx + 3, ty2 + 3], fill=TEXT)

    def _signature(self):
        t = self.tuner
        tpart = None
        if t is not None:
            tpart = (
                bool(t.enabled),
                bool(t.calibrating),
                len(t.calib_samples),
                t.status,
                round(float(t.thresholds.get("r8_min", 0.0)), 3),
                round(float(t.thresholds.get("r12_min", 0.0)), 3),
                round(float(t.thresholds.get("ring_max", 0.0)), 3),
                round(float(t.thresholds.get("sep_min", 0.0)), 3),
            )
        upart = None
        if self.updater is not None:
            try:
                u = self.updater.snapshot()
                upart = (
                    u.get("state"),
                    u.get("latest_version"),
                    int(u.get("progress_pct", 0) or 0),
                    u.get("message"),
                    u.get("primary_label"),
                    u.get("primary_action"),
                    u.get("error"),
                )
            except Exception:
                upart = None
        return (
            tuple(self.settings.values.get(k) for k in DEFAULT_SETTINGS),
            tpart,
            self.control_enabled,
            self._dragging,
            upart,
        )

    # ------------------------------------------------------------------ 渲染
    def render(self, force: bool = False) -> np.ndarray:
        sig = self._signature()
        now = time.monotonic()
        force_now = bool(force or self._force_render)
        if not force_now and self._cache_img is not None:
            if sig == self._cache_sig:
                return self._cache_img
            # 用户操作（滑块/开关/按钮）变化立即重绘；仅自适应状态/校准进度在变时限制重绘频率，
            # 避免收集样本期间每帧重绘 PIL 面板拖慢摄像头主循环。
            user_changed = (sig[0] != self._cache_sig[0]) or (sig[2:] != self._cache_sig[2:])
            if user_changed:
                min_interval = 0.03
            elif self.tuner is not None and self.tuner.calibrating:
                min_interval = 0.08
            else:
                min_interval = 0.15
            if now - self._cache_t < min_interval:
                return self._cache_img

        # 黑色渐变背景
        top = np.array(BG_TOP, dtype=np.float32)
        bot = np.array(BG_BOT, dtype=np.float32)
        t = np.linspace(0.0, 1.0, PANEL_H, dtype=np.float32)[:, None, None]
        bg = (top[None, None, :] * (1.0 - t) + bot[None, None, :] * t).astype(np.uint8)
        bg = np.repeat(bg, PANEL_W, axis=1)
        img = Image.fromarray(bg, "RGB")
        d = ImageDraw.Draw(img)

        # ---- 顶部标题栏 ----
        d.rounded_rectangle([CARD_X, 14, CARD_X + CARD_W, 86], radius=14,
                            fill=CARD_BG, outline=CARD_BORDER, width=1)
        d.text((CARD_X + 17, 29), "QuickFinger", font=rs.font(rs.FONT_BOLD, 27), fill=TEXT)
        status = "接管中" if self.control_enabled else "模拟模式"
        status_color = TEXT if self.control_enabled else MUTED
        status_outline = (206, 206, 211) if self.control_enabled else (82, 82, 87)
        sf = rs.font(rs.FONT_BOLD, 15)
        bb = d.textbbox((0, 0), status, font=sf)
        pw = (bb[2] - bb[0]) + 30
        px1 = CARD_X + CARD_W - 14
        px0 = px1 - pw
        py0, py1 = 34, 66
        d.rounded_rectangle([px0, py0, px1, py1], radius=16,
                            fill=(26, 26, 28), outline=status_outline, width=1)
        ty = py0 + ((py1 - py0) - (bb[3] - bb[1])) // 2 - bb[1]
        d.text((px0 + 15, ty), status, font=sf, fill=status_color)

        # ---- 三个滑块分组 ----
        for (y0, y1, title, keys) in self._section_boxes:
            d.rounded_rectangle([CARD_X, y0, CARD_X + CARD_W, y1], radius=13,
                                fill=CARD_BG, outline=CARD_BORDER, width=1)
            d.rounded_rectangle([CARD_X + 17, y0 + 13, CARD_X + 21, y0 + 31],
                                radius=2, fill=CARD_DIVIDER)
            d.text((CARD_X + 30, y0 + 10), title, font=rs.font(rs.FONT_BOLD, 17), fill=TEXT)
            for key in keys:
                spec = SLIDER_BY_KEY[key]
                row = self._slider_rows[key]
                val = self._display_value(key)
                d.text((CARD_X + 18, row["top"]), spec["label"],
                       font=rs.font(rs.FONT_REG, 15), fill=TEXT_SOFT)
                self._right_text(d, SLIDER_X1, row["top"], self._format_value(spec, val),
                                 rs.font(rs.FONT_BOLD, 15), TEXT)
                self._draw_slider_control(d, key, val)

        # ---- 手势开关卡片 ----
        y0, y1 = self._toggles_box
        d.rounded_rectangle([CARD_X, y0, CARD_X + CARD_W, y1], radius=13,
                            fill=CARD_BG, outline=CARD_BORDER, width=1)
        d.rounded_rectangle([CARD_X + 17, y0 + 12, CARD_X + 21, y0 + 30],
                            radius=2, fill=CARD_DIVIDER)
        d.text((CARD_X + 30, y0 + 9), "手势开关", font=rs.font(rs.FONT_BOLD, 17), fill=TEXT)
        for key, label, label_x in (
                ("five_pinch_enabled", "五指捏合拖动", 34),
                ("zoom_gate_enabled", "缩放几何校验", 264)):
            on = bool(self.settings.get(key))
            rect = self._toggle_rects[key]
            d.text((label_x, rect[1] + 2), label, font=rs.font(rs.FONT_REG, 15),
                   fill=TEXT_SOFT if on else MUTED)
            self._draw_switch(d, rect, on)

        # ---- 悬浮胶囊卡片（开启开关 + 大小滑块） ----
        y0, y1 = self._capsule_box
        d.rounded_rectangle([CARD_X, y0, CARD_X + CARD_W, y1], radius=13,
                            fill=CARD_BG, outline=CARD_BORDER, width=1)
        d.rounded_rectangle([CARD_X + 17, y0 + 11, CARD_X + 21, y0 + 29],
                            radius=2, fill=CARD_DIVIDER)
        d.text((CARD_X + 30, y0 + 8), "悬浮胶囊", font=rs.font(rs.FONT_BOLD, 17), fill=TEXT)
        capsule_on = bool(self.settings.get("capsule_enabled"))
        self._draw_switch(d, self._capsule_switch_rect, capsule_on)
        # 大小滑块
        cspec = SLIDER_BY_KEY["capsule_size"]
        crow = self._slider_rows["capsule_size"]
        cval = self._display_value("capsule_size")
        d.text((CARD_X + 18, crow["top"]), cspec["label"],
               font=rs.font(rs.FONT_REG, 15), fill=TEXT_SOFT if capsule_on else MUTED)
        ctext = self._format_value(cspec, cval)
        try:
            if float(cval) <= CAPSULE_COMPACT_THRESHOLD:
                ctext += " 仅图标"
        except (TypeError, ValueError):
            pass
        self._right_text(d, SLIDER_X1, crow["top"], ctext,
                         rs.font(rs.FONT_BOLD, 15), TEXT if capsule_on else MUTED)
        self._draw_slider_control(d, "capsule_size", cval)

        # ---- 个人化自适应卡片 ----
        y0, y1 = self._adaptive_box
        d.rounded_rectangle([CARD_X, y0, CARD_X + CARD_W, y1], radius=13,
                            fill=CARD_BG, outline=CARD_BORDER, width=1)
        d.rounded_rectangle([CARD_X + 17, y0 + 13, CARD_X + 21, y0 + 31],
                            radius=2, fill=CARD_DIVIDER)
        d.text((CARD_X + 30, y0 + 10), "个人化自适应", font=rs.font(rs.FONT_BOLD, 17), fill=TEXT)
        tuner = self.tuner
        if tuner is not None:
            on = bool(tuner.enabled)
            self._draw_switch(d, self._adaptive_switch_rect, on)
            status_y = y0 + 46
            if tuner.calibrating:
                n = len(tuner.calib_samples)
                status = f"校准中 · {n}/{tuner.CALIB_TARGET} 帧 · 请比剪刀手并保持"
                status_color = TEXT
            else:
                status = tuner.status or "默认阈值"
                status_color = TEXT_SOFT if on else MUTED
            d.text((CARD_X + 18, status_y), status, font=rs.font(rs.FONT_REG, 15), fill=status_color)
            detail_y = y0 + 76
            if tuner.calibrating:
                bx0, bx1 = SLIDER_X0, SLIDER_X1
                by0, by1 = detail_y + 4, detail_y + 12
                d.rounded_rectangle([bx0, by0, bx1, by1], radius=4, fill=TRACK_BG)
                frac = tuner.calibration_progress()
                if frac > 0:
                    d.rounded_rectangle([bx0, by0, bx0 + max(6, int((bx1 - bx0) * frac)), by1],
                                        radius=4, fill=ACCENT)
            else:
                thr = tuner.thresholds
                detail = (f"r8≥{thr['r8_min']:.2f}   r12≥{thr['r12_min']:.2f}   "
                          f"ring≤{thr['ring_max']:.2f}   sep≥{thr['sep_min']:.2f}")
                d.text((CARD_X + 18, detail_y), detail, font=rs.font(rs.FONT_REG, 15),
                       fill=MUTED)
        else:
            d.text((CARD_X + 18, y0 + 46), "未启用个人化自适应模块",
                   font=rs.font(rs.FONT_REG, 15), fill=MUTED)

        # 校准按钮 + 重置按钮（单色）
        primary = self._button_rects["calibrate"]
        calibrating = bool(tuner is not None and tuner.calibrating)
        d.rounded_rectangle(list(primary), radius=11, fill=ACCENT)
        label = "取消校准" if calibrating else "开始个人校准"
        lf = rs.font(rs.FONT_BOLD, 16)
        bb = d.textbbox((0, 0), label, font=lf)
        d.text(((primary[0] + primary[2]) // 2 - (bb[2] - bb[0]) // 2,
                primary[1] + (primary[3] - primary[1] - (bb[3] - bb[1])) // 2 - bb[1]),
               label, font=lf, fill=(14, 14, 16))
        secondary = self._button_rects["reset_adaptive"]
        d.rounded_rectangle(list(secondary), radius=11, fill=(30, 30, 33),
                            outline=(72, 72, 77), width=1)
        label = "重置默认"
        bb = d.textbbox((0, 0), label, font=lf)
        d.text(((secondary[0] + secondary[2]) // 2 - (bb[2] - bb[0]) // 2,
                secondary[1] + (secondary[3] - secondary[1] - (bb[3] - bb[1])) // 2 - bb[1]),
               label, font=lf, fill=TEXT_SOFT)

        # ---- 软件更新卡片 ----
        y0, y1 = self._update_box
        d.rounded_rectangle([CARD_X, y0, CARD_X + CARD_W, y1], radius=13,
                            fill=CARD_BG, outline=CARD_BORDER, width=1)
        d.rounded_rectangle([CARD_X + 17, y0 + 11, CARD_X + 21, y0 + 29],
                            radius=2, fill=CARD_DIVIDER)
        d.text((CARD_X + 30, y0 + 8), "软件更新", font=rs.font(rs.FONT_BOLD, 17), fill=TEXT)
        uf = rs.font(rs.FONT_REG, 15)
        state = None
        if self.updater is not None:
            try:
                state = self.updater.snapshot()
            except Exception:
                state = None
        progress = None
        if state is None:
            status_text = f"当前版本 {display_version(get_current_version())} · 更新模块未启用"
            status_color = MUTED
            primary_label = "检查更新"
            primary_enabled = False
            secondary_enabled = False
        else:
            cur_ver = display_version(state.get("current_version") or get_current_version())
            latest_ver = display_version(state.get("latest_version") or "")
            st = state.get("state")
            if st == "idle":
                status_text = f"当前版本 {cur_ver} · 点击检查更新"
            elif st == "checking":
                status_text = f"当前版本 {cur_ver} · 正在检查更新…"
            elif st == "up_to_date":
                status_text = f"当前版本 {cur_ver} · 已是最新版本"
            elif st == "available":
                status_text = f"当前 {cur_ver} → 最新 {latest_ver}"
            elif st == "downloading":
                status_text = f"正在下载 {latest_ver} · {int(state.get('progress_pct', 0) or 0)}%"
            elif st == "ready":
                status_text = f"更新包 {latest_ver} 已下载"
            elif st == "installing":
                status_text = f"正在安装 {latest_ver}，即将重启…"
            elif st == "error":
                status_text = str(state.get("message") or "检查更新失败")
            else:
                status_text = str(state.get("message") or f"当前版本 {cur_ver}")
            status_color = (TEXT if st in ("available", "ready", "downloading", "installing")
                            else (MUTED if st == "error" else TEXT_SOFT))
            primary_label = str(state.get("primary_label") or "检查更新")
            primary_enabled = not bool(state.get("busy"))
            secondary_enabled = True
            if st in ("downloading", "ready", "installing"):
                try:
                    progress = _clamp(float(state.get("progress", 0.0) or 0.0), 0.0, 1.0)
                except (TypeError, ValueError):
                    progress = 0.0
        status_text = self._fit_text(d, status_text, uf, CARD_W - 40)
        d.text((CARD_X + 18, y0 + 40), status_text, font=uf, fill=status_color)
        if progress is not None:
            bx0, bx1 = SLIDER_X0, SLIDER_X1
            by0, by1 = y0 + 66, y0 + 72
            d.rounded_rectangle([bx0, by0, bx1, by1], radius=3, fill=TRACK_BG)
            if progress > 0:
                fill_x = bx0 + max(6, int((bx1 - bx0) * progress))
                d.rounded_rectangle([bx0, by0, min(fill_x, bx1), by1], radius=3, fill=ACCENT)
        pf = rs.font(rs.FONT_BOLD, 16)
        primary = self._button_rects["update_primary"]
        if primary_enabled:
            d.rounded_rectangle(list(primary), radius=11, fill=ACCENT)
            primary_fill = (14, 14, 16)
        else:
            d.rounded_rectangle(list(primary), radius=11, fill=(30, 30, 33),
                                outline=(66, 66, 71), width=1)
            primary_fill = MUTED
        plabel = self._fit_text(d, primary_label, pf, primary[2] - primary[0] - 24)
        self._draw_centered_label(d, primary, plabel, pf, primary_fill)
        secondary = self._button_rects["open_release"]
        d.rounded_rectangle(list(secondary), radius=11, fill=(30, 30, 33),
                            outline=(72, 72, 77), width=1)
        slabel = self._fit_text(d, "打开发布页", pf, secondary[2] - secondary[0] - 20)
        self._draw_centered_label(d, secondary, slabel, pf,
                                  TEXT_SOFT if secondary_enabled else DIM)

        # ---- 底部提示 ----
        hint = "拖拽滑块实时生效 · 自动保存 · 按 C 显示或隐藏面板"
        hf = rs.font(rs.FONT_REG, 15)
        bb = d.textbbox((0, 0), hint, font=hf)
        d.text(((PANEL_W - (bb[2] - bb[0])) // 2, self._update_box[1] + 10),
               hint, font=hf, fill=MUTED)

        bgr = cv2.cvtColor(np.array(img), cv2.COLOR_RGB2BGR)
        self._cache_img = bgr
        self._cache_sig = sig
        self._cache_t = time.monotonic()
        self._force_render = False
        return bgr

    # ------------------------------------------------------------------ 窗口
    def open_window(self):
        cv2.namedWindow(PANEL_TITLE, cv2.WINDOW_AUTOSIZE)
        cv2.setMouseCallback(PANEL_TITLE, self.on_mouse)