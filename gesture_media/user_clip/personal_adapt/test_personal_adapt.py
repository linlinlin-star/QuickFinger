# -*- coding: utf-8 -*-
"""个人化自适应（Victory 几何阈值）+ 黑色控制面板：离线测试（不依赖摄像头/图片素材）。"""

import os
import shutil
import sys
import tempfile

import cv2

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))
ROOT = os.path.join(REPO, "mediapipe_demo")
sys.path.insert(0, ROOT)
os.chdir(ROOT)

import control_panel as cp          # noqa: E402
import personal_adapt as pa         # noqa: E402
import run_dynamic_control as dmc   # noqa: E402

FAILS = []


def check(tid, name, ok, detail=""):
    print(f"  {'PASS' if ok else 'FAIL'} {tid} {name}" + (f" | {detail}" if detail else ""))
    if not ok:
        FAILS.append(f"{tid} {name}")


def make_ctrl():
    backend = dmc.DryRunBackend(1920, 1080)
    ctrl = dmc.DynamicMouseController(backend, 1920, 1080)
    ctrl.set_frame_size(960, 540)
    return backend, ctrl


WEAK_V = {"r8": 1.32, "r12": 1.23, "ring_ratio": 0.58, "d48": 0.55, "sep_ratio": 1.30}
GOOD_V = {"r8": 1.42, "r12": 1.32, "ring_ratio": 0.50, "d48": 0.64, "sep_ratio": 1.46}


def main():
    tmp = tempfile.mkdtemp(prefix="qf_personal_adapt_")
    try:
        print("== T1 默认阈值对齐 ==")
        _, ctrl = make_ctrl()
        tuner0 = pa.VictoryPersonalTuner(os.path.join(tmp, "t0.json"), defaults=ctrl.base_victory_thresholds())
        check("T1", "默认阈值与控制器一致",
              tuner0.thresholds == ctrl.victory_thresholds == dmc.DynamicMouseController.base_victory_thresholds(ctrl),
              str(tuner0.thresholds))

        print("== T2 手动校准（面板按钮 → 每帧喂入 → 阈值放宽 → 生效/持久化） ==")
        tuning_path = os.path.join(tmp, "personal.json")
        settings_path = os.path.join(tmp, "settings.json")
        settings = cp.UserSettings(settings_path)
        _, ctrl = make_ctrl()
        tuner = pa.VictoryPersonalTuner(tuning_path, defaults=ctrl.base_victory_thresholds())
        ctrl.adaptive_tuner = tuner
        ctrl.set_victory_thresholds(tuner.controller_thresholds())
        panel = cp.ControlPanel(ctrl, settings, tuner, control_enabled=True)
        check("T2a", "弱 V 默认几何不通过", not ctrl._victory_geometry(WEAK_V))
        btn = panel._button_rects["calibrate"]
        panel.on_mouse(cv2.EVENT_LBUTTONDOWN, (btn[0] + btn[2]) // 2, (btn[1] + btn[3]) // 2, 1, None)
        panel.on_mouse(cv2.EVENT_LBUTTONUP, (btn[0] + btn[2]) // 2, (btn[1] + btn[3]) // 2, 0, None)
        check("T2b", "点击“开始个人校准”进入校准", tuner.calibrating)
        progress_seen = None
        for i in range(tuner.CALIB_TARGET):
            ctrl.metrics = dict(WEAK_V)
            ctrl.clock = i * 0.03
            ctrl._update_static({"gesture": "None", "score": 0.0, "landmarks": [()]}, i * 0.03, allowed=True)
            if i == 9:
                progress_seen = tuner.calibration_progress()
        check("T2c", "校准进度按帧推进", abs((progress_seen or 0.0) - 10 / 24.0) < 1e-6, f"p={progress_seen}")
        check("T2d", "24 帧后校准完成", (not tuner.calibrating) and len(tuner.samples) == tuner.CALIB_TARGET)
        thr = tuner.thresholds
        check("T2e", "个人阈值放宽（只放宽不收紧）",
              thr["r8_min"] < 1.35 and thr["r12_min"] < 1.25 and thr["ring_max"] > 0.55
              and thr["d48_min"] < 0.60 and thr["sep_min"] < 1.40, str(thr))
        check("T2f", "控制器已实时应用个人阈值", ctrl.victory_thresholds == thr)
        check("T2g", "应用后弱 V 可通过几何校验", ctrl._victory_geometry(WEAK_V))
        check("T2h", "阈值已保存到文件", os.path.isfile(tuning_path))
        tuner_reload = pa.VictoryPersonalTuner(tuning_path, defaults=ctrl.base_victory_thresholds())
        check("T2i", "重新加载恢复个人阈值/样本",
              tuner_reload.thresholds == thr and len(tuner_reload.samples) == tuner.CALIB_TARGET,
              f"source={tuner_reload.source}")
        check("T2j", "安全边界内（不越界）",
              all(pa.THRESHOLD_BOUNDS[k][0] - 1e-9 <= thr[k] <= pa.THRESHOLD_BOUNDS[k][1] + 1e-9
                  for k in pa.THRESHOLD_BOUNDS))

        print("== T3 自动学习（累计 24 个确认样本重算并应用） ==")
        auto_path = os.path.join(tmp, "auto.json")
        tuner_a = pa.VictoryPersonalTuner(auto_path, defaults=ctrl.base_victory_thresholds())
        _, ctrl_a = make_ctrl()
        ctrl_a.adaptive_tuner = tuner_a
        ctrl_a.set_victory_thresholds(tuner_a.controller_thresholds())
        for i in range(24):
            ctrl_a.metrics = dict(GOOD_V)
            ctrl_a.clock = i * 0.04
            ctrl_a._update_static({"gesture": "Victory", "score": 0.9, "landmarks": [()]}, i * 0.04, allowed=True)
        summ = tuner_a.summary()
        check("T3a", "自动收集 24 个样本", summ["sample_count"] == 24, str(summ["sample_count"]))
        check("T3b", "状态样本数与样本数一致", "24 个样本" in summ["status"], summ["status"])
        check("T3c", "自动重算阈值并生效",
              summ["source"] == "auto" and ctrl_a.victory_thresholds == summ["thresholds"]
              and summ["thresholds"]["r8_min"] < 1.35 and summ["thresholds"]["ring_max"] > 0.55,
              str(summ["thresholds"]))
        check("T3d", "自动学习文件已持久化", os.path.isfile(auto_path))

        print("== T4 面板交互：滑块 / 开关 / 自适应 / 重置 / 渲染 ==")
        p2 = os.path.join(tmp, "ui_tuning.json")
        s2 = os.path.join(tmp, "ui_settings.json")
        settings2 = cp.UserSettings(s2)
        _, ctrl2 = make_ctrl()
        tuner2 = pa.VictoryPersonalTuner(p2, defaults=ctrl2.base_victory_thresholds())
        ctrl2.adaptive_tuner = tuner2
        ctrl2.set_victory_thresholds(tuner2.controller_thresholds())
        panel2 = cp.ControlPanel(ctrl2, settings2, tuner2, control_enabled=False)
        img = panel2.render(force=True)
        check("T4a", "面板渲染尺寸/黑色主题",
              img.shape == (cp.PANEL_H, cp.PANEL_W, 3) and float(img.mean()) < 60.0,
              f"shape={img.shape} mean={float(img.mean()):.1f}")
        row = panel2._slider_rows["gain"]
        x80 = cp.SLIDER_X0 + int((cp.SLIDER_X1 - cp.SLIDER_X0) * 0.8)
        panel2.on_mouse(cv2.EVENT_LBUTTONDOWN, x80, row["track_y"], 1, None)
        panel2.on_mouse(cv2.EVENT_LBUTTONUP, x80, row["track_y"], 0, None)
        check("T4b", "拖拽灵敏度滑块实时生效并保存",
              abs(ctrl2.gain - 2.50) < 1e-6 and abs(settings2.get("gain") - 2.50) < 1e-6
              and abs(cp.UserSettings(s2).get("gain") - 2.50) < 1e-6,
              f"gain={ctrl2.gain}")
        # 滚轮步数（整数滑块）
        row_s = panel2._slider_rows["swipe_steps"]
        xh = cp.SLIDER_X0 + int((cp.SLIDER_X1 - cp.SLIDER_X0) * 0.9)
        panel2.on_mouse(cv2.EVENT_LBUTTONDOWN, xh, row_s["track_y"], 1, None)
        panel2.on_mouse(cv2.EVENT_LBUTTONUP, xh, row_s["track_y"], 0, None)
        check("T4c", "滚动步数滑块取整生效", ctrl2.swipe_steps == settings2.get("swipe_steps") == 9,
              f"steps={ctrl2.swipe_steps}")
        # 手势开关
        tr = panel2._toggle_rects["five_pinch_enabled"]
        before_fp = ctrl2.FIVE_PINCH_ENABLED
        panel2.on_mouse(cv2.EVENT_LBUTTONDOWN, (tr[0] + tr[2]) // 2, (tr[1] + tr[3]) // 2, 1, None)
        panel2.on_mouse(cv2.EVENT_LBUTTONUP, (tr[0] + tr[2]) // 2, (tr[1] + tr[3]) // 2, 0, None)
        check("T4d", "五指捏合开关实时生效",
              ctrl2.FIVE_PINCH_ENABLED is (not before_fp)
              and settings2.get("five_pinch_enabled") is (not before_fp))
        panel2.on_mouse(cv2.EVENT_LBUTTONDOWN, (tr[0] + tr[2]) // 2, (tr[1] + tr[3]) // 2, 1, None)
        panel2.on_mouse(cv2.EVENT_LBUTTONUP, (tr[0] + tr[2]) // 2, (tr[1] + tr[3]) // 2, 0, None)
        # 自适应开关
        sw = panel2._adaptive_switch_rect
        panel2.on_mouse(cv2.EVENT_LBUTTONDOWN, (sw[0] + sw[2]) // 2, (sw[1] + sw[3]) // 2, 1, None)
        panel2.on_mouse(cv2.EVENT_LBUTTONUP, (sw[0] + sw[2]) // 2, (sw[1] + sw[3]) // 2, 0, None)
        off_ok = (not tuner2.enabled) and ctrl2.victory_thresholds == ctrl2.base_victory_thresholds()
        panel2.on_mouse(cv2.EVENT_LBUTTONDOWN, (sw[0] + sw[2]) // 2, (sw[1] + sw[3]) // 2, 1, None)
        panel2.on_mouse(cv2.EVENT_LBUTTONUP, (sw[0] + sw[2]) // 2, (sw[1] + sw[3]) // 2, 0, None)
        check("T4e", "自适应开关关闭回默认/开启恢复", off_ok and tuner2.enabled)
        # 重置默认
        tuner2.samples = [dict(GOOD_V)] * 5
        tuner2.thresholds = {"r8_min": 1.16, "r12_min": 1.08, "ring_max": 0.66,
                             "d48_min": 0.45, "sep_min": 1.15, "ratio_min": 0.55, "ratio_max": 1.8}
        ctrl2.set_victory_thresholds(tuner2.thresholds)
        rb = panel2._button_rects["reset_adaptive"]
        panel2.on_mouse(cv2.EVENT_LBUTTONDOWN, (rb[0] + rb[2]) // 2, (rb[1] + rb[3]) // 2, 1, None)
        panel2.on_mouse(cv2.EVENT_LBUTTONUP, (rb[0] + rb[2]) // 2, (rb[1] + rb[3]) // 2, 0, None)
        check("T4f", "重置默认清空样本并恢复默认阈值",
              (not tuner2.samples) and tuner2.thresholds == ctrl2.base_victory_thresholds()
              and ctrl2.victory_thresholds == ctrl2.base_victory_thresholds())
        img2 = panel2.render(force=True)
        check("T4g", "参数变化后面板重绘", img2.shape == img.shape and not (img2 == img).all())

        print("== T5 旧 CLI/默认构造兼容 ==")
        _, ctrl3 = make_ctrl()
        check("T5a", "控制器默认 gain/deadzone 不变",
              abs(ctrl3.gain - 1.25) < 1e-9 and abs(ctrl3.deadzone - 0.0003) < 1e-9)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print("\n===== 汇总 =====")
    if FAILS:
        print("FAILS:", FAILS)
        return 1
    print("FAILS: 无（全部通过）")
    return 0


if __name__ == "__main__":
    sys.exit(main())