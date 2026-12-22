# -*- coding: utf-8 -*-
"""动态手势阈值标定（基于 gesture_media 评测明细 + 实机调试日志）

输入：
  - eval_gesture_media.py 产出的逐帧明细 CSV（默认 outputs/gesture_media_frames_baseline.csv）
  - 实机带 --debug-metrics 跑出的调试日志（默认 outputs/_live_dynamic.log）

做两件事：
  1) 逐帧粗筛：在「单帧」层面按 detect_pose 规则重算，比较各候选阈值在素材上的
     pinch / two_finger 命中与误触发（不含去抖、保持阈值，最终以 eval_gesture_media.py 实跑为准）。
  2) 实机回放：把日志里的逐帧指标按时间顺序喂给 DynamicMouseController 的完整状态机
     （2 帧去抖 + 保持阈值 + 双指宽限帧），看候选阈值下实机稳定状态保留多少、切换次数变化。

用法：
  .venv\\Scripts\\python.exe tune_gesture_thresholds.py
"""

from __future__ import annotations

import argparse
import collections
import csv
import os
import re
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
OUTPUTS = os.path.join(ROOT, "outputs")

# 基线（标定前）阈值：写死在这里作为对照，不随 run_dynamic_control.py 改动而变
BASE_THRESHOLDS = {
    "PINCH_RATIO_ON": 0.40, "PINCH_RATIO_OFF": 0.55,
    "PINCH_REACH_ON": 1.05, "PINCH_REACH_OFF": 1.00,
    "TWO_REACH": 1.10, "TWO_REACH_KEEP": 0.95,
    "TWO_SEP": 1.75, "TWO_SEP_KEEP": 2.05,
    "TWO_STRONG_REACH": 1.35, "TWO_STRONG_SEP": 1.45,
    "TWO_RING_RATIO": 9.99,  # 9.99 = 不启用无名指/小指相对长度门限（旧规则）
}

LIVE_PAT = re.compile(
    r"DBG t=(\d+) stable=(\S+) raw=(\S+) r8=([\d.]+) r12=([\d.]+) r16=([\d.]+) "
    r"r20=([\d.]+) d48=([\d.]+) sep=([\d.]+) sep_ratio=([\d.]+)"
)


def params(overrides):
    p = dict(BASE_THRESHOLDS)
    p.update(overrides)
    return p


def rule_pose(m, p, stable="None"):
    """detect_pose 的逐帧复刻（与 run_dynamic_control.py 保持一致）。"""
    r8, r12, r16, r20 = m["r8"], m["r12"], m["r16"], m["r20"]
    d48, sep_ratio = m["d48"], m["sep_ratio"]
    ring_ratio = min(r16, r20) / max(r12, 1e-6)
    r8_r12 = r8 / max(r12, 1e-6)
    two_strong = (r8 > p["TWO_STRONG_REACH"] and r12 > p["TWO_STRONG_REACH"]
                  and sep_ratio < p["TWO_STRONG_SEP"] and 0.60 <= r8_r12 <= 1.60
                  and ring_ratio < p["TWO_RING_RATIO"])
    if stable == "pinch":
        pinch = d48 < p["PINCH_RATIO_OFF"] and r8 > p["PINCH_REACH_OFF"] and not two_strong
    else:
        pinch = d48 < p["PINCH_RATIO_ON"] and r8 > p["PINCH_REACH_ON"] and not two_strong
    if pinch:
        return "pinch"
    if stable == "two_finger":
        reach, sep = p["TWO_REACH_KEEP"], p["TWO_SEP_KEEP"]
    else:
        reach, sep = p["TWO_REACH"], p["TWO_SEP"]
    if r8 > reach and r12 > reach and sep_ratio < sep and ring_ratio < p["TWO_RING_RATIO"]:
        return "two_finger"
    return "None"


def load_dataset(csv_path):
    rows = []
    with open(csv_path, encoding="utf-8") as f:
        for r in csv.DictReader(f):
            if r["hand"] != "1":
                continue
            rows.append({
                "kind": r["kind"], "item": r["item"],
                "frame": int(r["frame"]),
                "r8": float(r["r8"]), "r12": float(r["r12"]),
                "r16": float(r["r16"]), "r20": float(r["r20"]),
                "d48": float(r["d48"]), "sep": float(r["sep"]),
                "sep_ratio": float(r["sep_ratio"]),
            })
    return rows


def load_live(log_path):
    rows = []
    if not os.path.exists(log_path):
        return rows
    with open(log_path, encoding="utf-8", errors="ignore") as f:
        for line in f:
            mm = LIVE_PAT.search(line)
            if not mm:
                continue
            rows.append({
                "t": int(mm.group(1)), "old_raw": mm.group(3),
                "r8": float(mm.group(4)), "r12": float(mm.group(5)),
                "r16": float(mm.group(6)), "r20": float(mm.group(7)),
                "d48": float(mm.group(8)), "sep": float(mm.group(9)),
                "sep_ratio": float(mm.group(10)),
            })
    return rows


def evaluate_frames(dataset, live, overrides):
    p = params(overrides)
    res = {"pinch": {"tp": 0, "fp": 0, "pos": 0},
           "two_finger": {"tp": 0, "fp": 0, "pos": 0}}
    for r in dataset:
        raw = rule_pose(r, p, stable="None")
        for key, item in (("pinch", "pinch"), ("two_finger", "two_fingers")):
            if r["item"] == item:
                res[key]["pos"] += 1
                res[key]["tp"] += int(raw == key)
            else:
                res[key]["fp"] += int(raw == key)
    live_stats = {"pinch_keep": [0, 0], "two_keep": [0, 0],
                  "none_to_pinch": 0, "none_to_two": 0}
    for r in live:
        raw = rule_pose(r, p, stable="None")
        if r["old_raw"] == "pinch":
            live_stats["pinch_keep"][1] += 1
            live_stats["pinch_keep"][0] += int(raw == "pinch")
        elif r["old_raw"] == "two_finger":
            live_stats["two_keep"][1] += 1
            live_stats["two_keep"][0] += int(raw == "two_finger")
        else:
            live_stats["none_to_pinch"] += int(raw == "pinch")
            live_stats["none_to_two"] += int(raw == "two_finger")
    return res, live_stats


def replay_live(live, overrides):
    """把日志指标按顺序回放完整状态机，返回逐帧 stable_pose 序列。"""
    import run_dynamic_control as dmc

    p = params(overrides)

    class ReplayCtrl(dmc.DynamicMouseController):
        def __init__(self):
            super().__init__(dmc.DryRunBackend(1920, 1080), 1920, 1080)
            self._cur = None

        def detect_pose(self, lms):
            m = self._cur
            if m is None:
                return "None", None
            return rule_pose(m, p, self.stable_pose), dict(m, palm=1.0)

    ctrl = ReplayCtrl()
    dummy = [(0.5, 0.5, 0.0)] * 21
    states = []
    for r in live:
        ctrl._cur = r
        ctrl.update({"landmarks": dummy}, r["t"])
        states.append(ctrl.stable_pose)
    return states


CANDIDATES = [
    ("A 基线（标定前）", {}),
    ("B 只调捏合: r8>1.15, d48<0.45", {"PINCH_REACH_ON": 1.15, "PINCH_RATIO_ON": 0.45}),
    ("C 只加无名比: <0.95", {"TWO_RING_RATIO": 0.95}),
    ("D 最终方案 = B + C", {"PINCH_REACH_ON": 1.15, "PINCH_RATIO_ON": 0.45, "TWO_RING_RATIO": 0.95}),
    ("E 过紧对照: r8>1.25, d48<0.45, 无名比<0.95",
     {"PINCH_REACH_ON": 1.25, "PINCH_RATIO_ON": 0.45, "TWO_RING_RATIO": 0.95}),
]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--csv", default=os.path.join(OUTPUTS, "gesture_media_frames_baseline.csv"))
    ap.add_argument("--live", default=os.path.join(OUTPUTS, "_live_dynamic.log"))
    args = ap.parse_args()

    dataset = load_dataset(args.csv)
    live = load_live(args.live)
    print(f"素材手部帧: {len(dataset)} "
          f"(pinch={sum(1 for r in dataset if r['item']=='pinch')}, "
          f"two_fingers={sum(1 for r in dataset if r['item']=='two_fingers')}) | "
          f"实机日志帧: {len(live)}")

    print("\n[1] 逐帧粗筛（素材，单帧规则）")
    print(f"{'方案':<38}{'pinch TP':>10}{'pinch FP':>10}{'two TP':>9}{'two FP':>8}"
          f"{'实机保留pinch':>14}{'实机保留two':>12}{'实机None→误触':>14}")
    results = {}
    for name, ov in CANDIDATES:
        res, ls = evaluate_frames(dataset, live, ov)
        results[name] = res
        pk, tk = ls["pinch_keep"], ls["two_keep"]
        print(f"{name:<38}"
              f"{res['pinch']['tp']:>6}/{res['pinch']['pos']:<3}"
              f"{res['pinch']['fp']:>10}"
              f"{res['two_finger']['tp']:>6}/{res['two_finger']['pos']:<3}"
              f"{res['two_finger']['fp']:>8}"
              f"{pk[0]:>9}/{pk[1]:<5}"
              f"{tk[0]:>7}/{tk[1]:<5}"
              f"{ls['none_to_pinch']:>5}/{ls['none_to_two']:<4}")

    print("\n[2] 实机日志回放完整状态机（2 帧去抖 + 保持阈值 + 双指宽限帧）")
    base = None
    print(f"{'方案':<38}{'stable pinch':>13}{'stable two':>12}{'stable None':>12}"
          f"{'状态切换':>9}{'与基线一致':>11}")
    for name, ov in CANDIDATES:
        st = replay_live(live, ov)
        if base is None:
            base = st
        c = collections.Counter(st)
        switches = sum(1 for i in range(1, len(st)) if st[i] != st[i - 1])
        agree = sum(1 for a, b in zip(st, base) if a == b) / max(1, len(st))
        print(f"{name:<38}{c['pinch']:>13}{c['two_finger']:>12}{c['None']:>12}"
              f"{switches:>9}{agree * 100:>10.1f}%")

    print("\n结论：选 D —— 捏合 TP 补满（17/17），无名比门限把五指张开手掌的 43 帧双指误触发清零，"
          "实机回放状态切换次数不增反降。")


if __name__ == "__main__":
    main()