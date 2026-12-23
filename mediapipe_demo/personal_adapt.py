# -*- coding: utf-8 -*-
"""个人化自适应调参：按用户自己的剪刀手（Victory）几何分布微调判定阈值。

说明：MediaPipe 的 gesture_recognizer.task 是预训练固化模型，模型本身不能微调。
这里做的是「几何阈值层面」的个人化自适应：
  - 运行中收集内置标签明确为 Victory 且几何校验通过的高置信样本，自动微调阈值；
  - 也可以在控制面板点「开始个人校准」，按提示比几次剪刀手，按个人样本重新标定；
  - 阈值保存在 outputs/personal_tuning.json，下次启动自动加载；
  - 所有微调都限制在安全范围内，且不会比默认阈值更严格（避免越学越难触发）。
"""

from __future__ import annotations

import json
import os
import time

import numpy as np

# 与 DynamicMouseController 的默认 V 几何阈值保持一致（控制器启动时会传入自己的默认值）
DEFAULT_VICTORY_THRESHOLDS = {
    "r8_min": 1.35,      # 食指伸直（腕→食指尖 / 掌长）
    "r12_min": 1.25,     # 中指伸直
    "ring_max": 0.55,    # 无名指/小指蜷起
    "d48_min": 0.60,     # 拇指尖-食指尖距离（排除捏合/五指捏合）
    "sep_min": 1.40,     # 食指-中指指尖间距 / 指根间距（两指张开）
    "ratio_min": 0.55,   # r8 / r12 范围
    "ratio_max": 1.80,
}

# 安全边界：防止自适应把阈值调得过松导致误触，或过严导致识别不到
THRESHOLD_BOUNDS = {
    "r8_min": (1.15, 1.35),
    "r12_min": (1.08, 1.25),
    "ring_max": (0.55, 0.66),
    "d48_min": (0.45, 0.60),
    "sep_min": (1.15, 1.40),
    "ratio_min": (0.42, 0.55),
    "ratio_max": (1.80, 2.10),
}

METRIC_KEYS = ("r8", "r12", "ring_ratio", "d48", "sep_ratio")


def _clamp(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, v))


def _snapshot(metrics) -> dict | None:
    if not isinstance(metrics, dict):
        return None
    out = {}
    for k in METRIC_KEYS:
        if metrics.get(k) is None:
            return None
        try:
            out[k] = round(float(metrics[k]), 4)
        except (TypeError, ValueError):
            return None
    if out["r8"] <= 0 or out["r12"] <= 0:
        return None
    return out


class VictoryPersonalTuner:
    """管理个人 Victory 样本、阈值计算、校准流程与持久化。"""

    CALIB_TARGET = 24          # 手动校准需要收集的有效帧数
    CALIB_TIMEOUT_S = 15.0     # 校准超时
    MAX_SAMPLES = 160          # 最多保留多少条样本
    AUTO_RECOMPUTE_EVERY = 24  # 自动学习累计多少新样本后重算一次阈值

    def __init__(self, path: str, defaults: dict | None = None):
        self.path = path
        self.defaults = dict(DEFAULT_VICTORY_THRESHOLDS)
        if defaults:
            for k in self.defaults:
                if k in defaults:
                    try:
                        self.defaults[k] = float(defaults[k])
                    except (TypeError, ValueError):
                        pass
        self.enabled = True
        self.thresholds = dict(self.defaults)
        self.samples: list[dict] = []
        self.source = "default"        # default / auto / calibration
        self.updated_at: float | None = None
        self.calibrating = False
        self.calib_samples: list[dict] = []
        self.calib_start = 0.0
        self.status = ""
        self._since_calc = 0
        self._dirty = False
        self._last_save_wall = 0.0
        self.load()

    # ------------------------------------------------------------------ 持久化
    def load(self):
        self.enabled = True
        self.thresholds = dict(self.defaults)
        self.samples = []
        self.source = "default"
        self.updated_at = None
        self.calibrating = False
        self.calib_samples = []
        self.status = ""
        if not self.path or not os.path.exists(self.path):
            self._refresh_status()
            return
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except Exception:
            self._refresh_status()
            return
        if not isinstance(data, dict):
            self._refresh_status()
            return
        self.enabled = bool(data.get("enabled", True))
        samples = []
        for item in data.get("samples", []):
            snap = _snapshot(item)
            if snap is not None:
                samples.append(snap)
        self.samples = samples[-self.MAX_SAMPLES:]
        thr = data.get("thresholds")
        if isinstance(thr, dict):
            self.thresholds = self._sanitize_thresholds(thr)
            self.source = str(data.get("source", "auto")) if self.samples else "default"
        elif len(self.samples) >= 3:
            self.thresholds = self.compute_thresholds(self.samples)
            self.source = str(data.get("source", "auto"))
        try:
            self.updated_at = float(data["updated_at"]) if data.get("updated_at") is not None else None
        except (TypeError, ValueError):
            self.updated_at = None
        self._refresh_status()

    def save(self, force: bool = False):
        now = time.monotonic()
        if not force and now - self._last_save_wall < 1.0:
            return
        parent = os.path.dirname(os.path.abspath(self.path))
        os.makedirs(parent, exist_ok=True)
        data = {
            "version": 1,
            "enabled": bool(self.enabled),
            "source": self.source,
            "updated_at": self.updated_at,
            "thresholds": self.thresholds,
            "samples": self.samples[-self.MAX_SAMPLES:],
            "stats": self.sample_stats(),
        }
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, self.path)
        self._dirty = False
        self._last_save_wall = now

    def save_if_dirty(self):
        if self._dirty:
            self.save(force=True)

    def as_dict(self) -> dict:
        return {
            "enabled": bool(self.enabled),
            "thresholds": dict(self.thresholds),
            "samples": len(self.samples),
            "source": self.source,
            "path": self.path,
        }

    # ------------------------------------------------------------------ 阈值
    def _sanitize_thresholds(self, thr: dict) -> dict:
        out = dict(self.defaults)
        for k, (lo, hi) in THRESHOLD_BOUNDS.items():
            try:
                out[k] = round(_clamp(float(thr.get(k, out[k])), lo, hi), 3)
            except (TypeError, ValueError):
                pass
        if out["ratio_min"] >= out["ratio_max"] - 0.2:
            out["ratio_min"] = self.defaults["ratio_min"]
            out["ratio_max"] = self.defaults["ratio_max"]
        return out

    def compute_thresholds(self, samples: list[dict] | None = None) -> dict:
        """从个人样本分布计算阈值。结果只会在安全边界内，且不会比默认阈值更严格。"""
        samples = self.samples if samples is None else samples
        vals = [s for s in samples if _snapshot(s) is not None]
        if len(vals) < 3:
            return dict(self.defaults)
        r8 = np.array([float(s["r8"]) for s in vals], dtype=np.float64)
        r12 = np.array([float(s["r12"]) for s in vals], dtype=np.float64)
        ring = np.array([float(s["ring_ratio"]) for s in vals], dtype=np.float64)
        d48 = np.array([float(s["d48"]) for s in vals], dtype=np.float64)
        sep = np.array([float(s["sep_ratio"]) for s in vals], dtype=np.float64)
        ratio = r8 / np.maximum(r12, 1e-6)

        def pct(arr, q):
            return float(np.percentile(arr, q))

        raw = {
            "r8_min": pct(r8, 10) - 0.16,
            "r12_min": pct(r12, 10) - 0.15,
            "ring_max": pct(ring, 90) + 0.12,
            "d48_min": pct(d48, 10) - 0.10,
            "sep_min": pct(sep, 10) - 0.16,
            "ratio_min": pct(ratio, 5) - 0.10,
            "ratio_max": pct(ratio, 95) + 0.10,
        }
        out = {}
        for k, val in raw.items():
            lo, hi = THRESHOLD_BOUNDS[k]
            val = _clamp(val, lo, hi)
            # 只放宽不收紧：至少不比默认阈值更难触发
            if k.endswith("_min"):
                val = min(val, self.defaults[k])
            elif k == "ring_max":
                val = max(val, self.defaults[k])
            else:  # ratio_max
                val = max(val, self.defaults[k])
            out[k] = round(val, 3)
        if out["ratio_min"] >= out["ratio_max"] - 0.2:
            out["ratio_min"] = min(out["ratio_min"], self.defaults["ratio_min"])
            out["ratio_max"] = max(out["ratio_max"], self.defaults["ratio_max"])
        return out

    def sample_stats(self) -> dict:
        if not self.samples:
            return {}
        out = {"count": len(self.samples)}
        for k in ("r8", "r12", "ring_ratio", "d48", "sep_ratio"):
            arr = np.array([float(s[k]) for s in self.samples], dtype=np.float64)
            out[k] = {"mean": round(float(arr.mean()), 3),
                      "p10": round(float(np.percentile(arr, 10)), 3),
                      "p90": round(float(np.percentile(arr, 90)), 3)}
        return out

    def controller_thresholds(self) -> dict | None:
        return dict(self.thresholds) if self.enabled else None

    # ------------------------------------------------------------------ 启用/关闭/重置
    def _refresh_status(self):
        if not self.enabled:
            self.status = "自适应已关闭 · 使用默认阈值"
        elif self.samples:
            src = "手动校准" if self.source == "calibration" else "自动学习"
            self.status = f"已启用 · {len(self.samples)} 个样本（{src}）"
        else:
            self.status = "已启用 · 暂无样本（默认阈值）"

    def set_enabled(self, enabled: bool, save: bool = True) -> dict | None:
        self.enabled = bool(enabled)
        if not self.enabled and self.calibrating:
            self.cancel_calibration(save=False)
        self._refresh_status()
        if save:
            self._dirty = True
            self.save(force=True)
        return self.controller_thresholds()

    def reset(self):
        self.enabled = True
        self.thresholds = dict(self.defaults)
        self.samples = []
        self.source = "default"
        self.updated_at = None
        self.calibrating = False
        self.calib_samples = []
        self._since_calc = 0
        self._refresh_status()
        self.status = "已恢复默认阈值"
        self._dirty = True
        self.save(force=True)

    # ------------------------------------------------------------------ 手动校准
    def begin_calibration(self, now: float = 0.0):
        self.enabled = True
        self.calibrating = True
        self.calib_samples = []
        self.calib_start = float(now)
        self.status = "校准中 · 请比剪刀手并保持 1~2 秒"

    def cancel_calibration(self, save: bool = False):
        self.calibrating = False
        self.calib_samples = []
        self._refresh_status()
        if save:
            self.save(force=True)

    def calibration_progress(self) -> float:
        return max(0.0, min(1.0, len(self.calib_samples) / float(self.CALIB_TARGET)))

    @staticmethod
    def _looks_like_v(snap: dict) -> bool:
        """手动校准期间的候选帧过滤：比默认判定略宽，但仍要求是 V 形手型。"""
        if snap["r8"] < 1.10 or snap["r12"] < 1.05:
            return False
        if snap["ring_ratio"] > 0.80:
            return False
        if snap["d48"] < 0.40 or snap["sep_ratio"] < 1.08:
            return False
        ratio = snap["r8"] / max(snap["r12"], 1e-6)
        return 0.42 <= ratio <= 2.25

    # ------------------------------------------------------------------ 逐帧喂入
    def observe_frame(self, metrics, label: str, allowed: bool, has_hand: bool,
                      now: float, confirmed: bool = False) -> bool:
        """每帧调用；返回 True 表示控制器需要重新加载阈值。"""
        snap = _snapshot(metrics)
        if self.calibrating:
            if float(now) - self.calib_start > self.CALIB_TIMEOUT_S:
                self.calibrating = False
                self.calib_samples = []
                self._refresh_status()
                self.status = "校准超时 · 请重新开始"
                return False
            if has_hand and allowed and snap is not None and self._looks_like_v(snap):
                self.calib_samples.append(snap)
                if len(self.calib_samples) >= self.CALIB_TARGET:
                    self.samples = self.calib_samples[-self.MAX_SAMPLES:]
                    self.thresholds = self.compute_thresholds(self.samples)
                    self.source = "calibration"
                    self.updated_at = float(now)
                    self.calibrating = False
                    self.calib_samples = []
                    self._since_calc = 0
                    self._refresh_status()
                    self.status = f"校准完成 · 已应用个人阈值（{len(self.samples)} 样本）"
                    self._dirty = True
                    self.save(force=True)
                    return True
            return False

        # 自动学习：只收集内置标签明确为 Victory 且本次几何校验通过的帧
        if (self.enabled and allowed and has_hand and confirmed
                and snap is not None and self._auto_sample_ok(snap)):
            self.samples.append(snap)
            if len(self.samples) > self.MAX_SAMPLES:
                self.samples = self.samples[-self.MAX_SAMPLES:]
            self._since_calc += 1
            self._dirty = True
            self._refresh_status()
            if self._since_calc >= self.AUTO_RECOMPUTE_EVERY:
                self._since_calc = 0
                old = dict(self.thresholds)
                self.thresholds = self.compute_thresholds(self.samples)
                self.source = "auto"
                self.updated_at = float(now)
                self._refresh_status()
                self.save(force=True)
                return self.thresholds != old
            self.save()
        return False

    @staticmethod
    def _auto_sample_ok(snap: dict) -> bool:
        """自动学习样本的保守过滤，避免把边缘噪声带进个人分布。"""
        if snap["r8"] < 1.20 or snap["r12"] < 1.15:
            return False
        if snap["ring_ratio"] > 0.68 or snap["d48"] < 0.45 or snap["sep_ratio"] < 1.20:
            return False
        ratio = snap["r8"] / max(snap["r12"], 1e-6)
        return 0.45 <= ratio <= 2.15

    def summary(self) -> dict:
        return {
            "enabled": bool(self.enabled),
            "calibrating": bool(self.calibrating),
            "calib_progress": round(self.calibration_progress(), 3) if self.calibrating else 0.0,
            "calib_count": len(self.calib_samples),
            "calib_target": self.CALIB_TARGET,
            "sample_count": len(self.samples),
            "source": self.source,
            "thresholds": dict(self.thresholds),
            "status": self.status,
            "path": self.path,
        }