# -*- coding: utf-8 -*-
"""MediaPipe 手势测试场（Test Field）

同一个窗口里完成四件事：
  1. 摄像头实时预览（手部骨架 + 当前手型）
  2. 测试场画布：四向滚动 / 放大缩小 / 指针移动 / 点击卡片
  3. 「识别 → 实际」实时比对：识别到的手势、方向 与 画布真正发生的操作
  4. 识别诊断：手型判定各指标与阈值的差距、方向分量、未命中原因

手势映射（与 run_dynamic_control / run_mouse_control 保持一致）：
  捏合（拇指 + 食指）                 移动指针（相对移动）
  双指并拢 + 朝上/下/左/右移动并保持    连续滚动 上/下/左/右
  点赞 Thumb_Up                       按住放大
  倒赞 Thumb_Down                     按住缩小
  握拳 Closed_Fist                    左键单击（命中测试场里的卡片）
  剪刀手 Victory                      右键单击
  其余内置手势（Pointing_Up / Open_Palm / ILoveYou）未映射，只在诊断里显示

用法：
    # 摄像头 0 实时测试
    .venv\\Scripts\\python.exe test_field.py

    # 用合成视频离线跑一遍（不弹窗）
    .venv\\Scripts\\python.exe test_field.py --source assets\\dynamic_stream_input.mp4 --fast --no-show

按键：R 重置视图 · S 截图存证 · C 清空日志/计数 · Q / ESC 退出

退出时会把本次会话写入：
    outputs/test_field_session.json   事件日志 + 统计汇总
    outputs/test_field_frames.csv     每帧诊断数据（手型、指标、方向、动作）
"""

from __future__ import annotations

import argparse
import collections
import csv
import ctypes
import json
import math
import os
import statistics
import time

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont
import mediapipe as mp
from mediapipe.tasks import python as mp_tasks
from mediapipe.tasks.python import vision

import run_stream as rs
import run_dynamic_control as dmc

ROOT = os.path.dirname(os.path.abspath(__file__))
ASSETS = os.path.join(ROOT, "assets")
OUTPUTS = os.path.join(ROOT, "outputs")
os.makedirs(OUTPUTS, exist_ok=True)

# ---------------------------------------------------------------------------
# 调色板（RGB）与字体
# ---------------------------------------------------------------------------

CYAN = rs.CYAN
AMBER = rs.AMBER
ROSE = rs.ROSE
MINT = rs.MINT
VIOLET = rs.VIOLET
GRAY = rs.GRAY
ORANGE = (255, 130, 80)

RED = (255, 86, 108)
TEXT = (236, 243, 250)
MUTED = (152, 172, 194)
DIM = (104, 124, 146)
BG = (9, 14, 22)
PANEL = (12, 19, 29)
LINE = (34, 52, 72)

FONT_BOLD = rs.FONT_BOLD
FONT_REG = rs.FONT_REG

# ---------------------------------------------------------------------------
# 窗口布局（1600 × 900）
# ---------------------------------------------------------------------------

WIN_W, WIN_H = 1600, 900
PREVIEW = (16, 16, 640, 360)       # 摄像头预览
CARD = (668, 16, 384, 360)         # 识别 → 实际 比对卡
FIELD_PANEL = (16, 388, 1036, 496) # 测试场外框
VP = (28, 430, 1012, 432)          # 测试场画布视口 (x, y, w, h)
DIAG = (1064, 16, 520, 556)        # 识别诊断
LOG = (1064, 584, 520, 300)        # 动作比对日志

WINDOW_TITLE = "MediaPipe Gesture Test Field"

# 世界画布尺寸
WORLD_W, WORLD_H = 1800, 1200

DIR_ARROW = {"up": "↑", "down": "↓", "left": "←", "right": "→"}
DIR_CN = {"up": "上", "down": "下", "left": "左", "right": "右"}
DIR_NAME = {"up": "向上滚动", "down": "向下滚动", "left": "向左滚动", "right": "向右滚动"}
DIR_COLOR = {"up": MINT, "down": ORANGE, "left": VIOLET, "right": AMBER}
POSE_CN = {"pinch": "捏合", "two_finger": "双指并拢", "None": "无"}
STATIC_MAP_DESC = {
    "Thumb_Up": "→ 放大",
    "Thumb_Down": "→ 缩小",
    "Closed_Fist": "→ 左键单击",
    "Victory": "→ 右键单击",
}

# 测试场里的 6 张卡片（既是素材板内容，也是点击命中目标）
CARD_DEFS = [
    ("捏合", "Pinch · 动态手势", "捏住移动指针", "pinch.jpg", MINT),
    ("双指并拢", "Two-Finger · 动态手势", "方向保持 → 四向滚动", "two_fingers.jpg", AMBER),
    ("点赞", "Thumb_Up · 静态手势", "按住放大", "thumb_up.jpg", CYAN),
    ("剪刀手", "Victory · 静态手势", "右键单击", "victory.jpg", VIOLET),
    ("握拳", "Closed_Fist · 静态手势", "左键单击", "fist.jpg", ROSE),
    ("向上指", "Pointing_Up · 静态手势", "未映射（仅识别显示）", "pointing_up.jpg", (130, 200, 255)),
]
CARD_XS = [90, 660, 1230]
CARD_YS = [100, 690]
CARD_W, CARD_H = 480, 392


# ---------------------------------------------------------------------------
# 字体 / 文本贴片工具
# ---------------------------------------------------------------------------

_font_cache: dict[tuple[str, int], ImageFont.FreeTypeFont] = {}


def font(path: str, size: float):
    key = (path, max(1, int(round(size))))
    if key not in _font_cache:
        _font_cache[key] = ImageFont.truetype(path, key[1])
    return _font_cache[key]


_patch_cache: dict = {}


def text_patch(text, size, color, bold=False, bg=None, pad=6, radius=6, border=None):
    """把一段文字（可选圆角底/描边）渲染成 RGBA numpy 贴片，带缓存。"""
    key = (text, round(size, 1), tuple(color[:3]), bool(bold),
           None if bg is None else tuple(bg), pad, radius,
           None if border is None else tuple(border))
    p = _patch_cache.get(key)
    if p is not None:
        return p
    f = font(FONT_BOLD if bold else FONT_REG, size)
    tmp = Image.new("RGBA", (8, 8), (0, 0, 0, 0))
    bb = ImageDraw.Draw(tmp).textbbox((0, 0), text, font=f)
    tw, th = max(1, bb[2] - bb[0]), max(1, bb[3] - bb[1])
    w, h = tw + pad * 2, th + pad * 2
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    if bg is not None:
        bgv = tuple(bg) if len(bg) == 4 else tuple(bg) + (235,)
        bdv = None
        if border is not None:
            bdv = tuple(border) if len(border) == 4 else tuple(border) + (255,)
        d.rounded_rectangle([0, 0, w - 1, h - 1], radius=radius, fill=bgv, outline=bdv, width=1)
    d.text((pad - bb[0], pad - bb[1]), text, font=f, fill=tuple(color[:3]) + (255,))
    arr = np.array(img)
    if len(_patch_cache) > 800:
        _patch_cache.clear()
    _patch_cache[key] = arr
    return arr


def blit_rgba(canvas_bgr: np.ndarray, patch_rgba: np.ndarray, x: int, y: int):
    """把 RGBA 贴片 alpha 混合到 BGR 画布上。"""
    h, w = patch_rgba.shape[:2]
    H, W = canvas_bgr.shape[:2]
    x0, y0 = max(0, int(x)), max(0, int(y))
    x1, y1 = min(W, int(x) + w), min(H, int(y) + h)
    if x1 <= x0 or y1 <= y0:
        return
    p = patch_rgba[y0 - int(y):y1 - int(y), x0 - int(x):x1 - int(x)]
    a = p[..., 3:4].astype(np.float32) / 255.0
    rgb = p[..., :3][..., ::-1].astype(np.float32)  # RGB -> BGR
    region = canvas_bgr[y0:y1, x0:x1].astype(np.float32)
    canvas_bgr[y0:y1, x0:x1] = (region * (1.0 - a) + rgb * a).astype(np.uint8)


def to_bgr(pil_img: Image.Image) -> np.ndarray:
    return cv2.cvtColor(np.asarray(pil_img.convert("RGB")), cv2.COLOR_RGB2BGR)


def draw_segments(d: ImageDraw.ImageDraw, x: float, y: float, segments, fnt, default_color):
    cx = float(x)
    for text, color in segments:
        d.text((cx, y), text, font=fnt, fill=color or default_color)
        cx += d.textlength(text, font=fnt)
    return cx


def truncate_text(d: ImageDraw.ImageDraw, text: str, fnt, max_w: float) -> str:
    if d.textlength(text, font=fnt) <= max_w:
        return text
    while text and d.textlength(text + "…", font=fnt) > max_w:
        text = text[:-1]
    return text + "…"


def fit_into(img: np.ndarray, bw: int, bh: int):
    h, w = img.shape[:2]
    s = min(bw / float(w), bh / float(h))
    nw, nh = max(1, int(round(w * s))), max(1, int(round(h * s)))
    r = cv2.resize(img, (nw, nh), interpolation=cv2.INTER_AREA)
    return r, (bw - nw) // 2, (bh - nh) // 2


# ---------------------------------------------------------------------------
# 测试场状态
# ---------------------------------------------------------------------------

def build_targets():
    targets = []
    for i, (name, en, desc, img, color) in enumerate(CARD_DEFS):
        col, row = i % 3, i // 3
        targets.append({
            "name": name, "en": en, "desc": desc, "img": img, "color": color,
            "x": CARD_XS[col], "y": CARD_YS[row], "w": CARD_W, "h": CARD_H,
            "left": 0, "right": 0,
        })
    return targets


class FieldState:
    """测试场的视图、指针、事件与统计。"""

    def __init__(self, vw: int, vh: int, px_per_tick: float = 24.0,
                 zoom_min: float = 0.5, zoom_max: float = 2.5):
        self.vw, self.vh = int(vw), int(vh)
        self.px_per_tick = float(px_per_tick)
        self.zoom_min, self.zoom_max = float(zoom_min), float(zoom_max)
        self.cx = WORLD_W / 2.0
        self.cy = WORLD_H / 2.0
        self.zoom = 1.0
        self.clock = 0.0
        self.pointer = (self.vw // 2, self.vh // 2)
        self.trail = collections.deque(maxlen=26)
        self.events = []
        self.events_version = 0
        self.last_action = None
        self.toast = None
        self.flash_dir = None
        self.flash_t = -99.0
        self.click_flash = None
        self.scroll_counts = collections.Counter()   # 各方向累计滚动格数
        self.zoom_counts = collections.Counter()     # in / out 步数
        self.click_counts = collections.Counter()
        self.move_px = 0.0
        self.pinch_start = None
        self.frame_actions = []
        self.targets = build_targets()

    # ---- 视图几何 ----
    @property
    def ox(self) -> float:
        return self.cx - (self.vw / 2.0) / self.zoom

    @property
    def oy(self) -> float:
        return self.cy - (self.vh / 2.0) / self.zoom

    def _clamp_center(self):
        half_w = (self.vw / 2.0) / self.zoom
        half_h = (self.vh / 2.0) / self.zoom
        if WORLD_W <= 2.0 * half_w:
            self.cx = WORLD_W / 2.0
        else:
            self.cx = min(max(self.cx, half_w), WORLD_W - half_w)
        if WORLD_H <= 2.0 * half_h:
            self.cy = WORLD_H / 2.0
        else:
            self.cy = min(max(self.cy, half_h), WORLD_H - half_h)

    def reset_view(self):
        self.cx = WORLD_W / 2.0
        self.cy = WORLD_H / 2.0
        self.zoom = 1.0
        self.trail.clear()

    # ---- 事件 ----
    def add_event(self, src: str, dst: str, color, bad: bool = False):
        self.events.append({"t": round(self.clock, 2), "src": src, "dst": dst,
                            "color": tuple(color), "bad": bool(bad)})
        if len(self.events) > 400:
            del self.events[:-300]
        self.events_version += 1

    def frame_actions_add(self, tag: str, dedupe: bool = False):
        if dedupe and tag in self.frame_actions:
            return
        self.frame_actions.append(tag)

    # ---- 指针移动 ----
    def on_move(self, x: int, y: int):
        px, py = self.pointer
        self.move_px += math.hypot(x - px, y - py)
        self.pointer = (int(x), int(y))
        self.trail.append((int(x), int(y)))
        self.last_action = {
            "t": self.clock, "kind": "move", "src": "捏合",
            "label": "移动指针",
            "detail": f"指针 ({self.pointer[0]}, {self.pointer[1]}) · 累计 {self.move_px:.0f} px",
            "color": MINT,
        }

    # ---- 滚动 ----
    def scroll(self, direction: str, ticks: int):
        ticks = int(ticks)
        step = self.px_per_tick * ticks
        x0, y0 = self.cx, self.cy
        if direction == "up":
            self.cy -= step
        elif direction == "down":
            self.cy += step
        elif direction == "left":
            self.cx -= step
        elif direction == "right":
            self.cx += step
        self._clamp_center()
        x1, y1 = self.cx, self.cy
        moved = math.hypot(x1 - x0, y1 - y0)
        clamped = moved < step - 0.5
        color = DIR_COLOR.get(direction, AMBER)
        self.scroll_counts[direction] += ticks
        arrow = DIR_ARROW.get(direction, "")
        name = DIR_NAME.get(direction, direction)
        if moved < 0.5:
            short = "已到边界，画布未移动"
            detail = "已达边界 · 画布未发生可见移动（不是识别失败）"
        elif clamped:
            short = "部分到达边界"
            detail = f"视野 ({int(x0)},{int(y0)}) → ({int(x1)},{int(y1)}) · 部分到达边界"
        else:
            axis = y1 if direction in ("up", "down") else x1
            axis0 = y0 if direction in ("up", "down") else x0
            short = f"{'y' if direction in ('up', 'down') else 'x'} {int(round(axis0))}→{int(round(axis))}"
            detail = f"视野 ({int(x0)},{int(y0)}) → ({int(x1)},{int(y1)})"
        label = f"{arrow} {name} +{ticks} 格"
        self.add_event(f"双指 {arrow}", f"{name} +{ticks} 格 · {short}", color, bad=clamped)
        self.last_action = {
            "t": self.clock, "kind": "scroll", "src": f"双指并拢 · {arrow} 保持",
            "label": label, "detail": detail, "color": color,
        }
        self.toast = {"msg": label + ("（已到边界）" if clamped else ""), "color": color, "t": self.clock}
        self.flash_dir = direction
        self.flash_t = self.clock

    # ---- 缩放 ----
    def apply_zoom(self, direction: int, factor: float, src: str, color) -> bool:
        old = self.zoom
        z = old * factor if direction > 0 else old / factor
        z = max(self.zoom_min, min(self.zoom_max, z))
        if abs(z - old) < 1e-6:
            self.toast = {"msg": "已达缩放极限", "color": AMBER, "t": self.clock}
            return False
        self.zoom = z
        self._clamp_center()
        self.zoom_counts["in" if direction > 0 else "out"] += 1
        label = f"{'放大' if direction > 0 else '缩小'} {old * 100:.0f}% → {z * 100:.0f}%"
        self.add_event(src, label, color)
        self.last_action = {
            "t": self.clock, "kind": "zoom", "src": src, "label": label,
            "detail": f"缩放 {z * 100:.0f}% · 每步 ×{factor:.2f}", "color": color,
        }
        self.toast = {"msg": f"{'放大' if direction > 0 else '缩小'} {z * 100:.0f}%", "color": color, "t": self.clock}
        return True

    # ---- 点击 ----
    def click(self, button: str):
        left = button == "left"
        src = "握拳 Closed_Fist" if left else "剪刀手 Victory"
        color = ROSE if left else VIOLET
        wx = self.ox + self.pointer[0] / self.zoom
        wy = self.oy + self.pointer[1] / self.zoom
        hit = None
        for t in self.targets:
            if t["x"] <= wx <= t["x"] + t["w"] and t["y"] <= wy <= t["y"] + t["h"]:
                hit = t
                break
        self.click_counts[button + "_total"] += 1
        verb = "左键单击" if left else "右键单击"
        if hit:
            hit["left" if left else "right"] += 1
            self.click_counts[button + "_hit"] += 1
            label = f"{verb} · 命中『{hit['name']}』"
            bad = False
        else:
            label = f"{verb} · 未命中卡片"
            bad = True
        detail = f"指针 ({self.pointer[0]},{self.pointer[1]}) → 世界 ({wx:.0f},{wy:.0f})"
        self.add_event(src, label + ("" if hit else f" · 世界 ({wx:.0f},{wy:.0f})"), color, bad=bad)
        self.last_action = {
            "t": self.clock, "kind": "click", "src": src, "label": label,
            "detail": detail, "color": color,
        }
        self.toast = {"msg": label, "color": color, "t": self.clock}
        self.click_flash = {"t": self.clock, "x": self.pointer[0], "y": self.pointer[1], "button": button}

    # ---- 动态手势起止 ----
    def pinch_started(self, x: int, y: int):
        self.pinch_start = (int(x), int(y), self.clock)
        self.last_action = None
        self.add_event("捏合", "开始移动指针", MINT)

    def pinch_ended(self, x: int, y: int):
        if self.pinch_start is not None:
            sx, sy, _ = self.pinch_start
            dx, dy = int(x) - sx, int(y) - sy
            if abs(dx) + abs(dy) > 0:
                self.add_event("松开捏合", f"停止 · 本次位移 ({dx:+d}, {dy:+d})", MINT)
            else:
                self.add_event("松开捏合", "停止 · 本次未移动", GRAY)
        self.pinch_start = None
        self.trail.clear()

    def two_finger_started(self):
        self.last_action = None
        self.add_event("双指并拢", "已识别 · 朝方向移动并保持 → 滚动", AMBER)


# ---------------------------------------------------------------------------
# 后端：把 DynamicMouseController 的动作落到测试场
# ---------------------------------------------------------------------------

class FieldBackend:
    """伪装成鼠标后端：坐标范围 = 测试场视口像素。"""

    def __init__(self, state: FieldState):
        self.state = state
        self.screen_w, self.screen_h = state.vw, state.vh
        self.x, self.y = state.pointer[0], state.pointer[1]
        self.move_count = 0
        self.counts = collections.Counter()
        self.scroll_log = []

    def move(self, x, y):
        x = max(0, min(self.screen_w - 1, int(x)))
        y = max(0, min(self.screen_h - 1, int(y)))
        if x == self.x and y == self.y:
            return
        self.x, self.y = x, y
        self.move_count += 1
        self.state.on_move(x, y)
        self.state.frame_actions_add("move", dedupe=True)

    def scroll(self, direction: str, ticks: int):
        self.counts["scroll_" + direction] += 1
        self.scroll_log.append({"direction": direction, "ticks": int(ticks)})
        self.state.scroll(direction, int(ticks))
        self.state.frame_actions_add("scroll_" + direction)

    def cleanup(self):
        pass


class TestFieldController(dmc.DynamicMouseController):
    """复用 run_dynamic_control 的手型 / 方向状态机，并挂接测试场事件。"""

    # 测试场自己用 StaticGestureActions 处理点赞/倒赞/握拳/剪刀手（映射到测试场画布），
    # 不重复执行控制器里的系统级静态手势（放大/缩小/左键）
    STATIC_GESTURES_ENABLED = False

    def __init__(self, backend: FieldBackend, state: FieldState, **kw):
        self.state = state
        super().__init__(backend, state.vw, state.vh, **kw)

    def _on_pose_change(self, prev, new, clock):
        super()._on_pose_change(prev, new, clock)
        if prev == "pinch" and new != "pinch":
            self.state.pinch_ended(self.backend.x, self.backend.y)
        if new == "pinch":
            self.state.pinch_started(self.backend.x, self.backend.y)
        if new == "two_finger":
            self.state.two_finger_started()


# ---------------------------------------------------------------------------
# 静态（内置分类）手势：点赞放大 / 倒赞缩小 / 握拳左键 / 剪刀手右键
# ---------------------------------------------------------------------------

class StaticGestureActions:
    ZOOM = {"Thumb_Up": +1, "Thumb_Down": -1}
    CLICK = {"Closed_Fist": "left", "Victory": "right"}
    LABEL = {
        "Thumb_Up": ("点赞 Thumb_Up", MINT),
        "Thumb_Down": ("倒赞 Thumb_Down", ORANGE),
        "Closed_Fist": ("握拳 Closed_Fist", ROSE),
        "Victory": ("剪刀手 Victory", VIOLET),
    }

    def __init__(self, state: FieldState, zoom_factor: float = 1.06,
                 zoom_interval: float = 0.16, first_delay: float = 0.20,
                 click_cooldown: float = 0.35):
        self.state = state
        self.zoom_factor = float(zoom_factor)
        self.zoom_interval = float(zoom_interval)
        self.first_delay = float(first_delay)
        self.click_cooldown = float(click_cooldown)
        self.raw = "None"
        self.score = 0.0
        self.stable = "None"
        self._last_raw = "None"
        self._raw_count = 0
        self.active = None
        self.next_fire = 0.0
        self.last_click = -99.0

    def update(self, info, ts: int, geo_stable: str, geo_raw: str):
        clock = ts / 1000.0
        g = info.get("gesture", "None") if info else "None"
        self.raw = g
        self.score = float(info.get("score", 0.0)) if info else 0.0
        if g == self._last_raw:
            self._raw_count += 1
        else:
            self._last_raw = g
            self._raw_count = 1
        need = 3 if g == "None" else 2
        allowed = (geo_stable == "None" and geo_raw == "None")

        if self._raw_count >= need and self.stable != g:
            prev = self.stable
            self.stable = g
            if g in self.CLICK and allowed and (clock - self.last_click >= self.click_cooldown):
                self.last_click = clock
                self.state.click(self.CLICK[g])
                self.state.frame_actions_add("click_" + self.CLICK[g])

        desired = self.ZOOM.get(self.stable) if allowed else None
        if desired != self.active:
            self.active = desired
            if desired is not None:
                src, color = self.LABEL[self.stable]
                if self.state.apply_zoom(desired, self.zoom_factor, src, color):
                    self.state.frame_actions_add("zoom_in" if desired > 0 else "zoom_out")
                self.next_fire = clock + self.first_delay
        elif desired is not None and clock >= self.next_fire:
            src, color = self.LABEL[self.stable]
            if self.state.apply_zoom(desired, self.zoom_factor, src, color):
                self.state.frame_actions_add("zoom_in" if desired > 0 else "zoom_out")
            self.next_fire = clock + self.zoom_interval


# ---------------------------------------------------------------------------
# 世界画布：网格 + 6 张手势卡片（素材图）
# ---------------------------------------------------------------------------

def build_world_image(targets) -> np.ndarray:
    img = Image.new("RGB", (WORLD_W, WORLD_H), (11, 18, 28))
    d = ImageDraw.Draw(img)

    for x in range(0, WORLD_W + 1, 100):
        major = (x % 300 == 0)
        d.line([x, 0, x, WORLD_H], fill=(27, 44, 63) if major else (18, 29, 43), width=2 if major else 1)
    for y in range(0, WORLD_H + 1, 100):
        major = (y % 300 == 0)
        d.line([0, y, WORLD_W, y], fill=(27, 44, 63) if major else (18, 29, 43), width=2 if major else 1)
    for x in (300, 600, 900, 1200, 1500):
        d.text((x + 6, 4), f"x={x}", font=font(FONT_REG, 11), fill=(92, 116, 140))
    for y in (300, 600, 900):
        d.text((6, y + 4), f"y={y}", font=font(FONT_REG, 11), fill=(92, 116, 140))

    d.text((90, 26), "TEST FIELD · 手势素材板", font=font(FONT_BOLD, 24), fill=TEXT)
    d.text((90, 62), "四向滚动 / 缩放 / 指针移动 / 点击 都会作用在这块画布上", font=font(FONT_REG, 13), fill=MUTED)

    cxw, cyw = WORLD_W // 2, WORLD_H // 2
    d.line([cxw - 18, cyw, cxw + 18, cyw], fill=(96, 138, 168), width=2)
    d.line([cxw, cyw - 18, cxw, cyw + 18], fill=(96, 138, 168), width=2)
    d.text((cxw + 26, cyw - 8), "世界中心 (900, 600)", font=font(FONT_REG, 12), fill=(100, 130, 155))

    for i, t in enumerate(targets):
        x, y, w, h = t["x"], t["y"], t["w"], t["h"]
        d.rounded_rectangle([x, y, x + w - 1, y + h - 1], radius=20,
                            fill=(17, 27, 41), outline=(44, 68, 94), width=2)
        bx, by = x + 36, y + 36
        d.ellipse([bx - 17, by - 17, bx + 17, by + 17], fill=t["color"])
        nf = font(FONT_BOLD, 20)
        num = str(i + 1)
        bb = d.textbbox((0, 0), num, font=nf)
        d.text((bx - (bb[2] - bb[0]) / 2.0 - bb[0], by - (bb[3] - bb[1]) / 2.0 - bb[1]),
               num, font=nf, fill=(10, 16, 24))
        d.text((x + 24, y + 326), t["name"], font=font(FONT_BOLD, 23), fill=TEXT)
        tw = d.textlength(t["name"], font=font(FONT_BOLD, 23))
        d.text((x + 24 + tw + 12, y + 334), t["en"], font=font(FONT_REG, 13), fill=t["color"])
        d.text((x + 24, y + 360), t["desc"], font=font(FONT_REG, 13), fill=MUTED)

    base = cv2.cvtColor(np.asarray(img), cv2.COLOR_RGB2BGR)
    for t in targets:
        im = cv2.imread(os.path.join(ASSETS, t["img"]))
        if im is None:
            continue
        r, ox, oy = fit_into(im, t["w"] - 28, 304)
        px, py = t["x"] + 14 + ox, t["y"] + 14 + oy
        base[py:py + r.shape[0], px:px + r.shape[1]] = r
        cv2.rectangle(base, (px - 2, py - 2), (px + r.shape[1] + 1, py + r.shape[0] + 1),
                      (60, 86, 110), 1)
    return base


# ---------------------------------------------------------------------------
# 静态背景
# ---------------------------------------------------------------------------

def build_static_bg() -> np.ndarray:
    img = Image.new("RGB", (WIN_W, WIN_H), BG)
    d = ImageDraw.Draw(img)

    fx, fy, fw, fh = FIELD_PANEL
    d.rounded_rectangle([fx, fy, fx + fw - 1, fy + fh - 1], radius=16,
                        fill=PANEL, outline=LINE, width=2)
    d.text((fx + 14, fy + 8), "测试场 · TEST FIELD", font=font(FONT_BOLD, 20), fill=TEXT)
    d.text((fx + 238, fy + 16), "手势驱动的实时画布 · 识别与执行并排对照",
           font=font(FONT_REG, 12), fill=MUTED)

    vx, vy, vw, vh = VP
    d.rounded_rectangle([vx - 3, vy - 3, vx + vw + 2, vy + vh + 2], radius=8,
                        outline=(48, 104, 132), width=2)

    legend = ("捏合 = 移动指针 · 双指并拢 + 方向保持 = 上/下/左/右滚动 · "
              "点赞/倒赞 = 放大/缩小 · 握拳/剪刀手 = 左键/右键单击")
    d.text((fx + 14, fy + fh - 24), legend, font=font(FONT_REG, 11.5), fill=MUTED)
    keys = "R 重置视图 · S 截图 · C 清屏 · Q 退出"
    kf = font(FONT_REG, 11)
    d.text((fx + fw - 14 - d.textlength(keys, font=kf), fy + fh - 24), keys, font=kf, fill=DIM)

    px, py, pw, ph = PREVIEW
    d.rounded_rectangle([px - 3, py - 3, px + pw + 2, py + ph + 2], radius=12, outline=LINE, width=2)

    return cv2.cvtColor(np.asarray(img), cv2.COLOR_RGB2BGR)


# ---------------------------------------------------------------------------
# 面板渲染：识别 → 实际 比对卡
# ---------------------------------------------------------------------------

def render_card(ctrl, sga, info, state: FieldState, clock: float) -> Image.Image:
    W, H = CARD[2], CARD[3]
    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([0, 0, W - 1, H - 1], radius=16, fill=PANEL, outline=LINE, width=2)

    d.text((16, 12), "识别 → 实际 比对", font=font(FONT_BOLD, 17), fill=TEXT)

    # ---- 识别到 ----
    d.text((16, 46), "识别到", font=font(FONT_REG, 11), fill=MUTED)
    lms = info.get("landmarks") if info else None
    m = ctrl.metrics or {}
    stable = ctrl.stable_pose
    dx = dy = None
    if ctrl._swipe_origin is not None and ctrl.swipe_pos is not None:
        dx = ctrl.swipe_pos[0] - ctrl._swipe_origin[0]
        dy = ctrl.swipe_pos[1] - ctrl._swipe_origin[1]

    if stable == "pinch":
        title, color = "捏合 · 移动指针", MINT
        sub = f"d48 {m.get('d48', 0.0):.2f} · 指针 ({state.pointer[0]}, {state.pointer[1]})"
    elif stable == "two_finger":
        if ctrl._swipe_direction:
            dk = ctrl._swipe_direction
            title = f"双指并拢 · {DIR_ARROW[dk]} {DIR_CN[dk]}"
            color = DIR_COLOR[dk]
        else:
            title, color = "双指并拢 · 方向未定", AMBER
        sub = ((f"dx {dx:+.3f} · dy {dy:+.3f}" if dx is not None else "等待移动…")
               + f" · 每次 {ctrl.swipe_steps} 格 / {ctrl.swipe_repeat_s:.2f}s")
    elif sga.stable in ("Thumb_Up", "Thumb_Down"):
        up = sga.stable == "Thumb_Up"
        title = "点赞 · 放大" if up else "倒赞 · 缩小"
        color = MINT if up else ORANGE
        sub = f"内置置信度 {sga.score * 100:.0f}% · 每 {sga.zoom_interval:.2f}s 一档"
    elif sga.stable in ("Closed_Fist", "Victory"):
        left = sga.stable == "Closed_Fist"
        title = "握拳 · 左键单击" if left else "剪刀手 · 右键单击"
        color = ROSE if left else VIOLET
        sub = f"内置置信度 {sga.score * 100:.0f}%"
    elif sga.stable not in ("None", None):
        title, color = f"{sga.stable} · 未映射", AMBER
        sub = f"内置分类 {sga.stable} {sga.score * 100:.0f}% · 未绑定动作（仅识别显示）"
    elif lms is None:
        title, color, sub = "未检测到手", GRAY, "把手放到摄像头前"
    else:
        title, color = "未识别手型", ROSE
        g = info.get("gesture", "None") if info else "None"
        sub = f"内置分类 {g} · 原始手型 {POSE_CN.get(ctrl.raw_pose, ctrl.raw_pose)}"

    tsize = 24 if d.textlength(title, font=font(FONT_BOLD, 24)) <= W - 32 else 20
    d.text((16, 61), title, font=font(FONT_BOLD, tsize), fill=color)
    d.text((16, 95), sub, font=font(FONT_REG, 12), fill=MUTED)

    d.line([16, 119, W - 16, 119], fill=LINE, width=1)

    # ---- 实际操作 ----
    d.text((16, 126), "实际操作", font=font(FONT_REG, 11), fill=MUTED)
    la = state.last_action
    fresh = la is not None and (clock - la["t"]) <= 1.0
    if fresh:
        act_txt, act_col, act_sub = la["label"], la["color"], la["detail"]
    else:
        act_txt, act_col = "— 暂无操作 —", DIM
        act_sub = "手势触发后，这里显示画布真正发生的操作"
    asize = 22 if d.textlength(act_txt, font=font(FONT_BOLD, 22)) <= W - 32 else 18
    d.text((16, 140), act_txt, font=font(FONT_BOLD, asize), fill=act_col)
    d.text((16, 173), act_sub, font=font(FONT_REG, 12), fill=MUTED)

    # ---- 一致性判定 ----
    if fresh:
        v_title, v_col = "√ 识别与执行一致", MINT
        v_sub = f"{la['src']} → {la['label']}"
    elif stable == "pinch":
        v_title, v_col = "● 捏合生效 · 移动中", MINT
        v_sub = "识别：捏合 → 执行：移动指针"
    elif stable == "two_finger":
        if ctrl._swipe_direction:
            dk = ctrl._swipe_direction
            v_title, v_col = f"● 方向 {DIR_ARROW[dk]} 已锁定 · 滚动中", DIR_COLOR[dk]
            v_sub = f"识别：双指 {DIR_ARROW[dk]} → 执行：{DIR_NAME[dk]}"
        else:
            v_title, v_col = "○ 双指已识别 · 等待方向位移", AMBER
            v_sub = "朝上/下/左/右移动并保持 → 触发滚动"
    elif sga.active is not None:
        v_title, v_col = "● 静态手势生效 · 连续动作中", CYAN
        v_sub = f"识别：{sga.stable} → 执行：{'放大' if sga.active > 0 else '缩小'}"
    elif sga.stable in sga.CLICK:
        left = sga.stable == "Closed_Fist"
        v_title = "● 握拳保持中 · 左键已触发" if left else "● 剪刀手保持中 · 右键已触发"
        v_col = ROSE if left else VIOLET
        v_sub = "单击为一次性触发：松手后重新做手势可再次触发"
    elif lms is None:
        v_title, v_col = "· 等待手势", GRAY
        v_sub = "未检测到手"
    elif sga.stable not in ("None", None):
        v_title, v_col = "○ 内置手势未映射 · 不会触发动作", AMBER
        v_sub = f"{sga.stable} 未绑定动作；可试 捏合 / 双指 / 点赞 / 握拳 / 剪刀手"
    else:
        v_title, v_col = "× 手型未命中判定", ROSE
        v_sub = "看右侧「未命中原因」找差距"

    box_y0, box_y1 = 198, 258
    fill_c = tuple(int(10 + (v_col[i] - 10) * 0.16) for i in range(3))
    d.rounded_rectangle([16, box_y0, W - 16, box_y1], radius=10, fill=fill_c, outline=v_col, width=1)
    d.text((26, box_y0 + 8), v_title, font=font(FONT_BOLD, 13.5), fill=v_col)
    d.text((26, box_y0 + 31), truncate_text(d, v_sub, font(FONT_REG, 11), W - 52),
           font=font(FONT_REG, 11), fill=(220, 232, 244))

    # ---- 计数统计 ----
    sc, zc, cc = state.scroll_counts, state.zoom_counts, state.click_counts
    lines = [
        f"滚动格数  ↑{sc.get('up', 0)}  ↓{sc.get('down', 0)}  ←{sc.get('left', 0)}  →{sc.get('right', 0)}",
        f"缩放 {state.zoom * 100:.0f}%  ·  放大 {zc.get('in', 0)} 次  ·  缩小 {zc.get('out', 0)} 次",
        f"点击  左键 {cc.get('left_hit', 0)}/{cc.get('left_total', 0)} 命中  ·  右键 {cc.get('right_hit', 0)}/{cc.get('right_total', 0)} 命中",
        f"指针位移 {state.move_px:.0f} px  ·  双指触发 {sum(ctrl.swipe_counts.values())} 次",
    ]
    y = 266
    for line in lines:
        d.text((16, y), line, font=font(FONT_REG, 11), fill=MUTED)
        y += 18
    return img


# ---------------------------------------------------------------------------
# 面板渲染：识别诊断
# ---------------------------------------------------------------------------

def _metric_row(d, y, label, val, vmax, th, mode):
    f_lab = font(FONT_REG, 11.5)
    f_val = font(FONT_BOLD, 12)
    f_th = font(FONT_REG, 11)
    ok = None
    vtxt = "—"
    sym = "<" if mode == "lt" else ">"
    if val is not None:
        ok = (val < th) if mode == "lt" else (val > th)
        vtxt = f"{val:.2f}"
    d.text((18, y), label, font=f_lab, fill=MUTED)
    bx, bw, bh = 78, 150, 8
    by = y + 5
    d.rounded_rectangle([bx, by, bx + bw, by + bh], radius=4, fill=(24, 38, 54))
    if val is not None:
        col = (0, 195, 220) if ok else (255, 150, 70)
        frac = max(0.0, min(1.0, val / vmax))
        if frac > 0.02:
            d.rounded_rectangle([bx, by, bx + max(4, int(bw * frac)), by + bh], radius=4, fill=col)
    tfrac = max(0.0, min(1.0, th / vmax))
    tx = bx + int(bw * tfrac)
    d.line([tx, by - 3, tx, by + bh + 3], fill=(236, 244, 252), width=2)
    d.text((bx + bw + 10, y - 1), vtxt, font=f_val,
           fill=(240, 246, 252) if ok else ((255, 170, 90) if ok is False else DIM))
    thtxt = f"需 {sym}{th:.2f}"
    d.text((bx + bw + 62, y), thtxt, font=f_th, fill=MUTED)
    mark = "√" if ok else ("×" if ok is False else "")
    mc = (60, 210, 180) if ok else ((255, 165, 80) if ok is False else DIM)
    d.text((bx + bw + 62 + d.textlength(thtxt, font=f_th) + 6, y), mark, font=f_th, fill=mc)


def _tok(val, th, mode):
    if val is None:
        return False, "—"
    if mode == "lt":
        ok = val < th
        sym = "<" if ok else "≥"
    else:
        ok = val > th
        sym = ">" if ok else "≤"
    return ok, f"{val:.2f}{sym}{th:.2f}"


def render_diag(ctrl, sga, info, frame_idx: int, fps: float, latency: float) -> Image.Image:
    W, H = DIAG[2], DIAG[3]
    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([0, 0, W - 1, H - 1], radius=16, fill=PANEL, outline=LINE, width=2)

    f10 = font(FONT_REG, 10.5)
    f11 = font(FONT_REG, 11.5)
    f12 = font(FONT_REG, 12.5)
    f12b = font(FONT_BOLD, 12.5)

    d.text((18, 10), "识别诊断", font=font(FONT_BOLD, 18), fill=TEXT)
    rt = f"帧 {frame_idx:04d} · {fps:.1f} FPS · 延迟 {latency:.1f} ms"
    rf = font(FONT_REG, 11)
    d.text((W - 18 - d.textlength(rt, font=rf), 15), rt, font=rf, fill=MUTED)
    d.line([16, 40, W - 16, 40], fill=LINE, width=1)

    lms = info.get("landmarks") if info else None
    m = ctrl.metrics or {}

    def label_val(yy, label, segs):
        d.text((18, yy), label, font=f11, fill=MUTED)
        draw_segments(d, 62, yy, segs, f12b, TEXT)

    y = 48
    if info and lms:
        hand_txt = f"{info.get('handedness') or '未知手'} {float(info.get('hand_score', 0)) * 100:.0f}% · 21 关键点"
        label_val(y, "手部", [(hand_txt, TEXT)])
    elif lms:
        label_val(y, "手部", [("已检测到 · 21 关键点", TEXT)])
    else:
        label_val(y, "手部", [("未检测到", (255, 150, 150))])
    y += 21

    pose_color = MINT if ctrl.stable_pose == "pinch" else (AMBER if ctrl.stable_pose == "two_finger" else MUTED)
    label_val(y, "手型", [
        (f"原始 {POSE_CN.get(ctrl.raw_pose, ctrl.raw_pose)} → 稳定 {POSE_CN.get(ctrl.stable_pose, ctrl.stable_pose)}", pose_color),
        (f" · 去抖 {min(int(ctrl._raw_count), 2)}/2", DIM),
    ])
    y += 21

    if info:
        g = info.get("gesture", "None")
        sc = float(info.get("score", 0.0))
        segs = [(f"{g} {sc * 100:.0f}%", TEXT)]
        top3 = info.get("top3") or []
        if len(top3) > 1 and top3[1]["score"] >= 0.03:
            segs.append((f" · 次选 {top3[1]['name']} {top3[1]['score'] * 100:.0f}%", DIM))
        desc = STATIC_MAP_DESC.get(sga.stable)
        segs.append((f" · 稳定 {sga.stable} {desc}" if desc else f" · 稳定 {sga.stable}", CYAN if desc else DIM))
        label_val(y, "内置", segs)
    else:
        label_val(y, "内置", [("—", DIM)])
    y += 24
    d.line([16, y, W - 16, y], fill=LINE, width=1)
    y += 7

    # ---------------- 阈值指标 ----------------
    d.text((18, y), "阈值指标", font=font(FONT_BOLD, 12), fill=MUTED)
    hl = "条形 = 当前值 · 白线 = 阈值"
    d.text((W - 18 - d.textlength(hl, font=f10), y + 1), hl, font=f10, fill=DIM)
    y += 19

    pinch_hold = (ctrl.stable_pose == "pinch")
    r8p_th = ctrl.PINCH_REACH_OFF if pinch_hold else ctrl.PINCH_REACH_ON
    d.text((18, y), "捏合" + ("（保持阈值 d48_iso）" if pinch_hold else "（进入阈值 d48）"), font=f10, fill=DIM)
    y += 17
    if pinch_hold:
        _metric_row(d, y, "d48_iso", m.get("d48_iso"), 1.0, ctrl.PINCH_RATIO_OFF, "lt")
    else:
        _metric_row(d, y, "d48", m.get("d48"), 1.0, ctrl.PINCH_RATIO_ON, "lt")
    y += 22
    _metric_row(d, y, "r8", m.get("r8"), 2.4, r8p_th, "gt")
    y += 24

    two_hold = (ctrl.stable_pose == "two_finger")
    two_reach_th = ctrl.TWO_REACH_KEEP if two_hold else ctrl.TWO_REACH
    two_sep_th = ctrl.TWO_SEP_KEEP if two_hold else ctrl.TWO_SEP
    ring_ratio = None
    if m.get("r12") is not None:
        ring_ratio = min(m.get("r16", 0.0), m.get("r20", 0.0)) / max(m.get("r12", 1e-6), 1e-6)
    d.text((18, y), "双指并拢" + ("（保持阈值）" if two_hold else "（进入阈值）"), font=f10, fill=DIM)
    y += 17
    _metric_row(d, y, "r8", m.get("r8"), 2.4, two_reach_th, "gt")
    y += 22
    _metric_row(d, y, "r12", m.get("r12"), 2.4, two_reach_th, "gt")
    y += 22
    _metric_row(d, y, "sep比", m.get("sep_ratio"), 2.4, two_sep_th, "lt")
    y += 22
    _metric_row(d, y, "无名比", ring_ratio, 1.5, ctrl.TWO_RING_RATIO, "lt")
    y += 24
    d.line([16, y, W - 16, y], fill=LINE, width=1)
    y += 7

    # ---------------- 方向判定 ----------------
    d.text((18, y), "双指方向判定", font=font(FONT_BOLD, 12), fill=MUTED)
    y += 19
    dx = dy = None
    if ctrl._swipe_origin is not None and ctrl.swipe_pos is not None:
        dx = ctrl.swipe_pos[0] - ctrl._swipe_origin[0]
        dy = ctrl.swipe_pos[1] - ctrl._swipe_origin[1]
    if dx is not None:
        draw_segments(d, 18, y, [(f"dx {dx:+.3f}", TEXT), ("   ", TEXT), (f"dy {dy:+.3f}", TEXT)], f12b, TEXT)
        rule = f"|dy|≥{ctrl.swipe_min_dist:.2f} · |dx|≥{ctrl.swipe_min_dist_h:.2f}"
        d.text((W - 18 - d.textlength(rule, font=f11), y + 1), rule, font=f11, fill=DIM)
    else:
        d.text((18, y), "dx —   dy —   （等待双指稳定后记录起点）", font=f12, fill=MUTED)
    y += 21
    dk = ctrl._swipe_direction
    if dk:
        d.text((18, y), f"判定  {DIR_ARROW[dk]} {DIR_NAME[dk]} · 已锁定", font=f12b, fill=DIR_COLOR[dk])
    elif dx is not None:
        col = AMBER if ctrl.stable_pose == "two_finger" else MUTED
        d.text((18, y), "判定  无方向（位移或角度不满足）", font=f12, fill=col)
    else:
        d.text((18, y), "判定  —", font=f12, fill=DIM)
    y += 21
    if ctrl.stable_pose == "two_finger":
        since = max(0.0, ctrl.clock - ctrl._swipe_last_fire)
        d.text((18, y),
               f"距上次滚动 {since:.2f}s / 间隔 {ctrl.swipe_repeat_s:.2f}s · 每次 {ctrl.swipe_steps} 格",
               font=f11, fill=MUTED)
    else:
        rule2 = (f"竖直: |dy|≥{ctrl.swipe_min_dist:.2f} 且 ≥{ctrl.SWIPE_DOMINANCE_V:.2f}|dx| · "
                 f"横向: |dx|≥{ctrl.swipe_min_dist_h:.2f} 且 ≥{ctrl.SWIPE_DOMINANCE_H:.1f}|dy|")
        d.text((18, y), rule2, font=f10, fill=DIM)
    y += 21
    d.line([16, y, W - 16, y], fill=LINE, width=1)
    y += 7

    # ---------------- 未命中原因 ----------------
    d.text((18, y), "未命中原因", font=font(FONT_BOLD, 12), fill=MUTED)
    y += 20
    good_c, bad_c = (60, 205, 175), (255, 165, 80)
    if not lms:
        d.text((18, y), "未检测到手 — 请把手放进镜头画面", font=f12, fill=MUTED)
    elif ctrl.raw_pose != "None":
        d.text((18, y), f"当前判定成立：{POSE_CN.get(ctrl.raw_pose, ctrl.raw_pose)} √（手型已通过阈值）",
               font=f12, fill=MINT)
    elif sga.stable in sga.LABEL:
        src_label = sga.LABEL[sga.stable][0]
        d.text((18, y), f"当前判定成立：{src_label} √ {STATIC_MAP_DESC.get(sga.stable, '')}",
               font=f12, fill=MINT)
    else:
        if sga.stable not in ("None", None):
            d.text((18, y), f"内置 {sga.stable} 未映射 → 不会触发动作（仅识别）", font=f11, fill=AMBER)
            y += 19
        p1 = _tok(m.get("d48"), ctrl.PINCH_RATIO_ON, "lt")
        p1b = _tok(m.get("d48_iso"), ctrl.PINCH_RATIO_ON_ISO, "lt")
        p2 = _tok(m.get("r8"), ctrl.PINCH_REACH_ON, "gt")
        two_strong_now = False
        if m.get("r8") is not None and m.get("r12") is not None and ring_ratio is not None:
            rr = m["r8"] / max(m["r12"], 1e-6)
            two_strong_now = (m["r8"] > ctrl.TWO_STRONG_REACH and m["r12"] > ctrl.TWO_STRONG_REACH
                              and (m.get("sep_ratio") or 9.0) < ctrl.TWO_STRONG_SEP
                              and 0.60 <= rr <= 1.60 and ring_ratio < ctrl.TWO_RING_RATIO)
        p3_ok = not two_strong_now
        segs = [("捏合  ", MUTED),
                (f"d48 {p1[1]}", good_c if p1[0] else bad_c), ("  ", MUTED),
                (f"iso {p1b[1]}", good_c if p1b[0] else bad_c), ("  ", MUTED),
                (f"r8 {p2[1]}", good_c if p2[0] else bad_c), ("  ", MUTED),
                ("非强双指√" if p3_ok else "被强双指拦截", good_c if p3_ok else bad_c), ("  ", MUTED),
                (f"({int(p1[0]) + int(p1b[0]) + int(p2[0]) + int(p3_ok)}/4 满足)", DIM)]
        draw_segments(d, 18, y, segs, f11, MUTED)
        y += 19

        checks = [
            ("r8", m.get("r8"), ctrl.TWO_REACH, "gt"),
            ("r12", m.get("r12"), ctrl.TWO_REACH, "gt"),
            ("sep比", m.get("sep_ratio"), ctrl.TWO_SEP, "lt"),
            ("无名比", ring_ratio, ctrl.TWO_RING_RATIO, "lt"),
        ]
        res = [(name, _tok(val, th, md)[0], _tok(val, th, md)[1]) for name, val, th, md in checks]
        fails = [(n, t) for n, ok, t in res if not ok]
        pass_n = sum(1 for _, ok, _ in res if ok)
        show = fails if fails else [(n, t) for n, _, t in res]
        segs = [("双指  ", MUTED)]
        for name, txt in show[:2]:
            segs.append((f"{name} {txt}", bad_c))
            segs.append(("  ", MUTED))
        if len(show) > 2:
            segs.append((f"等{len(show)}项 ", DIM))
        segs.append((f"({pass_n}/4 满足)", DIM))
        draw_segments(d, 18, y, segs, f11, MUTED)
        y += 19
        d.text((18, y), "先看橙色项：手指再伸直/并拢些；无名比偏大就把无名指、小指收一点",
               font=f10, fill=DIM)

    return img


# ---------------------------------------------------------------------------
# 面板渲染：动作比对日志
# ---------------------------------------------------------------------------

def render_log(state: FieldState) -> Image.Image:
    W, H = LOG[2], LOG[3]
    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([0, 0, W - 1, H - 1], radius=16, fill=PANEL, outline=LINE, width=2)
    d.text((18, 10), "动作比对日志", font=font(FONT_BOLD, 17), fill=TEXT)
    rt = f"识别 → 实际 · 共 {len(state.events)} 条"
    rf = font(FONT_REG, 11)
    d.text((W - 18 - d.textlength(rt, font=rf), 16), rt, font=rf, fill=MUTED)
    d.line([16, 40, W - 16, 40], fill=LINE, width=1)

    events = state.events[-7:][::-1]
    if not events:
        msg = "还没有动作 · 做出手势试试"
        d.text((W / 2 - d.textlength(msg, font=font(FONT_REG, 13)) / 2.0, 130), msg,
               font=font(FONT_REG, 13), fill=DIM)
        return img

    y = 46
    for i, e in enumerate(events):
        if i == 0:
            d.rounded_rectangle([8, y - 2, W - 8, y + 27], radius=8,
                                fill=(17, 28, 43), outline=(40, 66, 90), width=1)
        d.text((16, y + 6), f"{e['t']:6.2f}s", font=font(FONT_REG, 10.5), fill=DIM)
        col = e["color"]
        d.ellipse([66, y + 8, 74, y + 16], fill=col)
        src = truncate_text(d, e["src"], font(FONT_BOLD, 12), 118)
        d.text((82, y + 4), src, font=font(FONT_BOLD, 12), fill=col)
        d.text((206, y + 4), "→", font=font(FONT_BOLD, 12), fill=DIM)
        dst_col = TEXT if not e["bad"] else (255, 180, 110)
        dst = truncate_text(d, e["dst"], font(FONT_REG, 11.5), 248)
        d.text((224, y + 4), dst, font=font(FONT_REG, 11.5), fill=dst_col)
        d.text((W - 30, y + 3), "√" if not e["bad"] else "!", font=font(FONT_BOLD, 13),
               fill=MINT if not e["bad"] else AMBER)
        y += 33
    return img


# ---------------------------------------------------------------------------
# 摄像头预览
# ---------------------------------------------------------------------------

def build_preview(frame_bgr: np.ndarray, info, ctrl, sga) -> np.ndarray:
    pw, ph = PREVIEW[2], PREVIEW[3]
    img = np.empty((ph, pw, 3), np.uint8)
    img[:] = (13, 20, 30)
    h, w = frame_bgr.shape[:2]
    s = min(pw / float(w), ph / float(h))
    nw, nh = max(1, int(round(w * s))), max(1, int(round(h * s)))
    r = cv2.resize(frame_bgr, (nw, nh), interpolation=cv2.INTER_AREA)
    ox, oy = (pw - nw) // 2, (ph - nh) // 2
    img[oy:oy + nh, ox:ox + nw] = r

    if info and info.get("landmarks"):
        pts = [(ox + int(round(x * nw)), oy + int(round(y * nh))) for x, y, _ in info["landmarks"]]
        if ctrl.stable_pose == "pinch":
            col = MINT
        elif ctrl.stable_pose == "two_finger":
            col = AMBER
        elif sga.stable in StaticGestureActions.LABEL:
            col = (0, 229, 255)
        else:
            col = (200, 214, 228)
        c = (col[2], col[1], col[0])
        for a, b in rs.HAND_CONNECTIONS:
            cv2.line(img, pts[a], pts[b], (12, 18, 26), 4, cv2.LINE_AA)
        for a, b in rs.HAND_CONNECTIONS:
            cv2.line(img, pts[a], pts[b], c, 2, cv2.LINE_AA)
        for j, p in enumerate(pts):
            if j in (0, 4, 8, 12, 16, 20):
                cv2.circle(img, p, 4, (255, 255, 255), -1, cv2.LINE_AA)
                cv2.circle(img, p, 5, c, 1, cv2.LINE_AA)
    return img


# ---------------------------------------------------------------------------
# 总渲染器
# ---------------------------------------------------------------------------

class FieldRenderer:
    def __init__(self, state: FieldState):
        self.bg = build_static_bg()
        self.world = build_world_image(state.targets)
        self._diag_bgr = None
        self._diag_frame = -99
        self._log_bgr = None
        self._log_ver = -1

    def _draw_view_overlays(self, canvas, state: FieldState, ctrl, clock: float):
        vx, vy, vw, vh = VP

        # ---- 滚动条 ----
        # RGB(30,46,64) / CYAN(0,229,255) → BGR
        track_col, thumb_col = (64, 46, 30), (255, 229, 0)
        tx = vx + vw - 6
        cv2.line(canvas, (tx, vy + 10), (tx, vy + vh - 10), track_col, 3)
        track = vh - 20
        ratio = min(1.0, (vh / state.zoom) / float(WORLD_H))
        th = max(26, int(track * ratio))
        rng = WORLD_H - vh / state.zoom
        frac = (state.cy - (vh / 2.0) / state.zoom) / rng if rng > 1e-6 else 0.5
        frac = min(max(frac, 0.0), 1.0) if rng > 1e-6 else 0.5
        ty0 = int(vy + 10 + frac * (track - th))
        cv2.rectangle(canvas, (tx - 2, ty0), (tx + 2, ty0 + th), thumb_col, -1)

        tyb = vy + vh - 6
        cv2.line(canvas, (vx + 10, tyb), (vx + vw - 10, tyb), track_col, 3)
        trackw = vw - 20
        ratio = min(1.0, (vw / state.zoom) / float(WORLD_W))
        tw = max(26, int(trackw * ratio))
        rng = WORLD_W - vw / state.zoom
        frac = (state.cx - (vw / 2.0) / state.zoom) / rng if rng > 1e-6 else 0.5
        frac = min(max(frac, 0.0), 1.0) if rng > 1e-6 else 0.5
        tx0 = int(vx + 10 + frac * (trackw - tw))
        cv2.rectangle(canvas, (tx0, tyb - 2), (tx0 + tw, tyb + 2), thumb_col, -1)

        # ---- 滚动方向闪动箭头 ----
        if state.flash_dir and (clock - state.flash_t) < 0.55:
            age = clock - state.flash_t
            a = max(0.0, 1.0 - age / 0.55)
            col = DIR_COLOR[state.flash_dir]
            c = tuple(int(24 + (col[i] - 24) * a) for i in range(3))[::-1]
            cxv, cyv = vx + vw // 2, vy + vh // 2
            if state.flash_dir == "up":
                cv2.arrowedLine(canvas, (cxv, vy + 82), (cxv, vy + 24), c, 6, cv2.LINE_AA, tipLength=0.4)
            elif state.flash_dir == "down":
                cv2.arrowedLine(canvas, (cxv, vy + vh - 82), (cxv, vy + vh - 24), c, 6, cv2.LINE_AA, tipLength=0.4)
            elif state.flash_dir == "left":
                cv2.arrowedLine(canvas, (vx + 92, cyv), (vx + 26, cyv), c, 6, cv2.LINE_AA, tipLength=0.4)
            else:
                cv2.arrowedLine(canvas, (vx + vw - 92, cyv), (vx + vw - 26, cyv), c, 6, cv2.LINE_AA, tipLength=0.4)

        # ---- 点击扩散环 ----
        cf = state.click_flash
        if cf and (clock - cf["t"]) < 0.45:
            age = clock - cf["t"]
            a = max(0.0, 1.0 - age / 0.45)
            col = MINT if cf["button"] == "left" else VIOLET
            c = tuple(int(24 + (col[i] - 24) * a) for i in range(3))[::-1]
            cv2.circle(canvas, (vx + cf["x"], vy + cf["y"]), 14 + int(46 * age), c, 2, cv2.LINE_AA)

        # ---- 指针轨迹 ----
        n = len(state.trail)
        for i, (tx_, ty_) in enumerate(state.trail):
            a = (i + 1) / float(max(1, n))
            r = 1 + int(3 * a)
            c = (int(30 + (255 - 30) * a * 0.35), int(30 + (235 - 30) * a * 0.8), int(30 + (170 - 30) * a))
            cv2.circle(canvas, (vx + tx_, vy + ty_), r, c, -1, cv2.LINE_AA)

        # ---- 指针准星 ----
        ppx, ppy = state.pointer
        sx_, sy_ = vx + ppx, vy + ppy
        pinch_on = ctrl.stable_pose == "pinch"
        col = MINT if pinch_on else CYAN
        c = (col[2], col[1], col[0])
        r = 16 if pinch_on else 14
        cv2.circle(canvas, (sx_, sy_), r, (12, 16, 22), 5, cv2.LINE_AA)
        cv2.circle(canvas, (sx_, sy_), r, c, 2, cv2.LINE_AA)
        cv2.line(canvas, (sx_ - r - 8, sy_), (sx_ - r + 4, sy_), c, 2, cv2.LINE_AA)
        cv2.line(canvas, (sx_ + r - 4, sy_), (sx_ + r + 8, sy_), c, 2, cv2.LINE_AA)
        cv2.line(canvas, (sx_, sy_ - r - 8), (sx_, sy_ - r + 4), c, 2, cv2.LINE_AA)
        cv2.line(canvas, (sx_, sy_ + r - 4), (sx_, sy_ + r + 8), c, 2, cv2.LINE_AA)
        cv2.circle(canvas, (sx_, sy_), 3, (255, 255, 255), -1, cv2.LINE_AA)

    def _draw_patches(self, canvas, state: FieldState, ctrl, sga, info, clock: float):
        vx, vy, vw, vh = VP
        fx, fy, fw, fh = FIELD_PANEL

        # ---- 测试场标题栏右侧实时数据 ----
        stats = (f"视野 ({state.cx:.0f}, {state.cy:.0f}) · 缩放 {state.zoom * 100:.0f}% · "
                 f"指针 ({state.pointer[0]}, {state.pointer[1]})")
        p = text_patch(stats, 12.5, MUTED, pad=6)
        blit_rgba(canvas, p, int(fx + fw - 14 - (p.shape[1] - 6)), int(fy + 12))

        # ---- 指针坐标小标签 ----
        ppx, ppy = state.pointer
        lab = f"({ppx}, {ppy})"
        p = text_patch(lab, 10.5, (228, 240, 250), pad=4, bg=(10, 16, 24, 215), radius=5)
        lx = vx + ppx + 18
        ly = vy + ppy - 30
        if lx + p.shape[1] > vx + vw - 8:
            lx = vx + ppx - 18 - p.shape[1]
        if ly < vy + 6:
            ly = vy + ppy + 12
        blit_rgba(canvas, p, int(lx), int(ly))

        # ---- 卡片命中徽标（世界坐标 → 视口坐标） ----
        for t in state.targets:
            if t["left"] + t["right"] == 0:
                continue
            sx0 = (t["x"] - state.ox) * state.zoom
            sy0 = (t["y"] - state.oy) * state.zoom
            sx1 = (t["x"] + t["w"] - state.ox) * state.zoom
            sy1 = (t["y"] + t["h"] - state.oy) * state.zoom
            if sx1 < 8 or sy1 < 8 or sx0 > vw - 8 or sy0 > vh - 8:
                continue
            txt = f"左{t['left']}  右{t['right']}"
            p = text_patch(txt, 10, (240, 246, 252), bold=True, bg=(20, 30, 44, 235), pad=4, radius=5)
            tx = int(vx + min(max(sx1 - p.shape[1] - 6, 4), vw - p.shape[1] - 6))
            ty = int(vy + min(max(sy0 + 6, 4), vh - p.shape[0] - 4))
            blit_rgba(canvas, p, tx, ty)

        # ---- 动作 Toast ----
        ts_ = state.toast
        if ts_ and (clock - ts_["t"]) <= 1.0:
            col = ts_["color"]
            p = text_patch(ts_["msg"], 19, (255, 255, 255), bold=True,
                           bg=(10, 16, 25, 238), pad=12, radius=12, border=col)
            blit_rgba(canvas, p, int(vx + vw / 2 - p.shape[1] / 2), int(vy + 14))

        # ---- 预览角标 ----
        p = text_patch("摄像头预览 · CAMERA", 10.5, (220, 234, 246), pad=5, bg=(10, 16, 24, 200), radius=6)
        blit_rgba(canvas, p, PREVIEW[0] + 10, PREVIEW[1] + 10)

        if ctrl.stable_pose == "pinch":
            pose_txt = "手型 捏合"
        elif ctrl.stable_pose == "two_finger":
            pose_txt = "手型 双指并拢"
        else:
            pose_txt = "手型 无"
        if info:
            bi = f"内置 {info.get('gesture', 'None')} {float(info.get('score', 0)) * 100:.0f}%"
        else:
            bi = "内置 —"
        p = text_patch(f"{pose_txt} · {bi}", 11, (226, 238, 250), pad=5, bg=(10, 16, 24, 205), radius=6)
        blit_rgba(canvas, p, PREVIEW[0] + 10, PREVIEW[1] + PREVIEW[3] - p.shape[0] - 10)

    def render(self, state: FieldState, ctrl, sga, info, preview: np.ndarray,
               frame_idx: int, fps: float, latency: float, clock: float) -> np.ndarray:
        canvas = self.bg.copy()
        vx, vy, vw, vh = VP

        z = state.zoom
        M = np.float32([[z, 0, vw / 2.0 - state.cx * z],
                        [0, z, vh / 2.0 - state.cy * z]])
        view = cv2.warpAffine(self.world, M, (vw, vh), flags=cv2.INTER_LINEAR,
                              borderMode=cv2.BORDER_CONSTANT, borderValue=(12, 19, 29))
        canvas[vy:vy + vh, vx:vx + vw] = view

        self._draw_view_overlays(canvas, state, ctrl, clock)

        px, py, pw, ph = PREVIEW
        canvas[py:py + ph, px:px + pw] = preview

        cx0, cy0, cw, ch = CARD
        card = render_card(ctrl, sga, info, state, clock)
        canvas[cy0:cy0 + ch, cx0:cx0 + cw] = to_bgr(card)

        dx0, dy0, dw, dh = DIAG
        if self._diag_bgr is None or (frame_idx - self._diag_frame) >= 2:
            self._diag_bgr = to_bgr(render_diag(ctrl, sga, info, frame_idx, fps, latency))
            self._diag_frame = frame_idx
        canvas[dy0:dy0 + dh, dx0:dx0 + dw] = self._diag_bgr

        lx0, ly0, lw, lh = LOG
        if self._log_bgr is None or self._log_ver != state.events_version:
            self._log_bgr = to_bgr(render_log(state))
            self._log_ver = state.events_version
        canvas[ly0:ly0 + lh, lx0:lx0 + lw] = self._log_bgr

        self._draw_patches(canvas, state, ctrl, sga, info, clock)
        return canvas


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------

FRAME_HEADER = ["t", "fps", "latency_ms", "has_hand", "builtin", "bscore", "geo_raw", "geo_stable",
                "r8", "r12", "r16", "r20", "d48", "sep_ratio", "dx", "dy", "dir",
                "zoom", "cx", "cy", "px", "py", "actions"]


def make_frame_row(clock, fps, latency, info, ctrl, state: FieldState):
    m = ctrl.metrics or {}
    lms = info.get("landmarks") if info else None

    def r(v):
        return "" if v is None else round(float(v), 4)

    dx = dy = ""
    if ctrl._swipe_origin is not None and ctrl.swipe_pos is not None:
        dx = round(ctrl.swipe_pos[0] - ctrl._swipe_origin[0], 4)
        dy = round(ctrl.swipe_pos[1] - ctrl._swipe_origin[1], 4)
    return [
        round(clock, 3), round(fps, 1), round(latency, 1), 1 if lms else 0,
        info.get("gesture", "") if info else "", round(float(info.get("score", 0.0)), 3) if info else 0,
        ctrl.raw_pose, ctrl.stable_pose,
        r(m.get("r8")), r(m.get("r12")), r(m.get("r16")), r(m.get("r20")), r(m.get("d48")), r(m.get("sep_ratio")),
        dx, dy, ctrl._swipe_direction or "",
        round(state.zoom, 3), round(state.cx, 1), round(state.cy, 1),
        state.pointer[0], state.pointer[1], ";".join(state.frame_actions),
    ]


def run(args):
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass

    src = args.source
    is_camera = src.isdigit()
    if is_camera:
        cap = cv2.VideoCapture(int(src), cv2.CAP_DSHOW)
        if not cap.isOpened():
            cap = cv2.VideoCapture(int(src))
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
    total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)

    vx, vy, vw, vh = VP
    state = FieldState(vw, vh)
    backend = FieldBackend(state)
    ctrl = TestFieldController(
        backend, state, gain=args.gain, deadzone=args.deadzone, smooth=args.smooth,
        jitter=args.jitter,
        accel=args.accel,
        swipe_min_dist=args.swipe_min, swipe_steps=args.swipe_steps,
        swipe_repeat_s=args.swipe_repeat,
    )
    sga = StaticGestureActions(state, zoom_factor=args.zoom_step, zoom_interval=args.zoom_interval)
    renderer = FieldRenderer(state)

    model_path = args.model if os.path.isabs(args.model) else os.path.join(ROOT, args.model)
    rstate = rs.StreamState()
    options = vision.GestureRecognizerOptions(
        base_options=mp_tasks.BaseOptions(model_asset_path=model_path),
        running_mode=vision.RunningMode.LIVE_STREAM,
        num_hands=1,
        min_hand_detection_confidence=0.5,
        min_hand_presence_confidence=0.5,
        result_callback=rs.make_callback(rstate),
    )

    show = not args.no_show
    frame_idx = 0
    last_ts = -1
    last_latency = 0.0
    fps_ema = src_fps
    last_wall = time.perf_counter()
    start = time.perf_counter()
    latest_info = None
    frame_rows = []
    shot_idx = 0

    dump_dir = args.dump_dir
    dump_idx = {}
    if dump_dir and total_frames > 0:
        os.makedirs(dump_dir, exist_ok=True)
        for i, frac in enumerate(args.dump_ats):
            dump_idx.setdefault(max(0, min(total_frames - 1, int(total_frames * frac))), []).append(i)

    print(f"TEST FIELD | source={src} | view={vw}x{vh} | fps={src_fps:.1f} | "
          f"show={show} | record={not args.no_record}")
    recognizer = vision.GestureRecognizer.create_from_options(options)

    try:
        while True:
            ok, frame = cap.read()
            if not ok:
                break
            # 镜像：手向右移动 → 指针向右 / 向右滚
            frame = cv2.flip(frame, 1)
            h0, w0 = frame.shape[:2]
            if w0 > args.max_width:
                nh = int(round(h0 * args.max_width / w0))
                rec_frame = cv2.resize(frame, (args.max_width, nh), interpolation=cv2.INTER_AREA)
            else:
                rec_frame = frame

            now = time.perf_counter()
            dt_wall = now - last_wall
            last_wall = now
            if dt_wall > 1e-4:
                fps_ema = 0.9 * fps_ema + 0.1 * (1.0 / dt_wall)

            if is_camera:
                ts = int((now - start) * 1000.0)
            else:
                ts = int(round(frame_idx * 1000.0 / src_fps))
            if ts <= last_ts:
                ts = last_ts + 1
            last_ts = ts

            rgb = np.ascontiguousarray(cv2.cvtColor(rec_frame, cv2.COLOR_BGR2RGB))
            mp_img = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb)
            with rstate.cond:
                rstate.sent_at[ts] = time.perf_counter()
            recognizer.recognize_async(mp_img, ts)

            timeout = 0.12 if not is_camera else 0.045
            deadline = time.perf_counter() + timeout
            with rstate.cond:
                while ts not in rstate.results_by_ts:
                    rem = deadline - time.perf_counter()
                    if rem <= 0:
                        break
                    rstate.cond.wait(rem)
                if ts in rstate.results_by_ts:
                    latest_info = rstate.results_by_ts.pop(ts)
                elif rstate.latest is not None:
                    latest_info = rstate.latest
                if rstate.latencies:
                    last_latency = rstate.latencies[-1]

            clock = ts / 1000.0
            state.clock = clock
            state.frame_actions = []

            ctrl.update(latest_info, ts)
            sga.update(latest_info, ts, ctrl.stable_pose, ctrl.raw_pose)

            if not args.no_record:
                frame_rows.append(make_frame_row(clock, fps_ema, last_latency, latest_info, ctrl, state))

            preview = build_preview(rec_frame, latest_info, ctrl, sga)
            out = renderer.render(state, ctrl, sga, latest_info, preview,
                                  frame_idx, fps_ema, last_latency, clock)

            if dump_idx and frame_idx in dump_idx:
                for k in dump_idx[frame_idx]:
                    dp = os.path.join(dump_dir, f"shot_{k:02d}_f{frame_idx:04d}.jpg")
                    cv2.imwrite(dp, out)
                    print(f"DUMP -> {dp}")

            if show:
                cv2.imshow(WINDOW_TITLE, out)
                key = cv2.waitKey(1) & 0xFF
                if key in (ord("q"), 27):
                    break
                elif key == ord("r"):
                    state.reset_view()
                    cx_, cy_ = vw // 2, vh // 2
                    state.pointer = (cx_, cy_)
                    backend.x, backend.y = cx_, cy_
                    ctrl.x, ctrl.y = float(cx_), float(cy_)
                    state.toast = {"msg": "视图已重置", "color": CYAN, "t": clock}
                elif key == ord("c"):
                    state.events.clear()
                    state.events_version += 1
                    state.last_action = None
                    state.scroll_counts.clear()
                    state.zoom_counts.clear()
                    state.click_counts.clear()
                    state.move_px = 0.0
                    ctrl.swipe_counts.clear()
                    ctrl.action_log.clear()
                    backend.counts.clear()
                    backend.move_count = 0
                    state.toast = {"msg": "日志与计数已清空", "color": CYAN, "t": clock}
                elif key == ord("s"):
                    shot_idx += 1
                    sp = os.path.join(OUTPUTS, f"test_field_shot_{shot_idx:02d}.jpg")
                    cv2.imwrite(sp, out)
                    print("SNAPSHOT ->", sp)
                    state.toast = {"msg": f"截图已保存 · {os.path.basename(sp)}", "color": CYAN, "t": clock}
                try:
                    if cv2.getWindowProperty(WINDOW_TITLE, cv2.WND_PROP_VISIBLE) < 1:
                        break
                except cv2.error:
                    break

            frame_idx += 1
            if is_camera and args.duration and (time.perf_counter() - start) >= args.duration:
                break
            if not is_camera and not args.fast:
                target = start + frame_idx / src_fps
                delay = target - time.perf_counter()
                if delay > 0:
                    time.sleep(delay)
    finally:
        backend.cleanup()
        cap.release()
        if show:
            cv2.destroyAllWindows()

    elapsed = time.perf_counter() - start
    lat = list(rstate.latencies)
    lat_sorted = sorted(lat)
    p95 = lat_sorted[min(len(lat_sorted) - 1, int(round(0.95 * (len(lat_sorted) - 1))))] if lat else 0.0

    session_path = os.path.join(OUTPUTS, "test_field_session.json")
    frames_path = os.path.join(OUTPUTS, "test_field_frames.csv")
    summary = {
        "mode": "TEST_FIELD",
        "source": src,
        "camera": is_camera,
        "mediapipe": mp.__version__,
        "frames": frame_idx,
        "duration_s": round(elapsed, 2),
        "fps": round(frame_idx / elapsed, 2) if elapsed > 0 else 0.0,
        "latency_ms": {
            "mean": round(statistics.mean(lat), 2) if lat else None,
            "p95": round(p95, 2) if lat else None,
            "max": round(max(lat), 2) if lat else None,
        },
        "counts": {
            "scroll_ticks": dict(state.scroll_counts),
            "zoom_steps": dict(state.zoom_counts),
            "clicks": dict(state.click_counts),
            "swipe_triggers": dict(ctrl.swipe_counts),
            "moves": int(backend.move_count),
            "move_px": round(state.move_px, 1),
        },
        "view": {
            "zoom": round(state.zoom, 3),
            "center": [round(state.cx, 1), round(state.cy, 1)],
            "pointer": list(state.pointer),
        },
        "events": state.events[-200:],
        "outputs": {"session": session_path, "frames_csv": None if args.no_record else frames_path},
    }
    if not args.no_record:
        with open(session_path, "w", encoding="utf-8") as f:
            json.dump(summary, f, ensure_ascii=False, indent=2)
        with open(frames_path, "w", newline="", encoding="utf-8") as f:
            wr = csv.writer(f)
            wr.writerow(FRAME_HEADER)
            wr.writerows(frame_rows)
        print("SESSION ->", session_path)
        print("FRAMES  ->", frames_path)
    print(json.dumps({"frames": summary["frames"], "fps": summary["fps"],
                      "latency_ms": summary["latency_ms"], "counts": summary["counts"],
                      "view": summary["view"]}, ensure_ascii=False, indent=2))
    import sys
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(0)


def main():
    p = argparse.ArgumentParser(description="MediaPipe 手势测试场（测试场画布 + 识别→实际比对 + 诊断）")
    p.add_argument("--source", default="0", help="摄像头编号（如 0）或视频文件路径")
    p.add_argument("--model", default=os.path.join("assets", "gesture_recognizer.task"))
    p.add_argument("--max-width", type=int, default=960, help="识别输入帧最大宽度（默认 960）")
    p.add_argument("--duration", type=float, default=0.0, help="摄像头模式下运行秒数，0 表示不限")
    p.add_argument("--gain", type=float, default=1.25, help="捏合移动指针的相对增益（默认 1.25）")
    p.add_argument("--deadzone", type=float, default=0.0003, help="捏合移动防抖死区（默认 0.0003）")
    p.add_argument("--smooth", type=float, default=0.55, help="捏合移动平滑系数（0~1，默认 0.55）")
    p.add_argument("--jitter", type=float, default=0.0, help="手抖抑制强度（0~1，0=关闭，默认 0 便于对照）")
    p.add_argument("--accel", type=float, default=0.0, help="指针速度自适应加速强度（0~1，0=关闭，默认 0 便于对照）")
    p.add_argument("--swipe-min", type=float, default=0.10, help="滑动识别最小位移（默认 0.10）")
    p.add_argument("--swipe-steps", type=int, default=3, help="每次触发滚动的格数（默认 3）")
    p.add_argument("--swipe-repeat", type=float, default=0.18, help="保持方向时连续滚动的间隔秒数（默认 0.18）")
    p.add_argument("--zoom-step", type=float, default=1.06, help="每次放大/缩小的比例（默认 1.06）")
    p.add_argument("--zoom-interval", type=float, default=0.16, help="按住点赞/倒赞连续缩放间隔秒数（默认 0.16）")
    p.add_argument("--no-record", action="store_true", help="不写 session json / frames csv")
    p.add_argument("--no-show", action="store_true", help="不弹出窗口")
    p.add_argument("--fast", action="store_true", help="视频文件模式不按真实时间节流")
    p.add_argument("--dump-dir", default=None, help="把若干代表性帧另存为 jpg 到该目录（调试用）")
    p.add_argument("--dump-ats", default="0.1,0.4,0.55,0.65,0.85", help="dump 时间点（占视频总长的比例）")
    args = p.parse_args()
    if args.dump_ats and isinstance(args.dump_ats, str):
        args.dump_ats = [float(x) for x in args.dump_ats.split(",") if x.strip()]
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