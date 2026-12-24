# -*- coding: utf-8 -*-
"""正式版自定义手势运行时：模板库管理、摄像头录制采集、实时匹配与防误触锁存。

设计要点：
  - 复用 custom_gestures.py 的旋转 / 镜像 / 尺度不变特征与 JSON 存储格式；
  - 只绑定离散动作（left / right / double / enter），复用 gesture_mapping 的四种动作与双语名称，
    不与连续鼠标移动、五指拖动、双指滚动绑定；
  - 连续匹配 3 帧才触发一次；手型未脱离前锁定不重复触发（一次保持只执行一次）；
  - 刚录制完成的手型默认处于“等待松手”状态，必须松开/变手型一次后才允许触发，
    防止录完瞬间还没放下手就误点当前光标位置；
  - 调用方（DynamicMouseController）负责在音量/亮度/缩放模式内及取消接管时完全不调用本模块，
    并在返回 matched=True 期间抑制内置动态/静态手势，避免同一手型同时触发两件事。
"""

from __future__ import annotations

from collections import deque
import re

import numpy as np

import custom_gestures as cg
from gesture_mapping import action_label as mapping_action_label, normalize_lang

MAX_CUSTOM_GESTURES = 6
CUSTOM_GESTURE_ACTIONS = ("left", "right", "double", "enter")
DEFAULT_MATCH_THRESHOLD = 0.14

_ACTION_KEY_TO_STORE = {
    "left": "left_click",
    "right": "right_click",
    "double": "double_click",
    "enter": "hotkey:enter",
}
_STORE_TO_ACTION_KEY = {v: k for k, v in _ACTION_KEY_TO_STORE.items()}


def store_action_for(action_key: str) -> str:
    return _ACTION_KEY_TO_STORE.get(action_key, "left_click")


def action_key_of(item) -> str:
    """支持传 gesture dict 或 store_action 字符串。"""
    raw = item.get("action", "left_click") if isinstance(item, dict) else str(item or "")
    return _STORE_TO_ACTION_KEY.get(raw, "left")


def is_supported_store_action(action: str) -> bool:
    return str(action or "") in _STORE_TO_ACTION_KEY


def custom_name_display(name: str, lang: str = "zh") -> str:
    """默认自动命名 'Custom N' 在中文界面显示为「自定义 N」，英文界面保持 'Custom N'。"""
    s = str(name or "").strip()
    m = re.match(r"^Custom (\d+)$", s)
    if m and normalize_lang(lang) == "zh":
        return f"自定义 {m.group(1)}"
    return s


def custom_action_label(action_key: str, lang: str = "zh") -> str:
    return mapping_action_label(action_key if action_key in CUSTOM_GESTURE_ACTIONS else "left", lang)


def custom_toast_zh(name: str, action_key: str) -> str:
    """给 controller._toast 用的中文标准文案（_toast 内部会调 tr_toast 翻成英文）。"""
    return f"{custom_name_display(name, 'zh')} · {custom_action_label(action_key, 'zh')}"


class RecordingSession:
    """一次手势录制：连续采集最近 N 帧特征（滑动窗口），足够稳定后自动完成。

    用 deque 滑动窗口的好处：手从移动过渡到保持不动后，无需重新点击按钮，
    窗口内旧帧被挤掉，紧接着的稳定 N 帧一凑齐就完成。
    """

    def __init__(self, required_frames: int = 10, max_dev: float = 0.085):
        self.required_frames = max(3, int(required_frames))
        self.max_dev = float(max_dev)
        self.buf: deque = deque(maxlen=self.required_frames)
        self._miss = 0
        self.status = "collecting"   # collecting / unsteady / no_hand / done
        self.result_feature = None

    def reset(self):
        self.buf.clear()
        self._miss = 0
        self.status = "collecting"
        self.result_feature = None

    def feed(self, landmarks) -> dict:
        feat = cg.landmark_features(landmarks) if landmarks else None
        if feat is None:
            self._miss += 1
            if self._miss >= 4:
                self.buf.clear()
                self.status = "no_hand"
            else:
                self.status = "collecting"
            return self.info()

        self._miss = 0
        self.buf.append(feat)
        if len(self.buf) < self.required_frames:
            self.status = "collecting"
            return self.info()

        arr = np.stack(list(self.buf), axis=0)
        mu = arr.mean(axis=0).tolist()
        max_d = max(cg.feature_distance(f, mu) for f in self.buf)
        if max_d <= self.max_dev:
            self.status = "done"
            self.result_feature = mu
        else:
            self.status = "unsteady"
        return self.info()

    def info(self) -> dict:
        if self.status == "done":
            pct = 100
        else:
            pct = int(round(100.0 * len(self.buf) / float(self.required_frames)))
        return {
            "status": self.status,
            "progress": min(1.0, len(self.buf) / float(self.required_frames)),
            "pct": pct,
            "feature": list(self.result_feature) if self.result_feature is not None else None,
        }


class CustomGestureRuntime:
    """管理自定义手势模板与实时匹配状态（挂在 controller.custom_runtime 上）。"""

    def __init__(self, store_path: str, threshold: float = DEFAULT_MATCH_THRESHOLD):
        self.threshold = float(threshold)
        self.store = cg.CustomGestureStore(store_path, threshold=self.threshold)
        self.matcher = cg.CustomGestureMatcher(self.store)

        self.min_match_frames = 3
        self.rearm_shape_gap_s = 0.25
        self.rearm_no_hand_s = 0.12
        self.min_fire_interval_s = 0.45

        self._load_filtered()
        self.reset()

    def _load_filtered(self):
        """只保留本运行时支持的 4 种离散动作模板，统一阈值。"""
        self.store.load()
        self.store.threshold = self.threshold
        kept = []
        for g in self.store.gestures:
            if is_supported_store_action(g.get("action")) and g.get("templates"):
                g["threshold"] = self.threshold
                kept.append(g)
        self.store.gestures = kept
        self.matcher = cg.CustomGestureMatcher(self.store)

    def reset(self):
        """清空去抖/锁存状态（切换接管、录制完成、增删改模板后调用）。"""
        self._last_cand_name = None
        self._cand_count = 0
        self._locked = False
        self._absent_since = None
        self._defer_release = False
        self.last_fire_clock = -1e9
        self.last_match = None

    def reload(self):
        self._load_filtered()
        self.reset()

    def has_gestures(self) -> bool:
        return bool(self.store.gestures)

    def names(self) -> list[str]:
        return [g["name"] for g in self.store.gestures]

    def next_default_name(self) -> str:
        existing = set(self.names())
        for i in range(1, MAX_CUSTOM_GESTURES + 1):
            cand = f"Custom {i}"
            if cand not in existing:
                return cand
        return f"Custom {len(existing) + 1}"

    def list_items(self) -> list[dict]:
        out = []
        for g in self.store.gestures:
            tpl = g["templates"][0] if g.get("templates") else None
            out.append({
                "name": g["name"],
                "action_key": action_key_of(g),
                "templates": len(g.get("templates", [])),
                "feature": list(tpl) if tpl is not None else None,
                "threshold": float(g.get("threshold", self.threshold)),
            })
        return out

    def add_gesture(self, feature_vec, action_key: str = "left", name: str | None = None) -> str | None:
        """新增或重录一个手势，成功返回手势名，失败（超限/非法特征）返回 None。"""
        if feature_vec is None or len(feature_vec) != cg.FEATURE_DIM:
            return None
        if action_key not in CUSTOM_GESTURE_ACTIONS:
            action_key = "left"
        target_name = str(name or "").strip() or self.next_default_name()
        existing = self.store.find(target_name)
        if existing is None and len(self.store.gestures) >= MAX_CUSTOM_GESTURES:
            return None
        self.store.add_template(target_name, store_action_for(action_key),
                                feature_vec, replace=True, threshold=self.threshold)
        self._load_filtered()
        self.reset()
        # 录完手还在镜头前：必须松开/变手型一次后才允许触发，防录完即误点
        self._defer_release = True
        return target_name

    def set_action(self, name: str, action_key: str) -> bool:
        if action_key not in CUSTOM_GESTURE_ACTIONS:
            return False
        g = self.store.find(name)
        if g is None:
            return False
        g["action"] = store_action_for(action_key)
        self.store.save()
        self.reset()
        return True

    def delete_gesture(self, name: str) -> bool:
        ok = self.store.delete(name)
        if ok:
            self.reset()
        return ok

    def update(self, landmarks, clock: float) -> dict:
        """返回 {'matched': 当前帧是否命中模板, 'fired': 触发动作 dict 或 None}。

        matched=True 表示这一帧手型属于某个自定义手势，调用方应抑制内置动态/静态手势，
        以免捏合移动/剪刀手等与自定义手势同时发生。
        """
        clock = float(clock)
        m = self.matcher.match(landmarks) if (landmarks and self.store.gestures) else None
        self.last_match = m
        matched_now = m is not None

        if not matched_now:
            self._last_cand_name = None
            self._cand_count = 0
            if self._locked or self._defer_release:
                if self._absent_since is None:
                    self._absent_since = clock
                gap = self.rearm_no_hand_s if not landmarks else self.rearm_shape_gap_s
                if (clock - self._absent_since) >= gap:
                    self._locked = False
                    self._defer_release = False
                    self._absent_since = None
            return {"matched": False, "fired": None}

        self._absent_since = None
        if m["name"] == self._last_cand_name:
            self._cand_count += 1
        else:
            self._last_cand_name = m["name"]
            self._cand_count = 1

        if (not self._locked and not self._defer_release
                and self._cand_count >= self.min_match_frames
                and (clock - self.last_fire_clock) >= self.min_fire_interval_s):
            self._locked = True
            self.last_fire_clock = clock
            ak = action_key_of(m)
            return {"matched": True, "fired": {"name": m["name"], "action": ak}}

        return {"matched": True, "fired": None}
