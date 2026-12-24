# -*- coding: utf-8 -*-
"""控制面板：实时滑块、开关、个人校准、配置码与更新入口（支持自由调整窗口大小）。"""

import json
import os
import time

import cv2
import numpy as np
from PIL import Image, ImageDraw

import run_stream as rs
from float_capsule import COMPACT_THRESHOLD as CAPSULE_COMPACT_THRESHOLD
from gesture_mapping import DEFAULT_MAPPING, normalize_mapping
from i18n import LANG_OPTIONS, normalize_lang, tr, tr_update_button, tr_updater
from settings_code import (
    SHARE_KEYS,
    SettingsCodeError,
    copy_to_clipboard,
    decode_settings,
    encode_settings,
    read_clipboard,
)
from updater import display_version, get_current_version

# HighGUI 在部分 Windows 机器上显示非 ASCII 窗口标题会乱码，标题保持 ASCII。
PANEL_TITLE = "QuickFinger Control Panel"
PANEL_W = 560
PANEL_H = 1024  # 默认视口高度：正好容纳全部内容（含「配置码」区）+ 底边距
PAD_X = 24
SLIDER_X0 = PAD_X + 4
SLIDER_X1 = PANEL_W - PAD_X - 4
SLIDER_X1 = SLIDER_X1 - 8  # 对齐右边界 528，留足滚动条空间
RIGHT = PANEL_W - PAD_X

CAPSULE_MIN_SCALE = 0.35
CAPSULE_MAX_SCALE = 1.40

# 单色暗色配色（保持 R≈G≈B，简洁且不依赖系统主题）
BG_TOP = (16, 16, 16)
BG_BOTTOM = (11, 11, 11)
PANEL_BG = BG_TOP
TEXT = (238, 238, 238)
TEXT_DIM = (164, 164, 164)
TEXT_MUTED = (112, 112, 112)
LINE = (38, 38, 38)
TRACK_BG = (52, 52, 52)
ACCENT = (232, 232, 232)
SWITCH_OFF = (58, 58, 58)
SWITCH_ON = (224, 224, 224)
BTN_BG = (30, 30, 30)
BTN_HOVER = (42, 42, 42)

DEFAULT_SETTINGS = {
    "gain": 1.25,
    "smooth": 0.55,
    "deadzone": 0.0003,
    "jitter": 0.50,
    "accel": 0.60,
    "swipe_steps": 3,
    "swipe_repeat_s": 0.15,
    "swipe_min_dist": 0.085,
    "click_cooldown_s": 0.45,
    "win_tab_hold_s": 3.0,
    "win_d_hold_s": 3.0,
    "voice_hold_s": 0.0,          # 四指语音输入触发时间（秒）：0=立即触发，0~3
    "five_pinch_enabled": True,
    "zoom_gate_enabled": True,   # 保留历史设置兼容，不在面板单独展示
    "volume_speed": 1.0,
    "brightness_speed": 1.0,
    "zoom_speed": 1.0,
    "volume_invert": False,
    "capsule_enabled": False,
    "capsule_size": 0.80,
    "capsule_x": -1,
    "capsule_y": -1,
    "language": "zh",            # 界面语言：zh 中文 / en English
    "mapping": dict(DEFAULT_MAPPING),  # 单次手势 → 单次动作映射（在 QuickFinger Mapping 窗口修改）
}

SETTING_LIMITS = {
    "gain": (0.4, 3.0),
    "smooth": (0.10, 0.95),
    "deadzone": (0.0001, 0.0020),
    "jitter": (0.0, 1.0),
    "accel": (0.0, 1.0),
    "swipe_steps": (1, 10),
    "swipe_repeat_s": (0.08, 0.40),
    "swipe_min_dist": (0.05, 0.25),
    "click_cooldown_s": (0.15, 1.20),
    "win_tab_hold_s": (1.0, 5.0),
    "win_d_hold_s": (1.0, 5.0),
    "voice_hold_s": (0.0, 3.0),
    "volume_speed": (0.25, 3.00),
    "brightness_speed": (0.25, 3.00),
    "zoom_speed": (0.25, 3.00),
    "volume_invert": (0, 1),
    "five_pinch_enabled": (0, 1),
    "zoom_gate_enabled": (0, 1),
    "capsule_enabled": (0, 1),
    "capsule_size": (CAPSULE_MIN_SCALE, CAPSULE_MAX_SCALE),
}
INT_KEYS = {"swipe_steps"}
BOOL_KEYS = {"five_pinch_enabled", "volume_invert", "capsule_enabled"}
POS_KEYS = {"capsule_x", "capsule_y"}

SLIDERS = [
    {"key": "gain", "label": "灵敏度", "min": 0.4, "max": 3.0, "step": 0.05,
     "decimals": 2, "fmt": "{:.2f}×"},
    {"key": "smooth", "label": "平滑", "min": 0.10, "max": 0.95, "step": 0.01,
     "decimals": 2, "fmt": "{:.2f}"},
    {"key": "jitter", "label": "防抖", "min": 0.0, "max": 1.0, "step": 0.05,
     "decimals": 2, "fmt": "{:.2f}"},
    {"key": "accel", "label": "加速", "min": 0.0, "max": 1.0, "step": 0.05,
     "decimals": 2, "fmt": "{:.2f}"},
    {"key": "deadzone", "label": "死区", "min": 0.0001, "max": 0.0020, "step": 0.0001,
     "decimals": 4, "fmt": "{:.4f}"},
    {"key": "swipe_steps", "label": "步数", "min": 1, "max": 10, "step": 1,
     "decimals": 0, "fmt": "{:.0f}"},
    {"key": "swipe_repeat_s", "label": "间隔", "min": 0.08, "max": 0.40, "step": 0.01,
     "decimals": 2, "fmt": "{:.2f}s"},
    {"key": "swipe_min_dist", "label": "触发距离", "min": 0.05, "max": 0.25, "step": 0.005,
     "decimals": 3, "fmt": "{:.3f}"},
    {"key": "click_cooldown_s", "label": "点击冷却", "min": 0.15, "max": 1.20, "step": 0.05,
     "decimals": 2, "fmt": "{:.2f}s"},
    {"key": "win_tab_hold_s", "label": "展示后台", "min": 1.0, "max": 5.0, "step": 0.25,
     "decimals": 2, "fmt": "{:.2f}s"},
    {"key": "win_d_hold_s", "label": "显示桌面", "min": 1.0, "max": 5.0, "step": 0.25,
     "decimals": 2, "fmt": "{:.2f}s"},
    {"key": "voice_hold_s", "label": "语音输入", "min": 0.0, "max": 3.0, "step": 0.05,
     "decimals": 2, "fmt": "{:.2f}s"},
    {"key": "volume_speed", "label": "音量", "min": 0.25, "max": 3.00, "step": 0.05,
     "decimals": 2, "fmt": "{:.2f}×"},
    {"key": "brightness_speed", "label": "亮度", "min": 0.25, "max": 3.00, "step": 0.05,
     "decimals": 2, "fmt": "{:.2f}×"},
    {"key": "zoom_speed", "label": "缩放", "min": 0.25, "max": 3.00, "step": 0.05,
     "decimals": 2, "fmt": "{:.2f}×"},
    {"key": "capsule_size", "label": "胶囊大小", "min": CAPSULE_MIN_SCALE, "max": CAPSULE_MAX_SCALE,
     "step": 0.05, "decimals": 2, "fmt": "{:.2f}×"},
]
SLIDER_BY_KEY = {s["key"]: s for s in SLIDERS}

SECTIONS = [
    ("指针", ["gain", "smooth", "jitter", "accel", "deadzone"]),
    ("滚动", ["swipe_steps", "swipe_repeat_s", "swipe_min_dist"]),
    ("长按与冷却", ["click_cooldown_s", "win_tab_hold_s", "win_d_hold_s", "voice_hold_s"]),
]


def _clamp(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, v))


class UserSettings:
    """控制面板参数持久化（默认 outputs/user_settings.json）。"""

    def __init__(self, path: str):
        self.path = path
        self.values = dict(DEFAULT_SETTINGS)
        self.load()

    def _coerce(self, key: str, value):
        if key == "language":
            return normalize_lang(value)
        if key == "mapping":
            return normalize_mapping(value)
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
        legacy_hold = src.get("hold_seconds")
        if legacy_hold is not None:
            if "win_tab_hold_s" not in src:
                self.values["win_tab_hold_s"] = self._coerce("win_tab_hold_s", legacy_hold)
            if "win_d_hold_s" not in src:
                self.values["win_d_hold_s"] = self._coerce("win_d_hold_s", legacy_hold)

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


class ControlPanel:
    """自绘控制面板：默认全部可见；窗口缩小后支持滚轮/滚动条，拉伸时按比例缩放。"""

    def __init__(self, controller, settings: UserSettings, tuner, control_enabled: bool = False,
                 updater=None):
        self.controller = controller
        self.settings = settings
        self.tuner = tuner
        self.control_enabled = bool(control_enabled)
        self.updater = updater
        self._dragging = None
        self._scrollbar_drag = False
        self._scrollbar_grab = 0.0
        self._hover = None
        self._share_code = ""        # 当前显示的配置码（生成 / 导入后才有）
        self._code_msg = None        # 配置码状态：("copied",) / ("imported",) / ("copy_failed",) / ("error", reason)
        self._force_render = True
        self._cache_img = None
        self._cache_sig = None
        self._logical_canvas = None
        self._logical_sig = None

        # 视口状态（窗口客户区物理像素尺寸 + 逻辑缩放与滚动偏移）
        self._view_w = PANEL_W
        self._view_h = PANEL_H
        self._scale = 1.0
        self._x_off = 0
        self._scroll_y = 0.0
        self._content_h = PANEL_H
        self._canvas_h = PANEL_H
        self._scrollbar_thumb = (0, 0, 0, 0)

        self._slider_rows = {}
        self._toggle_rects = {}
        self._button_rects = {}
        self._build_layout()
        self.apply_all()

    # ------------------------------------------------------------------ 布局
    def _build_layout(self):
        self._slider_rows = {}
        self._toggle_rects = {}
        self._button_rects = {}
        y = 58
        sec_h = 24
        row_h = 34
        group_gap = 8

        # 顶栏右侧语言切换分段按钮（中文 | EN），位于状态文字左侧
        lw, lh = 84, 26
        lx1 = RIGHT - 74
        self._lang_rect = (lx1 - lw, 11, lx1, 11 + lh)

        for title, keys in SECTIONS[:3]:
            self._draw_sec_pos = getattr(self, "_draw_sec_pos", {})
            self._draw_sec_pos[title] = y
            y += sec_h
            for key in keys:
                self._add_slider_row(key, y)
                y += row_h
            y += group_gap

        # 调节速度：右侧紧凑“反转”开关（多留 6px 标题空间避免与首个滑块行重叠）
        self._draw_sec_pos["调节速度"] = y
        vy = y
        self._volume_switch_rect = (RIGHT - 40, vy, RIGHT, vy + 22)
        y += sec_h + 6
        for key in ("volume_speed", "brightness_speed", "zoom_speed"):
            self._add_slider_row(key, y)
            y += row_h
        y += group_gap
        self._volume_box = (vy, y)

        # 开关行：左“五指捏合”，右“悬浮胶囊”；下方胶囊大小滑块
        ty0 = y
        self._draw_sec_pos["开关"] = y
        y += sec_h
        r1 = y
        self._toggle_rects["five_pinch_enabled"] = (RIGHT // 2 - 44, r1 + 5, RIGHT // 2 - 4, r1 + 27)
        self._capsule_switch_rect = (RIGHT - 40, r1 + 5, RIGHT, r1 + 27)
        self._five_row_y = (r1, r1 + 32)
        y = r1 + 38
        self._add_slider_row("capsule_size", y)
        y += row_h + group_gap
        self._toggles_box = (ty0, r1 + 32)
        self._capsule_box = (ty0, y - group_gap)

        # 个人校准：标题右侧开关 + 校准/重置按钮
        ay = y
        self._draw_sec_pos["个人校准"] = y
        self._adaptive_switch_rect = (RIGHT - 40, ay, RIGHT, ay + 22)
        btn_top = ay + 36
        btn_bottom = btn_top + 34
        mid = (PAD_X + RIGHT) // 2
        self._button_rects["calibrate"] = (PAD_X, btn_top, mid - 6, btn_bottom)
        self._button_rects["reset_adaptive"] = (mid + 6, btn_top, RIGHT, btn_bottom)
        self._adaptive_box = (ay, btn_bottom + 12)
        y = self._adaptive_box[1] + 8

        # 更新：一行内左侧版本/状态，右侧两个按钮（固定位置不随状态跳动）
        uy = y
        self._update_box = (uy, uy + 46)
        ub_bottom = uy + 34
        self._button_rects["update_primary"] = (RIGHT - 186, uy, RIGHT - 82, ub_bottom)
        self._button_rects["open_release"] = (RIGHT - 72, uy, RIGHT, ub_bottom)

        # 配置码：一行「标签 + 状态 + 生成并复制 / 导入」，下面一行显示当前配置码（32 字符）
        cy = self._update_box[1] + 10
        self._code_box = (cy, cy + 64)
        cb = cy + 34
        self._button_rects["gen_code"] = (RIGHT - 224, cy, RIGHT - 84, cb)
        self._button_rects["import_code"] = (RIGHT - 72, cy, RIGHT, cb)
        self._code_text_y = cy + 42

        self._content_h = self._code_box[1] + 8
        # 默认可视高度刚好容纳全部内容（且不小于 PANEL_H）
        self._canvas_h = max(self._content_h, PANEL_H)

    def _add_slider_row(self, key: str, top: int):
        self._slider_rows[key] = {
            "top": top,
            "bottom": top + 32,
            "track_y": top + 23,
            "x0": SLIDER_X0,
            "x1": SLIDER_X1,
            "rect": (SLIDER_X0 - 14, top, SLIDER_X1 + 14, top + 32),
        }

    # ------------------------------------------------------------------ 参数应用
    def apply_key(self, key: str, value):
        c = self.controller
        if key == "gain":
            c.gain = float(value)
        elif key == "smooth":
            c.smooth = float(value)
        elif key == "deadzone":
            c.deadzone = float(value)
        elif key == "jitter":
            c.jitter = max(0.0, min(1.0, float(value)))
        elif key == "accel":
            c.accel = max(0.0, min(1.0, float(value)))
        elif key == "swipe_steps":
            c.swipe_steps = max(1, int(round(float(value))))
        elif key == "swipe_repeat_s":
            c.swipe_repeat_s = max(0.05, float(value))
        elif key == "swipe_min_dist":
            c.swipe_min_dist = float(value)
            c.swipe_min_dist_h = max(c.SWIPE_MIN_DIST_H, c.swipe_min_dist * 1.6)
        elif key == "click_cooldown_s":
            c.CLICK_COOLDOWN_S = float(value)
        elif key == "volume_speed":
            speed = max(0.1, float(value))
            c.VOLUME_SPEED = speed
            c.VOLUME_TICK_INTERVAL = c.VOLUME_TICK_INTERVAL_BASE / speed
        elif key == "brightness_speed":
            speed = max(0.1, float(value))
            c.BRIGHTNESS_SPEED = speed
            c.BRIGHTNESS_TICK_INTERVAL = c.BRIGHTNESS_TICK_INTERVAL_BASE / speed
        elif key == "zoom_speed":
            speed = max(0.1, float(value))
            c.ZOOM_SPEED = speed
            c.ZOOM_TICK_INTERVAL = c.ZOOM_TICK_INTERVAL_BASE / speed
        elif key == "volume_invert":
            c.VOLUME_INVERT = bool(value)
        elif key == "win_tab_hold_s":
            c.OPEN_PALM_HOLD_S = float(value)
        elif key == "win_d_hold_s":
            c.CLOSED_FIST_HOLD_S = float(value)
        elif key == "voice_hold_s":
            c.FOUR_FINGERS_HOLD_S = max(0.0, float(value))
        elif key == "hold_seconds":
            c.OPEN_PALM_HOLD_S = float(value)
            c.CLOSED_FIST_HOLD_S = float(value)
            c.STATIC_HOLD_S = float(value)
        elif key == "five_pinch_enabled":
            c.FIVE_PINCH_ENABLED = bool(value)
            if not c.FIVE_PINCH_ENABLED and getattr(c, "_drag_active", False):
                c._stop_drag(c.clock, "disabled")
        elif key == "language":
            c.ui_lang = normalize_lang(value)
        elif key == "mapping":
            c.STATIC_CLICK = normalize_mapping(value)

    def apply_all(self):
        for spec in SLIDERS:
            self.apply_key(spec["key"], self.settings.get(spec["key"]))
        for key in BOOL_KEYS:
            self.apply_key(key, self.settings.get(key))
        self.apply_key("language", self.settings.get("language"))
        self.apply_key("mapping", self.settings.get("mapping"))
        if self.tuner is not None:
            self.controller.set_victory_thresholds(self.tuner.controller_thresholds())

    # ------------------------------------------------------------------ 配置码（分享 / 备份）
    def _collect_share_values(self) -> dict:
        """当前设置里进入配置码的那部分参数（不含界面语言与胶囊坐标）。"""
        return {k: self.settings.get(k) for k in SHARE_KEYS}

    def generate_code(self) -> str:
        """把当前整套设置编码成配置码并复制到剪贴板，返回配置码。"""
        code = encode_settings(self._collect_share_values())
        self._share_code = code
        self._code_msg = ("copied",) if copy_to_clipboard(code) else ("copy_failed",)
        self._force_render = True
        return code

    def import_code(self, text=None) -> bool:
        """解析并应用配置码（默认从剪贴板读取）；成功覆盖设置、立即生效并写盘，失败只提示不改设置。"""
        raw = read_clipboard() if text is None else text
        if raw is None or not str(raw).strip():
            self._code_msg = ("error", "empty")
            self._force_render = True
            return False
        try:
            values = decode_settings(raw)
        except SettingsCodeError as exc:
            self._code_msg = ("error", exc.reason)
            self._force_render = True
            return False
        for key in SHARE_KEYS:
            if key in values:
                self.settings.set(key, values[key])
        self.settings.save()
        self.apply_all()
        self._share_code = encode_settings(self._collect_share_values())
        self._code_msg = ("imported",)
        self._force_render = True
        return True

    def _sync_code_state(self):
        """设置一改，之前生成 / 导入的旧配置码就不再对应当前设置 → 自动清掉，避免抄到过期的码。"""
        if not self._share_code:
            return
        if encode_settings(self._collect_share_values()) != self._share_code:
            self._share_code = ""
            self._code_msg = None

    def _code_message_text(self, lang: str) -> str:
        msg = self._code_msg
        if not msg:
            return ""
        kind = msg[0]
        if kind == "copied":
            return tr("已复制到剪贴板", lang)
        if kind == "imported":
            return tr("已导入并应用", lang)
        if kind == "copy_failed":
            return tr("复制失败 · 请重试", lang)
        reason = msg[1] if len(msg) > 1 else "format"
        key = {
            "empty": "剪贴板里没有配置码",
            "checksum": "配置码校验失败",
            "version": "配置码版本不支持",
        }.get(reason, "配置码无效")
        return tr(key, lang)

    # ------------------------------------------------------------------ 鼠标与视口坐标
    @staticmethod
    def _inside(x, y, rect) -> bool:
        return rect[0] <= x <= rect[2] and rect[1] <= y <= rect[3]

    @staticmethod
    def _pad_rect(rect, pad):
        return (rect[0] - pad, rect[1] - pad, rect[2] + pad, rect[3] + pad)

    def _sync_view_size(self):
        """从 HighGUI 获取当前客户区尺寸（未打开窗口时使用默认尺寸）。"""
        try:
            if cv2.getWindowProperty(PANEL_TITLE, cv2.WND_PROP_VISIBLE) >= 1:
                _, _, w, h = cv2.getWindowImageRect(PANEL_TITLE)
                if w > 0 and h > 0:
                    self._view_w, self._view_h = int(w), int(h)
        except Exception:
            pass
        self._update_view_transform()

    def _update_view_transform(self):
        vw, vh = max(1, int(self._view_w)), max(1, int(self._view_h))
        scale = _clamp(vw / float(PANEL_W), 0.65, 1.75)
        self._scale = scale
        draw_w = PANEL_W * scale
        self._x_off = int(round((vw - draw_w) / 2.0))
        max_scroll = self._max_scroll()
        self._scroll_y = _clamp(self._scroll_y, 0.0, max_scroll)

    def _max_scroll(self) -> float:
        vh_logical = max(1.0, self._view_h / self._scale)
        return max(0.0, self._canvas_h - vh_logical)

    def set_view_size(self, width: int, height: int):
        """测试或无窗口环境显式指定视口尺寸。"""
        self._view_w, self._view_h = max(1, int(width)), max(1, int(height))
        self._update_view_transform()
        self._force_render = True

    def _to_logical(self, cx: int, cy: int):
        lx = (cx - self._x_off) / self._scale
        ly = cy / self._scale + self._scroll_y
        return lx, ly

    def to_client_point(self, lx: float, ly: float):
        """逻辑坐标 → 窗口客户区坐标（测试/自动化点击使用）。"""
        return (int(round(lx * self._scale + self._x_off)),
                int(round((ly - self._scroll_y) * self._scale)))

    def _update_scrollbar_rects(self):
        max_s = self._max_scroll()
        if max_s <= 0.5:
            self._scrollbar_thumb = (0, 0, 0, 0)
            return
        vh_logical = max(1.0, self._view_h / self._scale)
        ratio = min(1.0, vh_logical / self._canvas_h)
        thumb_h = max(28.0, self._view_h * ratio)
        travel = max(1.0, self._view_h - thumb_h)
        thumb_y = self._scroll_y / max_s * travel
        self._scrollbar_thumb = (self._view_w - 12, thumb_y, self._view_w - 5, thumb_y + thumb_h)

    def _scrollbar_event(self, event, cx, cy, flags) -> bool:
        max_s = self._max_scroll()
        if max_s <= 0.5:
            self._scrollbar_drag = False
            return False
        self._update_scrollbar_rects()
        tx0, ty0, tx1, ty1 = self._scrollbar_thumb
        if event == cv2.EVENT_LBUTTONDOWN and cx >= self._view_w - 18:
            if self._inside(cx, cy, self._scrollbar_thumb):
                self._scrollbar_grab = cy - ty0
            else:
                self._scrollbar_grab = (ty1 - ty0) / 2.0
            self._scrollbar_drag = True
            self._apply_scrollbar_y(cy)
            return True
        if self._scrollbar_drag and event == cv2.EVENT_MOUSEMOVE:
            self._apply_scrollbar_y(cy)
            return True
        if event == cv2.EVENT_LBUTTONUP and self._scrollbar_drag:
            self._scrollbar_drag = False
            return True
        return False

    def _apply_scrollbar_y(self, cy: int):
        max_s = self._max_scroll()
        thumb_h = self._scrollbar_thumb[3] - self._scrollbar_thumb[1]
        travel = max(1.0, self._view_h - thumb_h)
        self._scroll_y = _clamp((cy - self._scrollbar_grab) / travel * max_s, 0.0, max_s)
        self._update_scrollbar_rects()
        self._force_render = True

    def _wheel_delta(self, flags) -> float:
        u = int(flags) & 0xFFFFFFFF
        d = (u >> 16) & 0xFFFF
        if d >= 32768:
            d -= 65536
        return float(d)

    def on_mouse(self, event, x, y, flags, param=None):
        self._sync_view_size()
        cx, cy = int(x), int(y)

        if event in (cv2.EVENT_MOUSEWHEEL, getattr(cv2, "EVENT_MOUSEHWHEEL", 1007)):
            delta = self._wheel_delta(flags)
            if delta:
                self._scroll_y = _clamp(self._scroll_y - (delta / 120.0) * 72.0,
                                        0.0, self._max_scroll())
                self._force_render = True
            return

        if self._scrollbar_event(event, cx, cy, flags):
            return

        # 点击必须落在当前可视窗口内（避免点到底部被滚出视野的控件）
        if not (0 <= cy < self._view_h and 0 <= cx < self._view_w):
            return
        lx, ly = self._to_logical(cx, cy)

        if event == cv2.EVENT_LBUTTONDOWN:
            if self._inside(lx, ly, self._pad_rect(self._lang_rect, 3)):
                mid = (self._lang_rect[0] + self._lang_rect[2]) / 2.0
                self._set_language("zh" if lx < mid else "en")
                return
            for key, row in self._slider_rows.items():
                if self._inside(lx, ly, row["rect"]):
                    self._dragging = key
                    self._set_slider_from_x(key, lx, commit=False)
                    return
            for key, rect in self._toggle_rects.items():
                if self._inside(lx, ly, self._pad_rect(rect, 6)):
                    self._toggle(key)
                    return
            if self._inside(lx, ly, self._pad_rect(self._volume_switch_rect, 5)):
                self._toggle("volume_invert")
                return
            if self._inside(lx, ly, self._pad_rect(self._capsule_switch_rect, 5)):
                self._toggle("capsule_enabled")
                return
            if self._inside(lx, ly, self._pad_rect(self._adaptive_switch_rect, 5)):
                self._toggle("adaptive_enabled")
                return
            for name, rect in self._button_rects.items():
                if self._inside(lx, ly, self._pad_rect(rect, 4)):
                    self._click_button(name)
                    return
            # 五指开关左侧文字区也可点击切换
            fx0, fx1 = self._five_row_y
            if (PAD_X <= lx <= self._toggle_rects["five_pinch_enabled"][0]
                    and fx0 <= ly <= fx1):
                self._toggle("five_pinch_enabled")
                return
        elif event == cv2.EVENT_MOUSEMOVE:
            self._hover = self._hit_name(lx, ly) if not (flags & cv2.EVENT_FLAG_LBUTTON) else self._hover
            if self._dragging is not None and (flags & cv2.EVENT_FLAG_LBUTTON):
                self._set_slider_from_x(self._dragging, lx, commit=False)
        elif event == cv2.EVENT_LBUTTONUP:
            self._scrollbar_drag = False
            if self._dragging is not None:
                self._set_slider_from_x(self._dragging, lx, commit=True)
                self._dragging = None

    def _hit_name(self, lx, ly):
        for key, row in self._slider_rows.items():
            if self._inside(lx, ly, row["rect"]):
                return ("slider", key)
        for name, rect in self._button_rects.items():
            if self._inside(lx, ly, self._pad_rect(rect, 4)):
                return ("button", name)
        return None

    def _set_slider_from_x(self, key: str, x: float, commit: bool):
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
        self.settings.set(key, val)
        self.apply_key(key, val)
        if commit:
            self.settings.save()
        self._force_render = True

    def _lang(self) -> str:
        return normalize_lang(self.settings.get("language"))

    def _set_language(self, lang: str):
        """切换界面语言（控制面板 / 预览 HUD / 悬浮胶囊 / 托盘共用）。"""
        lang = normalize_lang(lang)
        self._force_render = True
        if lang == self._lang():
            return
        self.settings.set("language", lang)
        self.apply_key("language", lang)
        self.settings.save()

    def _toggle(self, key: str):
        self._force_render = True
        if key == "adaptive_enabled":
            if self.tuner is None:
                return
            self.controller.set_victory_thresholds(self.tuner.set_enabled(not self.tuner.enabled))
            return
        new = not bool(self.settings.get(key))
        self.settings.set(key, new)
        self.apply_key(key, new)
        self.settings.save()

    def _click_button(self, name: str):
        self._force_render = True
        if name == "gen_code":
            self.generate_code()
            return
        if name == "import_code":
            self.import_code()
            return
        if name == "update_primary" and self.updater is not None:
            self.updater.primary_action()
            return
        if name == "open_release" and self.updater is not None:
            self.updater.open_release_page()
            return
        t = self.tuner
        if t is None:
            return
        if name == "calibrate":
            if t.calibrating:
                t.cancel_calibration()
            else:
                t.begin_calibration(self.controller.clock)
            self.controller.set_victory_thresholds(t.controller_thresholds())
        elif name == "reset_adaptive":
            t.reset()
            self.controller.set_victory_thresholds(t.controller_thresholds())

    # ------------------------------------------------------------------ 绘制工具
    @staticmethod
    def _font(size: float, bold: bool = False):
        return rs.font(rs.FONT_BOLD if bold else rs.FONT_REG, size)

    @staticmethod
    def _right_text(draw, right_x, y, text, font, fill):
        bb = draw.textbbox((0, 0), text, font=font)
        draw.text((right_x - (bb[2] - bb[0]), y), text, font=font, fill=fill)

    def _fit_text(self, draw, text: str, font, max_w: int) -> str:
        text = str(text or "")
        if draw.textbbox((0, 0), text, font=font)[2] <= max_w:
            return text
        while text and draw.textbbox((0, 0), text + "…", font=font)[2] > max_w:
            text = text[:-1]
        return text + "…" if text else ""

    def _draw_switch(self, draw, rect, on: bool):
        x0, y0, x1, y1 = [int(round(v)) for v in rect]
        draw.rounded_rectangle([x0, y0, x1, y1], radius=max(1, (y1 - y0) // 2),
                               fill=SWITCH_ON if on else SWITCH_OFF)
        r = max(3, (y1 - y0) // 2 - 3)
        cy = (y0 + y1) // 2
        cx = x1 - r - 4 if on else x0 + r + 4
        fill = (24, 24, 24) if on else (215, 215, 215)
        draw.ellipse([cx - r, cy - r, cx + r, cy + r], fill=fill)

    def _draw_lang_switch(self, draw, lang: str):
        """顶栏语言分段按钮：中文 | EN，当前语言高亮。"""
        x0, y0, x1, y1 = [int(round(v)) for v in self._lang_rect]
        draw.rounded_rectangle([x0, y0, x1, y1], radius=(y1 - y0) // 2,
                               fill=(26, 26, 26), outline=(52, 52, 52), width=1)
        half = (x1 - x0) / 2.0
        for i, (code, label) in enumerate(LANG_OPTIONS):
            seg_x0 = x0 + i * half
            seg_x1 = seg_x0 + half
            active = (code == lang)
            if active:
                draw.rounded_rectangle([seg_x0 + 2, y0 + 2, seg_x1 - 2, y1 - 2],
                                       radius=max(1, (y1 - y0) // 2 - 2), fill=(226, 226, 226))
            f = self._font(12.5, bold=active)
            bb = draw.textbbox((0, 0), label, font=f)
            tw, th = bb[2] - bb[0], bb[3] - bb[1]
            draw.text(((seg_x0 + seg_x1 - tw) / 2 - bb[0], (y0 + y1 - th) / 2 - bb[1]),
                      label, font=f, fill=(18, 18, 18) if active else TEXT_DIM)

    def _draw_slider(self, draw, key: str):
        spec = SLIDER_BY_KEY[key]
        row = self._slider_rows[key]
        val = self.settings.get(key)
        t = _clamp((float(val) - spec["min"]) / (spec["max"] - spec["min"]), 0.0, 1.0)
        x0, x1 = SLIDER_X0, SLIDER_X1
        hx = int(round(x0 + t * (x1 - x0)))
        top = row["top"]
        ty = row["track_y"]
        active = (self._dragging == key) or (self._hover == ("slider", key))
        label_color = (248, 248, 248) if active else TEXT
        draw.text((PAD_X, top - 1), tr(spec["label"], self._lang()), font=self._font(14.5, False), fill=label_color)
        vtext = spec["fmt"].format(val)
        vcolor = (TEXT_DIM if not self.settings.get("capsule_enabled") else TEXT) if key == "capsule_size" else TEXT
        self._right_text(draw, SLIDER_X1, top, vtext, self._font(13.5, True), vcolor)
        draw.rounded_rectangle([x0, ty - 2, x1, ty + 1], radius=2, fill=TRACK_BG)
        if hx > x0:
            draw.rounded_rectangle([x0, ty - 2, hx, ty + 1], radius=2, fill=(215, 215, 215))
        r = 7.5 if self._dragging == key else 6.5
        draw.ellipse([hx - r, ty - r, hx + r, ty + r], fill=(250, 250, 250))

    def _draw_button(self, draw, rect, label: str, primary: bool = False):
        x0, y0, x1, y1 = rect
        hov = self._hover == ("button", label)
        if primary:
            fill = (228, 228, 228)
            fg = (18, 18, 18)
        else:
            fill = BTN_HOVER if hov else BTN_BG
            fg = TEXT
        draw.rounded_rectangle([x0, y0, x1, y1], radius=9, fill=fill)
        f = self._font(13.5, True if primary else False)
        label = self._fit_text(draw, label, f, (x1 - x0) - 14)
        bb = draw.textbbox((0, 0), label, font=f)
        tw, th = bb[2] - bb[0], bb[3] - bb[1]
        draw.text(((x0 + x1 - tw) // 2 - bb[0], (y0 + y1 - th) // 2 - bb[1]),
                  label, font=f, fill=fg)

    def _section_headers(self):
        return dict(self._draw_sec_pos)

    # ------------------------------------------------------------------ 渲染
    def _signature(self):
        tpart = None
        if self.tuner is not None:
            t = self.tuner
            tpart = (bool(t.enabled), bool(t.calibrating), len(getattr(t, "samples", [])),
                     len(getattr(t, "calib_samples", [])), round(float(t.calibration_progress()), 3))
        upart = None
        if self.updater is not None:
            try:
                u = self.updater.snapshot()
                upart = (u.get("state"), u.get("latest_version"), int(u.get("progress_pct", 0) or 0),
                         u.get("message"), u.get("primary_label"), u.get("busy"), u.get("error"))
            except Exception:
                upart = None
        return (
            tuple(self.settings.values.get(k) for k in DEFAULT_SETTINGS),
            tpart, self.control_enabled, self._dragging, self._hover,
            upart, (self._share_code, self._code_msg),
            (self._view_w, self._view_h), round(self._scale, 4),
            int(round(self._scroll_y * 4)), round(self._max_scroll(), 1),
        )

    def _render_logical(self) -> Image.Image:
        self._sync_code_state()  # 设置改了就把过期的旧配置码清掉
        h = int(self._canvas_h)
        # 背景纵向微渐变
        t = np.linspace(0.0, 1.0, h, dtype=np.float32)[:, None]
        top_c, bot_c = np.array(BG_TOP, np.float32), np.array(BG_BOTTOM, np.float32)
        row = ((1.0 - t[:, :, None]) * top_c + t[:, :, None] * bot_c).astype(np.uint8)
        bg = np.repeat(row, PANEL_W, axis=1)
        img = Image.fromarray(bg, "RGB")
        d = ImageDraw.Draw(img)
        lang = self._lang()

        # 顶栏：品牌 + 语言切换 + 简短状态
        d.text((PAD_X, 13), "QuickFinger", font=self._font(20, True), fill=TEXT)
        self._draw_lang_switch(d, lang)
        st = tr("接管中" if self.control_enabled else "已暂停", lang)
        sf = self._font(13, False)
        bb = d.textbbox((0, 0), st, font=sf)
        stw = bb[2] - bb[0]
        dot_cx = RIGHT - stw - 14
        d.ellipse([dot_cx - 4, 24 - 4, dot_cx + 4, 24 + 4],
                  fill=(235, 235, 235) if self.control_enabled else (110, 110, 110))
        d.text((dot_cx + 9, 15), st, font=sf, fill=TEXT_DIM)
        d.line([(PAD_X, 48), (RIGHT, 48)], fill=LINE, width=1)

        # 分组标题
        sec_font = self._font(13.5, True)
        switches_on_header = {"调节速度": self._volume_switch_rect[0],
                              "个人校准": self._adaptive_switch_rect[0]}
        for title, sy in self._section_headers().items():
            title_txt = tr(title, lang)
            d.text((PAD_X, sy + 2), title_txt, font=sec_font, fill=TEXT_MUTED)
            tw = d.textbbox((0, 0), title_txt, font=sec_font)[2]
            end_x = switches_on_header.get(title, RIGHT + 10) - 16
            if PAD_X + tw + 14 < end_x:
                d.line([(PAD_X + tw + 12, sy + 13), (end_x, sy + 13)], fill=(28, 28, 28), width=1)
        # 调节速度右侧：反转 + 开关
        vf = self._font(12.5, False)
        invert_txt = tr("反转", lang)
        vbb = d.textbbox((0, 0), invert_txt, font=vf)
        d.text((self._volume_switch_rect[0] - 10 - (vbb[2] - vbb[0]), self._volume_switch_rect[1] + 3),
               invert_txt, font=vf, fill=TEXT_DIM)
        self._draw_switch(d, self._volume_switch_rect, bool(self.settings.get("volume_invert")))

        # 滑块
        for key in self._slider_rows:
            self._draw_slider(d, key)

        # 五指捏合 / 悬浮胶囊 开关行
        r1_top, r1_bot = self._five_row_y
        ry = (r1_top + r1_bot) // 2 - 10
        d.text((PAD_X, ry - 2), tr("五指捏合", lang), font=self._font(14.5), fill=TEXT)
        self._draw_switch(d, self._toggle_rects["five_pinch_enabled"],
                          bool(self.settings.get("five_pinch_enabled")))
        cap_label_x = RIGHT // 2 + 26
        d.text((cap_label_x, ry - 2), tr("悬浮胶囊", lang), font=self._font(14.5), fill=TEXT)
        self._draw_switch(d, self._capsule_switch_rect, bool(self.settings.get("capsule_enabled")))

        # 个人校准：开关 + 简短状态 + 两个按钮
        t = self.tuner
        on = bool(t is not None and t.enabled)
        self._draw_switch(d, self._adaptive_switch_rect, on)
        if t is not None:
            if t.calibrating:
                hint = tr("校准中", lang)
            else:
                n = len(getattr(t, "samples", []) or [])
                if n > 0:
                    hint = (f"{n} sample" + ("" if n == 1 else "s")) if lang == "en" else f"{n} 样本"
                else:
                    hint = ""
            if hint:
                hf = self._font(12.5)
                d.text((self._adaptive_switch_rect[0] - 12 - (d.textbbox((0, 0), hint, font=hf)[2]),
                        self._adaptive_switch_rect[1] + 3), hint, font=hf, fill=TEXT_MUTED)
            cal_label = tr("取消校准" if t.calibrating else "校准剪刀手", lang)
            self._draw_button(d, self._button_rects["calibrate"], cal_label, primary=t.calibrating)
            self._draw_button(d, self._button_rects["reset_adaptive"], tr("重置", lang))
            if t.calibrating:
                ay1 = self._button_rects["calibrate"][3]
                bx0, bx1 = PAD_X, self._button_rects["reset_adaptive"][2]
                prog = _clamp(float(t.calibration_progress()), 0.0, 1.0)
                d.rounded_rectangle([bx0, ay1 + 5, bx1, ay1 + 7], radius=1, fill=(38, 38, 38))
                if prog > 0:
                    d.rounded_rectangle([bx0, ay1 + 5, bx0 + max(4, int((bx1 - bx0) * prog)), ay1 + 7],
                                        radius=1, fill=ACCENT)

        # 更新：版本 + 状态（仅非空闲时显示消息）+ 两按钮
        uy0, uy1 = self._update_box
        u = None
        if self.updater is not None:
            try:
                u = self.updater.snapshot()
            except Exception:
                u = None
        cur_ver = (u or {}).get("current_version") or get_current_version()
        ver_text = f"v{str(cur_ver).lstrip('v')}" if cur_ver else ""
        uf = self._font(13.5, True)
        ulabel = tr("更新", lang)
        d.text((PAD_X, uy0 + 9), ulabel, font=uf, fill=TEXT_DIM)
        if ver_text:
            vx = PAD_X + d.textbbox((0, 0), ulabel, font=uf)[2] + 10
            d.text((vx, uy0 + 9), ver_text, font=self._font(12.5), fill=TEXT_MUTED)
            msg_x = vx + d.textbbox((0, 0), ver_text, font=self._font(12.5))[2] + 10
        else:
            msg_x = PAD_X + d.textbbox((0, 0), ulabel, font=uf)[2] + 12
        msg = ""
        if u is not None and u.get("state") not in (None, "idle"):
            if u.get("state") == "error" and u.get("error"):
                msg = str(u.get("error"))
            else:
                msg = str(u.get("message") or u.get("primary_label") or "")
        if msg:
            msg = tr_updater(msg, lang)
            mf = self._font(12.5)
            max_w = self._button_rects["update_primary"][0] - 12 - msg_x
            d.text((msg_x, uy0 + 10), self._fit_text(d, msg, mf, max(20, max_w)), font=mf, fill=TEXT_MUTED)
        plabel = (u or {}).get("primary_label") or "检查更新"
        pshort = tr_update_button(plabel, lang)
        self._draw_button(d, self._button_rects["update_primary"], pshort,
                          primary=bool(u and u.get("primary_action") in ("download", "install", "restart")))
        self._draw_button(d, self._button_rects["open_release"], tr("发布页", lang))
        pct = int((u or {}).get("progress_pct", 0) or 0)
        px0 = self._button_rects["update_primary"][0]
        px1 = self._button_rects["open_release"][2]
        py0, py1 = uy0 + 38, uy0 + 40
        d.rounded_rectangle([px0, py0, px1, py1], radius=1, fill=(28, 28, 28))
        if pct > 0:
            d.rounded_rectangle([px0, py0, px0 + max(3, int((px1 - px0) * _clamp(pct / 100.0, 0, 1))),
                                 py1], radius=1, fill=ACCENT)

        # 配置码：标签 + 状态文字 + 生成并复制 / 导入 + 当前码
        cy0, cy1 = self._code_box
        cf = self._font(13.5, True)
        clabel = tr("配置码", lang)
        d.text((PAD_X, cy0 + 9), clabel, font=cf, fill=TEXT_DIM)
        msg_txt = self._code_message_text(lang)
        if msg_txt:
            mfx = PAD_X + d.textbbox((0, 0), clabel, font=cf)[2] + 10
            mf = self._font(12.5)
            max_w = self._button_rects["gen_code"][0] - 12 - mfx
            if max_w > 24:
                d.text((mfx, cy0 + 10), self._fit_text(d, msg_txt, mf, max_w), font=mf, fill=TEXT_MUTED)
        self._draw_button(d, self._button_rects["gen_code"], tr("生成并复制", lang))
        self._draw_button(d, self._button_rects["import_code"], tr("导入", lang))
        if self._share_code:
            code_font = self._font(13.0, True)
            d.text((PAD_X, self._code_text_y), self._share_code, font=code_font, fill=ACCENT)
        else:
            hint_font = self._font(12.5)
            d.text((PAD_X, self._code_text_y),
                   self._fit_text(d, tr("当前设置未生成配置码", lang), hint_font, RIGHT - PAD_X),
                   font=hint_font, fill=TEXT_MUTED)
        return img

    def render(self, force: bool = False) -> np.ndarray:
        self._sync_code_state()
        self._sync_view_size()
        sig = self._signature()
        if not force and not self._force_render and self._cache_img is not None and sig == self._cache_sig:
            return self._cache_img

        logical_sig = sig[:8]
        if self._logical_canvas is None or self._logical_sig != logical_sig:
            self._logical_canvas = self._render_logical()
            self._logical_sig = logical_sig

        scale = self._scale
        tw = int(round(PANEL_W * scale))
        th = int(round(self._canvas_h * scale))
        resized = cv2.resize(np.array(self._logical_canvas), (max(1, tw), max(1, th)),
                             interpolation=cv2.INTER_LINEAR if scale >= 1.0 else cv2.INTER_AREA)
        resized_bgr = cv2.cvtColor(resized, cv2.COLOR_RGB2BGR)

        vw, vh = max(1, int(self._view_w)), max(1, int(self._view_h))
        out = np.full((vh, vw, 3), BG_BOTTOM[0], dtype=np.uint8)
        sy0 = max(0, int(round(self._scroll_y * scale)))
        src_h = min(vh, max(0, resized_bgr.shape[0] - sy0))
        x0 = max(0, self._x_off)
        x1 = min(vw, self._x_off + resized_bgr.shape[1])
        if src_h > 0 and x1 > x0:
            out[:src_h, x0:x1] = resized_bgr[sy0:sy0 + src_h, x0 - self._x_off:x1 - self._x_off]

        # 滚动条（仅在内容超出窗口时显示）
        max_s = self._max_scroll()
        if max_s > 0.5:
            self._update_scrollbar_rects()
            tx0, ty0, tx1, ty1 = self._scrollbar_thumb
            cv2.rectangle(out, (self._view_w - 12, 0), (self._view_w - 1, self._view_h - 1), (22, 22, 22), -1)
            thumb = Image.fromarray(out)
            td = ImageDraw.Draw(thumb)
            td.rounded_rectangle([int(tx0), int(ty0), int(tx1), int(ty1)], radius=3, fill=(96, 96, 96))
            out = cv2.cvtColor(np.array(thumb), cv2.COLOR_RGB2BGR)

        self._cache_img = out
        self._cache_sig = sig
        self._force_render = False
        return out

    # ------------------------------------------------------------------ 窗口
    def open_window(self):
        try:
            if cv2.getWindowProperty(PANEL_TITLE, cv2.WND_PROP_VISIBLE) >= 1:
                cv2.setMouseCallback(PANEL_TITLE, self.on_mouse)
                return
        except Exception:
            pass
        # 自由比例缩放 + 记忆上次用户调整的窗口尺寸
        cv2.namedWindow(PANEL_TITLE, cv2.WINDOW_NORMAL | cv2.WINDOW_FREERATIO)
        w, h = int(self._view_w), int(self._view_h)
        cv2.resizeWindow(PANEL_TITLE, max(360, w), max(360, h))
        self._view_w, self._view_h = max(360, w), max(360, h)
        self._update_view_transform()
        self._force_render = True
        cv2.setMouseCallback(PANEL_TITLE, self.on_mouse)
