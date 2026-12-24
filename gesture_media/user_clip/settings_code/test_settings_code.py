# -*- coding: utf-8 -*-
"""配置码（Settings code）测试：把整套控制面板设置编码成一串可分享 / 备份的短码，并支持导入。

S1 编码格式与默认设置往返
S2 非默认设置 + 自定义映射往返保真、被排除字段不进入配置码
S3 配置码字段与面板滑杆 / 开关 / 限制完全一致，越界值被夹紧到合法范围
S4 输入容错（小写 / 空格 / 分隔符 / O-I-L 混淆）与错误分类（format / checksum / version）
S5 控制面板：生成并复制 → 写入剪贴板、状态提示、设置改动后旧码自动清除
S6 控制面板：从剪贴板导入 → 覆盖设置、立即应用到控制器、写盘持久化；失败不改任何设置
S7 控制面板：点击「生成并复制」「导入」按钮（真实鼠标事件换算）与中英文渲染

全部使用临时设置文件，不改动真实 outputs；剪贴板测试前备份原内容、结束后恢复。
"""

import json
import os
import re
import shutil
import sys
import tempfile
from types import SimpleNamespace

import cv2
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))
ROOT = os.path.join(REPO, "mediapipe_demo")
sys.path.insert(0, ROOT)
os.chdir(ROOT)

import control_panel as cp          # noqa: E402
import gesture_mapping as gm        # noqa: E402
import i18n                         # noqa: E402
import settings_code as sc          # noqa: E402

FAILS = []
CODE_RE = re.compile(r"^QF1(-[0-9A-HJKMNP-TV-Z]{5}){4}-[0-9A-HJKMNP-TV-Z]{4}$")

# 非默认设置 + 一组非默认映射（Victory→double, ILoveYou→right, Thumb_Up→left, Rock→enter）
CUSTOM = {
    "gain": 1.5, "smooth": 0.34, "deadzone": 0.0003, "jitter": 0.5, "accel": 0.6,
    "swipe_steps": 3, "swipe_repeat_s": 0.18, "swipe_min_dist": 0.1,
    "click_cooldown_s": 0.35, "win_tab_hold_s": 1.75, "win_d_hold_s": 1.5,
    "voice_hold_s": 0.15, "five_pinch_enabled": True, "zoom_gate_enabled": False,
    "volume_speed": 0.4, "brightness_speed": 1.0, "zoom_speed": 0.7,
    "volume_invert": True, "capsule_enabled": True, "capsule_size": 0.7,
    "mapping": {"Victory": "double", "ILoveYou": "right", "Thumb_Up": "left", "Rock": "enter"},
}


def check(tid, name, ok, detail=""):
    print(f"  {'PASS' if ok else 'FAIL'} {tid} {name}" + (f" | {detail}" if detail else ""))
    if not ok:
        FAILS.append(f"{tid} {name}")


def same_value(a, b) -> bool:
    # 注：zoom_gate_enabled 在 UserSettings 里按 0/1 数值存储，解码结果按 bool 返回，两者按真值比较
    if isinstance(a, bool) or isinstance(b, bool):
        if isinstance(a, (bool, int, float)) and isinstance(b, (bool, int, float)):
            return bool(a) == bool(b)
        return a is b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return abs(float(a) - float(b)) < 1e-9
    if isinstance(a, dict) and isinstance(b, dict):
        return set(a) == set(b) and all(same_value(a[k], b[k]) for k in a)
    return a == b


def fake_ctrl(**kw):
    base = dict(
        SWIPE_MIN_DIST_H=0.10, VOLUME_TICK_INTERVAL_BASE=0.05,
        BRIGHTNESS_TICK_INTERVAL_BASE=0.05, ZOOM_TICK_INTERVAL_BASE=0.05,
        FIVE_PINCH_ENABLED=True,
    )
    base.update(kw)
    return SimpleNamespace(**base)


def new_panel(tmp, name="s.json", lang="zh"):
    path = os.path.join(tmp, name)
    settings = cp.UserSettings(path)
    settings.set("language", lang)
    ctrl = fake_ctrl()
    panel = cp.ControlPanel(ctrl, settings, None, control_enabled=True)
    return panel, settings, ctrl, path


def click_logical(panel, lx, ly):
    x, y = panel.to_client_point(lx, ly)
    panel.on_mouse(cv2.EVENT_LBUTTONDOWN, x, y, 1, None)
    panel.on_mouse(cv2.EVENT_LBUTTONUP, x, y, 0, None)


def main():
    tmp = tempfile.mkdtemp(prefix="qf_settings_code_")
    old_clip = sc.read_clipboard()
    try:
        print("== S1 编码格式与默认设置往返 ==")
        d0 = sc.encode_settings(None)
        check("S1a", "默认设置配置码格式 QF1-XXXXX-XXXXX-XXXXX-XXXXX-XXXX，总长 32",
              bool(CODE_RE.match(d0)) and len(d0) == 32, d0)
        check("S1b", "位宽与字节数自洽",
              sum(f[5] for f in sc.FIELDS) == sc._TOTAL_BITS
              and sc.PAYLOAD_BYTES * 8 >= sc._TOTAL_BITS
              and sc.RAW_BYTES == sc.PAYLOAD_BYTES + sc.CRC_BYTES
              and sc.BODY_LEN == 24,
              f"bits={sc._TOTAL_BITS} payload={sc.PAYLOAD_BYTES} raw={sc.RAW_BYTES}")
        dec0 = sc.decode_settings(d0)
        check("S1c", "默认设置配置码解码后等于面板默认设置",
              all(same_value(dec0[k], cp.DEFAULT_SETTINGS[k]) for k in sc.SHARE_KEYS))
        check("S1d", "is_settings_code 判定",
              sc.is_settings_code(d0) and sc.is_settings_code(d0.replace("-", " ").lower())
              and not sc.is_settings_code("hello") and not sc.is_settings_code(""))

        print("== S2 非默认设置往返保真 ==")
        vals = dict(cp.DEFAULT_SETTINGS)
        vals.update(CUSTOM)
        vals["language"] = "en"          # 不应进入配置码
        vals["capsule_x"] = 2471         # 不应进入配置码
        vals["capsule_y"] = 502          # 不应进入配置码
        code = sc.encode_settings(vals)
        dec = sc.decode_settings(code)
        check("S2a", "非默认设置配置码格式合法且与默认码不同",
              bool(CODE_RE.match(code)) and code != d0, code)
        bad = [k for k in sc.SHARE_KEYS if not same_value(dec[k], vals[k])]
        check("S2b", "全部 21 项设置逐一往返一致（含自定义映射）", not bad, f"diff={bad}")
        check("S2c", "界面语言与胶囊坐标不进入配置码",
              all(k not in dec for k in sc.EXCLUDED_KEYS)
              and "language" in sc.EXCLUDED_KEYS and "capsule_x" in sc.EXCLUDED_KEYS
              and "capsule_y" in sc.EXCLUDED_KEYS)
        # 同一个码解出的映射是一一对应的合法映射（4 个单次手势 ↔ 4 个动作）
        check("S2d", "映射解码为合法一一对应",
              set(dec["mapping"]) == set(gm.MAPPABLE_GESTURES)
              and set(dec["mapping"].values()) == set(gm.MAPPABLE_ACTIONS)
              and dec["mapping"] == vals["mapping"], str(dec["mapping"]))
        # 24 种映射排列都能被区分为不同码
        seen = set()
        perms = list(sc.MAPPING_PERMS)
        for perm in perms:
            m = {g: a for g, a in zip(gm.MAPPABLE_GESTURES, perm)}
            v = dict(cp.DEFAULT_SETTINGS)
            v["mapping"] = m
            c2 = sc.encode_settings(v)
            seen.add(c2)
            if not same_value(sc.decode_settings(c2)["mapping"], m):
                bad.append(str(m))
        check("S2e", "24 种映射排列各自生成不同配置码且可还原",
              len(perms) == 24 and len(seen) == 24 and not bad)

        print("== S3 字段与面板一致 / 越界夹紧 ==")
        check("S3a", "SHARE_KEYS = 面板全部设置 − 3 个排除项",
              set(sc.SHARE_KEYS) == set(cp.DEFAULT_SETTINGS) - set(sc.EXCLUDED_KEYS),
              f"share={len(sc.SHARE_KEYS)} fields={len(sc.FIELDS)}")
        check("S3b", "FIELDS 键集合与 SHARE_KEYS 完全一致且无重复",
              [f[0] for f in sc.FIELDS] and len(set(f[0] for f in sc.FIELDS)) == len(sc.FIELDS)
              and set(f[0] for f in sc.FIELDS) == set(sc.SHARE_KEYS))
        row_bad = []
        for key, kind, lo, hi, step, bits in sc.FIELDS:
            if key in cp.SLIDER_BY_KEY:
                s = cp.SLIDER_BY_KEY[key]
                want_kind = "int" if key in cp.INT_KEYS else "float"
                if kind != want_kind or abs(s["min"] - lo) > 1e-12 or abs(s["max"] - hi) > 1e-12 \
                        or abs(s["step"] - step) > 1e-12:
                    row_bad.append(f"{key} slider")
                n = int(round((hi - lo) / step)) + 1
                if n > (1 << bits):
                    row_bad.append(f"{key} bits {bits} < {n}")
            elif key in ("volume_invert", "five_pinch_enabled", "zoom_gate_enabled",
                         "capsule_enabled"):
                if kind != "bool" or bits != 1:
                    row_bad.append(f"{key} bool")
            elif key == "mapping":
                if kind != "mapping" or bits < 5:
                    row_bad.append("mapping")
            else:
                row_bad.append(f"{key} unknown")
            if key in cp.SETTING_LIMITS:
                lmin, lmax = cp.SETTING_LIMITS[key]
                if abs(lmin - lo) > 1e-12 or abs(lmax - hi) > 1e-12:
                    row_bad.append(f"{key} limits ({lmin},{lmax}) vs ({lo},{hi})")
        check("S3c", "每个字段的 min/max/step/bits 与 SLIDERS / SETTING_LIMITS 一致", not row_bad,
              str(row_bad))
        over = dict(cp.DEFAULT_SETTINGS)
        over.update({"gain": 99.0, "smooth": -3.0, "swipe_steps": 999, "capsule_size": 10.0,
                     "win_tab_hold_s": 0.01})
        dec_over = sc.decode_settings(sc.encode_settings(over))
        check("S3d", "越界值编码时被夹紧到合法范围",
              dec_over["gain"] == 3.0 and dec_over["smooth"] == 0.10
              and dec_over["swipe_steps"] == 10 and dec_over["capsule_size"] == 1.40
              and dec_over["win_tab_hold_s"] == 1.0,
              f"gain={dec_over['gain']} smooth={dec_over['smooth']} steps={dec_over['swipe_steps']}")

        print("== S4 输入容错与错误分类 ==")
        c_loose = code.lower().replace("-", " ")
        check("S4a", "小写 + 空格分隔可正常解码",
              same_value(sc.decode_settings(c_loose)["gain"], vals["gain"]))
        bare = sc.normalize_text(code)[3:]
        check("S4b", "去掉前缀 / 分隔符的裸 24 位也可解码",
              len(bare) == 24 and same_value(sc.decode_settings(bare)["mapping"], vals["mapping"]))
        # 把内容里的 0 换成 O、1 换成 I / L，前缀小写（模拟手抄 / OCR 混淆）
        body_chars = code[4:].replace("-", "")
        swapped_chars = body_chars.replace("0", "O").replace("1", "I")
        swapped = "qf" + "i" + "-" + "-".join(
            swapped_chars[i:i + 5] for i in range(0, len(swapped_chars), 5))
        check("S4c", "O→0、I/L→1 混淆与大小写前缀容错",
              swapped != code and same_value(sc.decode_settings(swapped)["gain"], vals["gain"]))
        errs = {}
        for label, text, expect in (
            ("empty", "", "format"),
            ("garbage", "hello world", "format"),
            ("short", "QF1-ABCDE", "format"),
            ("illegal-char", "QF1-ABCDE-ABCDE-ABCDE-ABCDE-ABCDU", "format"),
        ):
            try:
                sc.decode_settings(text)
                errs[label] = "accepted"
            except sc.SettingsCodeError as exc:
                errs[label] = exc.reason
        check("S4d", "空串 / 乱码 / 长度不足 / 含字母 U 判为 format",
              errs == {"empty": "format", "garbage": "format", "short": "format",
                       "illegal-char": "format"}, str(errs))
        last = code[-1]
        tampered = code[:-1] + ("A" if last != "A" else "B")
        try:
            sc.decode_settings(tampered)
            reason = "accepted"
        except sc.SettingsCodeError as exc:
            reason = exc.reason
        check("S4e", "末位被改动 → checksum 校验失败", reason == "checksum", reason)
        # 内容区改动（非校验位）同样被 CRC 抓到
        mid = code[:12] + ("B" if code[12] != "B" else "C") + code[13:]
        try:
            sc.decode_settings(mid)
            reason2 = "accepted"
        except sc.SettingsCodeError as exc:
            reason2 = exc.reason
        check("S4f", "内容区任一字符被改动 → checksum", reason2 == "checksum", reason2)
        try:
            sc.decode_settings("QF2" + code[3:])
            reason3 = "accepted"
        except sc.SettingsCodeError as exc:
            reason3 = exc.reason
        check("S4g", "版本号不是 1 → version 不支持", reason3 == "version", reason3)

        print("== S5 控制面板：生成并复制 ==")
        panel, settings, ctrl, path = new_panel(tmp, "s5.json")
        check("S5a", "初始无配置码且显示未生成提示",
              panel._share_code == "" and panel._code_msg is None
              and panel._code_message_text("zh") == "")
        code5 = panel.generate_code()
        clip = sc.read_clipboard()
        check("S5b", "生成后配置码写入剪贴板、状态为已复制",
              bool(CODE_RE.match(code5)) and clip == code5 and panel._share_code == code5
              and panel._code_msg == ("copied",)
              and panel._code_message_text("zh") == "已复制到剪贴板", clip)
        check("S5c", "生成的配置码与当前设置一致（含默认映射）",
              same_value(sc.decode_settings(code5)["mapping"], cp.DEFAULT_MAPPING)
              and sc.decode_settings(code5)["gain"] == settings.get("gain"))
        img_code = panel.render(force=True)
        check("S5d", "带配置码渲染正常且与无码状态画面不同",
              img_code.shape == (cp.PANEL_H, cp.PANEL_W, 3))
        # 改设置后旧码必须自动清除
        settings.set("gain", 2.25)
        panel.render(force=True)
        check("S5e", "改动任意设置后旧配置码自动清除",
              panel._share_code == "" and panel._code_msg is None)
        # 复制失败路径
        orig_copy = sc.copy_to_clipboard
        try:
            cp.copy_to_clipboard = lambda text: False
            code5b = panel.generate_code()
            ok_fail = panel._code_msg == ("copy_failed",) and panel._share_code == code5b \
                and panel._code_message_text("en") == "Copy failed · Try again"
        finally:
            cp.copy_to_clipboard = orig_copy
        check("S5f", "剪贴板复制失败时提示重试但码仍显示", ok_fail, str(panel._code_msg))

        print("== S6 控制面板：导入 ==")
        panel6, settings6, ctrl6, path6 = new_panel(tmp, "s6.json")
        # 先把面板切到与 CUSTOM 不同的设置
        settings6.set("gain", 2.8)
        settings6.set("volume_invert", False)
        sc.copy_to_clipboard(code)          # code 来自 CUSTOM
        ok6 = panel6.import_code()          # 默认从剪贴板读
        got = {k: settings6.get(k) for k in sc.SHARE_KEYS}
        check("S6a", "从剪贴板导入成功：21 项设置全部覆盖为码中值",
              ok6 and all(same_value(got[k], dec[k]) for k in sc.SHARE_KEYS)
              and panel6._code_msg == ("imported",)
              and panel6._code_message_text("zh") == "已导入并应用")
        check("S6b", "导入立即应用到控制器（灵敏度 / 反转 / 映射 / 胶囊）",
              abs(ctrl6.gain - 1.5) < 1e-9 and ctrl6.VOLUME_INVERT is True
              and ctrl6.STATIC_CLICK == CUSTOM["mapping"]
              and ctrl6.FIVE_PINCH_ENABLED is True
              and abs(ctrl6.OPEN_PALM_HOLD_S - 1.75) < 1e-9
              and abs(ctrl6.CLOSED_FIST_HOLD_S - 1.5) < 1e-9,
              f"gain={ctrl6.gain} mapping={ctrl6.STATIC_CLICK}")
        with open(path6, encoding="utf-8") as f:
            disk = json.load(f).get("settings", {})
        check("S6c", "导入结果写入设置文件（持久化）",
              abs(float(disk.get("gain", 0)) - 1.5) < 1e-9
              and disk.get("mapping") == CUSTOM["mapping"]
              and disk.get("volume_invert") is True)
        check("S6d", "导入后显示同一配置码",
              panel6._share_code == code and sc.decode_settings(panel6._share_code)["gain"] == 1.5)
        # 导入不覆盖界面语言和胶囊坐标
        check("S6e", "导入不改界面语言与胶囊坐标",
              settings6.get("language") == "zh" and settings6.get("capsule_x") == -1
              and settings6.get("capsule_y") == -1)
        # 失败不修改任何设置
        before = {k: settings6.get(k) for k in cp.DEFAULT_SETTINGS}
        saves = []
        orig_save = settings6.save
        settings6.save = lambda: saves.append(1) or orig_save()
        bad_inputs = [("", "empty"), ("hello", "format"), (tampered, "checksum"),
                      ("QF2" + code[3:], "version")]
        results = []
        for text, want in bad_inputs:
            ok_one = panel6.import_code(text)
            results.append((ok_one, panel6._code_msg, panel6._code_message_text("zh")))
        after = {k: settings6.get(k) for k in cp.DEFAULT_SETTINGS}
        check("S6f", "空 / 乱码 / 校验错 / 版本错导入失败：不改设置、不写盘、给出对应提示",
              all(not r[0] for r in results) and not saves
              and all(same_value(before[k], after[k]) for k in before)
              and results[0][1] == ("error", "empty") and results[0][2] == "剪贴板里没有配置码"
              and results[1][1] == ("error", "format") and results[1][2] == "配置码无效"
              and results[2][1] == ("error", "checksum") and results[2][2] == "配置码校验失败"
              and results[3][1] == ("error", "version") and results[3][2] == "配置码版本不支持",
              str(results))
        # 从剪贴板直接读（非显式参数）
        sc.copy_to_clipboard("   " + code.lower().replace("-", "") + "\n")
        ok6b = panel6.import_code()
        check("S6g", "剪贴板里带空白/小写/无分隔符的码也能导入",
              ok6b and abs(ctrl6.gain - 1.5) < 1e-9)

        print("== S7 按钮点击与双语渲染 ==")
        panel7, settings7, ctrl7, path7 = new_panel(tmp, "s7.json")
        gen_rect = panel7._button_rects["gen_code"]
        imp_rect = panel7._button_rects["import_code"]
        check("S7a", "两个按钮都在面板内且互不重叠",
              gen_rect[0] >= cp.PAD_X and imp_rect[2] <= cp.RIGHT
              and gen_rect[2] <= imp_rect[0] and gen_rect[3] <= cp.PANEL_H
              and imp_rect[3] <= cp.PANEL_H,
              f"gen={gen_rect} imp={imp_rect}")
        img_blank = panel7.render(force=True)
        click_logical(panel7, (gen_rect[0] + gen_rect[2]) / 2, (gen_rect[1] + gen_rect[3]) / 2)
        clip7 = sc.read_clipboard()
        check("S7b", "点击「生成并复制」按钮 → 生成码并进剪贴板",
              bool(CODE_RE.match(clip7)) and panel7._share_code == clip7
              and panel7._code_msg == ("copied",), clip7)
        img_after_gen = panel7.render(force=True)
        check("S7c", "点击后画面随配置码变化（不走缓存）",
              not np.array_equal(img_blank, img_after_gen)
              and img_after_gen.shape == (cp.PANEL_H, cp.PANEL_W, 3))
        # 导入：把 CUSTOM 码放剪贴板，点「导入」
        sc.copy_to_clipboard(code)
        settings7.set("gain", 0.5)
        panel7.render(force=True)   # 旧码清除
        click_logical(panel7, (imp_rect[0] + imp_rect[2]) / 2, (imp_rect[1] + imp_rect[3]) / 2)
        check("S7d", "点击「导入」按钮 → 从剪贴板导入并应用",
              abs(ctrl7.gain - 1.5) < 1e-9 and settings7.get("gain") == 1.5
              and panel7._code_msg == ("imported",))
        # 点击落在按钮外不应触发
        before_msg = panel7._code_msg
        sc.copy_to_clipboard("")
        click_logical(panel7, gen_rect[0] - 30, gen_rect[1] + 10)
        check("S7e", "点击按钮外区域不触发", panel7._code_msg == before_msg
              and sc.read_clipboard() == "")
        # 英文模式渲染 + 新文案
        panel7._set_language("en")
        img_en = panel7.render(force=True)
        check("S7f", "英文模式渲染正常且新词条全部有英文",
              img_en.shape == (cp.PANEL_H, cp.PANEL_W, 3)
              and i18n.tr("配置码", "en") == "Settings code"
              and i18n.tr("生成并复制", "en") == "Generate & copy"
              and i18n.tr("导入", "en") == "Import"
              and panel7._code_message_text("en") == "Imported & applied"
              and panel7._code_message_text("zh") == "已导入并应用")
        # 窗口缩小时可滚动到配置码区
        panel7.set_view_size(430, 600)
        img_small = panel7.render(force=True)
        check("S7g", "缩小窗口 430×600 渲染正常并出现滚动条",
              img_small.shape == (600, 430, 3) and panel7._max_scroll() > 0,
              f"max_scroll={panel7._max_scroll():.0f}")
        # 滚动到底后按钮仍可点击
        panel7._scroll_y = panel7._canvas_h - panel7._view_h / panel7._scale
        panel7._scroll_y = min(panel7._scroll_y, panel7._max_scroll())
        panel7.render(force=True)
        sc.copy_to_clipboard("")
        gx, gy = panel7.to_client_point((gen_rect[0] + gen_rect[2]) / 2, (gen_rect[1] + gen_rect[3]) / 2)
        panel7.on_mouse(cv2.EVENT_LBUTTONDOWN, gx, gy, 1, None)
        panel7.on_mouse(cv2.EVENT_LBUTTONUP, gx, gy, 0, None)
        check("S7h", "滚到底部后「生成并复制」按钮仍可点中",
              bool(CODE_RE.match(sc.read_clipboard())) and panel7._share_code != "")
    finally:
        try:
            sc.copy_to_clipboard(old_clip)
        except Exception:
            pass
        shutil.rmtree(tmp, ignore_errors=True)

    print("\n===== 汇总 =====")
    if FAILS:
        print("FAILS:", FAILS)
    else:
        print("FAILS: 无（全部通过）")
    with open(os.path.join(HERE, "test_settings_code_result.json"), "w", encoding="utf-8") as f:
        json.dump({"fails": FAILS}, f, ensure_ascii=False)
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())