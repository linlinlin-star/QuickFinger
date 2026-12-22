# -*- coding: utf-8 -*-
"""端到端干跑对比：同一段视频，--no-zoom-gate（旧行为）vs 默认（几何校验）。"""
import json, os, subprocess, sys

ROOT = r"D:\Dwork\quickefiger\mediapipe_demo"
PY = os.path.join(ROOT, ".venv", "Scripts", "python.exe")
STATS = os.path.join(ROOT, "outputs", "dynamic_control_stats.json")
VIDEOS = [
    ("gesture_stream_input", os.path.join(ROOT, "assets", "gesture_stream_input.mp4")),
    ("thumb_up.mp4", os.path.join(ROOT, "..", "gesture_media", "videos", "thumb_up.mp4")),
    ("thumb_down.mp4", os.path.join(ROOT, "..", "gesture_media", "videos", "thumb_down.mp4")),
    ("dynamic_stream_input", os.path.join(ROOT, "assets", "dynamic_stream_input.mp4")),
]

out = {}
for name, path in VIDEOS:
    for gate in (False, True):
        cmd = [PY, "run_dynamic_control.py", "--source", path, "--no-show", "--fast", "--no-save"]
        if not gate:
            cmd.append("--no-zoom-gate")
        r = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace")
        if r.returncode != 0:
            print(name, gate, "FAILED rc=", r.returncode, r.stderr[-800:])
            continue
        j = json.load(open(STATS, encoding="utf-8"))
        c = j["controller"]
        z = [e for e in j["action_log"] if e.get("action") in ("zoom_in", "zoom_out", "zoom_end")]
        res = {
            "frames": j["frames"],
            "zoom_counts": c.get("zoom_counts"),
            "click_counts": c.get("click_counts"),
            "swipe_counts": c.get("swipe_counts"),
            "static_gesture": c.get("static_gesture"),
            "zoom_events": [(e["t"], e["action"], e.get("reason")) for e in z],
        }
        out.setdefault(name, {})["gate" if gate else "no_gate"] = res
        print(f"== {name}  gate={'ON ' if gate else 'OFF'}  frames={res['frames']}  zoom={res['zoom_counts']} "
              f"click={res['click_counts']} swipe={res['swipe_counts']} static={res['static_gesture']}")
        for t, a, why in res["zoom_events"]:
            print(f"     {t:6.2f} {a} {why or ''}")

json.dump(out, open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "dryrun_compare.json"), "w", encoding="utf-8"),
          ensure_ascii=False, indent=1)