# -*- coding: utf-8 -*-
"""用 PyInstaller 打包 run_dynamic_control.py 为当前平台的可执行文件。

输出：mediapipe_demo/dist/quickefiger(.exe)
用法（在任意目录）：python mediapipe_demo/build_release.py
"""
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join("assets", "gesture_recognizer.task") + os.pathsep + "assets"

args = [
    "--noconfirm",
    "--clean",
    "--onefile",
    "--windowed",
    "--name", "quickefiger",
    "--icon", os.path.join("assets", "tray_icon.ico"),
    "--add-data", DATA,
    "--collect-all", "mediapipe",
    "run_dynamic_control.py",
]

if __name__ == "__main__":
    subprocess.check_call([sys.executable, "-m", "PyInstaller", *args], cwd=HERE)