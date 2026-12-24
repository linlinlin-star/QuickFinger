# -*- coding: utf-8 -*-
"""用 PyInstaller 打包 run_dynamic_control.py 为当前平台的可执行文件。

输出：mediapipe_demo/dist/quickefiger(.exe)
用法（在任意目录）：python mediapipe_demo/build_release.py
版本号：优先使用环境变量 QUICKFINGER_VERSION（如 v0.2.0 / 0.2.0），否则使用 version.py。
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from version import APP_VERSION  # noqa: E402

# 运行时需要的资源：(源路径, 打包后的目标目录)
# 只打包运行所需文件（模型、托盘/窗口图标、胶囊图标），不要把演示视频和图片塞进 exe。
RUNTIME_DATA = [
    (os.path.join("assets", "gesture_recognizer.task"), "assets"),
    (os.path.join("assets", "tray_icon.ico"), "assets"),
    (os.path.join("assets", "gesture_icons"), os.path.join("assets", "gesture_icons")),
]


def release_version() -> str:
    raw = os.environ.get("QUICKFINGER_VERSION", "").strip()
    m = re.match(r"^[vV]?(\d+(?:\.\d+)*)$", raw)
    if m:
        return m.group(1)
    return APP_VERSION


def main():
    version = release_version()
    version_dir = tempfile.mkdtemp(prefix="qf_build_version_")
    version_file = os.path.join(version_dir, "app_version.txt")
    with open(version_file, "w", encoding="utf-8") as f:
        f.write(version + "\n")
    args = [
        "--noconfirm",
        "--clean",
        "--onefile",
        "--windowed",
        "--name", "quickefiger",
        "--icon", os.path.join("assets", "tray_icon.ico"),
    ]
    for src, dest in RUNTIME_DATA:
        args += ["--add-data", f"{src}{os.pathsep}{dest}"]
    args += [
        "--add-data", version_file + os.pathsep + ".",
        "--collect-all", "mediapipe",
        # 打包瘦身：run_stream 已改为仅在保存视频转码时才懒加载 imageio_ffmpeg，故此处可安全排除
        # 其约 100MB 跨平台 ffmpeg 二进制。注意不可排除 matplotlib：mediapipe.tasks.python.vision.drawing_utils
        # 在模块顶层 import matplotlib.pyplot，排除会导致打包后 import mediapipe 直接失败。
        "--exclude-module", "imageio_ffmpeg",
        # 通过 app_entry.py 启动：统一捕获顶层导入期与运行期异常并落盘 last_crash.log 后非零退出。
        "app_entry.py",
    ]
    print(f"Building QuickFinger version {version}")
    try:
        subprocess.check_call([sys.executable, "-m", "PyInstaller", *args], cwd=HERE)
    finally:
        shutil.rmtree(version_dir, ignore_errors=True)


if __name__ == "__main__":
    main()