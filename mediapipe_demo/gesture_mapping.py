# -*- coding: utf-8 -*-
"""可自定义的单次手势映射：4 个单次触发手势 ↔ 4 个单次动作（一一对应，可互换）。

只在「QuickFinger Mapping」窗口里改这 4 个手势；其余手势全部固定，不参与映射：
  - 连续控制：捏合移动、双指滚动、五指捏合拖动
  - 调节模式：倒赞 → 音量模式、竖中指 → 亮度模式、六手势 → 缩放模式
  - 语音输入：四指按住 → Win+H
  - 方向键：食指指向 → ↑↓←→
  - 长按快捷键：张开手掌 → Win+Tab、握拳 → Win+D
"""

from __future__ import annotations

import numpy as np
from PIL import Image, ImageDraw

from i18n import normalize_lang

# 可改的 4 个单次手势（按「修改映射」窗口里的行顺序 = 动作顺序）
MAPPABLE_GESTURES = ("Victory", "ILoveYou", "Thumb_Up", "Rock")
MAPPABLE_ACTIONS = ("left", "right", "double", "enter")

# 默认映射 = QuickFinger 一直以来的映射
DEFAULT_MAPPING = {
    "Victory": "left",     # 剪刀手 → 左键单击
    "ILoveYou": "right",   # 我爱你 → 右键单击
    "Thumb_Up": "double",  # 点赞 → 左键双击
    "Rock": "enter",       # 摇滚 → Enter 回车
}

# 每个手势在 assets/gesture_icons/ 下对应的图片名
GESTURE_ICONS = {
    "Victory": "victory",
    "ILoveYou": "iloveyou",
    "Thumb_Up": "thumb_up",
    "Rock": "rock",
}

GESTURE_NAMES = {
    "zh": {"Victory": "剪刀手", "ILoveYou": "我爱你", "Thumb_Up": "点赞", "Rock": "摇滚"},
    "en": {"Victory": "Victory", "ILoveYou": "I love you", "Thumb_Up": "Thumbs up", "Rock": "Rock"},
}
ACTION_NAMES = {
    "zh": {"left": "左键单击", "right": "右键单击", "double": "左键双击", "enter": "Enter 回车"},
    "en": {"left": "Left click", "right": "Right click", "double": "Left double-click", "enter": "Enter"},
}

# 固定手势（不参与「修改映射」）：在映射窗口下方列出来，方便对照哪个手势对应哪个动作。
# (图标文件名, 中文手势名, 中文动作, 英文手势名, 英文动作, 长按读秒用的手势 key；"" 表示无)
# 动作里的 {s} 会替换成该长按动作当前设置的保持秒数（控制面板可调）。
FIXED_GESTURE_ROWS = (
    ("pinch", "捏合", "移动鼠标", "Pinch", "Move cursor", ""),
    ("two_fingers", "双指并拢", "方向滚动", "Two fingers", "Scroll by direction", ""),
    ("five_pinch", "五指捏合", "拖动 / 框选", "Five-finger pinch", "Drag / select", ""),
    ("open_palm", "张开手掌", "长按 {s}s 任务视图", "Open palm", "Hold {s}s: Task view", "Open_Palm"),
    ("closed_fist", "握拳", "长按 {s}s 显示桌面", "Fist", "Hold {s}s: Show desktop", "Closed_Fist"),
    ("thumb_down", "倒赞长按", "音量模式", "Thumbs down", "Volume mode", ""),
    ("middle_up", "竖中指长按", "亮度模式", "Middle up", "Brightness mode", ""),
    ("six_up", "六手势长按", "缩放模式", "Six hold", "Zoom mode", ""),
    ("pointing_up", "食指指向", "方向键", "Pointing", "Arrow keys", ""),
    ("four_fingers", "四指按住", "语音输入", "Four fingers", "Voice input", ""),
)


# 固定手势区底部的一行模式调节说明：进入音量 / 亮度 / 缩放模式后怎么调大小。
FIXED_GESTURE_HINTS = {
    "zh": "进入音量/亮度/缩放模式后：拇指+食指捏合调低（缩小），拉开调高（放大），松开停止",
    "en": "In mode: pinch = lower / zoom out, spread = raise / zoom in, release = stop",
}


def fixed_gesture_hint(lang: str = "zh") -> str:
    """固定手势对照区底部说明：音量 / 亮度 / 缩放模式内捏合与拉开的调节方式。"""
    return FIXED_GESTURE_HINTS[normalize_lang(lang)]


def fixed_gesture_items(lang: str = "zh", hold_seconds=None):
    """固定手势对照表：返回 [(图标文件名, 手势名, 动作文案)]（按当前语言）。

    hold_seconds(gesture_key) -> float 可选，用来把长按动作的 {s} 换成当前设置的秒数（取不到时按 3 秒）。
    """
    en = normalize_lang(lang) == "en"
    out = []
    for icon, zh_g, zh_a, en_g, en_a, hold_key in FIXED_GESTURE_ROWS:
        name, action = (en_g, en_a) if en else (zh_g, zh_a)
        if "{s}" in action:
            sec = 3.0
            if hold_seconds is not None:
                try:
                    sec = float(hold_seconds(hold_key))
                except Exception:
                    sec = 3.0
            action = action.replace("{s}", f"{sec:g}")
        out.append((icon, name, action))
    return out


def ensure_circle_alpha(img):
    """四角不透明的方形图标（缺透明通道，如早期的 rock.png）裁成圆形，避免亮色方角在深色界面上溢出。"""
    if img.mode != "RGBA":
        img = img.convert("RGBA")
    w, h = img.size
    if w < 2 or h < 2:
        return img
    alpha = np.asarray(img.getchannel("A"))
    if (int(alpha[0, 0]) == 0 and int(alpha[0, -1]) == 0
            and int(alpha[-1, 0]) == 0 and int(alpha[-1, -1]) == 0):
        return img
    mask = Image.new("L", (w, h), 0)
    ImageDraw.Draw(mask).ellipse([0, 0, w - 1, h - 1], fill=255)
    out = img.copy()
    out.putalpha(mask)
    return out


def normalize_mapping(value) -> dict:
    """规范成完整的一一对应映射；不合法（缺项/未知手势或动作/重复动作）时回退默认映射。

    始终返回新的 dict，避免调用方改动到 DEFAULT_MAPPING。
    """
    if not isinstance(value, dict):
        return dict(DEFAULT_MAPPING)
    out = {}
    for g in MAPPABLE_GESTURES:
        a = value.get(g)
        if a not in MAPPABLE_ACTIONS:
            return dict(DEFAULT_MAPPING)
        out[g] = a
    if len(set(out.values())) != len(MAPPABLE_ACTIONS):
        return dict(DEFAULT_MAPPING)
    return out


def is_default_mapping(value) -> bool:
    return normalize_mapping(value) == DEFAULT_MAPPING


def gesture_label(gesture: str, lang: str = "zh") -> str:
    return GESTURE_NAMES[normalize_lang(lang)].get(gesture, gesture)


def action_label(action: str, lang: str = "zh") -> str:
    return ACTION_NAMES[normalize_lang(lang)].get(action, action)


def gesture_for_action(mapping, action: str) -> str:
    """反向查找：当前绑定到该动作的手势（找不到返回 ""）。"""
    m = normalize_mapping(mapping)
    for g, a in m.items():
        if a == action:
            return g
    return ""


def assign_gesture(mapping, action: str, gesture: str) -> dict:
    """把 gesture 绑定到 action。

    若 gesture 原先绑在别的动作上，则两者自动互换（保持一一对应）：
    例：默认 剪刀手→左键单击、点赞→左键双击；把 点赞 选给「左键单击」后变成
    点赞→左键单击、剪刀手→左键双击。
    """
    m = normalize_mapping(mapping)
    if action not in MAPPABLE_ACTIONS or gesture not in MAPPABLE_GESTURES:
        return m
    old_gesture = gesture_for_action(m, action)
    if old_gesture == gesture:
        return m
    new = dict(m)
    new[old_gesture] = m[gesture]
    new[gesture] = action
    return normalize_mapping(new)