# -*- coding: utf-8 -*-
"""自定义手势模板：基于 21 个手部关键点的旋转 / 镜像 / 尺度不变特征。

思路：
    - 以手腕 (0) 为原点、腕部到中指根 (9) 的长度为尺度归一化；
    - 旋转使腕部->中指根始终朝上，因此不挑剔手腕倾斜角度；
    - 按食指根与食指/小指根的左右关系统一镜像，左右手同一个手型得到同一特征；
    - 每个手势可保存最多 3 个模板（多次录制），运行时取最小加权 RMS 距离，
      距离 <= 阈值即匹配（阈值默认 0.16；实测同手势旋转/镜像抖动 < 0.06，
      不同手型之间的距离 > 0.26）。
"""

from __future__ import annotations

import json
import math
import os

import numpy as np

ROOT = os.path.dirname(os.path.abspath(__file__))
ASSETS = os.path.join(ROOT, "assets")
DEFAULT_PATH = os.path.join(ASSETS, "custom_gestures.json")
DEFAULT_THRESHOLD = 0.16
MAX_TEMPLATES_PER_GESTURE = 3
FEATURE_DIM = 42  # 21 个关键点 * (x, y)

ACTION_LABELS = {
    "left_click": "左键单击",
    "right_click": "右键单击",
    "double_click": "左键双击",
    "middle_click": "中键单击",
    "move": "移动鼠标指针",
    "zoom_in": "按住放大",
    "zoom_out": "按住缩小",
    "scroll_up": "按住向上滚动",
    "scroll_down": "按住向下滚动",
    "none": "仅识别 · 不操作",
}
CONTINUOUS_ACTIONS = ("zoom_in", "zoom_out", "scroll_up", "scroll_down")
DISCRETE_CLICK_ACTIONS = ("left_click", "right_click", "double_click", "middle_click")

# 指尖 / 指节加权，让手型差异更明显（已用 4 张标准手势图校准）
_POINT_W = np.ones(21, dtype=np.float64)
for _i in (4, 8, 12, 16, 20):
    _POINT_W[_i] = 2.5
for _i in (3, 7, 11, 15, 19):
    _POINT_W[_i] = 1.5
_POINT_W_SUM = float(_POINT_W.sum())


def action_label(action: str) -> str:
    """动作 -> 中文显示名。"""
    if not action:
        return ACTION_LABELS["none"]
    if action.startswith("hotkey:"):
        combo = action.split(":", 1)[1].strip()
        pretty = []
        for piece in combo.split("+"):
            p = piece.strip().lower()
            if not p:
                continue
            pretty.append(p.upper() if len(p) == 1 else p.capitalize())
        return "快捷键 " + "+".join(pretty)
    return ACTION_LABELS.get(action, action)


def validate_action(action: str) -> str:
    """校验动作定义，返回规范化后的字符串。"""
    action = (action or "none").strip()
    if action in ACTION_LABELS:
        return action
    if action.lower().startswith("hotkey:"):
        combo = action.split(":", 1)[1].strip()
        if combo and all(p.strip() for p in combo.split("+")):
            return "hotkey:" + combo.lower().replace(" ", "")
    raise ValueError(
        "不支持的动作：{!r}。可用动作：{}，或 hotkey:ctrl+c / hotkey:alt+tab / "
        "hotkey:win+d / hotkey:volumeup 等".format(action, ", ".join(ACTION_LABELS))
    )


def landmark_features(landmarks) -> np.ndarray | None:
    """21 个 (x, y, z) 关键点 -> 42 维归一化特征；无效输入返回 None。"""
    if not landmarks or len(landmarks) < 21:
        return None
    p = np.array([[float(l[0]), float(l[1])] for l in landmarks[:21]], dtype=np.float64)
    p = p - p[0]  # 手腕为原点
    scale = float(np.linalg.norm(p[9]))
    if scale < 1e-6:
        return None
    p = p / scale
    # 旋转：腕部->中指根 对齐到图像正上方（-pi/2）
    v = p[9]
    rot = (-math.pi / 2.0) - math.atan2(v[1], v[0])
    c, s = math.cos(rot), math.sin(rot)
    p = p @ np.array([[c, -s], [s, c]], dtype=np.float64).T
    # 镜像：统一为同一侧（食指根在 +x 侧），左右手同手型合并
    if p[5, 0] < 0:
        p[:, 0] *= -1.0
    p[0] = 0.0
    return p.reshape(-1)


def feature_distance(a, b) -> float:
    """两个 42 维特征之间的加权 RMS 距离。"""
    a = np.asarray(a, dtype=np.float64).reshape(21, 2)
    b = np.asarray(b, dtype=np.float64).reshape(21, 2)
    diff = a - b
    val = float((_POINT_W[:, None] * (diff * diff)).sum())
    return math.sqrt(val / (1.5 * _POINT_W_SUM))


class CustomGestureStore:
    """自定义手势模板文件（JSON）。"""

    def __init__(self, path: str | None = None, threshold: float = DEFAULT_THRESHOLD):
        self.path = path or DEFAULT_PATH
        self.threshold = float(threshold)
        self.gestures: list[dict] = []
        self.load()

    def load(self):
        self.gestures = []
        if not os.path.exists(self.path):
            return
        with open(self.path, "r", encoding="utf-8") as f:
            data = json.load(f)
        self.threshold = float(data.get("threshold", self.threshold))
        for g in data.get("gestures", []):
            name = str(g.get("name", "")).strip()
            templates = []
            for t in g.get("templates", []):
                arr = t.get("v") if isinstance(t, dict) else t
                if arr is not None and len(arr) == FEATURE_DIM:
                    templates.append([float(x) for x in arr])
            if not name or not templates:
                continue
            action = str(g.get("action", "none"))
            try:
                action = validate_action(action)
            except ValueError:
                action = "none"
            self.gestures.append({
                "name": name,
                "action": action,
                "templates": templates,
                "threshold": float(g.get("threshold", self.threshold)),
            })

    def save(self):
        os.makedirs(os.path.dirname(os.path.abspath(self.path)), exist_ok=True)
        data = {
            "version": 1,
            "threshold": self.threshold,
            "gestures": self.gestures,
        }
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)

    def find(self, name: str) -> dict | None:
        for g in self.gestures:
            if g["name"] == name:
                return g
        return None

    def add_template(self, name: str, action: str, vector, replace: bool = False,
                     threshold: float | None = None) -> dict:
        name = (name or "").strip()
        if not name:
            raise ValueError("手势名称不能为空")
        action = validate_action(action)
        vec = [float(v) for v in vector]
        if len(vec) != FEATURE_DIM:
            raise ValueError(f"特征维度应为 {FEATURE_DIM}，实际 {len(vec)}")
        g = self.find(name)
        if g is None:
            g = {
                "name": name,
                "action": action,
                "templates": [],
                "threshold": float(threshold if threshold is not None else self.threshold),
            }
            self.gestures.append(g)
        else:
            g["action"] = action
            if threshold is not None:
                g["threshold"] = float(threshold)
            if replace:
                g["templates"] = []
        g["templates"].append(vec)
        if len(g["templates"]) > MAX_TEMPLATES_PER_GESTURE:
            g["templates"] = g["templates"][-MAX_TEMPLATES_PER_GESTURE:]
        self.save()
        return g

    def delete(self, name: str) -> bool:
        before = len(self.gestures)
        self.gestures = [g for g in self.gestures if g["name"] != name]
        if len(self.gestures) != before:
            self.save()
            return True
        return False

    def summary(self) -> list[dict]:
        return [{
            "key": "custom:" + g["name"],
            "name": g["name"],
            "action": g["action"],
            "action_label": action_label(g["action"]),
            "templates": len(g["templates"]),
            "threshold": g.get("threshold", self.threshold),
        } for g in self.gestures]


class CustomGestureMatcher:
    """把实时关键点与模板库比对，返回距离最近且在阈值内的自定义手势。"""

    def __init__(self, store: CustomGestureStore):
        self.store = store

    def match_feature(self, feature) -> dict | None:
        if feature is None:
            return None
        best = None
        for g in self.store.gestures:
            thr = float(g.get("threshold", self.store.threshold))
            for t in g["templates"]:
                d = feature_distance(feature, t)
                if best is None or d < best["distance"]:
                    best = {
                        "key": "custom:" + g["name"],
                        "name": g["name"],
                        "action": g["action"],
                        "distance": d,
                        "threshold": thr,
                    }
        if best is not None and best["distance"] <= best["threshold"]:
            return best
        return None

    def match(self, landmarks) -> dict | None:
        if not landmarks:
            return None
        return self.match_feature(landmark_features(landmarks))

    def distances(self, landmarks) -> list[dict]:
        """返回每个自定义手势当前的最小距离（按距离升序），供设计器/测试界面显示。"""
        feat = landmark_features(landmarks)
        if feat is None:
            return []
        out = []
        for g in self.store.gestures:
            thr = float(g.get("threshold", self.store.threshold))
            if not g["templates"]:
                continue
            d = min(feature_distance(feat, t) for t in g["templates"])
            out.append({
                "key": "custom:" + g["name"],
                "name": g["name"],
                "action": g["action"],
                "distance": d,
                "threshold": thr,
                "matched": d <= thr,
            })
        out.sort(key=lambda x: x["distance"])
        return out