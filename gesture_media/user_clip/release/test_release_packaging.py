# -*- coding: utf-8 -*-
"""打包/安装向导回归测试：冻结版默认控制、资源与用户数据目录、PyInstaller 资源打包、Inno 安装脚本与向导图片。"""
import os
import sys
import tempfile

from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))
ROOT = os.path.join(REPO, "mediapipe_demo")
sys.path.insert(0, ROOT)
os.chdir(ROOT)

import build_release as br          # noqa: E402
import run_dynamic_control as dmc   # noqa: E402
import version as vmod              # noqa: E402

FAILS = []


def check(tid, name, ok, detail=""):
    print(f"  {'PASS' if ok else 'FAIL'} {tid} {name}" + (f" | {detail}" if detail else ""))
    if not ok:
        FAILS.append(f"{tid} {name}")


def main():
    print("== P1 参数解析：源码默认模拟，打包版默认真正接管控制 ==")
    p_src = dmc.build_arg_parser()
    check("P1a", "源码运行默认 control=False，--control 可开启",
          p_src.parse_args([]).control is False and p_src.parse_args(["--control"]).control is True)
    sentinel = object()
    old_frozen = getattr(sys, "frozen", sentinel)
    old_meipass = getattr(sys, "_MEIPASS", sentinel)
    old_appdata = os.environ.get("APPDATA")
    tmp = tempfile.mkdtemp(prefix="qf_pack_")
    meipass = os.path.join(tmp, "meipass")
    os.makedirs(meipass, exist_ok=True)
    appdata = os.path.join(tmp, "appdata")
    os.makedirs(appdata, exist_ok=True)
    try:
        sys.frozen = True
        sys._MEIPASS = meipass
        os.environ["APPDATA"] = appdata
        p_frozen = dmc.build_arg_parser()
        args_default = p_frozen.parse_args([])
        args_off = p_frozen.parse_args(["--no-control"])
        args_on = p_frozen.parse_args(["--control"])
        check("P1b", "打包版默认 control=True，--no-control 可关闭",
              args_default.control is True and args_off.control is False and args_on.control is True)
        check("P1c", "打包版内置资源目录 = _MEIPASS",
              dmc._resource_root() == meipass, dmc._resource_root())
        check("P1d", "打包版用户数据目录 = %APPDATA%\\QuickFinger（不写临时解压目录）",
              dmc._user_data_dir() == os.path.join(appdata, "QuickFinger"),
              dmc._user_data_dir())
    finally:
        if old_frozen is sentinel:
            try:
                delattr(sys, "frozen")
            except AttributeError:
                pass
        else:
            sys.frozen = old_frozen
        if old_meipass is sentinel:
            try:
                delattr(sys, "_MEIPASS")
            except AttributeError:
                pass
        else:
            sys._MEIPASS = old_meipass
        if old_appdata is None:
            os.environ.pop("APPDATA", None)
        else:
            os.environ["APPDATA"] = old_appdata
    check("P1e", "源码运行资源目录 = mediapipe_demo，用户数据目录 = outputs",
          dmc._resource_root() == os.path.abspath(ROOT)
          and dmc._user_data_dir() == os.path.join(os.path.abspath(ROOT), "outputs"),
          dmc._user_data_dir())

    print("== P2 PyInstaller 打包清单 ==")
    run_assets_ok = all(os.path.exists(os.path.join(ROOT, src)) for src, _ in br.RUNTIME_DATA)
    dests = {dest.replace("/", "\\") for _, dest in br.RUNTIME_DATA}
    check("P2a", "运行所需资源全部存在且覆盖模型/托盘图标/胶囊图标",
          run_assets_ok
          and any("gesture_recognizer.task" in src for src, _ in br.RUNTIME_DATA)
          and any("tray_icon.ico" in src for src, _ in br.RUNTIME_DATA)
          and any("gesture_icons" in src for src, _ in br.RUNTIME_DATA)
          and "assets" in dests and os.path.join("assets", "gesture_icons") in dests,
          str(br.RUNTIME_DATA))
    captured = {}
    old_check_call = br.subprocess.check_call
    try:
        def fake_check_call(cmd, cwd=None):
            captured["cmd"] = list(cmd)
            captured["cwd"] = cwd
            return 0
        br.subprocess.check_call = fake_check_call
        br.main()
    finally:
        br.subprocess.check_call = old_check_call
    cmd_line = " ".join(str(x) for x in captured.get("cmd", []))
    check("P2b", "build_release 使用 onefile/windowed 并打入模型、托盘图标、胶囊图标和版本文件",
          "--onefile" in cmd_line and "--windowed" in cmd_line
          and "gesture_recognizer.task" in cmd_line and "tray_icon.ico" in cmd_line
          and "gesture_icons" in cmd_line and "app_version.txt" in cmd_line,
          f"len={len(captured.get('cmd', []))}")

    print("== P3 Inno Setup 安装向导 ==")
    iss_path = os.path.join(REPO, "installer", "QuickFinger.iss")
    iss = open(iss_path, encoding="utf-8").read() if os.path.exists(iss_path) else ""
    check("P3a", "安装脚本存在，可自定义目录（默认 LocalAppData\\Programs\\QuickFinger）",
          "DisableDirPage=no" in iss
          and "DefaultDirName={localappdata}\\Programs\\{#MyAppName}" in iss
          and "PrivilegesRequired=lowest" in iss,
          f"len={len(iss)}")
    check("P3b", "安装脚本配置项目图标、中文向导、快捷方式与卸载项",
          all(k in iss for k in (
              "SetupIconFile=mediapipe_demo\\assets\\tray_icon.ico",
              "WizardImageFile=installer\\assets\\wizard-large.bmp",
              "WizardSmallImageFile=installer\\assets\\wizard-small.bmp",
              "MessagesFile: \"installer\\ChineseSimplified.isl\"",
              "desktopicon",
              "DestName: \"{#MyAppExeName}\"",
              "卸载 {#MyAppName}",
              "postinstall skipifsilent",
          ))
          and os.path.exists(os.path.join(REPO, "installer", "ChineseSimplified.isl")))
    large_path = os.path.join(REPO, "installer", "assets", "wizard-large.bmp")
    small_path = os.path.join(REPO, "installer", "assets", "wizard-small.bmp")
    ok_imgs = False
    try:
        with Image.open(large_path) as li, Image.open(small_path) as si:
            ok_imgs = li.size == (164, 314) and si.size == (55, 55)
    except Exception:
        ok_imgs = False
    check("P3c", "安装向导图片存在且尺寸符合 Inno（左侧 164x314、右上 55x55）", ok_imgs)

    print("== P4 Release 更新说明 ==")
    notes_path = os.path.join(REPO, "docs", "release-notes", f"v{vmod.APP_VERSION}.md")
    notes = open(notes_path, encoding="utf-8").read() if os.path.exists(notes_path) else ""
    check("P4a", f"v{vmod.APP_VERSION} Release 更新说明存在且为中英双语",
          bool(notes) and "## 中文" in notes and "## English" in notes,
          f"len={len(notes)}")
    notes_101 = os.path.join(REPO, "docs", "release-notes", "v1.0.1.md")
    notes_101_text = open(notes_101, encoding="utf-8").read() if os.path.exists(notes_101) else ""
    check("P4a2", "v1.0.1 Release 更新说明中英文均包含模式内调节方式说明",
          all(k in notes_101_text for k in ("音量", "亮度", "缩放", "拇指 + 食指捏合", "拉开", "松开立即停止"))
          and all(k in notes_101_text for k in ("Volume mode", "Brightness mode", "Zoom mode",
                                                "pinch thumb + index finger", "spread them apart",
                                                "release to stop immediately")),
          f"len={len(notes_101_text)}")
    wf_path = os.path.join(REPO, ".github", "workflows", "release.yml")
    wf = open(wf_path, encoding="utf-8").read() if os.path.exists(wf_path) else ""
    check("P4b", "Release 工作流从 docs/release-notes/<tag>.md 写入更新说明，并同步导出给 GitCode",
          "docs/release-notes/${TAG}.md" in wf
          and "gh release edit" in wf and "--notes-file" in wf
          and wf.index("Apply curated release notes") < wf.index("Export release notes")
          and wf.index("Export release notes") < wf.index("Publish to GitCode Release"),
          f"len={len(wf)}")
    wf_ci = os.path.join(REPO, ".github", "workflows", "ci-tests.yml")
    ci_text = open(wf_ci, encoding="utf-8").read() if os.path.exists(wf_ci) else ""
    check("P5", "Release 工作流先跑测试门禁再打包，tag 与 APP_VERSION 一致性校验，GitCode 同步真实 tag 引用",
          all(k in wf for k in ("needs: test", "Run release gate tests",
                                "Verify tag matches app version", "--sync-tag"))
          and wf.index("Run release gate tests") < wf.index("Build executable")
          and "branches: [main, debug]" in ci_text,
          f"len={len(wf)}/{len(ci_text)}")

    print("\n===== 汇总 =====")
    print("FAILS:", "无（全部通过）" if not FAILS else FAILS)
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())