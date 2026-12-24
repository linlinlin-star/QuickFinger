# -*- coding: utf-8 -*-
"""捏合松开（拇指+食指分开）后状态残留修复的仿真测试。

背景：实机日志（2026-12-24 14:38 与后续带 d48_iso 的会话）显示
  - raw=pinch 里约 9.5% 的帧 d48 已在 0.45~0.55（手指明显分开仍在滞回带内）；
  - 松开时 raw 在 None / two_finger 之间逐帧交替，旧去抖按“精确标签连续 2 帧”计数永远凑不齐；
  - 用户“松开”的实际姿态（食指伸直+拇指张开悬停）：d48≈0.41 仍 < 进入门限 0.45，但各向同性
    d48_iso≈0.52~0.58，恰好压在旧保持阈值 0.55 上，导致退出后又被锁回捏合。
修复（run_dynamic_control.py）：
  1) 捏合距离改用各向同性 d48_iso（x*宽高比），消除 16:9 下横向分开被压缩 9/16；
  2) 进入：d48 < 0.45 且 d48_iso < PINCH_RATIO_ON_ISO(0.45)；保持：d48_iso < PINCH_RATIO_OFF(0.50)
     （实机真捏合 d48_iso p99≈0.31/最大 0.35、素材最大 0.41；松开悬停 0.52~0.58，阈值落在空带）；
  3) 退出捏合按二值去抖：连续 2 帧 raw != "pinch" 且 d48_iso >= PINCH_RATIO_OFF 即退出
     （None/two_finger 怎样交替都累计；d48_iso 仍小的两位数抖动不计数，不打断真捏合）。

本测试用 gesture_media 图片关键点拼时间序列喂 DynamicMouseController.update()，验证：
  T1 捏合稳定进入并可移动指针（基线）
  T2 松开时 raw 在 None/two_finger 间交替 → 连续第 2 帧非捏合就退出，不再卡 pinch（核心回归）
  T3 松开后鼠标不再移动（第 1 帧非捏合就停）
  T4 捏合中单帧抖动（非捏合 1 帧）不会误退
  T5 松开后稳定双指 3 帧仍能正常进入 two_finger
  T6 d48_iso 为各向同性距离（960x540 下与手算一致；张开手掌 iso > d48）
  T6b 真捏合中 raw 被 two_strong 判成 two_finger（指尖仍靠拢）2 帧不误退 pinch
  T8 实机“松开悬停位”（d48<0.45 但 d48_iso≈0.54）：2 帧内退出 pinch，且之后 10 帧不会重新锁回
  T9 滞回带（d48_iso≈0.47，介于进入 0.45 与保持 0.50 之间）：保持期不误退，退出后不重新进入
"""
import os, sys, json, math

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))
ROOT = os.path.join(REPO, "mediapipe_demo")
sys.path.insert(0, ROOT)
os.chdir(ROOT)

import run_dynamic_control as dmc

FIXTURE = os.path.join(REPO, "gesture_media", "user_clip", "fixtures", "landmarks.json")
PINCH_FIXTURE = os.path.join(HERE, "pinch_fixture.json")
FPS = 30.0
W, H = 960, 540
SW, SH = 2560, 1440
IMG_NAMES = ("open_palm", "two_fingers")


def load_fixture():
    """open_palm / two_fingers：960x540 letterbox 图上的 (x, y, z) 归一化关键点；
    pinch：pinch.mp4 第 10 帧（480x268，aspect≈1.79，与 16:9 相差 <1%）的真实关键点。"""
    with open(FIXTURE, encoding="utf-8") as f:
        data = json.load(f)["letterbox_960x540"]
    out = {n: [tuple(p) for p in data[n]] for n in IMG_NAMES}
    with open(PINCH_FIXTURE, encoding="utf-8") as f:
        out["pinch"] = [tuple(p) for p in json.load(f)["landmarks"]]
    return out


class Seq:
    def __init__(self):
        self.backend = dmc.DryRunBackend(SW, SH)
        self.ctrl = dmc.DynamicMouseController(self.backend, SW, SH)
        self.ctrl.FIVE_PINCH_ENABLED = False   # pinch.jpg 回到旧行为 raw=pinch
        self.ctrl.set_frame_size(W, H)
        self.t = 0.0
        self.log = []

    def feed(self, lms, n=1, dx=0.0, dy=0.0, gesture="None"):
        for i in range(1, n + 1):
            lm = ([(x + dx * i, y + dy * i, z) for x, y, z in lms] if lms is not None else None)
            info = {"gesture": gesture, "score": 0.0, "landmarks": lm}
            self.ctrl.update(info, int(round(self.t * 1000)))
            self.log.append({"t": round(self.t, 3), "raw": self.ctrl.raw_pose,
                             "stable": self.ctrl.stable_pose,
                             "x": round(self.ctrl.x, 1), "y": round(self.ctrl.y, 1)})
            self.t += 1.0 / FPS


def acts(ctrl, name):
    return [a for a in ctrl.action_log if a["action"] == name]


def thumb_scaled(lms, target_iso):
    """把拇指尖 lms[4] 沿 [8]→[4] 方向移到指定的各向同性 d48_iso（其余关键点不变），
    用于复现实机“松开悬停位”（d48 仍小、d48_iso 偏大）与滞回带手型。"""
    c = dmc.DynamicMouseController(dmc.DryRunBackend(SW, SH), SW, SH)
    c.set_frame_size(W, H)
    _, m0 = c.detect_pose(lms)
    t = target_iso / max(m0["d48_iso"], 1e-6)
    out = [list(p) for p in lms]
    out[4] = [lms[8][0] + t * (lms[4][0] - lms[8][0]),
              lms[8][1] + t * (lms[4][1] - lms[8][1]),
              lms[4][2]]
    return [tuple(p) for p in out]


fails = []


def check(name, cond, detail=""):
    print(("  PASS " if cond else "  FAIL ") + name + (" | " + detail if detail else ""))
    if not cond:
        fails.append(name)


def main():
    LM = load_fixture()

    # ---- T1: 捏合稳定进入并可移动指针 ----
    s = Seq()
    s.feed(LM["pinch"], 10)
    check("T1 捏合稳定进入 pinch", s.ctrl.stable_pose == "pinch",
          f"stable={s.ctrl.stable_pose} raw={s.ctrl.raw_pose}")
    x0 = s.ctrl.x
    s.feed(LM["pinch"], 10, dx=0.01)
    check("T1b 捏合中指针跟手移动", s.ctrl.x - x0 > 50, f"dx={s.ctrl.x - x0:.1f}px")

    # ---- T2: 松开时 raw 在 None / two_finger 间逐帧交替 → 连续 2 帧非捏合即退出 ----
    s = Seq()
    s.feed(LM["pinch"], 10)
    assert s.ctrl.stable_pose == "pinch"
    s.feed(LM["open_palm"], 1)    # raw=None（第 1 帧非捏合：stable 仍 pinch，属 2 帧去抖）
    mid = s.ctrl.stable_pose
    s.feed(LM["two_fingers"], 1)  # raw=two_finger（第 2 帧非捏合：旧逻辑标签不连续会卡住）
    after = s.ctrl.stable_pose
    check("T2 松开抖动(open_palm→two_fingers)后第 2 帧退出 pinch",
          mid == "pinch" and after == "None",
          f"第1帧stable={mid} 第2帧stable={after} raw={s.ctrl.raw_pose}")
    # 继续交替抖动 4 帧：不能回到 pinch，也不该误进 two_finger
    seq = [("open_palm", "None"), ("two_fingers", "None")] * 2
    bad = []
    for name, _ in seq:
        s.feed(LM[name], 1)
        if s.ctrl.stable_pose != "None":
            bad.append((name, s.ctrl.raw_pose, s.ctrl.stable_pose))
    check("T2b 持续交替抖动也不会再回到 pinch", not bad, str(bad))
    # 旧逻辑对照：按“精确标签连续 2 帧”计数在这段序列上永远凑不齐（None,two_finger 交替），
    # 断言修复后动作日志里 pinch_end 已记录且只记录 1 次
    pe = acts(s.ctrl, "pinch_end")
    check("T2c 只触发一次 pinch_end", len(pe) == 1, f"pinch_end={len(pe)}")

    # ---- T3: 松开后鼠标不再移动（第 1 帧非捏合就停） ----
    s = Seq()
    s.feed(LM["pinch"], 10, dx=0.01)
    s.feed(LM["open_palm"], 1, dx=0.01)
    x_rel = s.ctrl.x
    s.feed(LM["two_fingers"], 3, dx=0.01)
    s.feed(LM["open_palm"], 2, dx=0.01)
    check("T3 松开第 1 帧起指针不再移动", abs(s.ctrl.x - x_rel) < 0.01,
          f"x释放后={s.ctrl.x - x_rel:.3f}px")

    # ---- T4: 捏合中单帧非捏合不误退 ----
    s = Seq()
    s.feed(LM["pinch"], 10)
    s.feed(LM["open_palm"], 1)
    s.feed(LM["pinch"], 3)
    check("T4 捏合中单帧抖动不退出", s.ctrl.stable_pose == "pinch"
          and len(acts(s.ctrl, "pinch_end")) == 0,
          f"stable={s.ctrl.stable_pose} pinch_end={len(acts(s.ctrl, 'pinch_end'))}")

    # ---- T5: 松开后稳定双指 3 帧正常进入 two_finger ----
    s = Seq()
    s.feed(LM["pinch"], 10)
    s.feed(LM["two_fingers"], 5)
    check("T5 松开后稳定双指仍能进入 two_finger", s.ctrl.stable_pose == "two_finger",
          f"stable={s.ctrl.stable_pose} raw={s.ctrl.raw_pose}")

    # ---- T6b: 真捏合中段 raw 变 two_finger 但指尖仍靠拢（two_strong 误触发）→ 不退出 ----
    s = Seq()
    s.feed(LM["pinch"], 8)
    orig_detect = s.ctrl.detect_pose
    # 模拟：raw 连续 2 帧被 two_strong 判成 two_finger，但 d48_iso=0.30 仍小于松开阈值 0.55
    # （旧逻辑 two_finger 需连续 3 帧才切入、保持 pinch；新逻辑 d48_iso 未过阈值不计数，行为一致）
    s.ctrl.detect_pose = lambda lms: ("two_finger", {"d48_iso": 0.30, "d48": 0.20})
    s.feed(LM["pinch"], 2)
    mid_t7 = s.ctrl.stable_pose
    s.ctrl.detect_pose = orig_detect
    s.feed(LM["pinch"], 3)
    check("T6b 指尖仍靠拢时 raw=two_finger 2 帧不退出 pinch",
          mid_t7 == "pinch" and s.ctrl.stable_pose == "pinch",
          f"after_two_finger={mid_t7} 恢复后={s.ctrl.stable_pose}")

    # ---- T7: d48_iso 各向同性（960x540，asp=16/9） ----
    ctrl = dmc.DynamicMouseController(dmc.DryRunBackend(SW, SH), SW, SH)
    ctrl.set_frame_size(W, H)
    lm = LM["open_palm"]
    raw, m = ctrl.detect_pose(lm)
    asp = W / H
    palm_iso = math.hypot((lm[0][0] - lm[9][0]) * asp, lm[0][1] - lm[9][1])
    expect = math.hypot((lm[4][0] - lm[8][0]) * asp, lm[4][1] - lm[8][1]) / palm_iso
    check("T6 d48_iso 与各向同性手算一致", abs(m["d48_iso"] - expect) < 1e-9,
          f"d48_iso={m['d48_iso']:.4f} expect={expect:.4f}")
    check("T6c 张开手掌 d48_iso > d48（横向分量被 16:9 放大）",
          m["d48_iso"] > m["d48"] + 0.1,
          f"d48={m['d48']:.3f} d48_iso={m['d48_iso']:.3f}")

    # ---- T8: 实机“松开悬停位”（d48<0.45 但 d48_iso≈0.54）→ 2 帧退出且不再锁回 pinch ----
    C = dmc.DynamicMouseController
    hover = thumb_scaled(LM["open_palm"], 0.54)
    s = Seq()
    s.feed(LM["pinch"], 10)
    assert s.ctrl.stable_pose == "pinch"
    _, mh = s.ctrl.detect_pose(hover)
    check("T8a 悬停位 d48<进入门限 而 d48_iso 超过保持阈值",
          mh["d48"] < C.PINCH_RATIO_ON and mh["d48_iso"] > C.PINCH_RATIO_OFF,
          f"d48={mh['d48']:.3f} d48_iso={mh['d48_iso']:.3f}")
    s.feed(hover, 2)
    after2 = s.ctrl.stable_pose
    s.feed(hover, 10)
    check("T8b 松开悬停位 2 帧退出 pinch 且之后 10 帧不重新锁回",
          after2 == "None" and s.ctrl.stable_pose == "None"
          and len(acts(s.ctrl, "pinch_end")) == 1 and s.ctrl.raw_pose == "None",
          f"2帧后={after2} 12帧后={s.ctrl.stable_pose} raw={s.ctrl.raw_pose} "
          f"pinch_end={len(acts(s.ctrl, 'pinch_end'))}")

    # ---- T9: 滞回带（0.45 < d48_iso≈0.47 < 0.50）：保持期不误退，退出后不重新进入 ----
    band = thumb_scaled(LM["pinch"], 0.47)
    s = Seq()
    s.feed(LM["pinch"], 10)
    _, mb = s.ctrl.detect_pose(band)
    s.feed(band, 5)
    check("T9a 滞回带内保持期不误退（iso 0.47 < 保持阈值 0.50）",
          s.ctrl.stable_pose == "pinch" and len(acts(s.ctrl, "pinch_end")) == 0,
          f"iso={mb['d48_iso']:.3f} stable={s.ctrl.stable_pose} raw={s.ctrl.raw_pose}")
    s.feed(hover, 3)
    b_after = s.ctrl.stable_pose
    s.feed(band, 6)
    check("T9b 滞回带手型在退出后不会重新进入 pinch（进入需 iso < 0.45）",
          b_after == "None" and s.ctrl.stable_pose == "None" and s.ctrl.raw_pose == "None",
          f"退出后={b_after} 再喂滞回带6帧={s.ctrl.stable_pose} raw={s.ctrl.raw_pose}")

    print("\n===== 汇总 =====")
    print("FAILS:", fails if fails else "无（全部通过）")
    with open(os.path.join(HERE, "test_pinch_release_result.json"), "w", encoding="utf-8") as f:
        json.dump({"fails": fails}, f, ensure_ascii=False, indent=2)
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()