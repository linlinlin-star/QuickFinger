# -*- coding: utf-8 -*-
"""自定义手势正式接入测试：录制采集、模板持久化、防误触锁存、控制器互斥与映射面板交互。

不依赖摄像头与个人图片素材：手势几何来自仓库内 fixture（landmarks.json）+ 几何变换，
在本地与 GitHub Actions Windows runner 均可直接运行。
"""
import json
import math
import os
import re
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))
ROOT = os.path.join(REPO, "mediapipe_demo")
sys.path.insert(0, ROOT)
os.chdir(ROOT)

import numpy as np

import custom_gestures as cg
from custom_gesture_runtime import (
    CUSTOM_GESTURE_ACTIONS,
    MAX_CUSTOM_GESTURES,
    CustomGestureRuntime,
    RecordingSession,
    custom_action_label,
    custom_name_display,
    custom_toast_zh,
)
import run_dynamic_control as dmc
from control_panel import UserSettings
from i18n import tr, tr_toast
from mapping_panel import (
    BOTTOM_LINE_Y,
    CUSTOM_RECORD_RECT,
    MAP_H,
    MAP_W,
    MappingPanel,
    TAB_BUILTIN,
    TAB_BUILTIN_RECT,
    TAB_CUSTOM,
    TAB_CUSTOM_RECT,
)

FIXTURE_PATH = os.path.join(REPO, "gesture_media", "user_clip", "fixtures", "landmarks.json")
ICON_DIR = os.path.join(ROOT, "assets", "gesture_icons")
OUT_DIR = os.path.join(ROOT, "outputs")

RESULTS = []
FAILS = []


def check(cid, name, ok, detail=""):
    ok = bool(ok)
    RESULTS.append({"id": cid, "name": name, "ok": ok, "detail": str(detail or "")})
    if not ok:
        FAILS.append(cid)
        print(f"[FAIL] {cid} {name} {detail}")
    else:
        print(f"[PASS] {cid} {name}")


def load_fixture():
    with open(FIXTURE_PATH, encoding="utf-8") as f:
        data = json.load(f)["letterbox_960x540"]
    return {k: [tuple(p) for p in v] for k, v in data.items()}


def transform_lms(lms, angle_deg=0.0, scale=1.0, mirror=False, tx=0.0, ty=0.0):
    """绕手腕 (lms[0]) 做旋转 / 镜像 / 缩放 / 平移，返回 3 元组关键点。"""
    wx, wy = lms[0][0], lms[0][1]
    th = math.radians(angle_deg)
    c, s = math.cos(th), math.sin(th)
    out = []
    for x, y, z in lms:
        dx, dy = (x - wx) * scale, (y - wy) * scale
        if mirror:
            dx = -dx
        rx = dx * c - dy * s
        ry = dx * s + dy * c
        out.append((wx + rx + tx, wy + ry + ty, z * scale))
    return out


def has_cjk(text: str) -> bool:
    return bool(re.search(r"[\u4e00-\u9fff]", str(text or "")))


def center_of(rect):
    return ((rect[0] + rect[2]) / 2.0, (rect[1] + rect[3]) / 2.0)


def main():
    tmp = tempfile.mkdtemp(prefix="qf_custom_test_")
    fix = load_fixture()
    feat = {k: cg.landmark_features(v) for k, v in fix.items()}
    assets_store = os.path.join(ROOT, "assets", "custom_gestures.json")
    assets_store_existed_before = os.path.exists(assets_store)

    try:
        # ---------------- CG1 特征与几何变换不变性 ----------------
        f_base = feat["pinch"]
        dists_rot = [cg.feature_distance(f_base, cg.landmark_features(transform_lms(fix["pinch"], angle_deg=a)))
                     for a in (15, -40, 75, -130, 170)]
        dists_scale = [cg.feature_distance(f_base, cg.landmark_features(transform_lms(fix["pinch"], scale=s)))
                       for s in (0.55, 0.8, 1.6, 2.4)]
        dist_mirror = cg.feature_distance(
            f_base, cg.landmark_features(transform_lms(fix["pinch"], mirror=True)))
        check("CG1a", "landmark_features 输出 42 维且不同手型特征距离远大于阈值",
              len(f_base) == cg.FEATURE_DIM and all(cg.feature_distance(feat["pinch"], feat[k]) > 0.30
                                                    for k in ("open_palm", "victory", "thumb_up")),
              str(dists_rot))
        check("CG1b", "自定义特征对旋转 / 尺度 / 镜像保持稳健（均远小于匹配阈值 0.14）",
              max(dists_rot) < 0.04 and max(dists_scale) < 0.04 and dist_mirror < 0.05,
              f"rot_max={max(dists_rot):.4f} scale_max={max(dists_scale):.4f} mirror={dist_mirror:.4f}")

        # ---------------- CG2 RecordingSession 采集状态机 ----------------
        rs1 = RecordingSession(required_frames=10, max_dev=0.085)
        steady = transform_lms(fix["closed_fist"], scale=1.002)
        for i in range(9):
            inf = rs1.feed(steady)
        check("CG2a", "未满 10 帧不完成录制（9 帧仍为采集中，不产生模板）",
              rs1.status == "collecting" and rs1.result_feature is None and inf["pct"] == 90)
        inf_done = rs1.feed(steady)
        check("CG2b", "第 10 帧稳定保持后自动完成并输出 42 维平均模板",
              rs1.status == "done" and inf_done["pct"] == 100
              and inf_done["feature"] is not None and len(inf_done["feature"]) == 42)

        rs_jit = RecordingSession(required_frames=10, max_dev=0.085)
        for i in range(30):
            # 手型持续变化（张开手掌 ↔ 握拳交替），特征距离远大于稳定阈值
            rs_jit.feed(fix["open_palm"] if i % 2 else fix["closed_fist"])
        check("CG2c", "手型持续剧烈晃动时不会误完成录制",
              rs_jit.status == "unsteady" and rs_jit.result_feature is None, rs_jit.status)

        rs_miss = RecordingSession(required_frames=10)
        for _ in range(6):
            rs_miss.feed(fix["pinch"])
        for _ in range(3):
            inf_m = rs_miss.feed(None)
        pct_after_3_miss = inf_m["pct"]
        rs_miss.feed(None)
        check("CG2d", "短暂漏检（≤3 帧）保留已采集进度，连续丢手 4 帧才清零重来",
              pct_after_3_miss == 60 and rs_miss.status == "no_hand"
              and len(rs_miss.buf) == 0 and rs_miss.info()["pct"] == 0,
              f"after3={pct_after_3_miss} final={rs_miss.status}")

        # ---------------- CG3 Runtime 存取 / 动作映射 / 上限 / 旧格式过滤 ----------------
        store_path = os.path.join(tmp, "custom_gestures.json")
        rt = CustomGestureRuntime(store_path)
        check("CG3a", "默认模板库为空，自动命名为 Custom 1",
              not rt.has_gestures() and rt.next_default_name() == "Custom 1")
        names_added = []
        for i, ak in enumerate(CUSTOM_GESTURE_ACTIONS):
            src_key = ("pinch", "closed_fist", "victory", "thumb_up")[i]
            names_added.append(rt.add_gesture(feat[src_key], ak))
        on_disk = json.load(open(store_path, encoding="utf-8"))
        store_actions = [g["action"] for g in on_disk["gestures"]]
        rt2 = CustomGestureRuntime(store_path)
        reload_aks = [it["action_key"] for it in rt2.list_items()]
        check("CG3b", "四种动作（left/right/double/enter）落盘为标准 store_action，重载后映射完全往返一致",
              names_added == ["Custom 1", "Custom 2", "Custom 3", "Custom 4"]
              and store_actions == ["left_click", "right_click", "double_click", "hotkey:enter"]
              and reload_aks == list(CUSTOM_GESTURE_ACTIONS),
              f"disk={store_actions} reload={reload_aks}")

        ok_display = (custom_name_display("Custom 2", "zh") == "自定义 2"
                      and custom_name_display("Custom 2", "en") == "Custom 2"
                      and not has_cjk(custom_action_label("enter", "en")))
        toast_en = [tr_toast(custom_toast_zh(f"Custom {i}", ak), "en")
                    for i, ak in enumerate(CUSTOM_GESTURE_ACTIONS, 1)]
        check("CG3c", "中文名显示/英文动作名双语正确，自定义触发气泡转英文后零中文残留",
              ok_display and all(not has_cjk(s) for s in toast_en)
              and toast_en[3] == "Custom 4 · Enter",
              str(toast_en))

        check("CG3d", "切换绑定动作持久化到 JSON",
              rt2.set_action("Custom 1", "double")
              and CustomGestureRuntime(store_path).list_items()[0]["action_key"] == "double")

        # 填满 6 个后新增被拒，但重录已有可成功
        rt_cap = CustomGestureRuntime(os.path.join(tmp, "cap.json"))
        all_keys = list(fix.keys())
        while len(rt_cap.list_items()) < MAX_CUSTOM_GESTURES:
            k = all_keys[len(rt_cap.list_items())]
            # 如果特征相近导致后续匹配互相干扰不影响上限测试
            rt_cap.add_gesture(feat[k], "left")
        over_add = rt_cap.add_gesture(feat["two_fingers"], "left")
        rerecord_ok = rt_cap.add_gesture(feat["open_palm"], "enter", name="Custom 1")
        check("CG3e", "满 6 个手势后拒绝继续新建，但允许重录已有手势模板与动作",
              over_add is None and len(rt_cap.list_items()) == MAX_CUSTOM_GESTURES
              and rerecord_ok == "Custom 1" and rt_cap.list_items()[0]["action_key"] == "enter")

        # 兼容旧 store：非本运行时支持的连续动作（如 move）不加载触发
        legacy_path = os.path.join(tmp, "legacy.json")
        with open(legacy_path, "w", encoding="utf-8") as f:
            json.dump({"version": 1, "threshold": 0.16, "gestures": [
                {"name": "LegacyMove", "action": "move", "templates": [feat["pinch"].tolist()], "threshold": 0.16},
                {"name": "Custom 5", "action": "right_click", "templates": [feat["pinch"].tolist()], "threshold": 0.16},
            ]}, f, ensure_ascii=False)
        rt_leg = CustomGestureRuntime(legacy_path)
        check("CG3f", "只加载支持的 4 种离散动作模板（旧版 move 类模板不会被误当作左键触发）",
              rt_leg.names() == ["Custom 5"], str(rt_leg.names()))

        # ---------------- CG4 去抖 / 锁存 / 录完防误触 ----------------
        rt_t = CustomGestureRuntime(os.path.join(tmp, "trig.json"))
        rt_t.add_gesture(feat["closed_fist"], "left", name="Custom 1")
        t = 100.0
        fired_during_hold_after_record = 0
        for _ in range(30):
            r = rt_t.update(fix["closed_fist"], t)
            if r["fired"]:
                fired_during_hold_after_record += 1
            t += 0.1  # 持续保持 3 秒
        # 手型换成别的（手仍在画面内）不足 0.25s：仍不解锁
        for i in range(2):
            rt_t.update(fix["open_palm"], t + i * 0.05)
        r_short = rt_t.update(fix["closed_fist"], t + 0.12)
        # 再保持非本手型超过 0.25s 完成解锁
        for i in range(6):
            rt_t.update(fix["open_palm"], t + 0.5 + i * 0.06)
        seq_fires = []
        for i in range(6):
            r = rt_t.update(fix["closed_fist"], t + 1.0 + i * 0.1)
            if r["fired"]:
                seq_fires.append(i + 1)
        check("CG4a", "刚录完手未松开绝不立即触发；必须变手型/松手解除锁定后，连续 3 帧才触发且一次保持只触发一次",
              fired_during_hold_after_record == 0
              and r_short["fired"] is None and r_short["matched"]
              and seq_fires == [3],
              f"early={fired_during_hold_after_record} seq={seq_fires}")

        # 手完全离开画面（None）短时间即重新武装
        rt_t2 = CustomGestureRuntime(os.path.join(tmp, "trig2.json"))
        rt_t2.add_gesture(feat["thumb_up"], "double", name="Custom 1")
        for _ in range(15):  # 先持续给非匹配手型清掉 _defer_release
            rt_t2.update(fix["pinch"], t)
            t += 0.05
        for i in range(3):
            rt_t2.update(fix["thumb_up"], t + i * 0.05)
        for i in range(3):
            r_gone = rt_t2.update(None, t + 0.5 + i * 0.08)  # 连续离手达 0.16s (>0.12s)
        rearm_fires = []
        for i in range(4):
            r = rt_t2.update(fix["thumb_up"], t + 1.2 + i * 0.05)
            if r["fired"]:
                rearm_fires.append(i + 1)
        check("CG4b", "手完全离开画面超过 0.12s 即可重新武装，再次比出手型连续 3 帧可再次触发",
              r_gone["matched"] is False and rearm_fires == [3],
              str(rearm_fires))

        # ---------------- CG5 控制器集成：动作分发、内置抑制、模式/接管互斥 ----------------
        be = dmc.DryRunBackend(2560, 1440)
        ctrl = dmc.DynamicMouseController(be, 2560, 1440)
        ctrl.set_frame_size(960, 540)
        default_ok = (ctrl.custom_runtime is None and hasattr(ctrl, "custom_gesture_counts"))
        ctrl.update({"gesture": "None", "score": 0.0, "landmarks": fix["open_palm"]}, 10)
        check("CG5a", "默认未挂载 custom_runtime 时控制器行为与旧版一致（不报错、不误触）",
              default_ok and int(ctrl.custom_gesture_counts.get("Custom 1", 0)) == 0)

        ctrl_rt = CustomGestureRuntime(os.path.join(tmp, "ctrl_custom.json"))
        ctrl.custom_runtime = ctrl_rt
        # 把“剪刀手”录成右键单击：检验同时压住内置剪刀手左键单击
        ctrl_rt.add_gesture(feat["victory"], "right", name="Custom 1")
        for _i in range(20):  # 先给无关手型持续 1.0s（>0.25s 解锁间隔），解除录制后的 _defer_release
            ctrl.update({"gesture": "None", "score": 0.0, "landmarks": fix["pinch"]},
                        1000 + _i * 50)
        before_right = int(be.counts.get("right_click", 0))
        ts_base = 5000
        for i in range(15):
            # 同时给出真实内置分类标签 "Victory" 与剪刀手 landmarks！
            ctrl.update({"gesture": "Victory", "score": 0.95, "landmarks": fix["victory"]},
                        ts_base + i * 40)
        check("CG5b", "自定义手势绑定为剪刀手时：只执行自定义右键，内置剪刀手左键单击被完全抑制（0 次）",
              int(be.counts.get("right_click", 0)) - before_right == 1
              and int(be.counts.get("left_click", 0)) == 0
              and int(ctrl.click_counts.get("Victory", 0)) == 0,
              f"right={be.counts.get('right_click', 0)} left={be.counts.get('left_click', 0)} click_counts={dict(ctrl.click_counts)}")

        # 四个动作在控制器上都映射到正确后端 API
        be2 = dmc.DryRunBackend(2560, 1440)
        ctrl2 = dmc.DynamicMouseController(be2, 2560, 1440)
        ctrl2.set_frame_size(960, 540)
        ctrl2_rt = CustomGestureRuntime(os.path.join(tmp, "ctrl_four.json"))
        ctrl2.custom_runtime = ctrl2_rt
        four_map = [("pinch", "left"), ("closed_fist", "right"),
                    ("thumb_up", "double"), ("two_fingers", "enter")]
        for k, (sk, ak) in enumerate(four_map):
            ctrl2_rt.add_gesture(feat[sk], ak, name=f"Custom {k + 1}")
        tms = 10000
        expected_counts = {"left_click": 0, "right_click": 0, "double_click": 0, "enter": 0}
        for sk, ak in four_map:
            for _ in range(12):  # 非匹配手型解锁
                ctrl2.update({"gesture": "None", "score": 0.0, "landmarks": fix["open_palm"] if sk != "open_palm" else fix["victory"]}, tms)
                tms += 40
            for _ in range(6):   # 目标手型保持 6 帧
                ctrl2.update({"gesture": "None", "score": 0.0, "landmarks": fix[sk]}, tms)
                tms += 40
            expected_counts[{"left": "left_click", "right": "right_click",
                             "double": "double_click", "enter": "enter"}[ak]] += 1
        actual_counts = {k: int(be2.counts.get(k, 0)) for k in expected_counts}
        check("CG5c", "四个绑定动作（左键/右键/双击/回车）经控制器各触发恰好一次，累计计数独立准确",
              actual_counts == expected_counts and sum(ctrl2.custom_gesture_counts[k] for k in ("Custom 1", "Custom 2", "Custom 3", "Custom 4")) == 4,
              f"expected={expected_counts} actual={actual_counts} cgc={dict(ctrl2.custom_gesture_counts)}")

        # 五指拖动（左键按住中）切入自定义手势：立即抬左键，不卡键
        ctrl2._drag_active = True
        be2.left_down()
        ctrl2_rt.update(fix["open_palm"], tms / 1000.0 - 1.0)  # 只预热匹配，不改 defer（open_palm 不在库中，确保库内匹配手型测试）
        # 直接用库里有的 closed_fist 录一个动作再模拟拖动切入
        ctrl2_rt.add_gesture(feat["closed_fist"], "left", name="Custom 6")
        # 当前手先离开再喂自定义模板
        ctrl2.update({"gesture": "None", "score": 0.0, "landmarks": None}, tms + 1000)
        tms += 1040
        ctrl2._drag_active = True
        be2.left_down()
        for i in range(4):
            ctrl2.update({"gesture": "Closed_Fist", "score": 0.9, "landmarks": fix["closed_fist"]}, tms + i * 40)
        check("CG5d", "拖动/按住左键中切入自定义手型：左键立即安全抬起，不残留按住状态，也不触发长按 Win+D",
              ctrl2._drag_active is False and be2.left_down_active is False
              and int(be2.counts.get("win_d", 0)) == 0)

        # 调节模式（音量/亮度/缩放）内完全不触发自定义手势
        mode_clean = True
        for attr in ("volume_mode", "brightness_mode", "zoom_mode"):
            be3 = dmc.DryRunBackend(2560, 1440)
            c3 = dmc.DynamicMouseController(be3, 2560, 1440)
            c3.set_frame_size(960, 540)
            r3 = CustomGestureRuntime(os.path.join(tmp, f"mode_{attr}.json"))
            r3.add_gesture(feat["pinch"], "double", name="Custom 1")
            r3._defer_release = False
            r3._locked = False
            c3.custom_runtime = r3
            setattr(c3, attr, True)
            for i in range(30):
                c3.update({"gesture": "None", "score": 0.0, "landmarks": fix["pinch"]}, 20000 + i * 40)
            cnt = sum(int(v) for k, v in be3.counts.items() if "click" in k)
            if c3.custom_gesture_counts or cnt != 0 or r3.last_match is not None:
                mode_clean = False
        check("CG5e", "音量/亮度/缩放模式内：自定义手势 0 触发、鼠标点击 0 触发，实时命中显示保持清空",
              mode_clean)

        # 取消接管（暂停）后自定义手势 0 触发
        be3.set_takeover(True) if hasattr(be3, "set_takeover") else None
        c4 = dmc.DynamicMouseController(be3, 2560, 1440)
        c4.set_frame_size(960, 540)
        r4 = CustomGestureRuntime(os.path.join(tmp, "off.json"))
        r4.add_gesture(feat["pinch"], "left", name="Custom 1")
        r4._defer_release = False
        c4.custom_runtime = r4
        c4.set_takeover(False, clock=1.0)
        for i in range(20):
            c4.update({"gesture": "None", "score": 0.0, "landmarks": fix["pinch"]}, 30000 + i * 40)
        check("CG5f", "取消接管（暂停）状态下：自定义手势完全不触发",
              not c4.custom_gesture_counts and int(be3.counts.get("left_click", 0)) == 0)

        # ---------------- CG6 映射面板双页签与自定义页完整交互 ----------------
        settings = UserSettings(os.path.join(tmp, "settings.json"))
        ctrl.custom_runtime = CustomGestureRuntime(os.path.join(tmp, "panel_custom.json"))
        ctrl.takeover_enabled = True
        mp = MappingPanel(ctrl, settings, icon_dir=ICON_DIR)
        icon_ok = True
        ic = mp._skeleton_icon(feat["pinch"], 44)
        check("CG6a", "默认打开内置映射页；手型骨架缩略图圆角透明、内部有真实线条像素",
              mp._tab == TAB_BUILTIN and ic.size == (44, 44) and ic.getpixel((0, 0))[3] == 0
              and any(ic.getpixel((x, y))[3] > 0 for x in range(12, 32) for y in range(12, 36)))

        map_before = dict(settings.get("mapping"))
        hit_c = mp.handle_click(*center_of(TAB_CUSTOM_RECT))
        # 自定义页真正没有控件的空白区域（底部栏上方空白带）点击不应有任何副作用
        empty_point = (MAP_W // 2, BOTTOM_LINE_Y - 12)
        r_in_custom_empty = mp.handle_click(*empty_point)
        check("CG6b", "点击顶部页签切到自定义页；自定义页点击空白区不改内置映射、不误触发控件",
              hit_c == ("tab", TAB_CUSTOM) and mp._tab == TAB_CUSTOM
              and r_in_custom_empty is None
              and mp._recording is None
              and dict(settings.get("mapping")) == map_before)

        # 内置页点击内置行正常选中，切回内置页后一切照旧
        mp.handle_click(*center_of(TAB_BUILTIN_RECT))
        hit_builtin_row = mp.handle_click(*center_of(mp._row_rect(0)))
        builtin_tab_ok = mp._tab == TAB_BUILTIN and hit_builtin_row is not None and hit_builtin_row[0] == "row"
        mp.handle_click(*center_of(TAB_CUSTOM_RECT))  # 回到自定义页继续测试

        # 通过真实按钮点击 + 主循环 _tick_state 路径录制两个手势
        ctrl.last_landmarks = None
        ctrl.camera_active = True
        mp.handle_click(*center_of(CUSTOM_RECORD_RECT))
        rec_started = mp._recording is not None
        cclk = getattr(ctrl, "clock", 10.0)
        for i in range(15):
            ctrl.last_landmarks = fix["thumb_up"]
            cclk += 0.05
            ctrl.clock = cclk
            mp.render()
        after_rec1 = len(mp.custom_items())
        # 第 2 个：录制过程中再次点录制按钮取消（验证取消分支）
        mp.handle_click(*center_of(CUSTOM_RECORD_RECT))
        ctrl.last_landmarks = fix["pinch"]
        ctrl.clock = cclk + 0.05
        mp.render()
        mid_cnt = len(mp._recording.buf) if mp._recording is not None else -1
        # 不推进 ctrl.clock 再渲染两次：同帧不应重复喂入（防渲染帧率把进度催快）
        mp.render()
        mp.render(force=True)
        same_frame_cnt = len(mp._recording.buf) if mp._recording is not None else -1
        mp.handle_click(*center_of(CUSTOM_RECORD_RECT))
        cancelled_ok = (mp._recording is None and len(mp.custom_items()) == after_rec1)

        # 重新录第 2 个完整手势
        mp.handle_click(*center_of(CUSTOM_RECORD_RECT))
        for i in range(15):
            ctrl.last_landmarks = fix["open_palm"]
            cclk += 0.05
            ctrl.clock = cclk
            mp.render()
        check("CG6c", "点击录制按钮后按控制器帧时钟自动采集（同帧不重复喂入）、中途可取消、保持约半秒自动入库命名 Custom 1/2",
              rec_started and after_rec1 == 1 and mp.custom_items()[0]["name"] == "Custom 1"
              and builtin_tab_ok
              and mid_cnt >= 1 and mid_cnt == same_frame_cnt and cancelled_ok
              and [it["name"] for it in mp.custom_items()] == ["Custom 1", "Custom 2"],
              f"names={[it['name'] for it in mp.custom_items()]}")

        # 动作按钮循环切换
        seen_cycle = []
        for _ in range(4):
            mp.handle_click(*center_of(mp._custom_btn_rects(mp.custom_row_rect(0))[0]))
            seen_cycle.append(mp.custom_items()[0]["action_key"])
        check("CG6d", "点击行内动作按钮按 左键→右键→双击→回车→左键 循环并落盘",
              seen_cycle == ["right", "double", "enter", "left"] and seen_cycle[-1] == "left",
              str(seen_cycle))

        # 重录：先给第 1 行设为 enter，再点重录换 pinch 手型，应保持名字与动作不变、模板更新
        mp.handle_click(*center_of(mp._custom_btn_rects(mp.custom_row_rect(0))[0]))  # left -> right
        mp.handle_click(*center_of(mp._custom_btn_rects(mp.custom_row_rect(0))[0]))  # right -> double
        mp.handle_click(*center_of(mp._custom_btn_rects(mp.custom_row_rect(0))[0]))  # double -> enter
        old_feature = list(mp.custom_items()[0]["feature"])
        mp.handle_click(*center_of(mp._custom_btn_rects(mp.custom_row_rect(0))[1]))
        rr_target = (mp._record_target, mp._record_action)
        for i in range(14):
            mp.feed_recording(fix["pinch"])
        new_it = mp.custom_items()[0]
        check("CG6e", "重录指定手势：保留原名字与原绑定动作（enter），替换为新录制的手型模板",
              rr_target == ("Custom 1", "enter") and new_it["name"] == "Custom 1"
              and new_it["action_key"] == "enter"
              and cg.feature_distance(new_it["feature"], old_feature) > 0.3
              and cg.feature_distance(new_it["feature"], feat["pinch"]) < 0.03)

        # 两步确认删除 + 超时保护
        ba_del = mp._custom_btn_rects(mp.custom_row_rect(1))[2]
        mp.handle_click(*center_of(ba_del))
        first_not_deleted = (len(mp.custom_items()) == 2 and mp._pending_delete == "Custom 2")
        img_confirm = mp.render(force=True)
        mp.handle_click(*center_of(ba_del))
        second_deleted = (len(mp.custom_items()) == 1 and mp._pending_delete is None)

        # 超时未确认自动失效
        mp.delete_custom("Custom 1", now=100.0)
        expired_first = mp.delete_custom("Custom 1", now=103.0)  # 超过 2.5s，仍是重新进入待确认
        still_there = len(mp.custom_items()) == 1
        confirmed_del = mp.delete_custom("Custom 1", now=103.4)
        empty_after = len(mp.custom_items()) == 0
        check("CG6f", "删除需两步确认：首点不删，2.5s 内再点才删；超时自动失效，防误删",
              first_not_deleted and second_deleted and expired_first is False
              and still_there and confirmed_del and empty_after)

        # 填满 6 个渲染中英文整页截图（输出到 gitignored 的 mediapipe_demo/outputs/ 供人工核验版式）
        rt_full = ctrl.custom_runtime
        for i, k in enumerate(("pinch", "closed_fist", "open_palm", "victory", "two_fingers", "thumb_up")):
            rt_full.add_gesture(feat[k], CUSTOM_GESTURE_ACTIONS[i % 4], name=f"Custom {i + 1}")
        mp.set_tab(TAB_CUSTOM)
        last_row_bottom = mp.custom_row_rect(MAX_CUSTOM_GESTURES - 1)[3]
        settings.set("language", "zh")
        os.makedirs(OUT_DIR, exist_ok=True)
        zh_img = mp.render(force=True)
        import cv2
        cv2.imwrite(os.path.join(OUT_DIR, "_custom_tab_zh_6rows.png"), zh_img)
        # 命中高亮图：喂当前匹配模板
        ctrl.last_landmarks = fix["victory"]
        rt_full.reset()
        rt_full._defer_release = False
        for i in range(4):
            ctrl.update({"gesture": "Victory", "score": 0.95, "landmarks": fix["victory"]},
                        60000 + i * 40)
        live_img = mp.render(force=True)
        cv2.imwrite(os.path.join(OUT_DIR, "_custom_tab_active.png"), live_img)

        settings.set("language", "en")
        en_img = mp.render(force=True)
        cv2.imwrite(os.path.join(OUT_DIR, "_custom_tab_en_6rows.png"), en_img)
        en_labels = [tr(k, "en") for k in (
            "内置映射", "自定义手势", "比一下你的手型，执行专属动作",
            "录完请松开手一次再使用 · 调节模式内不触发", "+ 录制新手势",
            "手势库已满（最多 6 个）", "重录", "删除", "确认?", "当前命中", "未命中")]
        check("CG6g", "满 6 个手势时一屏完整排布不溢出底栏；中英文页面渲染尺寸一致、英文标签零中文残留",
              last_row_bottom < BOTTOM_LINE_Y
              and zh_img.shape == (MAP_H, MAP_W, 3) and en_img.shape == (MAP_H, MAP_W, 3)
              and not np.array_equal(zh_img, en_img)
              and all(not has_cjk(s) for s in en_labels)
              and not np.array_equal(live_img, zh_img),
              f"last_row_bottom={last_row_bottom} BOTTOM_LINE_Y={BOTTOM_LINE_Y}")

        check("CG6h", "自定义手势测试全程不写入仓库 assets/custom_gestures.json",
              os.path.exists(assets_store) == assets_store_existed_before
              and (not assets_store_existed_before),
              f"exists={os.path.exists(assets_store)}")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print("\n===== 汇总 =====")
    print("TOTAL:", len(RESULTS), "FAILS:", FAILS if FAILS else "无（全部通过）")
    with open(os.path.join(HERE, "test_custom_gestures_result.json"), "w", encoding="utf-8") as f:
        json.dump({"total": len(RESULTS), "fails": FAILS, "cases": RESULTS}, f, ensure_ascii=False, indent=2)
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
