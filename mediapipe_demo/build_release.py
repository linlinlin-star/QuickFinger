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

DATA = os.path.join("assets", "gesture_recognizer.task") + os.pathsep + "assets"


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
        "--add-data", DATA,
        "--add-data", version_file + os.pathsep + ".",
        "--collect-all", "mediapipe",
        "run_dynamic_control.py",
    ]
    print(f"Building QuickFinger version {version}")
    try:
        subprocess.check_call([sys.executable, "-m", "PyInstaller", *args], cwd=HERE)
    finally:
        shutil.rmtree(version_dir, ignore_errors=True)


if __name__ == "__main__":
    main()