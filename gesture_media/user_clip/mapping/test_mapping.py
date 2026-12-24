# -*- coding: utf-8 -*-
"""修改映射（QuickFinger Mapping）测试：

M1 映射数据层：默认值 / 合法性校验 / 冲突自动互换 / 中英文名称
M2 设置持久化与 ControlPanel.apply_all → controller.STATIC_CLICK
M3 MappingPanel 交互：点击行动作展开候选、点选候选自动互换并持久化、恢复默认、缩放后点击坐标正确
M4 状态机：剪刀手 / 我爱你改绑后按新动作触发（toast 中英文同步）
M5 状态机：点赞 / 摇滚改绑后仍按手势就绪（几何保持时间）触发，默认映射行为不变
M6 悬浮胶囊 / 预览 HUD / 手势说明跟随当前映射
M7 托盘菜单「修改映射…」与新增双语文案
M8 固定手势对照区（不可修改）：10 项数据、中英文案、长按秒数跟随设置、布局不重叠、
   只读不可点、文字不溢出单元格、底部模式调节说明（音量/亮度/缩放进入后捏合/拉开怎么调）
M9 手势图标圆形透明：rock.png 圆形透明底、方形图标兜底裁圆、映射窗口与悬浮胶囊不再溢出

全部使用临时设置文件与 DryRunBackend，不改动真实 outputs，也不注入真实鼠标事件。
"""

import os
import shutil
import sys
import tempfile
from types import SimpleNamespace

import cv2
import numpy as np
from PIL import Image, ImageDraw

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))
ROOT = os.path.join(REPO, "mediapipe_demo")
sys.path.insert(0, ROOT)
os.chdir(ROOT)

import control_panel as cp          # noqa: E402
import float_capsule as fc          # noqa: E402
import gesture_mapping as gm        # noqa: E402
import i18n                         # noqa: E402
import mapping_panel as mp          # noqa: E402
import personal_adapt as pa         # noqa: E402
import run_dynamic_control as dmc   # noqa: E402
import tray_app as ta               # noqa: E402

ICON_DIR = os.path.join(ROOT, "assets", "gesture_icons")
FAILS = []


def check(tid, name, ok, detail=""):
    print(f"  {'PASS' if ok else 'FAIL'} {tid} {name}" + (f" | {detail}" if detail else ""))
    if not ok:
        FAILS.append(f"{tid} {name}")


def has_cjk(s: str) -> bool:
    return any("\u4e00" <= ch <= "\u9fff" for ch in str(s))


def fake_ctrl(**kw):
    base = dict(stable_pose="None", _drag_active=False, _swipe_direction=None,
                _hold_gesture=None, _hold_fired=False, static_gesture="None",
                hold_progress=lambda: 0.0, clock=0.0)
    base.update(kw)
    return SimpleNamespace(**base)


class Seq:
    """按帧喂给 DynamicMouseController（与 test_iloveyou_right_click 同一套仿真方式）。"""

    FPS = 30.0

    def __init__(self, mapping=None):
        self.backend = dmc.DryRunBackend(2560, 1440)
        self.ctrl = dmc.DynamicMouseController(self.backend, 2560, 1440)
        self.ctrl.set_frame_size(960, 540)
        if mapping is not None:
            self.ctrl.STATIC_CLICK = gm.normalize_mapping(mapping)
        self.t = 0.0

    def feed(self, gesture, n=1, score=0.9, lms=None):
        for _ in range(n):
            info = {"gesture": gesture, "score": score, "landmarks": lms}
            self.ctrl.update(info, int(round(self.t * 1000)))
            self.t += 1.0 / self.FPS

    def c(self, k):
        return int(self.backend.counts.get(k, 0))


def main():
    tmp = tempfile.mkdtemp(prefix="qf_mapping_")
    try:
        print("== M1 映射数据层 ==")
        check("M1a", "默认映射 = 当前手势映射",
              gm.DEFAULT_MAPPING == {"Victory": "left", "ILoveYou": "right",
                                     "Thumb_Up": "double", "Rock": "enter"}
              and gm.normalize_mapping({"Victory": "left", "ILoveYou": "right",
                                        "Thumb_Up": "double", "Rock": "enter"})
              == gm.DEFAULT_MAPPING)
        check("M1b", "非法输入回退默认（None / 缺项 / 重复动作 / 未知动作）",
              gm.normalize_mapping(None) == gm.DEFAULT_MAPPING
              and gm.normalize_mapping({"Victory": "left"}) == gm.DEFAULT_MAPPING
              and gm.normalize_mapping({"Victory": "left", "ILoveYou": "left",
                                        "Thumb_Up": "double", "Rock": "enter"}) == gm.DEFAULT_MAPPING
              and gm.normalize_mapping({"Victory": "jump", "ILoveYou": "right",
                                        "Thumb_Up": "double", "Rock": "enter"}) == gm.DEFAULT_MAPPING)
        norm = gm.normalize_mapping(gm.DEFAULT_MAPPING)
        norm["Victory"] = "enter"
        check("M1c", "normalize_mapping 返回新 dict，不污染 DEFAULT_MAPPING",
              gm.DEFAULT_MAPPING["Victory"] == "left" and norm is not gm.DEFAULT_MAPPING)
        sw = gm.assign_gesture(gm.DEFAULT_MAPPING, "left", "Thumb_Up")
        check("M1d", "把点赞选给左键单击 → 与剪刀手自动互换，其余不变",
              sw == {"Victory": "double", "ILoveYou": "right", "Thumb_Up": "left", "Rock": "enter"},
              str(sw))
        sw2 = gm.assign_gesture(sw, "double", "Rock")
        check("M1e", "再次互换（摇滚 → 左键双击，剪刀手 → Enter）仍保持一一对应",
              sw2 == {"Victory": "enter", "ILoveYou": "right", "Thumb_Up": "left", "Rock": "double"}
              and set(sw2.values()) == set(gm.MAPPABLE_ACTIONS), str(sw2))
        check("M1f", "选回原本已绑定的手势 / 非法动作或手势：映射不变",
              gm.assign_gesture(sw, "left", "Thumb_Up") == sw
              and gm.assign_gesture(sw, "jump", "Victory") == sw
              and gm.assign_gesture(sw, "left", "Open_Palm") == sw)
        check("M1g", "反向查找与默认判定",
              gm.gesture_for_action(sw, "left") == "Thumb_Up"
              and gm.gesture_for_action(sw, "enter") == "Rock"
              and gm.is_default_mapping(gm.DEFAULT_MAPPING) and not gm.is_default_mapping(sw))
        check("M1h", "中英文名称",
              gm.gesture_label("Victory", "zh") == "剪刀手" and gm.gesture_label("Victory", "en") == "Victory"
              and gm.gesture_label("ILoveYou", "en") == "I love you"
              and gm.gesture_label("Thumb_Up", "en") == "Thumbs up"
              and gm.action_label("double", "en") == "Left double-click"
              and gm.action_label("enter", "zh") == "Enter 回车"
              and gm.action_label("left", "en") == "Left click")

        print("== M2 设置持久化与控制器同步 ==")
        spath = os.path.join(tmp, "s.json")
        settings = cp.UserSettings(spath)
        check("M2a", "新设置文件默认 mapping = 默认映射", settings.get("mapping") == gm.DEFAULT_MAPPING)
        custom = {"Victory": "double", "ILoveYou": "right", "Thumb_Up": "left", "Rock": "enter"}
        settings.set("mapping", custom)
        settings.save()
        check("M2b", "自定义映射写入磁盘可重新加载",
              cp.UserSettings(spath).get("mapping") == custom)
        bad = dict(custom)
        bad["Rock"] = "left"   # 重复动作 → 非法
        settings.set("mapping", bad)
        check("M2c", "set 非法映射自动回退默认", settings.get("mapping") == gm.DEFAULT_MAPPING)
        settings.set("mapping", custom)
        settings.save()
        backend = dmc.DryRunBackend(1920, 1080)
        ctrl = dmc.DynamicMouseController(backend, 1920, 1080)
        ctrl.set_frame_size(960, 540)
        tuner = pa.VictoryPersonalTuner(os.path.join(tmp, "t.json"), defaults=ctrl.base_victory_thresholds())
        ctrl.adaptive_tuner = tuner
        ctrl.set_victory_thresholds(tuner.controller_thresholds())
        panel = cp.ControlPanel(ctrl, settings, tuner, control_enabled=True)
        check("M2d", "ControlPanel.apply_all 把 mapping 应用到 controller.STATIC_CLICK",
              ctrl.STATIC_CLICK == custom, str(ctrl.STATIC_CLICK))
        fresh_ctrl = dmc.DynamicMouseController(dmc.DryRunBackend(1920, 1080), 1920, 1080)
        check("M2e", "新控制器的 STATIC_CLICK 为默认映射的独立拷贝",
              fresh_ctrl.STATIC_CLICK == gm.DEFAULT_MAPPING
              and fresh_ctrl.STATIC_CLICK is not gm.DEFAULT_MAPPING
              and fresh_ctrl.STATIC_CLICK is not dmc.DynamicMouseController.STATIC_CLICK)
        settings.set("language", "zh")

        print("== M3 MappingPanel 交互 ==")
        settings.set("mapping", gm.DEFAULT_MAPPING)
        settings.save()
        pctrl = SimpleNamespace(STATIC_CLICK=dict(gm.DEFAULT_MAPPING))
        mpanel = mp.MappingPanel(pctrl, settings, icon_dir=ICON_DIR)
        img0 = mpanel.render(force=True)
        check("M3a", "中文默认渲染尺寸与画布一致", img0.shape == (mp.MAP_H, mp.MAP_W, 3), str(img0.shape))

        def logical_click(lx, ly):
            cx, cy = mpanel.to_client_point(lx, ly)
            mpanel.on_mouse(cv2.EVENT_LBUTTONDOWN, cx, cy, 1, None)
            mpanel.on_mouse(cv2.EVENT_LBUTTONUP, cx, cy, 0, None)

        def center(rect):
            return ((rect[0] + rect[2]) / 2.0, (rect[1] + rect[3]) / 2.0)

        hit = mpanel._hit(*center(mpanel.row_rect("left")))
        check("M3b0", "命中测试：动作行中心 → ('row', 'left')", hit == ("row", "left"), str(hit))
        logical_click(*center(mpanel.row_rect("left")))
        check("M3b", "点击「左键单击」行 → 展开候选区",
              mpanel._selected == "left"
              and not np.array_equal(mpanel.render(force=True), img0))
        check("M3c", "候选区 4 个手势均在画布内且不重叠",
              all(0 <= mpanel.candidate_rect(g)[0] < mpanel.candidate_rect(g)[2] <= mp.RIGHT
                  and mpanel.candidate_rect(g)[3] <= mp.RESET_RECT[1] for g in gm.MAPPABLE_GESTURES)
              and [mpanel.candidate_rect(g)[0] for g in gm.MAPPABLE_GESTURES]
              == sorted(mpanel.candidate_rect(g)[0] for g in gm.MAPPABLE_GESTURES))
        logical_click(*center(mpanel.candidate_rect("Thumb_Up")))
        check("M3d", "点选「点赞」→ 左键单击 ↔ 左键双击自动互换，立即生效并写盘",
              settings.get("mapping") == {"Victory": "double", "ILoveYou": "right",
                                          "Thumb_Up": "left", "Rock": "enter"}
              and pctrl.STATIC_CLICK == settings.get("mapping")
              and cp.UserSettings(spath).get("mapping") == settings.get("mapping")
              and mpanel._selected is None, str(settings.get("mapping")))
        img_swapped = mpanel.render(force=True)
        check("M3e", "互换后界面重绘且与默认不同", not np.array_equal(img_swapped, img0))

        # 缩放后的坐标换算：窗口缩小到 390×388 再点「摇滚」行 + 候选「剪刀手」
        mpanel.set_view_size(390, 388)
        img_small = mpanel.render(force=True)
        check("M3f", "缩小窗口渲染为新尺寸", img_small.shape == (388, 390, 3), str(img_small.shape))
        logical_click(*center(mpanel.row_rect("enter")))
        check("M3g", "缩放后点击坐标仍命中「Enter 回车」行", mpanel._selected == "enter",
              f"selected={mpanel._selected}")
        logical_click(*center(mpanel.candidate_rect("Victory")))
        check("M3h", "缩放后点选「剪刀手」→ 与左键双击自动互换",
              settings.get("mapping") == {"Victory": "enter", "ILoveYou": "right",
                                          "Thumb_Up": "left", "Rock": "double"},
              str(settings.get("mapping")))
        mpanel.set_view_size(mp.MAP_W, mp.MAP_H)
        logical_click(*center(mp.RESET_RECT))
        check("M3i", "「恢复默认」一键还原默认映射并写盘",
              settings.get("mapping") == gm.DEFAULT_MAPPING
              and pctrl.STATIC_CLICK == gm.DEFAULT_MAPPING
              and cp.UserSettings(spath).get("mapping") == gm.DEFAULT_MAPPING)
        check("M3j", "点击空白处不改映射",
              mpanel.handle_click(10, 10) is None and settings.get("mapping") == gm.DEFAULT_MAPPING)

        # 英文渲染 + 放大窗口
        settings.set("language", "en")
        img_en = mpanel.render(force=True)
        mpanel.select_action("left")
        img_en_pick = mpanel.render(force=True)
        mpanel.set_view_size(780, 777)
        img_big = mpanel.render(force=True)
        mpanel.set_view_size(mp.MAP_W, mp.MAP_H)
        mpanel.select_action(None)
        check("M3k", "英文渲染 / 候选展开 / 放大窗口均正常且与中文不同",
              img_en.shape == (mp.MAP_H, mp.MAP_W, 3) and img_en_pick.shape == (mp.MAP_H, mp.MAP_W, 3)
              and img_big.shape == (777, 780, 3) and not np.array_equal(img_en, img0))
        check("M3l", "英文候选标题",
              mp.MappingPanel._pick_title("Left click", "en") == 'Pick a gesture for "Left click"'
              and mp.MappingPanel._pick_title("左键单击", "zh") == "为「左键单击」选择手势")
        settings.set("language", "zh")

        print("== M4 状态机：剪刀手 / 我爱你改绑 ==")
        map_a = {"Victory": "enter", "ILoveYou": "double", "Thumb_Up": "left", "Rock": "right"}
        s1 = Seq(map_a)
        horns_a = [False, False]   # [rock_geo, iloveyou_geo]
        s1.ctrl._horns_gestures = lambda lms, metrics: tuple(horns_a)
        s1.feed("None", 4)
        s1.feed("Victory", 12)
        acts = [a for a in s1.ctrl.action_log if a["action"] == "enter_key"]
        check("M4a", "剪刀手改绑 Enter 回车 → 只触发 enter（不触发左键）",
              s1.c("enter") == 1 and s1.c("left_click") == 0 and s1.c("double_click") == 0
              and len(acts) == 1 and acts[0].get("gesture") == "Victory"
              and s1.ctrl.last_clicked_gesture == "Victory",
              f"enter={s1.c('enter')} left={s1.c('left_click')} acts={acts}")
        check("M4b", "中文 toast 跟随映射：剪刀手 · Enter 回车",
              s1.ctrl.toast_msg == "剪刀手 · Enter 回车", s1.ctrl.toast_msg)
        s1.feed("None", 14)
        horns_a[:] = [False, True]   # 几何命中我爱你（食指+小指竖起、拇指外伸）
        s1.feed("ILoveYou", 12)
        check("M4c", "我爱你改绑左键双击 → 只触发 double（不触发右键）",
              s1.c("double_click") == 1 and s1.c("right_click") == 0
              and s1.ctrl.last_clicked_gesture == "ILoveYou"
              and s1.ctrl.toast_msg == "我爱你 · 左键双击",
              f"double={s1.c('double_click')} right={s1.c('right_click')} toast={s1.ctrl.toast_msg}")
        s1.ctrl.ui_lang = "en"
        s1.feed("None", 14)
        horns_a[:] = [False, False]
        s1.feed("Victory", 12)
        check("M4d", "英文 toast 跟随映射：Victory · Enter",
              s1.c("enter") == 2 and s1.ctrl.toast_msg == "Victory · Enter", s1.ctrl.toast_msg)
        s2 = Seq()   # 默认映射保持不变
        horns_2 = [False, False]
        s2.ctrl._horns_gestures = lambda lms, metrics: tuple(horns_2)
        s2.feed("None", 4)
        s2.feed("Victory", 10)
        s2.feed("None", 14)
        horns_2[:] = [False, True]
        s2.feed("ILoveYou", 10)
        check("M4e", "默认映射：剪刀手 → 左键单击、我爱你 → 右键单击",
              s2.c("left_click") == 1 and s2.c("right_click") == 1
              and s2.c("enter") == 0 and s2.c("double_click") == 0
              and s2.ctrl.toast_msg == "我爱你 · 右键单击", s2.ctrl.toast_msg)

        print("== M5 状态机：点赞 / 摇滚改绑后仍按手势就绪 ==")
        map_b = {"Victory": "double", "ILoveYou": "right", "Thumb_Up": "left", "Rock": "enter"}
        s3 = Seq(map_b)
        thumb_on = [True]
        s3.ctrl._thumb_up_geometry = lambda lms, metrics, g: thumb_on[0]
        s3.feed("None", 4)
        s3.feed("None", 15)   # 几何直接命中 Thumb_Up（不依赖内置标签）
        check("M5a", "点赞改绑左键单击 → 保持 0.22s 后触发 left（不触发 double）",
              s3.c("left_click") == 1 and s3.c("double_click") == 0
              and s3.ctrl.last_clicked_gesture == "Thumb_Up"
              and s3.ctrl.toast_msg == "点赞 · 左键单击",
              f"left={s3.c('left_click')} double={s3.c('double_click')} toast={s3.ctrl.toast_msg}")
        s3.ctrl.ui_lang = "en"
        thumb_on[0] = False
        s3.feed("None", 16)
        thumb_on[0] = True
        s3.feed("None", 15)
        check("M5b", "点赞英文 toast：Thumbs up · Left click",
              s3.c("left_click") == 2 and s3.ctrl.toast_msg == "Thumbs up · Left click",
              s3.ctrl.toast_msg)
        # 点赞改绑左键单击时，极短闪现（< 0.22s）仍不触发（就绪判定按手势保持）
        s3b = Seq(map_b)
        s3b.ctrl._thumb_up_geometry = lambda lms, metrics, g: True
        s3b.feed("None", 4)
        s3b.feed("None", 4)    # 约 0.13s < 0.22s
        check("M5c", "点赞不足保持时间（4 帧）不触发左键", s3b.c("left_click") == 0,
              f"left={s3b.c('left_click')}")

        map_c = {"Victory": "double", "ILoveYou": "right", "Thumb_Up": "enter", "Rock": "left"}
        s4 = Seq(map_c)
        rock_on = [True]
        s4.ctrl._horns_gestures = lambda lms, metrics: (rock_on[0], False)   # 几何命中 Rock（拇指收拢）
        s4.feed("None", 4)
        s4.feed("None", 16)
        check("M5d", "摇滚改绑左键单击 → 保持 0.22s 后触发 left（不触发 enter）",
              s4.c("left_click") == 1 and s4.c("enter") == 0
              and s4.ctrl.last_clicked_gesture == "Rock"
              and s4.ctrl.toast_msg == "摇滚 · 左键单击",
              f"left={s4.c('left_click')} enter={s4.c('enter')} toast={s4.ctrl.toast_msg}")
        s4.ctrl.ui_lang = "en"
        rock_on[0] = False
        s4.feed("None", 16)
        rock_on[0] = True
        s4.feed("None", 16)
        check("M5e", "摇滚英文 toast：Rock · Left click",
              s4.c("left_click") == 2 and s4.ctrl.toast_msg == "Rock · Left click", s4.ctrl.toast_msg)

        # 默认映射下点赞 / 摇滚仍按原动作触发（回归）
        s5 = Seq()
        s5.ctrl._thumb_up_geometry = lambda lms, metrics, g: True
        s5.feed("None", 4)
        s5.feed("None", 15)
        s6 = Seq()
        s6.ctrl._horns_gestures = lambda lms, metrics: (True, False)
        s6.feed("None", 4)
        s6.feed("None", 16)
        check("M5f", "默认映射回归：点赞 → 左键双击、摇滚 → Enter 回车",
              s5.c("double_click") == 1 and s5.c("left_click") == 0
              and s6.c("enter") == 1 and s6.c("left_click") == 0,
              f"thumb double={s5.c('double_click')} rock enter={s6.c('enter')}")

        print("== M6 胶囊 / HUD / 手势说明跟随映射 ==")
        check("M6a", "胶囊中文文案跟随映射：摇滚 → 左键单击、点赞 → Enter 回车",
              dmc.capsule_display_state(fake_ctrl(static_gesture="Rock", STATIC_CLICK=map_c))[:2]
              == ("rock", "左键单击")
              and dmc.capsule_display_state(fake_ctrl(static_gesture="Thumb_Up", STATIC_CLICK=map_c))[:2]
              == ("thumb_up", "Enter 回车"))
        check("M6b", "胶囊英文文案跟随映射：Rock → Left click、Thumbs up → Enter",
              dmc.capsule_display_state(fake_ctrl(static_gesture="Rock", STATIC_CLICK=map_c), "en")[:2]
              == ("rock", "Left click")
              and dmc.capsule_display_state(fake_ctrl(static_gesture="Thumb_Up", STATIC_CLICK=map_c), "en")[:2]
              == ("thumb_up", "Enter"))
        check("M6c", "无 STATIC_CLICK 属性的旧调用/测试对象仍回退默认映射",
              dmc.capsule_display_state(fake_ctrl(static_gesture="Victory"))[:2] == ("victory", "左键单击")
              and dmc.capsule_display_state(fake_ctrl(static_gesture="Thumb_Up"), "en")[:2]
              == ("thumb_up", "Left double-click"))
        frame = np.full((540, 960, 3), 44, dtype=np.uint8)
        hc = dmc.DynamicMouseController(dmc.DryRunBackend(1920, 1080), 1920, 1080)
        hc.set_frame_size(960, 540)
        hc.clock = 5.0
        hc.last_click_time = 4.9
        hc.last_clicked_gesture = "Thumb_Up"
        hc.STATIC_CLICK = gm.normalize_mapping(map_b)       # 点赞 → 左键单击
        hud_remap = dmc.annotate_dynamic(frame.copy(), None, hc, 1, 30.0, 10.0, True, lang="zh")
        hud_remap_en = dmc.annotate_dynamic(frame.copy(), None, hc, 1, 30.0, 10.0, True, lang="en")
        hc.STATIC_CLICK = dict(gm.DEFAULT_MAPPING)           # 点赞 → 左键双击
        hud_def = dmc.annotate_dynamic(frame.copy(), None, hc, 1, 30.0, 10.0, True, lang="zh")
        check("M6d", "HUD 点击反馈按当前映射显示（点赞→左键单击 与 默认 左键双击 渲染不同）",
              hud_remap.shape == (540, 960, 3) and hud_remap_en.shape == (540, 960, 3)
              and not np.array_equal(hud_remap, hud_def))
        hc.last_click_time = -99.0
        hc.STATIC_CLICK = gm.normalize_mapping(map_b)
        guide_remap = dmc.annotate_dynamic(frame.copy(), None, hc, 1, 30.0, 10.0, True,
                                           show_guide=True, lang="zh")
        hc.STATIC_CLICK = dict(gm.DEFAULT_MAPPING)
        guide_default_en = dmc.annotate_dynamic(frame.copy(), None, hc, 1, 30.0, 10.0, True,
                                                show_guide=True, lang="en")
        guide_default_zh = dmc.annotate_dynamic(frame.copy(), None, hc, 1, 30.0, 10.0, True,
                                                show_guide=True, lang="zh")
        check("M6e", "手势说明浮层按当前映射生成（中英文均可渲染且映射不同则内容不同）",
              guide_remap.shape == (540, 960, 3) and guide_default_en.shape == (540, 960, 3)
              and not np.array_equal(guide_remap, guide_default_zh))
        check("M6f", "toast 翻译规则覆盖 4 手势 × 4 动作任意组合",
              i18n.tr_toast("点赞 · 左键单击", "en") == "Thumbs up · Left click"
              and i18n.tr_toast("摇滚 · Enter 回车", "en") == "Rock · Enter"
              and i18n.tr_toast("我爱你 · 左键双击", "en") == "I love you · Left double-click"
              and i18n.tr_toast("剪刀手 · 右键单击", "en") == "Victory · Right click"
              and i18n.tr_toast("剪刀手 · 右键单击", "zh") == "剪刀手 · 右键单击")

        print("== M7 托盘菜单与双语文案 ==")
        zh_menu = ta.tray_menu_texts("zh", True, True, False, False)
        en_menu = ta.tray_menu_texts("en", True, True, False, False)
        zh_menu_on = ta.tray_menu_texts("zh", True, True, False, False, True)
        en_menu_on = ta.tray_menu_texts("en", True, True, False, False, True)
        check("M7a", "托盘菜单新增「修改映射…」/「收起映射窗口」",
              zh_menu["mapping"] == "修改映射…" and zh_menu_on["mapping"] == "收起映射窗口")
        check("M7b", "英文菜单：Edit mapping… / Hide mapping window 且无中文",
              en_menu["mapping"] == "Edit mapping…" and en_menu_on["mapping"] == "Hide mapping window"
              and not any(has_cjk(v) for v in en_menu.values() if v)
              and not any(has_cjk(v) for v in en_menu_on.values() if v), str(en_menu))
        st = ta.TrayState(control_enabled=True, control_toggleable=True)
        st.set_mapping_visible(True)
        check("M7c", "TrayState 记录映射窗口可见状态且 snapshot 仍为 3 元组（兼容旧测试）",
              st.get_mapping_visible() is True and st.snapshot() == (True, False, False)
              and len(st.snapshot()) == 3)
        tray = ta.TrayApp(st)
        tray._handle_command(ta.ID_TOGGLE_MAPPING)
        acts = tray.poll_actions()
        check("M7d", "托盘命令 ID_TOGGLE_MAPPING → 动作 toggle_mapping",
              acts == ["toggle_mapping"], str(acts))
        check("M7e", "映射窗口新增静态文案中英文",
              i18n.tr("手势映射", "en") == "Gesture mapping"
              and i18n.tr("修改 ›", "en") == "Change ›"
              and i18n.tr("恢复默认", "en") == "Restore defaults"
              and i18n.tr("当前为默认映射", "en") == "Default mapping in use"
              and i18n.tr("已自定义映射", "en") == "Custom mapping in use"
              and i18n.tr("手势映射", "zh") == "手势映射")

        print("== M8 固定手势对照区（不可修改） ==")
        hold_fn = lambda g: 1.75 if g == "Open_Palm" else (1.5 if g == "Closed_Fist" else 3.0)
        zh_items = gm.fixed_gesture_items("zh")
        en_items = gm.fixed_gesture_items("en")
        zh_custom = gm.fixed_gesture_items("zh", hold_fn)
        en_custom = gm.fixed_gesture_items("en", hold_fn)
        check("M8a", "固定手势共 10 项，不包含可映射的 4 个手势",
              len(zh_items) == 10
              and all(g not in ("Victory", "ILoveYou", "Thumb_Up", "Rock")
                      for _, g, _ in zh_items + en_items)
              and ("pinch", "捏合", "移动鼠标") in zh_items
              and ("two_fingers", "双指并拢", "方向滚动") in zh_items
              and ("five_pinch", "五指捏合", "拖动 / 框选") in zh_items
              and ("four_fingers", "四指按住", "语音输入") in zh_items)
        check("M8b", "固定手势：默认长按按 3s，传入 hold_seconds 后跟随设置秒数",
              ("open_palm", "张开手掌", "长按 3s 任务视图") in zh_items
              and ("closed_fist", "握拳", "长按 3s 显示桌面") in zh_items
              and ("open_palm", "张开手掌", "长按 1.75s 任务视图") in zh_custom
              and ("closed_fist", "握拳", "长按 1.5s 显示桌面") in zh_custom)
        check("M8c", "固定手势英文版无中文且文案完整",
              len(en_items) == 10 and not any(has_cjk(x) for item in en_items for x in item[1:])
              and ("pinch", "Pinch", "Move cursor") in en_items
              and ("open_palm", "Open palm", "Hold 1.75s: Task view") in en_custom
              and ("closed_fist", "Fist", "Hold 1.5s: Show desktop") in en_custom
              and ("four_fingers", "Four fingers", "Voice input") in en_items)
        check("M8d", "固定手势图标都在 assets/gesture_icons 下存在",
              all(os.path.exists(os.path.join(ICON_DIR, icon + ".png")) for icon, _, _ in zh_items))

        hold_s = [1.75, 1.5]
        pctrl2 = SimpleNamespace(
            STATIC_CLICK=dict(gm.DEFAULT_MAPPING),
            hold_duration_s=lambda g=None: (hold_s[0] if g == "Open_Palm"
                                            else (hold_s[1] if g == "Closed_Fist" else 3.0)),
        )
        mp2 = mp.MappingPanel(pctrl2, settings, icon_dir=ICON_DIR)
        items_1 = mp2._fixed_items("zh")
        img_fix1 = mp2.render(force=True)
        hold_s[:] = [2.5, 2.0]
        items_2 = mp2._fixed_items("zh")
        img_fix2 = mp2.render()
        check("M8e", "映射窗口固定手势区跟随长按设置并触发重绘",
              ("open_palm", "张开手掌", "长按 1.75s 任务视图") in items_1
              and ("open_palm", "张开手掌", "长按 2.5s 任务视图") in items_2
              and not np.array_equal(img_fix1, img_fix2))
        check("M8f", "布局：固定手势区在候选区下方、底栏上方且全部落在画布内",
              mp.FIXED_LINE_Y > mp.PICKER_TILE_Y + mp.PICKER_TILE_H
              and mp.FIXED_TITLE_Y > mp.FIXED_LINE_Y
              and mp.FIXED_GRID_TOP > mp.FIXED_TITLE_Y
              and mp.FIXED_GRID_TOP + 5 * mp.FIXED_ROW_H <= mp.BOTTOM_LINE_Y
              and mp.RESET_RECT[1] > mp.BOTTOM_LINE_Y
              and mp.MAP_H - mp.RESET_RECT[3] >= 10)
        check("M8g", "固定手势区只读：点击其网格区域不会改变映射或选中状态",
              mp2.handle_click(mp.PAD + 20, mp.FIXED_GRID_TOP + 10) is None
              and mp2._selected is None
              and settings.get("mapping") == gm.DEFAULT_MAPPING)
        probe_d = ImageDraw.Draw(Image.new("RGB", (8, 8)))
        fname_f = mp2._font(13)
        fact_f = mp2._font(12)
        cell_w = (mp.RIGHT - mp.PAD - mp.FIXED_COL_GAP) // 2
        avail_w = cell_w - mp.FIXED_ICON - 8

        def _cell_text_w(text, font):
            bb = probe_d.textbbox((0, 0), text, font=font)
            return bb[2] - bb[0]

        over_zh = [it[1] for it in gm.fixed_gesture_items("zh", hold_fn)
                   if _cell_text_w(it[1], fname_f) + mp.FIXED_TEXT_GAP
                   + _cell_text_w(it[2], fact_f) > avail_w]
        over_en = [it[1] for it in gm.fixed_gesture_items("en", hold_fn)
                   if _cell_text_w(it[1], fname_f) + mp.FIXED_TEXT_GAP
                   + _cell_text_w(it[2], fact_f) > avail_w]
        check("M8h", "固定手势区中英文单元格文案放得下（不会出现省略号）",
              not over_zh and not over_en, f"zh={over_zh} en={over_en}")
        check("M8i", "固定手势区标题中英双语",
              i18n.tr("固定手势（不可修改）", "zh") == "固定手势（不可修改）"
              and i18n.tr("固定手势（不可修改）", "en") == "Fixed gestures (not editable)")
        settings.set("language", "en")
        img_fix_en = mp2.render(force=True)
        settings.set("language", "zh")
        check("M8j", "固定手势区英文渲染正常且与中文不同",
              img_fix_en.shape == (mp.MAP_H, mp.MAP_W, 3)
              and not np.array_equal(img_fix_en, mp2.render(force=True)))

        zh_hint = gm.fixed_gesture_hint("zh")
        en_hint = gm.fixed_gesture_hint("en")
        check("M8k", "固定手势区模式调节说明：说明音量/亮度/缩放模式内捏合调低(缩小)、拉开调高(放大)、松开停止",
              all(k in zh_hint for k in ("音量", "亮度", "缩放", "捏合", "调低", "缩小", "拉开", "调高", "放大", "松开", "停止"))
              and all(k in en_hint for k in ("lower", "zoom out", "raise", "zoom in", "release"))
              and not has_cjk(en_hint)
              and "（" not in en_hint)
        hint_font = mp2._font(12)
        hint_max_w = mp.RIGHT - mp.PAD
        zh_hint_w = _cell_text_w(zh_hint, hint_font)
        en_hint_w = _cell_text_w(en_hint, hint_font)
        check("M8l", "模式调节说明中英文都能单行放下（不出现省略号）且位于固定手势网格与底栏之间",
              zh_hint_w <= hint_max_w and en_hint_w <= hint_max_w
              and mp.FIXED_GRID_TOP + 5 * mp.FIXED_ROW_H <= mp.FIXED_HINT_Y
              and mp.FIXED_HINT_Y + 18 <= mp.BOTTOM_LINE_Y
              and mp.BOTTOM_LINE_Y <= mp.RESET_RECT[1],
              f"zh={zh_hint_w}px en={en_hint_w}px max={hint_max_w}px")
        band_zh = mp2.render(force=True)
        band_en = img_fix_en
        y0h, y1h = mp.FIXED_HINT_Y - 1, min(mp.FIXED_HINT_Y + 17, mp.MAP_H)
        zh_px = int((band_zh[y0h:y1h, mp.PAD:mp.RIGHT, :3].max(axis=2) > 90).sum())
        en_px = int((band_en[y0h:y1h, mp.PAD:mp.RIGHT, :3].max(axis=2) > 90).sum())
        check("M8m", "模式调节说明已实际绘制在固定手势区底部（中英文均有文字像素）",
              zh_px > 150 and en_px > 150, f"zh_px={zh_px} en_px={en_px}")

        print("== M9 手势图标圆形透明（摇滚图标不溢出） ==")
        rock_im = Image.open(os.path.join(ICON_DIR, "rock.png"))
        rock_a = np.array(rock_im.convert("RGBA"))
        vic_a = np.array(Image.open(os.path.join(ICON_DIR, "victory.png")).convert("RGBA"))
        check("M9a", "rock.png 为 RGBA 圆形透明底，与其它手势图标轮廓一致",
              rock_im.mode == "RGBA"
              and int(rock_a[0, 0, 3]) == 0 and int(rock_a[0, -1, 3]) == 0
              and int(rock_a[-1, 0, 3]) == 0 and int(rock_a[-1, -1, 3]) == 0
              and int(rock_a[64, 64, 3]) == 255
              and int((rock_a[..., 3] > 0).sum()) == int((vic_a[..., 3] > 0).sum()))
        sq = Image.new("RGB", (128, 128), (255, 255, 255))
        circ = gm.ensure_circle_alpha(sq)
        ca = np.array(circ)
        check("M9b", "ensure_circle_alpha：方形不透明图标兜底裁圆",
              circ.mode == "RGBA" and int(ca[0, 0, 3]) == 0 and int(ca[64, 64, 3]) == 255
              and int(ca[3, 64, 3]) == 255 and int(ca[1, 1, 3]) == 0)
        keep = gm.ensure_circle_alpha(Image.open(os.path.join(ICON_DIR, "victory.png")).convert("RGBA"))
        check("M9b2", "已有透明圆形图标保持原样（不重复处理）", np.array_equal(np.array(keep), vic_a))
        keys = sorted({k for k in gm.GESTURE_ICONS.values()}
                      | {it[0] for it in gm.fixed_gesture_items("zh")})
        bad_icons = []
        for k in keys:
            for size in (22, 24, 40):
                ic = np.array(mpanel._icon(k, size))
                if ic.shape != (size, size, 4) or int(ic[0, 0, 3]) != 0 or int(ic[size // 2, size // 2, 3]) == 0:
                    bad_icons.append((k, size))
        check("M9c", "映射窗口加载的全部手势图标四角透明、中心不透明（含摇滚，各尺寸）",
              not bad_icons, str(bad_icons))
        im_cap = fc.render_capsule(ICON_DIR, "rock", "Enter 回车", None, 0.7)
        px_corner = im_cap.getpixel((8, 8))
        px_center = im_cap.getpixel((28, 28))
        im_full = fc.render_capsule(ICON_DIR, "rock", "Enter 回车", None, 1.0)
        p_corner = im_full.getpixel((19, 13))
        p_center = im_full.getpixel((45, 39))
        check("M9d", "悬浮胶囊：摇滚图标不再露出亮色方角（紧凑圆胶囊外缘透明、胶囊内角为深色底）",
              px_corner[3] == 0 and px_center[3] == 255 and sum(px_center[:3]) > 120
              and max(p_corner[:3]) < 90 and sum(p_center[:3]) > 120,
              f"compact corner={px_corner} center={px_center}; full corner={p_corner} center={p_center}")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print("\n===== 汇总 =====")
    print("FAILS:", FAILS if FAILS else "无（全部通过）")
    try:
        import json
        with open(os.path.join(HERE, "test_mapping_result.json"), "w", encoding="utf-8") as f:
            json.dump({"fails": FAILS}, f, ensure_ascii=False)
    except Exception:
        pass
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())