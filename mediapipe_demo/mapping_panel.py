# -*- coding: utf-8 -*-
"""QuickFinger Mapping 窗口：修改 4 个单次手势 → 单次动作的对应关系。

界面与控制面板同一套暗色风格，可自由缩放窗口（WINDOW_NORMAL | WINDOW_FREERATIO），支持中英双语：
  - 每行一个动作：左侧是当前绑定的手势图片 + 手势名，右侧「修改 ›」
  - 点击某一行 → 底部候选区列出 4 个手势（每项带图），点击即改；已被占用的手势自动互换
  - 下方「固定手势（不可修改）」两列对照：其余 10 个手势各带图 + 对应动作，只读展示；
    底部一行说明进入音量 / 亮度 / 缩放模式后怎么调大小（捏合调低 / 缩小，拉开调高 / 放大，松开停止）
  - 底部「恢复默认」；修改立即写回 settings 的 mapping 字段并同步到 controller.STATIC_CLICK
逻辑画布 540×740；窗口大小变化时等比缩放并居中显示。
"""

from __future__ import annotations

import os
import time

import cv2
import numpy as np
from PIL import Image, ImageDraw

import run_stream as rs
from control_panel import BG_BOTTOM, BG_TOP, BTN_BG, BTN_HOVER, LINE, TEXT, TEXT_DIM, TEXT_MUTED, _clamp
from custom_gesture_runtime import (
    CUSTOM_GESTURE_ACTIONS,
    MAX_CUSTOM_GESTURES,
    RecordingSession,
    custom_action_label as custom_action_text,
    custom_name_display,
)
from gesture_mapping import (
    DEFAULT_MAPPING,
    GESTURE_ICONS,
    MAPPABLE_ACTIONS,
    MAPPABLE_GESTURES,
    action_label,
    assign_gesture,
    ensure_circle_alpha,
    fixed_gesture_hint,
    fixed_gesture_items,
    gesture_for_action,
    gesture_label,
    is_default_mapping,
    normalize_mapping,
)
from i18n import normalize_lang, tr

# HighGUI 在部分 Windows 机器上显示非 ASCII 窗口标题会乱码，标题保持 ASCII。
MAPPING_TITLE = "QuickFinger Mapping"
MAP_W = 540
MAP_H = 740

PAD = 24
RIGHT = MAP_W - PAD

ROW_TOP = 102
ROW_H = 58
ROW_GAP = 8
ROW_ICON = 40
ROW_ICON_X = 12
ROW_TEXT_X = 64

PICKER_TOP = 380
PICKER_TILE_W = 112
PICKER_TILE_H = 52
PICKER_TILE_GAP = 8
PICKER_TILE_Y = 404
PICKER_ICON = 24
PICKER_ICON_X = 6
PICKER_TEXT_GAP = 5
PICKER_TEXT_PAD_R = 6

# 固定手势（不可修改）对照区：分隔线 → 标题 → 2 列 × 5 行 → 模式调节说明
FIXED_LINE_Y = 468
FIXED_TITLE_Y = 477
FIXED_GRID_TOP = 498
FIXED_COL_GAP = 12
FIXED_ROW_H = 31
FIXED_ICON = 22
FIXED_TEXT_GAP = 10
FIXED_HINT_Y = 657

RESET_RECT = (RIGHT - 132, 692, RIGHT, 724)
DEFAULT_LINE_Y = 366
BOTTOM_LINE_Y = 684

# 顶部标签页：内置映射（默认，像素布局与旧版完全一致） / 自定义手势
TAB_BUILTIN = "builtin"
TAB_CUSTOM = "custom"
TAB_BUILTIN_RECT = (162, 8, 286, 40)
TAB_CUSTOM_RECT = (294, 8, RIGHT, 40)

# 自定义手势页布局（单色暗色，正文字号 ≥ 12，一屏放下全部最多 6 个手势，无需滚动）
CUSTOM_RECORD_RECT = (PAD, 110, RIGHT, 158)
CUSTOM_STATUS_Y = 168
CUSTOM_LIST_TOP = 200
CUSTOM_ROW_H = 70
CUSTOM_ROW_GAP = 8

# 标准 21 点手部骨架连线（用于把录制模板画成单色小手型缩略图，无需额外图标资源）
HAND_EDGES = (
    (0, 1), (1, 2), (2, 3), (3, 4),
    (0, 5), (5, 6), (6, 7), (7, 8),
    (5, 9), (9, 10), (10, 11), (11, 12),
    (9, 13), (13, 14), (14, 15), (15, 16),
    (13, 17), (0, 17), (17, 18), (18, 19), (19, 20),
)


class MappingPanel:
    """手势映射窗口（自绘 + OpenCV HighGUI 鼠标交互）。"""

    def __init__(self, controller, settings, icon_dir: str | None = None):
        self.controller = controller
        self.settings = settings
        self.icon_dir = icon_dir or os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                                 "assets", "gesture_icons")
        self._selected = None       # 当前展开候选手势的动作（None = 未选中）
        self._hover = None          # ("row", action) / ("cand", gesture) / ("reset",) / ("tab", tab) / 自定义页命中
        self._tab = TAB_BUILTIN
        self._recording = None
        self._record_target = None
        self._record_action = "left"
        self._last_record_feed_clock = None
        self._last_recording_info = {"status": "idle", "pct": 0, "progress": 0.0}
        self._pending_delete = None
        self._pending_delete_until = 0.0
        self._force_render = True
        self._cache_img = None
        self._cache_sig = None
        self._logical_canvas = None
        self._logical_sig = None
        self._icons = {}
        self._view_w = MAP_W
        self._view_h = MAP_H
        self._scale = 1.0
        self._x_off = 0
        self._y_off = 0
        self._update_view_transform()

    # ------------------------------------------------------------------ 状态 / 修改
    def mapping(self) -> dict:
        """当前生效的映射（以 settings 为准，不合法时回退默认）。"""
        return normalize_mapping(self.settings.get("mapping"))

    def _lang(self) -> str:
        return normalize_lang(self.settings.get("language"))

    def _apply_mapping(self, new: dict, save: bool = True):
        new = normalize_mapping(new)
        self.settings.set("mapping", new)
        try:
            self.controller.STATIC_CLICK = dict(new)
        except Exception:
            pass
        if save:
            self.settings.save()
        self._force_render = True

    def select_action(self, action):
        """展开 / 收起某个动作的候选手势（再次点击同一行收起）。"""
        if action is None:
            self._selected = None
        elif action in MAPPABLE_ACTIONS:
            self._selected = action if self._selected != action else None
        self._force_render = True

    def assign(self, action: str, gesture: str):
        """为动作选择手势：冲突自动互换，写设置并立即生效，随后收起候选区。"""
        if action not in MAPPABLE_ACTIONS or gesture not in MAPPABLE_GESTURES:
            return
        cur = self.mapping()
        if cur.get(gesture) != action:
            self._apply_mapping(assign_gesture(cur, action, gesture))
        self._selected = None
        self._force_render = True

    def reset_defaults(self):
        """恢复默认映射并立即生效。"""
        self._apply_mapping(dict(DEFAULT_MAPPING))
        self._selected = None

    # ------------------------------------------------------------------ 自定义手势页
    def _runtime(self):
        return getattr(self.controller, "custom_runtime", None)

    def custom_items(self) -> list[dict]:
        rt = self._runtime()
        return rt.list_items() if rt is not None else []

    @staticmethod
    def custom_row_rect(index: int):
        y0 = CUSTOM_LIST_TOP + index * (CUSTOM_ROW_H + CUSTOM_ROW_GAP)
        return (PAD, y0, RIGHT, y0 + CUSTOM_ROW_H)

    @staticmethod
    def _custom_btn_rects(row_rect):
        x1, ry0, ry1 = row_rect[2], row_rect[1] + 15, row_rect[3] - 15
        return (
            (x1 - 320, ry0, x1 - 188, ry1),
            (x1 - 180, ry0, x1 - 92, ry1),
            (x1 - 84, ry0, x1 - 4, ry1),
        )

    def set_tab(self, tab: str):
        if tab not in (TAB_BUILTIN, TAB_CUSTOM):
            return
        self._tab = tab
        self._selected = None
        self._pending_delete = None
        if tab != TAB_CUSTOM:
            self.cancel_recording()
        self._force_render = True

    def start_recording(self, target_name: str | None = None) -> bool:
        """开始录制新手势（target_name=None）或重录指定手势的手型。"""
        rt = self._runtime()
        if rt is None:
            return False
        items = rt.list_items()
        if target_name is None:
            if len(items) >= MAX_CUSTOM_GESTURES:
                return False
            action_key = "left"
        else:
            found = next((it for it in items if it["name"] == target_name), None)
            if found is None:
                return False
            action_key = found["action_key"]
        self._recording = RecordingSession()
        self._record_target = target_name
        self._record_action = action_key
        self._last_record_feed_clock = None
        self._last_recording_info = self._recording.info()
        self._pending_delete = None
        self._force_render = True
        return True

    def cancel_recording(self):
        self._recording = None
        self._record_target = None
        self._force_render = True

    def feed_recording(self, landmarks) -> dict:
        """向当前录制会话喂一帧关键点；稳定集齐后自动写入模板库。"""
        if self._recording is None:
            return {"status": "idle", "pct": 0, "progress": 0.0, "feature": None}
        info = self._recording.feed(landmarks)
        if info["status"] == "done" and info.get("feature") is not None:
            rt = self._runtime()
            saved_name = None
            if rt is not None:
                saved_name = rt.add_gesture(info["feature"], self._record_action,
                                           name=self._record_target)
            self._recording = None
            self._record_target = None
            info["saved_name"] = saved_name
        self._last_recording_info = info
        self._force_render = True
        return info

    def _tick_state(self):
        """每帧 render 前推进：过期删除确认自动取消、按 controller 帧时钟推进录制采集。"""
        if self._pending_delete is not None and time.monotonic() > self._pending_delete_until:
            self._pending_delete = None
            self._pending_delete_until = 0.0
            self._force_render = True
        if self._recording is None:
            return
        c_clock = getattr(self.controller, "clock", None)
        if c_clock is not None and c_clock == self._last_record_feed_clock:
            return
        self._last_record_feed_clock = c_clock
        self.feed_recording(getattr(self.controller, "last_landmarks", None))

    def cycle_custom_action(self, name: str) -> str | None:
        rt = self._runtime()
        if rt is None:
            return None
        cur = next((it for it in rt.list_items() if it["name"] == name), None)
        if cur is None:
            return None
        keys = CUSTOM_GESTURE_ACTIONS
        cur_idx = keys.index(cur["action_key"]) if cur["action_key"] in keys else 0
        nxt = keys[(cur_idx + 1) % len(keys)]
        rt.set_action(name, nxt)
        self._pending_delete = None
        self._force_render = True
        return nxt

    def delete_custom(self, name: str, now: float | None = None) -> bool:
        """两步确认删除：第一次点击进入待确认状态（2.5 秒内有效），第二次才真正删除。"""
        rt = self._runtime()
        if rt is None:
            return False
        now = time.monotonic() if now is None else float(now)
        if self._pending_delete == name and now <= self._pending_delete_until:
            ok = rt.delete_gesture(name)
            self._pending_delete = None
            self._pending_delete_until = 0.0
            self._force_render = True
            return bool(ok)
        self._pending_delete = name
        self._pending_delete_until = now + 2.5
        self._force_render = True
        return False

    # ------------------------------------------------------------------ 布局 / 命中
    @staticmethod
    def _inside(x, y, rect) -> bool:
        return rect[0] <= x <= rect[2] and rect[1] <= y <= rect[3]

    @staticmethod
    def _row_rect(index: int):
        y0 = ROW_TOP + index * (ROW_H + ROW_GAP)
        return (PAD, y0, RIGHT, y0 + ROW_H)

    @staticmethod
    def _cand_rect(index: int):
        x0 = PAD + index * (PICKER_TILE_W + PICKER_TILE_GAP)
        return (x0, PICKER_TILE_Y, x0 + PICKER_TILE_W, PICKER_TILE_Y + PICKER_TILE_H)

    def row_rect(self, action: str):
        if action not in MAPPABLE_ACTIONS:
            return (0, 0, 0, 0)
        return self._row_rect(MAPPABLE_ACTIONS.index(action))

    def candidate_rect(self, gesture: str):
        if gesture not in MAPPABLE_GESTURES:
            return (0, 0, 0, 0)
        return self._cand_rect(MAPPABLE_GESTURES.index(gesture))

    def _hit(self, lx, ly):
        if self._inside(lx, ly, TAB_BUILTIN_RECT):
            return ("tab", TAB_BUILTIN)
        if self._inside(lx, ly, TAB_CUSTOM_RECT):
            return ("tab", TAB_CUSTOM)
        if self._tab == TAB_CUSTOM:
            if self._inside(lx, ly, CUSTOM_RECORD_RECT):
                return ("custom_record",)
            items = self.custom_items()
            for i, it in enumerate(items[:MAX_CUSTOM_GESTURES]):
                r = self.custom_row_rect(i)
                if not self._inside(lx, ly, r):
                    continue
                ba, br, bd = self._custom_btn_rects(r)
                if self._inside(lx, ly, ba):
                    return ("custom_action", it["name"])
                if self._inside(lx, ly, br):
                    return ("custom_rerecord", it["name"])
                if self._inside(lx, ly, bd):
                    return ("custom_delete", it["name"])
                return ("custom_row", it["name"])
            return None
        for i, action in enumerate(MAPPABLE_ACTIONS):
            if self._inside(lx, ly, self._row_rect(i)):
                return ("row", action)
        if self._selected:
            for j, gesture in enumerate(MAPPABLE_GESTURES):
                if self._inside(lx, ly, self._cand_rect(j)):
                    return ("cand", gesture)
        if self._inside(lx, ly, RESET_RECT):
            return ("reset",)
        return None

    def handle_click(self, lx, ly):
        """处理逻辑坐标上的一次左键点击（on_mouse 与测试共用）。"""
        hit = self._hit(lx, ly)
        if hit is None:
            return None
        kind = hit[0]
        if kind == "tab":
            self.set_tab(hit[1])
        elif kind == "custom_record":
            if self._recording is not None:
                self.cancel_recording()
            else:
                self.start_recording(None)
        elif kind == "custom_action":
            self.cycle_custom_action(hit[1])
        elif kind == "custom_rerecord":
            self.start_recording(hit[1])
        elif kind == "custom_delete":
            self.delete_custom(hit[1])
        elif kind == "row":
            self.select_action(hit[1])
        elif kind == "cand":
            if self._selected:
                self.assign(self._selected, hit[1])
        elif kind == "reset":
            self.reset_defaults()
        return hit

    # ------------------------------------------------------------------ 坐标变换（可缩放窗口）
    def _sync_view_size(self):
        try:
            if cv2.getWindowProperty(MAPPING_TITLE, cv2.WND_PROP_VISIBLE) >= 1:
                _, _, w, h = cv2.getWindowImageRect(MAPPING_TITLE)
                if w > 0 and h > 0:
                    self._view_w, self._view_h = int(w), int(h)
        except Exception:
            pass
        self._update_view_transform()

    def _update_view_transform(self):
        vw, vh = max(1, int(self._view_w)), max(1, int(self._view_h))
        # 等比适配整个窗口（不强制窗口比例），窗口过小时最低 0.50 倍（最小 380×380 仍能看全），超出部分裁剪居中
        scale = _clamp(min(vw / float(MAP_W), vh / float(MAP_H)), 0.50, 2.2)
        self._scale = scale
        self._x_off = int(round((vw - MAP_W * scale) / 2.0))
        self._y_off = int(round((vh - MAP_H * scale) / 2.0))

    def set_view_size(self, width: int, height: int):
        """测试或无窗口环境显式指定视口尺寸。"""
        self._view_w, self._view_h = max(1, int(width)), max(1, int(height))
        self._update_view_transform()
        self._force_render = True

    def _to_logical(self, cx: int, cy: int):
        lx = (cx - self._x_off) / self._scale
        ly = (cy - self._y_off) / self._scale
        return lx, ly

    def to_client_point(self, lx: float, ly: float):
        """逻辑坐标 → 窗口客户区坐标（测试 / 自动化点击使用）。"""
        return (int(round(lx * self._scale + self._x_off)),
                int(round(ly * self._scale + self._y_off)))

    # ------------------------------------------------------------------ 鼠标
    def on_mouse(self, event, x, y, flags, param=None):
        self._sync_view_size()
        cx, cy = int(x), int(y)
        if not (0 <= cx < self._view_w and 0 <= cy < self._view_h):
            return
        lx, ly = self._to_logical(cx, cy)
        if event == cv2.EVENT_MOUSEMOVE:
            hit = self._hit(lx, ly)
            if hit != self._hover:
                self._hover = hit
                self._force_render = True
        elif event == cv2.EVENT_LBUTTONDOWN:
            self._hover = self._hit(lx, ly)
            self.handle_click(lx, ly)

    # ------------------------------------------------------------------ 绘制工具
    @staticmethod
    def _font(size: float, bold: bool = False):
        return rs.font(rs.FONT_BOLD if bold else rs.FONT_REG, size)

    def _fit_text(self, draw, text: str, font, max_w: int) -> str:
        text = str(text or "")
        if draw.textbbox((0, 0), text, font=font)[2] <= max_w:
            return text
        while text and draw.textbbox((0, 0), text + "…", font=font)[2] > max_w:
            text = text[:-1]
        return text + "…" if text else ""

    @staticmethod
    def _pick_title(action_text: str, lang: str) -> str:
        if normalize_lang(lang) == "en":
            return f'Pick a gesture for "{action_text}"'
        return f"为「{action_text}」选择手势"

    def _icon(self, key: str, size: int):
        cache_key = (key, int(size))
        img = self._icons.get(cache_key)
        if img is not None:
            return img
        path = os.path.join(self.icon_dir, str(key) + ".png")
        try:
            img = Image.open(path).convert("RGBA")
            img = ensure_circle_alpha(img)
            img = img.resize((int(size), int(size)), Image.Resampling.LANCZOS)
        except Exception:
            # 缺失图标时的兜底：深色圆底 + 白色圆点
            img = Image.new("RGBA", (int(size), int(size)), (0, 0, 0, 0))
            fd = ImageDraw.Draw(img)
            r = int(size) - 1
            fd.ellipse([0, 0, r, r], fill=(30, 30, 30, 255))
            fd.ellipse([int(size * 0.34), int(size * 0.34), int(size * 0.66), int(size * 0.66)],
                       fill=(225, 225, 225, 255))
        self._icons[cache_key] = img
        return img

    def _draw_button(self, d, rect, label: str, hover: bool = False, dim: bool = False):
        x0, y0, x1, y1 = rect
        fill = BTN_HOVER if hover else BTN_BG
        d.rounded_rectangle([x0, y0, x1, y1], radius=10, fill=fill)
        f = self._font(13.5)
        label = self._fit_text(d, label, f, (x1 - x0) - 16)
        bb = d.textbbox((0, 0), label, font=f)
        d.text(((x0 + x1 - (bb[2] - bb[0])) / 2 - bb[0], (y0 + y1 - (bb[3] - bb[1])) / 2 - bb[1]),
               label, font=f, fill=TEXT_MUTED if dim else TEXT)

    # ------------------------------------------------------------------ 渲染
    def _hold_seconds(self, gesture: str) -> float:
        """长按动作当前设置的保持秒数（取不到时按 3 秒，供固定手势对照区显示）。"""
        try:
            return float(self.controller.hold_duration_s(gesture))
        except Exception:
            return 3.0

    def _fixed_items(self, lang: str):
        """固定手势对照表（只读）：[(图标名, 手势名, 动作文案)]。"""
        return fixed_gesture_items(lang, self._hold_seconds)

    def _canvas_signature(self):
        """只包含 PIL 逻辑层画布内容的签名（不含视图缩放，缩放变化只重做 cv2 resize）。"""
        lang = self._lang()
        if self._tab == TAB_BUILTIN:
            return (self._tab, tuple(sorted(self.mapping().items())), self._selected,
                    self._hover, lang, tuple(self._fixed_items(lang)))
        rt = self._runtime()
        lm = rt.last_match if rt is not None else None
        rec_sig = None
        if self._recording is not None:
            inf = self._last_recording_info
            rec_sig = (inf.get("status"), int(inf.get("pct", 0)))
        items_sig = tuple((it["name"], it["action_key"]) for it in self.custom_items())
        return (self._tab, lang, self._hover, items_sig, rec_sig,
                self._pending_delete, (lm["name"] if lm else None))

    def _signature(self):
        return self._canvas_signature() + (int(self._view_w), int(self._view_h),
                                           round(self._scale, 4))

    @staticmethod
    def _skeleton_icon(feature_vec, size: int = 44) -> Image.Image:
        """把 42 维手型特征画成单色小手型骨架缩略图（无需外部图标文件）。"""
        icon = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        d = ImageDraw.Draw(icon)
        d.rounded_rectangle((0, 0, size - 1, size - 1), radius=11, fill=(28, 28, 28, 255),
                            outline=(54, 54, 54, 255), width=1)
        if feature_vec is not None and len(feature_vec) == 42:
            pts = np.asarray(feature_vec, dtype=float).reshape(21, 2)
            scale = size / 3.2
            px = size * 0.5 + pts[:, 0] * scale
            py = size * 0.84 + pts[:, 1] * scale
            coords = [(float(px[i]), float(py[i])) for i in range(21)]
            for a, b in HAND_EDGES:
                d.line([coords[a], coords[b]], fill=(172, 172, 172, 255), width=2)
            for i in (0, 4, 8, 12, 16, 20):
                x, y = coords[i]
                r = 1.8
                d.ellipse((x - r, y - r, x + r, y + r), fill=(238, 238, 238, 255))
        return icon

    def _draw_tab_button(self, d, rect, label, active: bool, hover: bool):
        x0, y0, x1, y1 = [int(v) for v in rect]
        fill = (44, 44, 44) if active else ((30, 30, 30) if hover else (22, 22, 22))
        outline = (150, 150, 150) if active else ((80, 80, 80) if hover else (44, 44, 44))
        d.rounded_rectangle((x0, y0, x1, y1), radius=10, fill=fill, outline=outline, width=1)
        f = self._font(13.5, active)
        bb = d.textbbox((0, 0), label, font=f)
        tw = bb[2] - bb[0]
        if tw > (x1 - x0) - 12:
            f = self._font(12.5, active)
            bb = d.textbbox((0, 0), label, font=f)
            tw = bb[2] - bb[0]
        th = bb[3] - bb[1]
        d.text(((x0 + x1 - tw) / 2 - bb[0], (y0 + y1 - th) / 2 - bb[1] - 1), label, font=f,
               fill=TEXT if (active or hover) else TEXT_DIM)

    def _render_logical(self) -> Image.Image:
        lang = self._lang()

        # 背景纵向微渐变（与控制面板一致）
        t = np.linspace(0.0, 1.0, MAP_H, dtype=np.float32)[:, None]
        top_c, bot_c = np.array(BG_TOP, np.float32), np.array(BG_BOTTOM, np.float32)
        rows = ((1.0 - t[:, :, None]) * top_c + t[:, :, None] * bot_c).astype(np.uint8)
        bg = np.repeat(rows, MAP_W, axis=1)
        img = Image.fromarray(bg, "RGB")
        d = ImageDraw.Draw(img)

        # ---- 顶栏：品牌 + 双页签（内置映射 / 自定义手势） ----
        d.text((PAD, 13), "QuickFinger", font=self._font(20, True), fill=TEXT)
        self._draw_tab_button(d, TAB_BUILTIN_RECT, tr("内置映射", lang), self._tab == TAB_BUILTIN,
                              self._hover == ("tab", TAB_BUILTIN))
        self._draw_tab_button(d, TAB_CUSTOM_RECT, tr("自定义手势", lang), self._tab == TAB_CUSTOM,
                              self._hover == ("tab", TAB_CUSTOM))
        d.line([(PAD, 48), (RIGHT, 48)], fill=LINE, width=1)

        if self._tab == TAB_CUSTOM:
            return self._render_custom_body(img, d, lang)

        m = self.mapping()

        # ---- 说明（两行） ----
        d.text((PAD, 58), tr("点一行动作，再为它选一个手势", lang),
               font=self._font(14), fill=TEXT_DIM)
        d.text((PAD, 80), tr("已被占用的手势会自动互换 · 修改立即生效", lang),
               font=self._font(12), fill=TEXT_MUTED)

        # ---- 4 行动作 ----
        row_font = self._font(16, True)
        sub_font = self._font(12.5)
        for i, action in enumerate(MAPPABLE_ACTIONS):
            x0, y0, x1, y1 = self._row_rect(i)
            g = gesture_for_action(m, action)
            selected = (self._selected == action)
            hover = (self._hover == ("row", action))
            fill = (32, 32, 32) if (hover or selected) else (24, 24, 24)
            outline = (200, 200, 200) if selected else ((56, 56, 56) if hover else (40, 40, 40))
            d.rounded_rectangle([x0, y0, x1, y1], radius=14, fill=fill, outline=outline,
                                width=2 if selected else 1)
            # 动作前面：该动作当前绑定的手势图片
            icon = self._icon(GESTURE_ICONS.get(g, "ready"), ROW_ICON)
            img.paste(icon, (x0 + ROW_ICON_X, y0 + (ROW_H - ROW_ICON) // 2), icon)
            d.text((x0 + ROW_TEXT_X, y0 + 7), action_label(action, lang), font=row_font, fill=TEXT)
            d.text((x0 + ROW_TEXT_X, y0 + 31), gesture_label(g, lang), font=sub_font, fill=TEXT_DIM)
            hint = tr("修改 ›", lang)
            hf = self._font(12.5)
            hb = d.textbbox((0, 0), hint, font=hf)
            d.text((x1 - 16 - (hb[2] - hb[0]), y0 + (ROW_H - (hb[3] - hb[1])) / 2 - hb[1]),
                   hint, font=hf, fill=TEXT if selected else TEXT_MUTED)

        # ---- 底部候选区 ----
        d.line([(PAD, DEFAULT_LINE_Y), (RIGHT, DEFAULT_LINE_Y)], fill=LINE, width=1)
        if self._selected:
            act_txt = action_label(self._selected, lang)
            d.text((PAD, PICKER_TOP), self._pick_title(act_txt, lang), font=sub_font, fill=TEXT_DIM)
            cur_g = gesture_for_action(m, self._selected)
            for j, gesture in enumerate(MAPPABLE_GESTURES):
                tx0, ty0, tx1, ty1 = self._cand_rect(j)
                active = (gesture == cur_g)
                hover = (self._hover == ("cand", gesture))
                fill = (36, 36, 36) if (active or hover) else (25, 25, 25)
                outline = (226, 226, 226) if active else ((84, 84, 84) if hover else (44, 44, 44))
                d.rounded_rectangle([tx0, ty0, tx1, ty1], radius=12, fill=fill, outline=outline,
                                    width=2 if active else 1)
                icon = self._icon(GESTURE_ICONS[gesture], PICKER_ICON)
                img.paste(icon, (tx0 + PICKER_ICON_X, ty0 + (PICKER_TILE_H - PICKER_ICON) // 2), icon)
                gf = self._font(12.5, bold=active)
                gl = gesture_label(gesture, lang)
                tx = tx0 + PICKER_ICON_X + PICKER_ICON + PICKER_TEXT_GAP
                max_tw = tx1 - tx - PICKER_TEXT_PAD_R
                gl = self._fit_text(d, gl, gf, max_tw)
                gb = d.textbbox((0, 0), gl, font=gf)
                d.text((tx, ty0 + (PICKER_TILE_H - (gb[3] - gb[1])) / 2 - gb[1]),
                       gl, font=gf, fill=TEXT if active else TEXT_DIM)
        else:
            tip = tr("点上面任意一行开始修改", lang)
            d.text((PAD, PICKER_TOP + 18), tip, font=sub_font, fill=TEXT_MUTED)

        # ---- 固定手势（不可修改）：两列对照，知道哪个手势对应哪个动作 ----
        d.line([(PAD, FIXED_LINE_Y), (RIGHT, FIXED_LINE_Y)], fill=LINE, width=1)
        d.text((PAD, FIXED_TITLE_Y), tr("固定手势（不可修改）", lang),
               font=self._font(13), fill=TEXT_DIM)
        fixed = self._fixed_items(lang)
        fname_font = self._font(13)
        fact_font = self._font(12)
        cell_w = (RIGHT - PAD - FIXED_COL_GAP) // 2
        for idx, (icon_key, gname, act) in enumerate(fixed):
            col, row = idx % 2, idx // 2
            x0 = PAD + col * (cell_w + FIXED_COL_GAP)
            cy = FIXED_GRID_TOP + row * FIXED_ROW_H + FIXED_ROW_H // 2
            icon = self._icon(icon_key, FIXED_ICON)
            img.paste(icon, (x0, cy - FIXED_ICON // 2), icon)
            tx = x0 + FIXED_ICON + 8
            avail = x0 + cell_w - tx
            name_w = d.textbbox((0, 0), gname, font=fname_font)[2]
            act_w = d.textbbox((0, 0), act, font=fact_font)[2]
            if name_w + FIXED_TEXT_GAP + act_w <= avail:
                name_s, act_s = gname, act
            else:
                # 放不下时手势名优先（最多占 46%），其余留给动作，两边都超宽才各自加省略号
                name_s = self._fit_text(d, gname, fname_font, int(avail * 0.46))
                name_w = d.textbbox((0, 0), name_s, font=fname_font)[2]
                act_s = self._fit_text(d, act, fact_font, avail - name_w - FIXED_TEXT_GAP)
            ab = d.textbbox((0, 0), act_s, font=fact_font)
            act_w = ab[2] - ab[0]
            nb = d.textbbox((0, 0), name_s, font=fname_font)
            d.text((tx, cy - (nb[3] - nb[1]) / 2 - nb[1]), name_s, font=fname_font, fill=TEXT)
            d.text((x0 + cell_w - act_w - ab[0], cy - (ab[3] - ab[1]) / 2 - ab[1]),
                   act_s, font=fact_font, fill=TEXT_DIM)

        # 模式调节说明（音量 / 亮度 / 缩放进入后怎么调大小），只读提示
        hint = fixed_gesture_hint(lang)
        if hint:
            hint_font = self._font(12)
            hint = self._fit_text(d, hint, hint_font, RIGHT - PAD)
            d.text((PAD, FIXED_HINT_Y), hint, font=hint_font, fill=TEXT_DIM)

        # ---- 底栏：默认状态 + 恢复默认 ----
        d.line([(PAD, BOTTOM_LINE_Y), (RIGHT, BOTTOM_LINE_Y)], fill=LINE, width=1)
        default_now = is_default_mapping(m)
        status = tr("当前为默认映射", lang) if default_now else tr("已自定义映射", lang)
        sb = d.textbbox((0, 0), status, font=sub_font)
        d.text((PAD, (RESET_RECT[1] + RESET_RECT[3] - (sb[3] - sb[1])) / 2 - sb[1]),
               status, font=sub_font, fill=TEXT_MUTED)
        self._draw_button(d, RESET_RECT, tr("恢复默认", lang),
                          hover=(self._hover == ("reset",)), dim=default_now)
        return img

    def _render_custom_body(self, img: Image.Image, d: ImageDraw.ImageDraw, lang: str) -> Image.Image:
        items = self.custom_items()
        rt = self._runtime()

        d.text((PAD, 58), tr("比一下你的手型，执行专属动作", lang), font=self._font(14), fill=TEXT_DIM)
        sub_f = self._font(12)
        sub = self._fit_text(d, tr("录完请松开手一次再使用 · 调节模式内不触发", lang), sub_f, RIGHT - PAD)
        d.text((PAD, 81), sub, font=sub_f, fill=TEXT_MUTED)

        # 大录制按钮（录制中显示单色进度条并支持点击取消）
        rx0, ry0, rx1, ry1 = [int(v) for v in CUSTOM_RECORD_RECT]
        rec_hover = self._hover == ("custom_record",)
        full = (len(items) >= MAX_CUSTOM_GESTURES) and self._recording is None
        if self._recording is not None:
            pct = int(self._last_recording_info.get("pct", 0))
            label = self._fit_text(d, f"{tr('正在录制… 请保持手势不动', lang)} {pct}%",
                                  self._font(14), rx1 - rx0 - 24)
            d.rounded_rectangle((rx0, ry0, rx1, ry1), radius=11, fill=(34, 34, 34),
                                outline=(120, 120, 120), width=1)
            inner_w = int((rx1 - rx0 - 24) * max(0, min(100, pct)) / 100.0)
            if inner_w > 0:
                d.rounded_rectangle((rx0 + 12, ry1 - 8, rx0 + 12 + inner_w, ry1 - 4), radius=2,
                                    fill=(214, 214, 214))
        else:
            label = tr("手势库已满（最多 6 个）", lang) if full else tr("+ 录制新手势", lang)
            label = self._fit_text(d, label, self._font(14), rx1 - rx0 - 24)
            d.rounded_rectangle((rx0, ry0, rx1, ry1), radius=11,
                                fill=(36, 36, 36) if rec_hover and not full else BTN_BG)
        bf = self._font(14, True)
        bb = d.textbbox((0, 0), label, font=bf)
        d.text(((rx0 + rx1 - (bb[2] - bb[0])) / 2 - bb[0], ry0 + 14), label, font=bf,
               fill=TEXT_MUTED if full else TEXT)

        # 状态行：录制提示 / 实时匹配到的自定义手势
        if self._recording is not None:
            st = self._last_recording_info.get("status", "collecting")
            if not bool(getattr(self.controller, "camera_active", True)):
                stxt = tr("摄像头暂停中，恢复接管后再录制", lang)
            elif st == "no_hand":
                stxt = tr("未检测到手，请把手伸到摄像头前", lang)
            elif st == "unsteady":
                stxt = tr("手在移动，请保持手型不动", lang)
            else:
                stxt = tr("点击上方按钮可取消", lang)
        else:
            lm = rt.last_match if rt is not None else None
            matched_name = custom_name_display(lm["name"], lang) if lm else tr("未命中", lang)
            stxt = f"{tr('当前命中', lang)}: {matched_name}"
        stf = self._font(12.5)
        stxt = self._fit_text(d, stxt, stf, RIGHT - PAD)
        d.text((PAD, CUSTOM_STATUS_Y), stxt, font=stf, fill=TEXT_DIM)

        if not items:
            t1 = tr("还没有自定义手势", lang)
            t2f = self._font(13)
            t2 = self._fit_text(d, tr("点上方按钮录一个：保持手型约半秒自动完成", lang),
                                t2f, RIGHT - PAD)
            d.text((PAD, CUSTOM_LIST_TOP + 70), t1, font=self._font(15, True), fill=TEXT)
            d.text((PAD, CUSTOM_LIST_TOP + 102), t2, font=t2f, fill=TEXT_DIM)
        else:
            lm_name = rt.last_match["name"] if (rt is not None and rt.last_match) else None
            for i, it in enumerate(items[:MAX_CUSTOM_GESTURES]):
                r = self.custom_row_rect(i)
                x0, y0, x1, y1 = [int(v) for v in r]
                is_live = lm_name == it["name"]
                d.rounded_rectangle((x0, y0, x1, y1), radius=12,
                                    fill=(30, 30, 30) if is_live else (23, 23, 23),
                                    outline=(110, 110, 110) if is_live else (46, 46, 46), width=1)
                icon = self._skeleton_icon(it.get("feature"), 44)
                img.paste(icon, (x0 + 10, y0 + (CUSTOM_ROW_H - 44) // 2), icon)

                nm_f = self._font(16, True)
                nm = self._fit_text(d, custom_name_display(it["name"], lang), nm_f, (x1 - 332) - (x0 + 64))
                d.text((x0 + 64, y0 + 24), nm, font=nm_f, fill=TEXT)

                ba, br, bd = self._custom_btn_rects(r)
                self._draw_button(d, ba, custom_action_text(it["action_key"], lang),
                                  hover=self._hover == ("custom_action", it["name"]), dim=False)
                self._draw_button(d, br, tr("重录", lang),
                                  hover=self._hover == ("custom_rerecord", it["name"]), dim=False)
                confirming = self._pending_delete == it["name"]
                self._draw_button(d, bd, tr("确认?", lang) if confirming else tr("删除", lang),
                                  hover=(self._hover == ("custom_delete", it["name"])) or confirming,
                                  dim=not confirming)
                if confirming:
                    d.rounded_rectangle([int(v) for v in bd], radius=10, outline=(216, 216, 216), width=2)

        d.line([(PAD, BOTTOM_LINE_Y), (RIGHT, BOTTOM_LINE_Y)], fill=LINE, width=1)
        hf = self._font(12)
        hint = self._fit_text(d, tr("自定义手势只在接管开启且非音量/亮度/缩放模式时触发", lang),
                              hf, RIGHT - PAD)
        d.text((PAD, 704), hint, font=hf, fill=TEXT_MUTED)
        return img

    def render(self, force: bool = False) -> np.ndarray:
        self._sync_view_size()
        self._tick_state()
        sig = self._signature()
        if not force and not self._force_render and self._cache_img is not None and sig == self._cache_sig:
            return self._cache_img

        canvas_sig = self._canvas_signature()
        if self._logical_canvas is None or self._logical_sig != canvas_sig:
            self._logical_canvas = self._render_logical()
            self._logical_sig = canvas_sig

        scale = self._scale
        tw = max(1, int(round(MAP_W * scale)))
        th = max(1, int(round(MAP_H * scale)))
        resized = cv2.resize(np.array(self._logical_canvas), (tw, th),
                             interpolation=cv2.INTER_LINEAR if scale >= 1.0 else cv2.INTER_AREA)
        resized_bgr = cv2.cvtColor(resized, cv2.COLOR_RGB2BGR)

        vw, vh = max(1, int(self._view_w)), max(1, int(self._view_h))
        out = np.full((vh, vw, 3), BG_BOTTOM[0], dtype=np.uint8)
        x0 = max(0, self._x_off)
        y0 = max(0, self._y_off)
        sx0 = max(0, -self._x_off)
        sy0 = max(0, -self._y_off)
        cw = min(vw - x0, tw - sx0)
        ch = min(vh - y0, th - sy0)
        if cw > 0 and ch > 0:
            out[y0:y0 + ch, x0:x0 + cw] = resized_bgr[sy0:sy0 + ch, sx0:sx0 + cw]

        self._cache_img = out
        self._cache_sig = sig
        self._force_render = False
        return out

    # ------------------------------------------------------------------ 窗口
    def open_window(self):
        try:
            if cv2.getWindowProperty(MAPPING_TITLE, cv2.WND_PROP_VISIBLE) >= 1:
                cv2.setMouseCallback(MAPPING_TITLE, self.on_mouse)
                return
        except Exception:
            pass
        cv2.namedWindow(MAPPING_TITLE, cv2.WINDOW_NORMAL | cv2.WINDOW_FREERATIO)
        w, h = int(self._view_w), int(self._view_h)
        cv2.resizeWindow(MAPPING_TITLE, max(380, w), max(380, h))
        self._view_w, self._view_h = max(380, w), max(380, h)
        self._selected = None
        self._hover = None
        self._tab = TAB_BUILTIN
        self._pending_delete = None
        self.cancel_recording()
        self._update_view_transform()
        self._force_render = True
        cv2.setMouseCallback(MAPPING_TITLE, self.on_mouse)