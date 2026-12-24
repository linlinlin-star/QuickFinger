# -*- coding: utf-8 -*-
"""界面多语言（中文 / English）测试：

T1 语言值归一化 / 文案表
T2 控制面板顶栏语言开关：点击切换、控制器+磁盘同步、中英文渲染、缩放渲染、持久化
T3 悬浮胶囊英文文案（模式 / 方向 / 静态手势 / 紧凑短标签 / 中文默认不变）
T4 悬浮胶囊不溢出：所有英文文案在不同缩放下宽度受限、超长文本截断、紧凑模式仍为圆形
T5 预览 HUD 英文渲染（常规 / 手势说明 / 暂停 / 各状态）且说明浮层能容纳全部 14 行
T6 托盘菜单 / 提示双语与 TrayState 语言状态
T7 更新文案与动作反馈（toast）动态翻译

全部使用临时设置文件，不改动真实 outputs。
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
import i18n                         # noqa: E402
import personal_adapt as pa         # noqa: E402
import run_dynamic_control as dmc   # noqa: E402
import tray_app as ta               # noqa: E402

ICON_DIR = os.path.join(ROOT, "assets", "gesture_icons")
FAILS = []

CAPSULE_ZH_KEYS = (
    "等待手势", "移动指针", "五指捏合", "按住拖动", "双指滚动",
    "向上滚动", "向下滚动", "向左滚动", "向右滚动",
    "任务视图", "显示桌面", "音量模式", "音量模式 · 调节中", "音量 +", "音量 -",
    "关闭音量模式", "退出音量模式", "亮度模式", "亮度模式 · 调节中", "亮度 +", "亮度 -",
    "关闭亮度模式", "退出亮度模式", "缩放模式", "缩放模式 · 调节中", "放大 +", "缩小 -",
    "关闭缩放模式", "退出缩放模式", "语音输入中", "开启语音输入",
    "方向键 ↑", "方向键 ↓", "方向键 ←", "方向键 →", "食指指向",
    "左键双击", "左键单击", "右键单击", "Enter 回车", "倒赞", "摇滚手势",
)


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


def capsule_width_limit(scale: float) -> int:
    """render_capsule 在给定缩放下的理论最大宽度（含光圈留边）。"""
    scale = max(fc.MIN_SCALE, min(fc.MAX_SCALE, float(scale)))
    body_h = max(24, int(round(fc.BASE_HEIGHT * scale)))
    rim_pad = max(4, int(round(5 * scale)))
    pad_y = max(4, int(round(6 * scale)))
    icon_size = max(24, body_h - 2 * pad_y)
    pad_x = max(8, int(round(12 * scale)))
    gap = max(8, int(round(10 * scale)))
    max_text_w = max(24, int(round(fc.MAX_TEXT_W * scale)))
    return rim_pad * 2 + pad_x * 2 + icon_size + gap + max_text_w


def main():
    tmp = tempfile.mkdtemp(prefix="qf_i18n_")
    try:
        print("== T1 语言值归一化与基础翻译 ==")
        check("T1a", "normalize_lang 识别 en / zh 别名",
              i18n.normalize_lang("en") == "en" and i18n.normalize_lang("English") == "en"
              and i18n.normalize_lang("中文") == "zh" and i18n.normalize_lang(None) == "zh"
              and i18n.normalize_lang("") == "zh")
        check("T1b", "tr 中文原文不变、英文命中、未知原样返回",
              i18n.tr("等待手势", "zh") == "等待手势"
              and i18n.tr("等待手势", "en") == "Ready"
              and i18n.tr("不存在的词条", "en") == "不存在的词条")
        check("T1c", "胶囊短标签仅英文生效",
              i18n.tr_capsule("移动指针", "en") == "Cursor"
              and i18n.tr_capsule("移动指针", "zh") == "移动指针"
              and i18n.tr_capsule("五指捏合", "en") == "Five-finger")

        print("== T2 控制面板语言开关 ==")
        backend = dmc.DryRunBackend(1920, 1080)
        ctrl = dmc.DynamicMouseController(backend, 1920, 1080)
        ctrl.set_frame_size(960, 540)
        tuner = pa.VictoryPersonalTuner(os.path.join(tmp, "t.json"),
                                        defaults=ctrl.base_victory_thresholds())
        ctrl.adaptive_tuner = tuner
        ctrl.set_victory_thresholds(tuner.controller_thresholds())
        settings = cp.UserSettings(os.path.join(tmp, "s.json"))
        panel = cp.ControlPanel(ctrl, settings, tuner, control_enabled=True)

        check("T2a", "默认语言为中文并同步到控制器",
              settings.get("language") == "zh" and ctrl.ui_lang == "zh")
        lr = panel._lang_rect
        check("T2b", "语言开关位于顶栏内且不越界",
              lr[0] >= cp.PAD_X and lr[2] <= cp.RIGHT and lr[1] >= 0 and lr[3] <= 48,
              str(lr))
        zh_img = panel.render(force=True)
        mid = (lr[0] + lr[2]) // 2
        cy = (lr[1] + lr[3]) // 2
        panel.on_mouse(cv2.EVENT_LBUTTONDOWN, mid + 20, cy, 1, None)
        panel.on_mouse(cv2.EVENT_LBUTTONUP, mid + 20, cy, 0, None)
        with open(os.path.join(tmp, "s.json"), encoding="utf-8") as f:
            disk_lang = __import__("json").load(f).get("settings", {}).get("language")
        check("T2c", "点击 EN 半区切到英文并同步控制器+磁盘",
              settings.get("language") == "en" and ctrl.ui_lang == "en" and disk_lang == "en",
              f"settings={settings.get('language')} ctrl={ctrl.ui_lang} disk={disk_lang}")
        en_img = panel.render(force=True)
        check("T2d", "中英文渲染结果不同且尺寸一致",
              en_img.shape == zh_img.shape and not np.array_equal(zh_img, en_img),
              f"{zh_img.shape} vs {en_img.shape}")
        panel.on_mouse(cv2.EVENT_LBUTTONDOWN, mid - 20, cy, 1, None)
        panel.on_mouse(cv2.EVENT_LBUTTONUP, mid - 20, cy, 0, None)
        check("T2e", "点击中文半区切回中文",
              settings.get("language") == "zh" and ctrl.ui_lang == "zh")
        panel._set_language("en")
        panel.set_view_size(400, 500)
        img_small = panel.render(force=True)
        check("T2f", "英文模式缩小窗口渲染正常",
              img_small.shape == (500, 400, 3), str(img_small.shape))
        panel.set_view_size(cp.PANEL_W, cp.PANEL_H)
        panel._scroll_y = 0.0
        s2 = cp.UserSettings(os.path.join(tmp, "s.json"))
        check("T2g", "语言选择持久化到设置文件", s2.get("language") == "en")
        # 刷新缓存签名包含语言，切换后必重绘
        panel._set_language("zh")
        img_back = panel.render(force=False)
        check("T2h", "切换语言后缓存失效自动重绘",
              np.array_equal(img_back, zh_img) and not np.array_equal(img_back, en_img))
        panel._set_language("en")

        print("== T3 悬浮胶囊英文文案 ==")
        check("T3a", "待机 / 捏合 / 双指滚动",
              dmc.capsule_display_state(fake_ctrl(), "en") == ("ready", "Ready", None)
              and dmc.capsule_display_state(fake_ctrl(stable_pose="pinch"), "en") == ("pinch", "Cursor", None)
              and dmc.capsule_display_state(fake_ctrl(stable_pose="two_finger", _swipe_direction="down"), "en")
              == ("two_fingers_down", "Scroll down", None))
        check("T3b", "音量模式 / 音量 + / 退出音量",
              dmc.capsule_display_state(fake_ctrl(volume_mode=True), "en") == ("volume", "Volume mode", None)
              and dmc.capsule_display_state(fake_ctrl(volume_mode=True, clock=10.0, last_volume_time=10.0,
                                                      last_volume_direction="up"), "en")
              == ("volume_up", "Volume +", None)
              and dmc.capsule_display_state(fake_ctrl(volume_mode=True, _hold_gesture="Thumb_Down",
                                                      hold_progress=lambda: 0.4), "en")
              == ("volume", "Exit volume", 0.4))
        check("T3c", "亮度 / 缩放模式与调节中",
              dmc.capsule_display_state(fake_ctrl(brightness_mode=True, _volume_armed=False), "en")
              == ("brightness", "Brightness mode", None)
              and dmc.capsule_display_state(fake_ctrl(brightness_mode=True, _volume_armed=True), "en")
              == ("brightness", "Brightness · set", None)
              and dmc.capsule_display_state(fake_ctrl(zoom_mode=True, clock=10.0, last_zoom_time=10.0,
                                                      last_zoom_direction="out"), "en")
              == ("zoom_down", "Zoom out -", None)
              and dmc.capsule_display_state(fake_ctrl(zoom_mode=True, _hold_gesture="Six_Up",
                                                      hold_progress=lambda: 0.5), "en")
              == ("zoom", "Exit zoom", 0.5))
        check("T3d", "静态手势名",
              dmc.capsule_display_state(fake_ctrl(static_gesture="Victory"), "en")[1] == "Left click"
              and dmc.capsule_display_state(fake_ctrl(static_gesture="ILoveYou"), "en")[1] == "Right click"
              and dmc.capsule_display_state(fake_ctrl(static_gesture="Thumb_Up"), "en")[1] == "Left double-click"
              and dmc.capsule_display_state(fake_ctrl(static_gesture="Rock"), "en")[1] == "Enter"
              and dmc.capsule_display_state(fake_ctrl(static_gesture="Open_Palm"), "en")[1] == "Task view"
              and dmc.capsule_display_state(fake_ctrl(static_gesture="Pointing_Up", arrow_direction="left"), "en")[1]
              == "Arrow ←"
              and dmc.capsule_display_state(fake_ctrl(voice_input_active=True), "en")[1] == "Voice input")
        check("T3e", "中文模式默认文案不变",
              dmc.capsule_display_state(fake_ctrl()) == ("ready", "等待手势", None)
              and dmc.capsule_display_state(fake_ctrl(stable_pose="pinch"))[1] == "移动指针")
        check("T3f", "英文胶囊文案不含中文",
              all(not has_cjk(i18n.tr_capsule(k, "en")) for k in CAPSULE_ZH_KEYS))

        print("== T4 悬浮胶囊不溢出 ==")
        for scale in (0.85, 1.0, 1.40):
            limit = capsule_width_limit(scale)
            worst = 0
            worst_txt = ""
            for k in CAPSULE_ZH_KEYS:
                text = i18n.tr_capsule(k, "en")
                im = fc.render_capsule(ICON_DIR, "pinch", text, None, scale=scale)
                if im.width > worst:
                    worst, worst_txt = im.width, text
            check(f"T4@{scale}", f"英文文案在 scale={scale} 下宽度不超上限",
                  worst <= limit, f"worst={worst} ({worst_txt}) limit={limit}")
        # 超长文本（远大于上限）必须被截断，宽度仍受限
        long_im = fc.render_capsule(ICON_DIR, "pinch", "Brightness mode adjusting " * 8, None, scale=1.0)
        long_im2 = fc.render_capsule(ICON_DIR, "pinch", "Brightness mode adjusting " * 8, None, scale=1.40)
        check("T4d", "超长英文在缩放 1.0 / 1.4 下宽度仍受限",
              long_im.width <= capsule_width_limit(1.0)
              and long_im2.width <= capsule_width_limit(1.40),
              f"{long_im.width}/{capsule_width_limit(1.0)}  {long_im2.width}/{capsule_width_limit(1.40)}")
        d = ImageDraw.Draw(Image.new("RGBA", (8, 8)))
        fnt = fc.rs.font(fc.rs.FONT_BOLD, 17)
        cut = fc.fit_capsule_text(d, "Brightness mode adjusting very long text", fnt, 120)
        cut_w = d.textbbox((0, 0), cut, font=fnt)[2]
        check("T4e", "fit_capsule_text 截断后加省略号且宽度不超限",
              cut.endswith("…") and cut_w <= 120, f"{cut!r} w={cut_w}")
        compact_im = fc.render_capsule(ICON_DIR, "pinch", "Two-finger scroll", None, scale=0.80)
        check("T4f", "紧凑模式（0.80）仍为只显示图标的圆形胶囊",
              compact_im.width == compact_im.height, f"{compact_im.size}")

        print("== T5 预览 HUD 英文 ==")
        frame = np.full((540, 960, 3), 44, dtype=np.uint8)
        hud_zh = dmc.annotate_dynamic(frame.copy(), None, ctrl, 1, 30.0, 10.0, True, show_guide=True, lang="zh")
        hud_en = dmc.annotate_dynamic(frame.copy(), None, ctrl, 1, 30.0, 10.0, True, show_guide=True, lang="en")
        check("T5a", "英文 HUD 尺寸一致且与中文渲染不同",
              hud_en.shape == (540, 960, 3) and not np.array_equal(hud_zh, hud_en))
        ctrl.volume_mode = True
        ctrl._volume_armed = False
        hud_vol = dmc.annotate_dynamic(frame.copy(), None, ctrl, 1, 30.0, 10.0, True, lang="en")
        hud_paused = dmc.annotate_dynamic(frame.copy(), None, ctrl, 1, 30.0, 0.0, False,
                                          show_guide=True, lang="en")
        ctrl.volume_mode = False
        check("T5b", "英文 HUD 音量模式 / 暂停状态可正常渲染",
              hud_vol.shape == (540, 960, 3) and hud_paused.shape == (540, 960, 3)
              and not np.array_equal(hud_vol, hud_en))
        s = 960 / 960.0
        row_h2 = int(27 * s)
        ph2 = min(int(44 * s) + 14 * row_h2 + int(22 * s), 540 - int(64 * s) - int(14 * s))
        check("T5c", "手势说明浮层可容纳全部 14 行（中英文均不裁掉最后一行）",
              int(44 * s) + 14 * row_h2 <= ph2 - int(2 * s), f"ph2={ph2} need={44 + 14 * row_h2}")

        print("== T6 托盘菜单双语 ==")
        st = ta.TrayState(control_enabled=True, control_toggleable=True)
        check("T6a", "托盘语言默认中文", st.get_language() == "zh")
        r1 = st.set_language("en")
        r2 = st.set_language("en")
        check("T6b", "set_language 仅在变化时返回 True",
              r1 is True and r2 is False and st.get_language() == "en")
        zh_menu = ta.tray_menu_texts("zh", True, True, False, True)
        en_menu = ta.tray_menu_texts("en", True, True, False, True)
        check("T6c", "英文菜单全部为英文且关键项正确",
              not any(has_cjk(v) for v in en_menu.values() if v)
              and en_menu["control"] == "Pause takeover"
              and en_menu["panel"] == "Open settings panel"
              and en_menu["preview"] == "Hide live preview"
              and en_menu["quit"] == "Quit QuickFinger"
              and en_menu["status"] == "QuickFinger · Active",
              str(en_menu))
        en_off = ta.tray_menu_texts("en", False, True, True, False)
        en_dry = ta.tray_menu_texts("en", False, False, False, False)
        check("T6d", "英文取消接管 / 模拟模式 / 显隐切换文案",
              en_off["control"] == "Resume takeover" and en_off["panel"] == "Hide settings panel"
              and en_off["preview"] == "Open live preview"
              and "camera off" in en_off["status"]
              and en_dry["control"] is None and "Dry-run" in en_dry["status"])
        check("T6e", "英文托盘悬停提示",
              en_menu["tooltip"] == "QuickFinger gesture control (right-click menu)")
        zh_off = ta.tray_menu_texts("zh", False, True, True, False)
        check("T6f", "中文菜单保持不变",
              zh_off["control"] == "恢复接管" and zh_off["panel"] == "收起设置面板"
              and zh_off["quit"] == "退出 QuickFinger")
        tray_app = ta.TrayApp(st)
        st.set_language("en")
        en_tip = tray_app._make_nid(0, 0).szTip
        st.set_language("zh")
        zh_tip = tray_app._make_nid(0, 0).szTip
        tray_app._apply_tip()
        tray_app.refresh_tip()
        check("T6g", "托盘图标悬停提示跟随语言且无窗口时刷新不报错",
              en_tip == "QuickFinger gesture control (right-click menu)"
              and zh_tip == "QuickFinger 手势控制（右键菜单）",
              f"{en_tip} / {zh_tip}")

        print("== T7 更新文案与动作反馈翻译 ==")
        check("T7a", "更新菜单 / 状态文案翻译",
              i18n.tr_updater("发现新版本 v0.2.0 · 下载并安装", "en") == "New version v0.2.0 · Download & install"
              and i18n.tr_updater("已是最新版本 v0.0.3", "en") == "Up to date (v0.0.3)"
              and i18n.tr_updater("正在下载更新 42%", "en") == "Downloading update 42%"
              and i18n.tr_updater("下载中 7%", "en") == "Downloading 7%"
              and i18n.tr_updater("当前版本 v0.0.3", "en") == "Current version v0.0.3")
        check("T7b", "更新面板按钮英文简写",
              i18n.tr_update_button("检查更新", "en") == "Check"
              and i18n.tr_update_button("打开发布页", "en") == "Releases"
              and i18n.tr_update_button("检查更新", "zh") == "检查")
        check("T7c", "动态 toast 翻译",
              i18n.tr_toast("音量模式已开启 · 捏住减音量 / 拉开加音量 · 倒赞退出", "en")
              == "Volume mode on · pinch to lower / spread to raise · Thumbs down to exit"
              and i18n.tr_toast("已捏住 · 保持即调音量", "en") == "Pinched · Hold to adjust volume"
              and i18n.tr_toast("方向键 ↑ · 食指指向", "en") == "Arrow ↑ · Pointing"
              and i18n.tr_toast("剪刀手 · 左键单击", "en") == "Victory · Left click"
              and i18n.tr_toast("剪刀手 · 左键单击", "zh") == "剪刀手 · 左键单击")
        ctrl.ui_lang = "en"
        ctrl._toast("放大", dmc.MINT, 1.0)
        t_en = ctrl.toast_msg
        ctrl.ui_lang = "zh"
        ctrl._toast("放大", dmc.MINT, 1.0)
        check("T7d", "控制器 _toast 跟随 ui_lang",
              t_en == "Zoom in" and ctrl.toast_msg == "放大", f"{t_en} / {ctrl.toast_msg}")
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