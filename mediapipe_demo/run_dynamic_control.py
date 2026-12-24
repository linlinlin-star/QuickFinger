# -*- coding: utf-8 -*-
"""MediaPipe 手势操控鼠标（动态手势 + 静态手势）

1) 拇指 + 食指捏合  ->  捏住移动鼠标指针；松开（不再捏合）立即停止。
   - 只在“捏住”期间接管鼠标，采用相对移动（捏住时指针不跳，手往哪边移指针就往哪边移）；
   - 增益默认 1.25×，带轻微平滑和防抖死区。

2) 食指 + 中指伸出并拢  ->  保持方向连续滚动
   - 保持“双指并拢”手型，把双指朝上/下/左/右移动并保持；
   - 向上保持=持续向上滚动，向下=向下滚动，向左=向左滚动，向右=向右滚动；
   - 保持不动时每 0.18s 连续滚动 3 格；手回到起始位置附近即停止，换方向按住即换向。

3) 静态手势（只在动态手势空闲时生效；内置分类去抖 2 帧，竖中指/六手势用关键点几何自研）
   - 剪刀手 Victory   左键单击（同一保持期内不连点，冷却 0.35s）
   - 我爱你 ILoveYou   右键单击（同样不连点，与剪刀手共用 0.35s 冷却）；食指+小指竖起且拇指外伸
   - 摇滚 Rock_On     食指+小指竖起、拇指收拢 = Enter 回车（保持约 0.22 秒触发一次，一次保持只发一次）
   - 点赞 Thumb_Up     左键双击（带拇指伸直/四指蜷起几何校验，一次保持只双击一次）
   - 张开手掌 Open_Palm  按住设定时长（默认 3 秒）= Win+Tab（任务视图：展示后台所有窗口 / 任务）
   - 握拳 Closed_Fist   按住设定时长（默认 3 秒）= Win+D（显示桌面；再按一次恢复），两个动作时长可分别调整，长按期间 HUD 该行有进度条，满格触发一次
   - 倒赞 Thumb_Down（竖起大拇指向下，几何校验）按住 1 秒 = 开启/退出“音量模式”。
     音量模式下鼠标指针/点击/滚动全部暂停，先捏住拇指+食指激活，之后保持捏住=音量持续减、
     拉开拇指食指=音量持续加（不需要反复开合）；再次长按倒赞退出，避免与捏合移动鼠标冲突。
   - 食指指向 Pointing_Up（食指伸直、其余三指蜷起，几何自研）按指尖指向的方向映射方向键：
     朝上/下/左/右 = 连续发送 ↑/↓/←/→ 方向键（保持方向连续触发，换方向即换键）。
   - 竖起中指 Middle_Up（内置分类没有该类，关键点几何自研）按住 1 秒 = 开启/退出“亮度模式”。
     亮度调节方式与音量完全一致：先捏住拇指+食指激活，保持捏住=亮度持续减、拉开=亮度持续加、
     中间距离停止；模式内鼠标手势全部暂停。亮度通过 WMI（优先活动显示器）或 DDC/CI 控制。
   - 六手势 Six_Up（拇指+小指伸出，食指/中指/无名指蜷起，关键点几何自研）按住 1 秒 = 开启/退出“缩放模式”。
     缩放调节方式与音量完全一致：先捏住拇指+食指激活，保持捏住=持续缩小、拉开=持续放大、中间停止；
     每格通过 Ctrl+滚轮发给指针所在窗口。音量、亮度、缩放的变化速度在控制面板分别可调。

3.5) 五指捏合（拇指+其余四指指尖全部聚拢，内置分类没有这一类 → 关键点几何自研判定）
   - 捏住不放 = 左键按住：五指指尖聚拢成一团即按下左键，光标以五指尖质心跟随手移动（拖动选取），
     松开（指尖散开）/ 换成别的动态手势 → 左键抬起；捏住-松开不动就是一次单击（按下+抬起）。
   - 五指聚拢时拇指+食指也靠拢，会先被“捏合移动”判据命中，所以捏合移动只认“只有拇指食指捏、
     其余三指不聚拢”的手型，避免拖动时指针乱动。

4) 主通路漏检回退（默认开启，--no-detect-fallback 关闭）
   - 双指朝下（尤其手背朝镜头）时内置手掌检测经常漏检；主通路没检出人手时，
     用低阈值识别器 + 旋转帧（0°/180°/270°/90°）重检，只接受“双指并拢”结果。

用法：
    # 安全预览（不注入系统事件）
    .venv\\Scripts\\python.exe run_dynamic_control.py --source 0 --no-save

    # 真正接管鼠标
    .venv\\Scripts\\python.exe run_dynamic_control.py --source 0 --no-save --control

    # 离线干跑测试（视频）
    .venv\\Scripts\\python.exe run_dynamic_control.py --source assets\\gesture_stream_input.mp4 --no-show --fast
"""

from __future__ import annotations

import argparse
import collections
import ctypes
import json
import math
import os
import queue
import statistics
import subprocess
import sys
import threading
import time
from ctypes import wintypes

import cv2
import numpy as np
from PIL import Image, ImageDraw
import mediapipe as mp
from mediapipe.tasks import python as mp_tasks
from mediapipe.tasks.python import vision

import run_stream as rs
from control_panel import ControlPanel, PANEL_TITLE, PANEL_W, PANEL_H, UserSettings
from float_capsule import FloatingCapsule
from gesture_mapping import (
    DEFAULT_MAPPING,
    MAPPABLE_GESTURES,
    action_label,
    gesture_label,
    normalize_mapping,
)
from i18n import normalize_lang, tr, tr_capsule, tr_toast, tr_updater
from mapping_panel import MappingPanel, MAPPING_TITLE, MAP_W, MAP_H
from personal_adapt import VictoryPersonalTuner
from tray_app import TrayApp, TrayState
from updater import (AUTO_UPDATE_INTERVAL_S, UpdateManager, display_version,
                     get_current_version, notify_update_boot_ok)
from instance_lock import SingleInstanceLock
import autostart as autostart_mod
from camera_guard import CameraGuard
from custom_gesture_runtime import (
    CustomGestureRuntime,
    custom_toast_zh,
)
from runtime_state import load_takeover_enabled, save_takeover_enabled
from window_icon import apply_window_icon, set_process_app_user_model_id

def _resource_root():
    """内置资源目录：源码运行=脚本目录；PyInstaller 打包=解包目录（_MEIPASS）或 exe 所在目录。"""
    if getattr(sys, "frozen", False):
        return getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(sys.executable)))
    return os.path.dirname(os.path.abspath(__file__))


def _user_data_dir():
    """用户数据目录：源码运行=脚本目录/outputs；打包版=%APPDATA%/QuickFinger。"""
    if getattr(sys, "frozen", False) and os.name == "nt":
        base = os.environ.get("APPDATA") or os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
        return os.path.join(base, "QuickFinger")
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "outputs")


ROOT = _resource_root()
ASSETS = os.path.join(ROOT, "assets")
APP_ICON_PATH = os.path.join(ASSETS, "tray_icon.ico")
OUTPUTS = _user_data_dir()
os.makedirs(OUTPUTS, exist_ok=True)

CYAN = rs.CYAN
AMBER = rs.AMBER
ROSE = rs.ROSE
MINT = rs.MINT
VIOLET = rs.VIOLET
GRAY = rs.GRAY
ORANGE = (255, 130, 80)
LIME = (168, 226, 110)     # 握拳 Closed_Fist（长按 Win+D）
SKY = (120, 200, 255)      # 张开手掌 Open_Palm（长按 Win+Tab）

SWIPE_LABELS = {
    "up": "↑ 向上保持 · 连续滚动",
    "down": "↓ 向下保持 · 连续滚动",
    "left": "← 向左保持 · 连续滚动",
    "right": "→ 向右保持 · 连续滚动",
}
SWIPE_COLORS = {
    "up": MINT,
    "down": ORANGE,
    "left": VIOLET,
    "right": AMBER,
}
SWIPE_ARROWS = {"up": "↑", "down": "↓", "left": "←", "right": "→"}


# ---------------------------------------------------------------------------
# 鼠标后端
# ---------------------------------------------------------------------------

class DryRunBackend:
    """模拟后端：不注入任何系统事件，只统计动作。"""

    def __init__(self, screen_w: int, screen_h: int):
        self.screen_w, self.screen_h = int(screen_w), int(screen_h)
        self.x, self.y = self.screen_w // 2, self.screen_h // 2
        self.move_count = 0
        self.counts = collections.Counter()
        self.scroll_log = []
        self.left_down_active = False

    def move(self, x, y):
        self.x = max(0, min(self.screen_w - 1, int(x)))
        self.y = max(0, min(self.screen_h - 1, int(y)))
        self.move_count += 1

    def scroll(self, direction: str, ticks: int):
        self.counts["scroll_" + direction] += 1
        self.scroll_log.append({"direction": direction, "ticks": int(ticks)})

    def left_click(self):
        self.counts["left_click"] += 1

    def double_click(self):
        self.counts["double_click"] += 1

    def right_click(self):
        self.counts["right_click"] += 1

    def win_tab(self):
        self.counts["win_tab"] += 1

    def win_d(self):
        self.counts["win_d"] += 1

    def win_h(self):
        self.counts["win_h"] += 1

    def arrow_key(self, direction: str):
        if direction in ("up", "down", "left", "right"):
            self.counts["arrow_" + direction] += 1

    def enter_key(self):
        self.counts["enter"] += 1

    def left_down(self):
        if not self.left_down_active:
            self.left_down_active = True
            self.counts["left_down"] += 1

    def left_up(self):
        if self.left_down_active:
            self.left_down_active = False
            self.counts["left_up"] += 1

    def zoom(self, direction: int, repeat: int = 1):
        key = "zoom_in" if direction > 0 else "zoom_out"
        self.counts[key] += max(1, int(repeat))

    def volume(self, direction: int, repeat: int = 1):
        key = "volume_up" if direction > 0 else "volume_down"
        self.counts[key] += max(1, int(repeat))

    def brightness(self, direction: int, repeat: int = 1):
        key = "brightness_up" if direction > 0 else "brightness_down"
        self.counts[key] += max(1, int(repeat))

    def has_brightness(self) -> bool:
        return True

    def cleanup(self):
        pass


class _PHYSICAL_MONITOR(ctypes.Structure):
    _fields_ = [
        ("hPhysicalMonitor", wintypes.HANDLE),
        ("szPhysicalMonitorDescription", wintypes.WCHAR * 128),
    ]


class WindowsBrightnessController:
    """Windows 屏幕亮度后端：活动屏幕是 WMI 可管的笔记本内屏时优先 WMI；否则用 DDC/CI（dxva2.dll）。

    - WMI 写入通过一个常驻 PowerShell 进程逐行执行（单次约 15ms，避免每次重启 PowerShell 的 0.4s 延迟）；
    - 只在后台线程里合并写入目标亮度，DDC 模式下一次写入至少间隔 0.15s，失败按 0.35s 重试，避免触发显示器 DDC 忙保护；
    - 每次触发按 STEP_PERCENT（2%）步进，范围 0~100，钳制在显示器支持的 min/max 内。
    """

    STEP_PERCENT = 2
    DDC_MIN_WRITE_INTERVAL = 0.15   # DDC/CI 两次写入最小间隔（秒）：太快显示器会返回失败/把 DDC 锁住
    DDC_RETRY_INTERVAL = 0.35       # 写入失败后的重试间隔（秒），避免故障时刷请求

    def __init__(self, debug: bool = False):
        self.debug = bool(debug)
        self._cond = threading.Condition()
        self._target = None
        self._seq = 0
        self._applied_seq = 0
        self._last_applied_target = None
        self._stop = False
        self._mode = None
        self._ddc_monitors = []      # [(hPhysicalMonitor, min, max)]
        self._ddc_arrays = []        # 保持 PHYSICAL_MONITOR 数组内存，close 时释放
        self._wmi_proc = None        # 常驻 PowerShell（WMI 逐行执行）
        # 优先 WMI：仅当 WMI 亮度实例对应当前活动显示器（通常是笔记本内屏）才采用；
        # 外接显示器或 WMI 不可用时回退 DDC/CI（探测短暂失败会稍等重试一次）。
        if not self._init_wmi():
            if not self._init_ddc():
                try:
                    time.sleep(0.15)
                except Exception:
                    pass
                self._init_ddc()
        if self._mode is not None and self._target is not None:
            self._thread = threading.Thread(target=self._worker, name="QuickFingerBrightness", daemon=True)
            self._thread.start()
        else:
            self._thread = None
        if self.debug:
            print(f"BRIGHTDBG ready mode={self._mode} level={self._target}", flush=True)

    @property
    def available(self) -> bool:
        return self._mode is not None and self._target is not None

    @property
    def current_percent(self):
        return None if self._target is None else int(self._target)

    # ---- 初始化 ----
    def _init_ddc(self) -> bool:
        try:
            dxva2 = ctypes.windll.dxva2
            user32 = ctypes.windll.user32
            mon_enum_proc = ctypes.WINFUNCTYPE(
                wintypes.BOOL, wintypes.HANDLE, wintypes.HDC,
                ctypes.c_void_p, wintypes.LPARAM)
            user32.EnumDisplayMonitors.argtypes = [wintypes.HDC, ctypes.c_void_p,
                                                   mon_enum_proc, wintypes.LPARAM]
            user32.EnumDisplayMonitors.restype = wintypes.BOOL
            user32.MonitorFromPoint.argtypes = [wintypes.POINT, wintypes.DWORD]
            user32.MonitorFromPoint.restype = wintypes.HANDLE
            dxva2.GetNumberOfPhysicalMonitorsFromHMONITOR.argtypes = [
                wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
            dxva2.GetNumberOfPhysicalMonitorsFromHMONITOR.restype = wintypes.BOOL
            dxva2.GetPhysicalMonitorsFromHMONITOR.argtypes = [
                wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(_PHYSICAL_MONITOR)]
            dxva2.GetPhysicalMonitorsFromHMONITOR.restype = wintypes.BOOL
            dxva2.GetMonitorBrightness.argtypes = [
                wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD),
                ctypes.POINTER(wintypes.DWORD), ctypes.POINTER(wintypes.DWORD)]
            dxva2.GetMonitorBrightness.restype = wintypes.BOOL
            dxva2.SetMonitorBrightness.argtypes = [wintypes.HANDLE, wintypes.DWORD]
            dxva2.SetMonitorBrightness.restype = wintypes.BOOL
            dxva2.DestroyPhysicalMonitors.argtypes = [
                wintypes.DWORD, ctypes.POINTER(_PHYSICAL_MONITOR)]
            dxva2.DestroyPhysicalMonitors.restype = wintypes.BOOL

            hmons = []

            def _cb(hmon, hdc, lprect, lparam):
                if hmon:
                    hmons.append(hmon)
                return True

            cb = mon_enum_proc(_cb)
            user32.EnumDisplayMonitors(None, None, cb, 0)
            if not hmons:
                return False
            try:
                primary = user32.MonitorFromPoint(wintypes.POINT(0, 0), 1)
                if primary in hmons:
                    hmons.remove(primary)
                    hmons.insert(0, primary)
            except Exception:
                pass

            first_cur = None
            for hmon in hmons:
                n = wintypes.DWORD(0)
                if not dxva2.GetNumberOfPhysicalMonitorsFromHMONITOR(hmon, ctypes.byref(n)) or n.value <= 0:
                    continue
                arr = (_PHYSICAL_MONITOR * n.value)()
                if not dxva2.GetPhysicalMonitorsFromHMONITOR(
                        hmon, n.value, ctypes.cast(arr, ctypes.POINTER(_PHYSICAL_MONITOR))):
                    continue
                used = False
                for i in range(n.value):
                    pm = arr[i]
                    mn, cur, mx = wintypes.DWORD(), wintypes.DWORD(), wintypes.DWORD()
                    ok = dxva2.GetMonitorBrightness(
                        pm.hPhysicalMonitor, ctypes.byref(mn), ctypes.byref(cur), ctypes.byref(mx))
                    if ok and mx.value > mn.value:
                        self._ddc_monitors.append((pm.hPhysicalMonitor, int(mn.value), int(mx.value)))
                        if first_cur is None:
                            first_cur = (int(cur.value), int(mn.value), int(mx.value))
                        used = True
                if used:
                    self._ddc_arrays.append((n.value, arr))
                else:
                    dxva2.DestroyPhysicalMonitors(
                        n.value, ctypes.cast(arr, ctypes.POINTER(_PHYSICAL_MONITOR)))
            if self._ddc_monitors and first_cur is not None:
                cur, mn, mx = first_cur
                pct = int(round((cur - mn) * 100.0 / max(1, mx - mn)))
                self._target = max(0, min(100, pct))
                self._last_applied_target = self._target
                self._mode = "ddc"
                return True
        except Exception as exc:
            if self.debug:
                print(f"BRIGHTDBG ddc_init_error={exc}", flush=True)
        self._ddc_monitors = []
        for n, arr in self._ddc_arrays:
            try:
                ctypes.windll.dxva2.DestroyPhysicalMonitors(
                    n, ctypes.cast(arr, ctypes.POINTER(_PHYSICAL_MONITOR)))
            except Exception:
                pass
        self._ddc_arrays = []
        return False

    def _start_wmi_proc(self) -> bool:
        try:
            if self._wmi_proc is not None and self._wmi_proc.poll() is None:
                return True
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            self._wmi_proc = subprocess.Popen(
                ["powershell", "-NoProfile", "-NonInteractive", "-Command", "-"],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                text=True, bufsize=1, creationflags=flags)
            return True
        except Exception as exc:
            self._wmi_proc = None
            if self.debug:
                print(f"BRIGHTDBG wmi_proc_error={exc}", flush=True)
            return False

    def _close_wmi_proc(self):
        proc = getattr(self, "_wmi_proc", None)
        self._wmi_proc = None
        if proc is None:
            return
        try:
            if proc.stdin:
                proc.stdin.close()
        except Exception:
            pass
        try:
            proc.terminate()
        except Exception:
            pass
        try:
            proc.wait(timeout=0.5)
        except Exception:
            pass

    def _wmi_send(self, script: str, expect_prefix: str) -> str:
        """向常驻 PowerShell 发送一行命令并读回带前缀的结果行；进程退出时抛异常由调用方重试/重启。"""
        if not self._start_wmi_proc():
            raise RuntimeError("wmi shell unavailable")
        proc = self._wmi_proc
        proc.stdin.write(script.replace("\n", " ") + "\n")
        proc.stdin.flush()
        while True:
            line = proc.stdout.readline()
            if line == "":
                self._close_wmi_proc()
                raise RuntimeError("wmi shell closed")
            s = line.strip()
            if s.startswith(expect_prefix):
                return s

    def _init_wmi(self) -> bool:
        """探测 WMI 亮度；要求 WmiMonitorBrightness 实例属于当前 Active 的显示器。"""
        try:
            if not self._start_wmi_proc():
                return False
            script = (
                "$active = @(Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBasicDisplayParams "
                "-ErrorAction SilentlyContinue | Where-Object { $_.Active } | ForEach-Object { $_.InstanceName }); "
                "$b = Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightness "
                "-ErrorAction SilentlyContinue | Where-Object { ($active.Count -eq 0) -or ($active -contains $_.InstanceName) } "
                "| Select-Object -First 1; "
                "if ($b) { Write-Output ('QFINFO|' + $b.InstanceName + '|' + $b.CurrentBrightness) } "
                "else { Write-Output 'QFINFO||' }")
            info = self._wmi_send(script, "QFINFO|")
            parts = info.split("|")
            inst = parts[1].strip() if len(parts) > 1 else ""
            cur = int(parts[2].strip()) if len(parts) > 2 and parts[2].strip() else -1
            if inst and 0 <= cur <= 100:
                self._target = cur
                self._last_applied_target = cur
                self._mode = "wmi"
                return True
        except Exception as exc:
            if self.debug:
                print(f"BRIGHTDBG wmi_init_error={exc}", flush=True)
        self._close_wmi_proc()
        return False

    # ---- 调节 ----
    def adjust(self, direction: int, ticks: int = 1):
        ticks = max(1, int(ticks))
        with self._cond:
            if self._target is None:
                return
            step = int(direction) * ticks * self.STEP_PERCENT
            new_target = max(0, min(100, int(self._target) + step))
            if new_target == self._target:
                return
            self._target = new_target
            self._seq += 1
            self._cond.notify()

    def _worker(self):
        """后台合并写入：目标亮度可高频变化，但 DDC 按最小间隔节流；失败不标记已应用并稍后重试。"""
        last_write = -1e9
        fail_streak = 0
        while True:
            with self._cond:
                while not self._stop and self._applied_seq >= self._seq:
                    self._cond.wait(timeout=1.0)
                if self._stop:
                    return
                seq = self._seq
                target = int(self._target)
                if target == self._last_applied_target:
                    self._applied_seq = max(self._applied_seq, seq)
                    continue
                interval = self.DDC_MIN_WRITE_INTERVAL if self._mode == "ddc" else 0.0
                if fail_streak > 0:
                    interval = max(interval, self.DDC_RETRY_INTERVAL)
                wait = last_write + interval - time.monotonic()
                if wait > 0.0:
                    self._cond.wait(timeout=wait)
                    continue   # 等待期间目标可能又变了，重新取最新目标再写
            try:
                ok = self._apply_target(target)
            except Exception as exc:
                ok = False
                if self.debug:
                    print(f"BRIGHTDBG apply_error={exc} target={target}", flush=True)
            last_write = time.monotonic()
            with self._cond:
                if ok:
                    fail_streak = 0
                    self._last_applied_target = target
                    self._applied_seq = max(self._applied_seq, seq)
                else:
                    fail_streak += 1
                    if self.debug:
                        print(f"BRIGHTDBG retry_after_failure target={target} streak={fail_streak}", flush=True)
                    # 不更新 _last_applied_target / _applied_seq：等重试间隔后按最新目标重试

    def _apply_target(self, target: int) -> bool:
        if self._mode == "ddc":
            dxva2 = ctypes.windll.dxva2
            all_ok = True
            for handle, mn, mx in self._ddc_monitors:
                raw = int(round(mn + (mx - mn) * float(target) / 100.0))
                try:
                    ok = bool(dxva2.SetMonitorBrightness(handle, wintypes.DWORD(raw)))
                except Exception:
                    ok = False
                if not ok:
                    all_ok = False
                if self.debug:
                    print(f"BRIGHTDBG ddc_set target={target} raw={raw} ok={ok}", flush=True)
            return all_ok
        if self._mode == "wmi":
            script = (
                "$m = Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightnessMethods "
                "| Select-Object -First 1; "
                "if ($m) { Invoke-CimMethod -InputObject $m -MethodName WmiSetBrightness "
                "-Arguments @{ Brightness = [byte]" + str(int(target))
                + "; Timeout = [uint32]1 } | Out-Null; Write-Output 'QFOK' } else { Write-Output 'QFNO' }")
            try:
                res = self._wmi_send(script, "QF")
                ok = (res == "QFOK")
                if self.debug:
                    print(f"BRIGHTDBG wmi_set target={target} ok={ok}", flush=True)
                return ok
            except Exception as exc:
                if self.debug:
                    print(f"BRIGHTDBG wmi_error={exc} target={target}", flush=True)
                return False
        return False

    def close(self):
        with self._cond:
            self._stop = True
            self._cond.notify_all()
        thread = getattr(self, "_thread", None)
        if thread is not None and thread.is_alive():
            thread.join(timeout=0.5)
        for n, arr in self._ddc_arrays:
            try:
                ctypes.windll.dxva2.DestroyPhysicalMonitors(
                    n, ctypes.cast(arr, ctypes.POINTER(_PHYSICAL_MONITOR)))
            except Exception:
                pass
        self._ddc_arrays = []
        self._close_wmi_proc()


class _WINMOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class _WININPUTUNION(ctypes.Union):
    _fields_ = [("mi", _WINMOUSEINPUT)]


class _WININPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [("type", wintypes.DWORD), ("u", _WININPUTUNION)]


class WinMouseBackend:
    """Win32 后端：SetCursorPos + SendInput 垂直/水平滚轮（SendInput 失败时回退 mouse_event）。"""

    MOUSEEVENTF_LEFTDOWN = 0x0002
    MOUSEEVENTF_LEFTUP = 0x0004
    MOUSEEVENTF_RIGHTDOWN = 0x0008
    MOUSEEVENTF_RIGHTUP = 0x0010
    MOUSEEVENTF_WHEEL = 0x0800
    MOUSEEVENTF_HWHEEL = 0x01000
    INPUT_MOUSE = 0
    VK_CONTROL = 0x11
    VK_LWIN = 0x5B
    VK_TAB = 0x09
    VK_D = 0x44
    VK_H = 0x48
    VK_RETURN = 0x0D
    VK_LEFT = 0x25
    VK_UP = 0x26
    VK_RIGHT = 0x27
    VK_DOWN = 0x28
    VK_ARROWS = {"left": VK_LEFT, "up": VK_UP, "right": VK_RIGHT, "down": VK_DOWN}
    VK_VOLUME_DOWN = 0xAE
    VK_VOLUME_UP = 0xAF
    KEYEVENTF_KEYUP = 0x0002

    def __init__(self, debug: bool = False):
        self.user32 = ctypes.windll.user32
        self.user32.SetProcessDPIAware()
        self.screen_w = int(self.user32.GetSystemMetrics(0))
        self.screen_h = int(self.user32.GetSystemMetrics(1))
        self.debug = bool(debug)
        self.user32.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
        self.user32.SetCursorPos.restype = wintypes.BOOL
        self.user32.mouse_event.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
                                            wintypes.DWORD, ctypes.c_void_p]
        self.user32.mouse_event.restype = None
        self.user32.keybd_event.argtypes = [wintypes.BYTE, wintypes.BYTE, wintypes.DWORD,
                                            ctypes.c_void_p]
        self.user32.keybd_event.restype = None
        self.user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(_WININPUT), ctypes.c_int]
        self.user32.SendInput.restype = wintypes.UINT
        self.user32.GetForegroundWindow.restype = wintypes.HWND
        self.user32.WindowFromPoint.argtypes = [wintypes.POINT]
        self.user32.WindowFromPoint.restype = wintypes.HWND
        self.user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        self.user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        self.user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
        self.user32.GetAncestor.restype = wintypes.HWND
        self.user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        self.user32.GetWindowThreadProcessId.restype = wintypes.DWORD
        self.user32.SetForegroundWindow.argtypes = [wintypes.HWND]
        self.user32.SetForegroundWindow.restype = wintypes.BOOL
        self.user32.BringWindowToTop.argtypes = [wintypes.HWND]
        self.user32.BringWindowToTop.restype = wintypes.BOOL
        self.user32.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
        self.user32.AttachThreadInput.restype = wintypes.BOOL
        self.kernel32 = ctypes.windll.kernel32
        self.kernel32.GetCurrentThreadId.restype = wintypes.DWORD
        pt = wintypes.POINT()
        self.user32.GetCursorPos(ctypes.byref(pt))
        self.x, self.y = int(pt.x), int(pt.y)
        self.move_count = 0
        self.counts = collections.Counter()
        self.scroll_log = []
        self.last_sendinput_ok = None
        self.left_down_active = False
        # 运行时可取消接管：False 时所有系统注入（鼠标/滚轮/点击/热键/音量/亮度/缩放）全部拦截，
        # 仅保留 left_up 以释放可能还按住的左键。
        self.takeover_enabled = True
        self._brightness = None
        self._brightness_probed = False

    def set_takeover(self, enabled: bool):
        """切换是否真正接管系统输入。取消接管时先抬起仍按住的左键；恢复时同步真实光标位置。"""
        enabled = bool(enabled)
        if enabled == self.takeover_enabled:
            return
        if not enabled:
            if self.left_down_active:
                try:
                    self.left_up()
                except Exception:
                    pass
            self.takeover_enabled = False
        else:
            self.sync_cursor()
            self.takeover_enabled = True

    def sync_cursor(self):
        """把后端记录的光标坐标同步为当前真实鼠标位置（恢复接管时避免指针跳变）。"""
        try:
            pt = wintypes.POINT()
            self.user32.GetCursorPos(ctypes.byref(pt))
            self.x, self.y = int(pt.x), int(pt.y)
        except Exception:
            pass

    def move(self, x, y):
        if not self.takeover_enabled:
            return
        x = max(0, min(self.screen_w - 1, int(x)))
        y = max(0, min(self.screen_h - 1, int(y)))
        if x != self.x or y != self.y:
            self.x, self.y = x, y
            self.user32.SetCursorPos(x, y)
            self.move_count += 1

    def _win_desc(self, hwnd) -> str:
        if not hwnd:
            return "none"
        title = ctypes.create_unicode_buffer(256)
        cls = ctypes.create_unicode_buffer(128)
        self.user32.GetWindowTextW(hwnd, title, 256)
        self.user32.GetClassNameW(hwnd, cls, 128)
        return f"'{title.value}'[{cls.value}]"

    def _target_desc(self) -> str:
        pt = wintypes.POINT()
        self.user32.GetCursorPos(ctypes.byref(pt))
        under = self.user32.WindowFromPoint(pt)
        fg = self.user32.GetForegroundWindow()
        return f"under={self._win_desc(under)} fg={self._win_desc(fg)} cursor=({pt.x},{pt.y})"

    def _root(self, hwnd):
        if not hwnd:
            return 0
        return int(self.user32.GetAncestor(hwnd, 2) or hwnd)  # GA_ROOT=2

    def _hwnd_pid(self, hwnd) -> int:
        pid = wintypes.DWORD(0)
        if hwnd:
            self.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        return int(pid.value)

    def _class_name(self, hwnd) -> str:
        cls = ctypes.create_unicode_buffer(128)
        if hwnd:
            self.user32.GetClassNameW(hwnd, cls, 128)
        return cls.value

    def _activate_target(self):
        """滚轮按前台窗口分发：把鼠标指针下方的窗口切到前台，避免被预览窗吞掉。"""
        pt = wintypes.POINT()
        self.user32.GetCursorPos(ctypes.byref(pt))
        under = self.user32.WindowFromPoint(pt)
        target = self._root(under)
        fg = self.user32.GetForegroundWindow()
        fg_root = self._root(fg)
        info = {"activated": False, "own": False, "target": target}
        if not target:
            return info
        # 指针就在我们自己的预览窗上：不抢前台，也没法滚后面的窗口
        if self._hwnd_pid(target) == os.getpid():
            info["own"] = True
            info["target"] = target
            return info
        # 桌面 / 任务栏本身不可滚动，不切前台
        if self._class_name(target) in ("Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd"):
            return info
        if target != fg_root:
            self.user32.SetForegroundWindow(target)
            if self._root(self.user32.GetForegroundWindow()) != target:
                fg_tid = self.user32.GetWindowThreadProcessId(fg_root or fg, None)
                cur_tid = self.kernel32.GetCurrentThreadId()
                attached = False
                if fg_tid and fg_tid != cur_tid:
                    attached = bool(self.user32.AttachThreadInput(cur_tid, fg_tid, True))
                self.user32.BringWindowToTop(target)
                self.user32.SetForegroundWindow(target)
                if attached:
                    self.user32.AttachThreadInput(cur_tid, fg_tid, False)
            if self._root(self.user32.GetForegroundWindow()) == target:
                info["activated"] = True
                time.sleep(0.02)  # 等前台切换生效再发滚轮
        return info

    def _send_wheel(self, flags: int, data: int) -> bool:
        inp = _WININPUT()
        inp.type = self.INPUT_MOUSE
        inp.mi.dx = 0
        inp.mi.dy = 0
        inp.mi.mouseData = data & 0xFFFFFFFF
        inp.mi.dwFlags = flags
        inp.mi.time = 0
        inp.mi.dwExtraInfo = 0
        sent = self.user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(_WININPUT))
        if sent == 1:
            return True
        # 回退：旧 API mouse_event
        self.user32.mouse_event(flags, 0, 0, data & 0xFFFFFFFF, None)
        return False

    def scroll(self, direction: str, ticks: int):
        if not self.takeover_enabled:
            return
        delta = 120 * max(1, int(ticks))
        act = self._activate_target() if direction in ("up", "down", "left", "right") else {}
        if direction == "up":
            ok = self._send_wheel(self.MOUSEEVENTF_WHEEL, delta)
        elif direction == "down":
            ok = self._send_wheel(self.MOUSEEVENTF_WHEEL, -delta)
        elif direction == "right":
            ok = self._send_wheel(self.MOUSEEVENTF_HWHEEL, delta)
        elif direction == "left":
            ok = self._send_wheel(self.MOUSEEVENTF_HWHEEL, -delta)
        else:
            return
        self.last_sendinput_ok = ok
        self.counts["scroll_" + direction] += 1
        self.scroll_log.append({"direction": direction, "ticks": int(ticks),
                                "activated": bool(act.get("activated"))})
        if self.debug:
            print(f"SCROLLDBG dir={direction} ticks={ticks} sendinput_ok={ok} "
                  f"activated={act.get('activated')} own={act.get('own')} {self._target_desc()}", flush=True)

    def left_click(self):
        if not self.takeover_enabled:
            return
        self.user32.mouse_event(self.MOUSEEVENTF_LEFTDOWN, 0, 0, 0, None)
        self.user32.mouse_event(self.MOUSEEVENTF_LEFTUP, 0, 0, 0, None)
        self.counts["left_click"] += 1
        if self.debug:
            print(f"CLICKDBG left {self._target_desc()}", flush=True)

    def double_click(self):
        """左键双击（点赞 Thumb_Up）：两次按下+抬起，间隔 60ms 确保系统识别为双击。"""
        if not self.takeover_enabled:
            return
        for i in range(2):
            self.user32.mouse_event(self.MOUSEEVENTF_LEFTDOWN, 0, 0, 0, None)
            self.user32.mouse_event(self.MOUSEEVENTF_LEFTUP, 0, 0, 0, None)
            if i == 0:
                time.sleep(0.06)
        self.counts["double_click"] += 1
        if self.debug:
            print(f"CLICKDBG double {self._target_desc()}", flush=True)

    def right_click(self):
        """右键单击（我爱你手势 ILoveYou）：按下 + 抬起。"""
        if not self.takeover_enabled:
            return
        self.user32.mouse_event(self.MOUSEEVENTF_RIGHTDOWN, 0, 0, 0, None)
        self.user32.mouse_event(self.MOUSEEVENTF_RIGHTUP, 0, 0, 0, None)
        self.counts["right_click"] += 1
        if self.debug:
            print(f"CLICKDBG right {self._target_desc()}", flush=True)

    def _win_hotkey(self, vk: int, name: str):
        """Win + 单键（keybd_event）：按下 Win → 按下/抬起该键 → 抬起 Win，保证 Win 不会卡在按下态。"""
        if not self.takeover_enabled:
            return
        u = self.user32
        u.keybd_event(self.VK_LWIN, 0, 0, None)
        try:
            u.keybd_event(vk, 0, 0, None)
            u.keybd_event(vk, 0, self.KEYEVENTF_KEYUP, None)
        finally:
            u.keybd_event(self.VK_LWIN, 0, self.KEYEVENTF_KEYUP, None)
        self.counts[name] += 1
        if self.debug:
            print(f"HOTKEYDBG {name} {self._target_desc()}", flush=True)

    def win_tab(self):
        """Win+Tab：任务视图，展示后台所有窗口 / 任务。"""
        self._win_hotkey(self.VK_TAB, "win_tab")

    def win_d(self):
        """Win+D：显示桌面（再次触发恢复窗口）。"""
        self._win_hotkey(self.VK_D, "win_d")

    def win_h(self):
        """Win+H：Windows 自带语音输入（语音键入）开/关。"""
        self._win_hotkey(self.VK_H, "win_h")

    def arrow_key(self, direction: str):
        """方向键（食指指向映射）：按下 + 抬起对应方向键，发给当前前台窗口。"""
        if not self.takeover_enabled:
            return
        vk = self.VK_ARROWS.get(direction)
        if vk is None:
            return
        self.user32.keybd_event(vk, 0, 0, None)
        self.user32.keybd_event(vk, 0, self.KEYEVENTF_KEYUP, None)
        self.counts["arrow_" + direction] += 1
        if self.debug:
            print(f"ARROWDBG dir={direction} {self._target_desc()}", flush=True)

    def enter_key(self):
        """Enter 回车键（摇滚手势 Rock：食指+小指竖起）：按下 + 抬起，发给当前前台窗口。"""
        if not self.takeover_enabled:
            return
        self.user32.keybd_event(self.VK_RETURN, 0, 0, None)
        self.user32.keybd_event(self.VK_RETURN, 0, self.KEYEVENTF_KEYUP, None)
        self.counts["enter"] += 1
        if self.debug:
            print(f"ENTERDBG {self._target_desc()}", flush=True)

    def left_down(self):
        """左键按下（五指捏合按住 = 拖动选取）：一直保持到 left_up / cleanup。"""
        if not self.takeover_enabled:
            return
        if self.left_down_active:
            return
        self.left_down_active = True
        self.user32.mouse_event(self.MOUSEEVENTF_LEFTDOWN, 0, 0, 0, None)
        self.counts["left_down"] += 1
        if self.debug:
            print(f"DRAGDBG down {self._target_desc()}", flush=True)

    def left_up(self):
        if not self.left_down_active:
            return
        self.left_down_active = False
        self.user32.mouse_event(self.MOUSEEVENTF_LEFTUP, 0, 0, 0, None)
        self.counts["left_up"] += 1
        if self.debug:
            print(f"DRAGDBG up {self._target_desc()}", flush=True)

    def zoom(self, direction: int, repeat: int = 1):
        """按住 Ctrl 发 repeat 格滚轮：浏览器 / 看图 / Office 里就是放大 / 缩小。"""
        if not self.takeover_enabled:
            return
        repeat = max(1, int(repeat))
        delta = 120 if direction > 0 else -120
        act = self._activate_target()
        ok = False
        self.user32.keybd_event(self.VK_CONTROL, 0, 0, None)
        try:
            for _ in range(repeat):
                ok = self._send_wheel(self.MOUSEEVENTF_WHEEL, delta)
        finally:
            self.user32.keybd_event(self.VK_CONTROL, 0, self.KEYEVENTF_KEYUP, None)
        self.last_sendinput_ok = ok
        self.counts["zoom_in" if direction > 0 else "zoom_out"] += repeat
        if self.debug:
            print(f"ZOOMDBG dir={'in' if direction > 0 else 'out'} repeat={repeat} sendinput_ok={ok} "
                  f"activated={act.get('activated')} own={act.get('own')} {self._target_desc()}", flush=True)

    def volume(self, direction: int, repeat: int = 1):
        """系统音量加/减（VK_VOLUME_UP/DOWN 媒体键，系统全局生效，不依赖前台窗口）。"""
        if not self.takeover_enabled:
            return
        repeat = max(1, int(repeat))
        vk = self.VK_VOLUME_UP if direction > 0 else self.VK_VOLUME_DOWN
        for _ in range(repeat):
            self.user32.keybd_event(vk, 0, 0, None)
            self.user32.keybd_event(vk, 0, self.KEYEVENTF_KEYUP, None)
        key = "volume_up" if direction > 0 else "volume_down"
        self.counts[key] += repeat
        if self.debug:
            print(f"VOLUMEDBG dir={'up' if direction > 0 else 'down'} repeat={repeat}", flush=True)

    def _get_brightness(self):
        if not self._brightness_probed:
            self._brightness_probed = True
            try:
                ctrl = WindowsBrightnessController(debug=self.debug)
                if ctrl.available:
                    self._brightness = ctrl
                else:
                    if self.debug:
                        print("BRIGHTDBG unavailable (ddc+wmi failed)", flush=True)
                    try:
                        ctrl.close()
                    except Exception:
                        pass
            except Exception as exc:
                if self.debug:
                    print(f"BRIGHTDBG init_error={exc}", flush=True)
        return self._brightness

    def has_brightness(self) -> bool:
        return self._get_brightness() is not None

    def brightness(self, direction: int, repeat: int = 1):
        """屏幕亮度加/减：DDC/CI 优先，WMI 回退；后台线程合并写入。"""
        if not self.takeover_enabled:
            return
        repeat = max(1, int(repeat))
        ctrl = self._get_brightness()
        if ctrl is not None:
            ctrl.adjust(direction, repeat)
        key = "brightness_up" if direction > 0 else "brightness_down"
        self.counts[key] += repeat
        if self.debug:
            level = ctrl.current_percent if ctrl is not None else None
            print(f"BRIGHTDBG dir={'up' if direction > 0 else 'down'} repeat={repeat} level={level}", flush=True)

    def cleanup(self):
        # 退出/异常时如果左键还按着（拖动中），必须先抬起，避免系统里残留“按住左键”
        if getattr(self, "left_down_active", False):
            try:
                self.left_up()
            except Exception:
                pass
        if getattr(self, "_brightness", None) is not None:
            try:
                self._brightness.close()
            except Exception:
                pass
            self._brightness = None


def get_screen_size():
    try:
        u = ctypes.windll.user32
        return int(u.GetSystemMetrics(0)), int(u.GetSystemMetrics(1))
    except Exception:
        return 1920, 1080


# ---------------------------------------------------------------------------
# 动态手势状态机
# ---------------------------------------------------------------------------

def _dist2(a, b) -> float:
    return math.hypot(float(a[0]) - float(b[0]), float(a[1]) - float(b[1]))


def _euro_alpha(cutoff: float, dt: float) -> float:
    """一阶低通在截止频率 cutoff(Hz)、帧间隔 dt(s) 下的平滑系数（EMA 的 α）。"""
    tau = 1.0 / (2.0 * math.pi * max(cutoff, 1e-3))
    return 1.0 / (1.0 + tau / dt)


class PointerDenoiser:
    """手抖抑制：3 点中值去尖刺 + One Euro 自适应低通。

    - 去尖刺：只有当前点偏离 3 点中值超过阈值（MediaPipe 单帧跳点）才用中值替换，
      正常轨迹原样通过，不引入固定 1 帧滞后；阈值取 max(spike, 1.6×近期单帧步长中位数)，
      快速移动时阈值随步长抬高，不会把正常快移误当成跳点；
    - One Euro（Casiez 2012）：手停/慢动时用低截止频率 min_cutoff 压掉关键点抖动，
      手快速移动时截止频率随速度抬高 cutoff = min_cutoff + beta*|v|，自动放开保持跟手。
    坐标用归一化画面坐标（0~1），速度单位 1/s；只有 jitter>0 时才接入（0=关闭，与旧行为一致）。
    """

    def __init__(self, d_cutoff: float = 1.0):
        self.d_cutoff = float(d_cutoff)
        self._hist = []
        self._last_raw = None
        self._steps = []
        self._out = None
        self._vel = None
        self._t = None

    def reset(self):
        self._hist = []
        self._last_raw = None
        self._steps = []
        self._out = None
        self._vel = None
        self._t = None

    def update(self, fx: float, fy: float, now: float, min_cutoff: float, beta: float,
               spike: float = 0.005):
        if self._last_raw is not None:
            self._steps.append(max(abs(fx - self._last_raw[0]), abs(fy - self._last_raw[1])))
            if len(self._steps) > 5:
                self._steps.pop(0)
        self._last_raw = (fx, fy)
        self._hist.append((fx, fy))
        if len(self._hist) > 3:
            self._hist.pop(0)
        if len(self._hist) == 3:
            mx = sorted(p[0] for p in self._hist)[1]
            my = sorted(p[1] for p in self._hist)[1]
            ref = sorted(self._steps)[len(self._steps) // 2] if self._steps else 0.0
            thr = max(spike, 1.6 * ref)
            if abs(fx - mx) > thr or abs(fy - my) > thr:
                fx, fy = mx, my
        if self._out is None:
            self._out = [fx, fy]
            self._vel = [0.0, 0.0]
            self._t = now
            return fx, fy
        dt = now - self._t
        if dt <= 1e-4:
            dt = 1.0 / 30.0
        dt = min(dt, 0.2)   # 掉帧/切后台后不放大速度
        self._t = now
        a_d = _euro_alpha(self.d_cutoff, dt)
        raw = (fx, fy)
        for i in range(2):
            dx = (raw[i] - self._out[i]) / dt
            self._vel[i] = a_d * dx + (1.0 - a_d) * self._vel[i]
            cutoff = min_cutoff + beta * abs(self._vel[i])
            a = _euro_alpha(cutoff, dt)
            self._out[i] = a * raw[i] + (1.0 - a) * self._out[i]
        return self._out[0], self._out[1]


class DynamicMouseController:
    # ---- 捏合判定（比值基于掌长 dist(wrist, middle_mcp)） ----
    # 素材标定（gesture_media）：pinch 素材 d48 最高 0.42、r8 最低 1.49；
    # 原 0.40 / 1.05 会漏掉边缘帧，同时把 pointing_up 动画里手指尚未完全伸直的帧误判成捏合。
    PINCH_RATIO_ON = 0.45
    # 进入捏合还要求各向同性 d48_iso < 0.45（实机标定：真捏合 d48_iso p99≈0.31、最大 0.35，素材最大 0.41；
    # 松手时“食指伸直+拇指张开”的悬停位 d48≈0.41 仍 < 0.45 但 d48_iso≈0.52~0.58，加此门限后松开位不会重新锁回捏合）
    PINCH_RATIO_ON_ISO = 0.45
    # 保持期按各向同性 d48_iso：0.50 位于“真捏合最大 0.35~0.41”与“松开悬停 0.52~0.58”之间的空带
    PINCH_RATIO_OFF = 0.50
    PINCH_REACH_ON = 1.15
    PINCH_REACH_OFF = 1.00

    # ---- 双指并拢判定 ----
    # 核心看食指+中指：伸直（腕->指尖 / 掌长）且并拢（指尖间距 / 指根间距）。
    # 无名指、小指不单独要求弯曲（2D 投影不可靠），只要求「至少一根明显比中指短」：
    # 素材实测五指张开的手掌 ring_ratio≈0.98~1.00，双指并拢≈0.53，取门限 0.95 排除张开手掌。
    TWO_REACH = 1.05      # 食指、中指伸直进入门限（向下移动时手指透视变短，1.25 会把真实双指挡住）
    TWO_REACH_KEEP = 0.95 # 已进入双指状态后的保持门限（手背/点赞误锁已由前面的 _thumb_up_geometry 排除）
    TWO_SEP = 1.75        # 指尖间距 / 食指-中指指根间距：进入门限（分开手指即退出）
    TWO_SEP_KEEP = 2.05   # 已进入双指状态后的保持门限
    TWO_RING_RATIO = 0.95 # min(r16, r20) / r12：无名指/小指至少一根明显短于中指
    # 进入双指需要连续 3 帧（约 0.1s），过滤捏合松开瞬间 1~2 帧的抖动；
    # 手背点赞误判由 detect_pose 中排在前面的点赞几何直接排除，不再依赖高门槛和大延迟。
    TWO_ENTER_FRAMES = 3
    # 明确的“双指并拢”证据：用于在拇指靠近食指时仍优先判为双指滚动，而不是捏合移动鼠标
    TWO_STRONG_REACH = 1.35
    TWO_STRONG_SEP = 1.45
    # 用户“双指朝下”截图（手背朝镜头、拇指被食指挡住）实测 d48 仅 0.38，落在捏合 d48 门限内，
    # 只要无名指/小指投影偏长（ring_ratio 抖到 >=0.95）就会掉进捏合 → 光标乱动/滑动原点被清。
    # 真捏合时中指是弯的（pinch 素材 r12 最高约 1.39），中指伸到 1.45 以上不可能是捏合：
    # 此时即使 ring_ratio 偏高也判为“双指证据”，不进入捏合分支。
    TWO_STRONG_MID = 1.45
    TWO_GRACE_FRAMES = 10 # 双指稳定后允许分类抖动/运动模糊的宽限帧数（手仍在画面内时生效）
    # 实拍（用户自拍 15fps）标定：大幅快滑时手会短暂出画/漏检 1~5 帧，若立刻清空滑动原点，
    # 回画后会把落点当新原点，该方向就再也触发不了（“向上/向右滑不动”）。
    # 手短暂离开画面不超过该时长（秒）又回到双指状态时，沿用原滑动原点/方向继续判定；<=0 关闭
    TWO_ABSENT_KEEP_S = 0.50
    # 运动模糊帧（手仍在画面内、但手型分类不是 two_finger 的宽限帧）是否继续用关键点 8/12 中点跟踪滑动；
    # 默认关闭：实测在“握拳↔伸双指”手指操 / 触控板教程视频上会多出误触发（more_03 的 down 44→52），
    # 对用户自拍片段没有额外收益，仅保留开关备后续实验
    TWO_TRACK_IN_GRACE = False

    # ---- 静态手势（内置分类/自研几何）：只在动态手势空闲（stable/raw 都是 None）时生效 ----
    # 剪刀手左键单击，我爱你手势（ILoveYou）右键单击，摇滚 Rock（食指+小指竖起）Enter，
    # 点赞 Thumb_Up 左键双击；六手势（Six_Up，拇指+小指伸出）长按进/退缩放模式。
    STATIC_CLICK = {"Victory": "left", "ILoveYou": "right", "Thumb_Up": "double", "Rock": "enter"}
    # 点赞双击的几何校验：拇指伸直 + 其余四指蜷起 + 拇指尖与食指尖分开 + 拇指朝上。
    # 用“拇指长 / 四指最长”的相对比例判定，不依赖手心/手背朝向——实测手背朝镜头时
    # 拇指透视会变短（r4 可从 2.0 降到 1.2），绝对阈值会漏；相对比例仍稳定区分举拳/六/张开手掌。
    THUMB_UP_GATE_ENABLED = True
    THUMB_UP_R4_MIN = 1.15
    THUMB_UP_F4_RATIO_MAX = 0.66   # 四指最长 r <= 0.66 * 拇指长 r4（实机标定：手背点赞 0.5~0.65，六手势约 0.8、张开手掌 >1）
    THUMB_UP_F4_MAX = 1.60         # 四指不能真的伸直（防拇指特别靠近镜头时比例失真）
    THUMB_UP_D48_MIN = 0.50
    THUMB_UP_D48_RATIO_MIN = 0.38  # d48 >= 0.38 * r4（实机手背点赞 0.38~0.55；蜷拳/捏合只有 0.1~0.2）
    THUMB_UP_DIR_MIN = 0.15
    # 点赞必须连续保持 0.22s（同时动态层空闲）才双击：MediaPipe 在捏合/双指过渡帧会短暂
    # 误报 Thumb_Up；实机标定过渡误报只持续 1~3 帧（≤0.1s），0.22s 可过滤且保留手背快比手感。
    THUMB_UP_HOLD_S = 0.22
    # 倒赞 Thumb_Down：几何与点赞完全同构，仅拇指指向设为朝下（图像坐标 y 增大方向）；
    # 用于长按 1 秒进入/退出音量模式（手心/手背均可由几何识别）。
    THUMB_DOWN_GATE_ENABLED = True
    THUMB_DOWN_DIR_MIN = 0.15
    # ---- 摇滚 Rock（食指+小指竖起，中指/无名指蜷起，拇指收拢）→ Enter 回车 ----
    # 与“我爱你 ILoveYou”共用手型：食指+小指伸直、中指+无名指蜷起；
    # 唯一区别是拇指：明显外伸 = ILoveYou（右键单击），拇指收拢/贴掌 = Rock（Enter）。
    # 用 r8/r20 判定食指/小指伸直，max(r12,r16) 判定中指/无名指蜷起，
    # 拇指外伸用 r4 + 拇指尖到中指根(tmid)/掌心(tcen) 距离判定；全部相对掌长，手心/手背通用。
    ROCK_GATE_ENABLED = True
    ROCK_R8_ON = 1.45
    ROCK_R8_KEEP = 1.30
    ROCK_R20_ON = 1.30
    ROCK_R20_KEEP = 1.18
    ROCK_FOLD_MAX_ON = 1.30         # max(r12, r16)：中指/无名指蜷起上限
    ROCK_FOLD_MAX_KEEP = 1.42
    ROCK_HOLD_S = 0.22              # 连续保持 0.22 秒触发一次 Enter（一次保持只发一次，松开再触发）
    ILOVEYOU_GATE_ENABLED = True
    ILOVEYOU_R8_ON = 1.45
    ILOVEYOU_R8_KEEP = 1.30
    ILOVEYOU_R20_ON = 1.30
    ILOVEYOU_R20_KEEP = 1.18
    ILOVEYOU_FOLD_MAX_ON = 1.30
    ILOVEYOU_FOLD_MAX_KEEP = 1.42
    ILOVEYOU_R4_MIN_ON = 1.00       # 拇指伸直：腕→拇指尖 / 掌长（样图 1.19）
    ILOVEYOU_R4_MIN_KEEP = 0.94
    ILOVEYOU_THUMB_TMID_ON = 0.46   # 拇指尖到中指根距离 / 掌长（样图 0.65；收拢时约 0.1~0.4）
    ILOVEYOU_THUMB_TMID_KEEP = 0.40
    ILOVEYOU_THUMB_TCEN_ON = 0.54   # 拇指尖到掌心距离 / 掌长（样图 0.74）
    ILOVEYOU_THUMB_TCEN_KEEP = 0.48
    # ---- 食指指向（食指伸直 + 其余三指蜷起，任意方向）→ 映射方向键 ----
    # 内置分类只给 Pointing_Up（朝上），左右/朝下时标签为 None；用关键点几何统一识别，
    # 食指 MCP5→指尖8 的向量方向决定映射：上/下/左/右，保持方向连续发方向键。
    POINT_GATE_ENABLED = True
    POINT_R8_ON = 1.40             # 食指伸直进入：腕→食指尖 / 掌长（样图 2.05）
    POINT_R8_KEEP = 1.25
    POINT_FOLD_MAX_ON = 1.25       # 中指/无名指/小指蜷起上限（三指 r12/r16/r20 最大值；样图 0.69）
    POINT_FOLD_MAX_KEEP = 1.35
    POINT_D48_MIN = 0.55           # 拇指-食指分开（排除捏合手型；样图 1.17）
    POINT_DIR_MIN = 0.50           # 食指 MCP→指尖向量长度 / 掌长（样图 0.95，过短视为弯曲）
    POINT_DIR_STABLE_FRAMES = 2    # 方向连续稳定帧数（防指向过渡抖动频繁换键）
    POINT_ARROW_REPEAT_S = 0.18    # 同一方向连续发送方向键的间隔（秒）
    # ---- 四指语音输入（四指伸直 + 大拇指贴掌心，自研几何）----
    # 按住进入语音输入（Win+H 开关一次），保持手势期间不重复发送，松开后延迟关闭。
    # 标定：四指伸直时 r8/r12/r16/r20 都明显大于蜷指手势；大拇指贴掌时
    # tmid=拇指尖到中指根距离、tcen=拇指尖到掌心距离都很小（张开手掌的拇指远离掌心）。
    # 与双指滚动互斥：四指并拢时 ring_ratio 也常低于 0.95，必须在 detect_pose 中提前排除。
    FOUR_FINGERS_GATE_ENABLED = True
    FOUR_FINGERS_R8_ON = 1.40
    FOUR_FINGERS_R12_ON = 1.45
    FOUR_FINGERS_R16_ON = 1.35
    FOUR_FINGERS_R20_ON = 1.30
    FOUR_FINGERS_R8_KEEP = 1.25
    FOUR_FINGERS_R12_KEEP = 1.30
    FOUR_FINGERS_R16_KEEP = 1.20
    FOUR_FINGERS_R20_KEEP = 1.15
    FOUR_FINGERS_THUMB_MID_ON = 0.50    # 拇指尖到中指根距离 / 掌长
    FOUR_FINGERS_THUMB_MID_KEEP = 0.58
    FOUR_FINGERS_THUMB_CENTER_ON = 0.42 # 拇指尖到掌心距离 / 掌长
    FOUR_FINGERS_THUMB_CENTER_KEEP = 0.50
    FOUR_FINGERS_HOLD_S = 0.0           # 连续保持多久开启（控制面板「语音输入」滑块 0~3 秒；0=立即触发，默认 0）
    FOUR_FINGERS_RELEASE_S = 0.30       # 手势丢失后多久停止语音输入（容忍单帧抖动）
    # ---- 静态手势长按设定时长 → 系统快捷键（只在动态空闲时计时，松开/换手势即取消） ----
    #   张开手掌 Open_Palm  按住 OPEN_PALM_HOLD_S 秒（默认 3 秒）= Win+Tab（任务视图）
    #   握拳 Closed_Fist   按住 CLOSED_FIST_HOLD_S 秒（默认 3 秒）= Win+D（显示桌面；再按一次恢复窗口）
    #   倒赞 Thumb_Down 按住 1 秒 = 开启 / 退出音量模式（音量模式下指针/点击/滚动暂停）
    #   食指指向 Pointing_Up = 指向哪个方向就连续发送对应方向键（↑ ↓ ← →）
    #   六手势 Six_Up（拇指+小指伸出）按住 1 秒 = 开启 / 退出缩放模式
    #   保持时间独立可调；None 表示回退到 STATIC_HOLD_S
    #   一次按住只触发一次（触发后继续按不会重复），必须松开/换手势后重新计时
    STATIC_HOLD_S = 3.0
    OPEN_PALM_HOLD_S = None
    CLOSED_FIST_HOLD_S = None
    VOLUME_MODE_HOLD_S = 1.0
    BRIGHTNESS_MODE_HOLD_S = 1.0
    ZOOM_MODE_HOLD_S = 1.0
    STATIC_HOLD = {
        "Open_Palm": {"action": "win_tab", "hotkey": "Win+Tab", "cn": "展示后台任务",
                      "color": SKY, "hold_attr": "OPEN_PALM_HOLD_S"},
        "Closed_Fist": {"action": "win_d", "hotkey": "Win+D", "cn": "显示桌面",
                        "color": LIME, "hold_attr": "CLOSED_FIST_HOLD_S"},
        "Thumb_Down": {"action": "toggle_volume_mode", "hotkey": "长按1秒 进/退音量模式", "cn": "音量模式",
                       "color": CYAN, "hold_attr": "VOLUME_MODE_HOLD_S"},
        "Middle_Up": {"action": "toggle_brightness_mode", "hotkey": "长按1秒 进/退亮度模式", "cn": "亮度模式",
                      "color": AMBER, "hold_attr": "BRIGHTNESS_MODE_HOLD_S"},
        "Six_Up": {"action": "toggle_zoom_mode", "hotkey": "长按1秒 进/退缩放模式", "cn": "缩放模式",
                   "color": MINT, "hold_attr": "ZOOM_MODE_HOLD_S"},
    }
    STATIC_GESTURES_ENABLED = True   # test_field 自带静态手势面板，其子类会关闭这一份
    CLICK_COOLDOWN_S = 0.35          # 两次点击（左键/右键）的最小间隔（同一保持期内不连点）

    # ---- 剪刀手（Victory）灵敏度修正（修复“剪刀手识别不够灵敏”） ----
    # 实机 44 分钟日志（40369 帧）定位到两个问题：
    #   1) 内置分类器做 V 手势时经常给 None（Victory 标签 773 帧，标签 None 但 V 几何成立 2017 帧）→
    #      用关键点几何补位：标签为 None 且 V 几何成立时视作 Victory；
    #   2) 旧逻辑只在 static_gesture 跳变的那一帧尝试点击：若那一帧恰好被动态手势占用
    #      （raw/stable=two_finger）或冷却中，这次点击就被永久吞掉。
    #      改成“待发锁存”：条件不满足时先挂起，allowed 恢复且过冷却立即点；一次按住只点一次；
    #      再叠加上面的 VICTORY_TRUST_LABEL 双指占位豁免。
    # 几何阈值标定（实机日志 + gesture_media 素材）：
    #   Victory 标签帧 734/773 通过；其它静态手势标签 6909 帧仅 12 帧通过（Open_Palm 10/Thumb_Down 1/Pointing_Up 1 过渡帧）；
    #   victory 样图 r8=2.00 r12=1.99 ring=0.24 d48=1.20 sepR=3.12；
    #   五指张开 ring_ratio≈0.67~1.0、捏合 r12≈0.7~1.0、双指并拢 sepR≈0.7 → 都被门限排除。
    VICTORY_GATE_ENABLED = True
    VICTORY_R8_MIN = 1.35      # 食指伸直：腕→食指尖 / 掌长
    VICTORY_R12_MIN = 1.25     # 中指伸直：腕→中指尖 / 掌长
    VICTORY_RING_MAX = 0.55    # 无名指/小指蜷起：min(r16, r20) / r12
    VICTORY_D48_MIN = 0.60     # 拇指尖-食指尖 / 掌长：排除捏合/五捏
    VICTORY_SEP_MIN = 1.40     # 食指-中指指尖间距 / 指根间距：两指张开（双指并拢≈0.7）
    VICTORY_RATIO_MIN = 0.55   # r8 / r12：两指长度接近
    VICTORY_RATIO_MAX = 1.80
    # 点击锁存重新武装：连续没有 V 证据（Victory 标签或 V 几何）超过该时长 → 下次再做 V 可再点；
    # 防止分类器闪烁导致一次长按连点，同时支持连续多次剪刀手
    CLICK_REARM_S = 0.30
    # 双指占位时的剪刀手单击豁免（不降 TWO_SEP，避免伤到双指滚动）：
    # 实机 44 分钟日志里 671 个滚轮帧中内置标签 Victory 只有 1 帧（且那 1 帧恰是做 V 时被误判双指触发的滚轮），
    # 真双指滚动段（raw=two_finger）内置标签是 None 占 586/671；而“滚完直接换 V”时，已进入双指稳定态用
    # TWO_SEP_KEEP=2.05，手指张到 1.8~2.0 的剪刀手仍被判 two_finger（日志 163 帧），旧逻辑 allowed=False
    # 会把整段按住都挡住（如 722.0~722.7 连续 16 帧 Victory 0.75、ring 0.22 却没点）。
    # 收紧为「内置标签 Victory + V 几何通过」才豁免；只靠 None+V 几何（双指滚动保持段也大量满足）不豁免。
    VICTORY_TRUST_LABEL = True

    # ---- 五指捏合（拇指+四指指尖全部聚拢）= 左键按住 / 拖动选取 ----
    # 内置分类器没有“五指捏合”这一类，只能关键点几何自研判定（与双指/点赞校验同一套方法）。
    # 指标（各向同性坐标：x*宽高比 后再除以各向同性掌长 dist(腕, 中指根)，抗远近、与画面宽高比无关）：
    #   t_spread  = 五个指尖(4,8,12,16,20)两两最大距离      聚成一团时小（样图 0.33；其余 562 帧最小 0.46=拇指过渡帧，握拳 0.74）
    #   d4max     = 拇指尖到其余四指尖的最大距离            聚拢时小（样图 0.21；其余最小 0.40）
    #   reach     = 五个指尖到腕的平均距离                  聚拢时指尖在掌前（样图 1.19）；握拳指尖缩回掌内（0.86）
    #   t2m       = 各指指尖到自身指根的平均距离            聚拢弯折（样图 0.76）；握拳折叠（0.19）
    # 标定：唯一正样本 gesture_media/images/pinch.jpg（五指捏合样图）；
    #   负样本 = 9 段视频 + 其余 8 张图 562 帧（各向同性坐标重采样）：进入门限 0 误触
    #   （最接近的是 thumb_down 视频 1 帧过渡帧 0.46/0.40/1.28/0.71，只有 1 帧凑不满 2 帧去抖）。
    # 进入/保持双门限：保持门限略宽，手指轻抖不丢状态；判定顺序在“捏合”之前，且捏合判定排除“聚拢”手型。
    FIVE_PINCH_ENABLED = True
    GATHER_SPREAD_ON = 0.45    # 进入：指尖两两最大距离 / 掌长
    GATHER_SPREAD_KEEP = 0.58  # 保持
    GATHER_D4MAX_ON = 0.50     # 进入：拇指尖到其余四指尖最大距离 / 掌长
    GATHER_D4MAX_KEEP = 0.65
    GATHER_REACH_ON = 1.05     # 进入：五指尖到腕平均距离 / 掌长（排除握拳）
    GATHER_REACH_KEEP = 0.98
    GATHER_T2M_ON = 0.60       # 进入：指尖到自身指根平均距离 / 掌长（排除握拳/蜷指）
    GATHER_T2M_KEEP = 0.50
    FIVE_GRACE_FRAMES = 3      # 五指捏合中允许分类/几何抖动（手仍在画面内）的宽限帧数，超时才松开左键

    # ---- 方向保持判定（各向同性坐标：x 按画面宽高比拉伸，单位=画面高度） ----
    SWIPE_MIN_DIST = 0.075
    # 上下判定优先：偏离水平 26.6° 以上都归上下（|dy| >= 0.50|dx|），横向漂移不会把上下带偏
    SWIPE_DOMINANCE_V = 0.50
    # 左右判定收紧：横向分量至少是竖向的 2.2 倍（水平 ±24.4° 内）才算左右，且位移更大
    SWIPE_DOMINANCE_H = 2.20
    SWIPE_MIN_DIST_H = 0.16
    SWIPE_RELEASE_RATIO = 0.55   # 回到中心附近才清除方向，避免边界抖动
    SWIPE_REPEAT_S = 0.18        # 同一方向保持时，连续触发滚动的间隔（秒）
    # 回拉暂停：手沿着当前方向的反方向回拉超过该距离时，先暂停滚动（避免“手往回收、还朝原方向滚”）；
    # 回到最远点附近再恢复保持滚动，彻底越过中心则按新方向重新触发
    SWIPE_PAUSE_RETRACE = 0.035
    SWIPE_RESUME_RETRACE = 0.015
    # 水平方向已锁定时，反向回拉超过该距离且越过中心线才切到相反水平方向
    SWIPE_SWITCH_DIST_H = 0.14
    SWIPE_CROSS_MARGIN = 0.03
    SWIPE_RELEASE_H_RATIO = 0.30  # 水平方向回到中心附近（< min_dist_h * 0.30）即停止
    # 未触发方向时，手在原地停稳超过该时间就把起始中心移到当前位置（避免陈旧原点/边缘够不到阈值）
    SWIPE_IDLE_RECENTER_S = 0.35
    SWIPE_IDLE_EPS = 0.006

    # ---- 音量模式（与捏合移动鼠标完全分开，避免同一手势抢动作） ----
    # 倒赞 Thumb_Down 长按 VOLUME_MODE_HOLD_S 秒进入/退出音量模式（原 Pointing_Up 改为方向键映射）；
    # 进入后先捏住拇指+食指激活，之后保持捏住 = 音量持续减，拉开拇指食指 = 音量持续加；
    # 中间距离停止，不需要反复做开合动作。每格系统音量键约 2%。
    # 控制面板「音量变化速度」以倍数调整重复间隔：VOLUME_TICK_INTERVAL = BASE / 倍数（越大越快）。
    VOLUME_TICK_INTERVAL_BASE = 0.15  # 1.00× 时每格音量的重复间隔（秒）
    VOLUME_TICK_INTERVAL = VOLUME_TICK_INTERVAL_BASE
    VOLUME_SPEED = 1.0                # 音量变化速度倍数（控制面板可调）
    VOLUME_INVERT = False             # False: 捏住=减，拉开=加；True 反转（音量/亮度/缩放共用，控制面板可调）
    VOLUME_R8_MIN = 1.05              # 食指仍伸直（握拳不调数值）
    VOLUME_PINCH_D48 = 0.50           # 捏合进入“减”的 d48 上限（并要求 pinch 手型，排除双指）
    VOLUME_PINCH_RELEASE_D48 = 0.58   # 已捏住状态保持到该值，超过则离开“减”
    VOLUME_OPEN_D48 = 0.85            # 拉开进入“加”的 d48 下限
    VOLUME_OPEN_RELEASE_D48 = 0.70    # 已拉开状态保持到该值，低于则离开“加”

    # ---- 亮度模式（与音量模式完全同构，竖中指 Middle_Up 长按开关） ----
    # 内置手势分类没有“竖起中指”，用关键点几何自研判定（见 _middle_up_geometry）：
    #   中指伸直朝上（r12 大 + 指尖在中指根上方）且食指/无名指/小指蜷起（r8/r16/r20 小）；拇指不限。
    # 进入后与音量共用同一套“先捏住激活，捏住=减、拉开=加、中间停止”状态机；
    # 速度单独由控制面板「亮度变化速度」调整（BRIGHTNESS_TICK_INTERVAL = BASE / 倍数）。
    MIDDLE_UP_GATE_ENABLED = True
    MIDDLE_UP_R12_ON = 1.40           # 中指伸直进入阈值（腕→中指尖 / 掌长）
    MIDDLE_UP_R12_KEEP = 1.25         # 已竖起后保持阈值
    MIDDLE_UP_FOLD_MAX_ON = 1.18      # 食指/无名指/小指蜷起上限（三指 r8/r16/r20 最大值；手背视角关键点略偏，放宽）
    MIDDLE_UP_FOLD_MAX_KEEP = 1.28    # 已竖起后保持上限（实机正面约 0.7~1.0，捏合时食指常 1.05~1.2 但动态占用时允许=false）
    MIDDLE_UP_DY_MIN = 0.30           # (中指根 y - 中指尖 y) / 掌长：指尖朝上程度（排除横向中指）
    BRIGHTNESS_TICK_INTERVAL_BASE = 0.15  # 1.00× 时每格亮度的重复间隔（秒）
    BRIGHTNESS_TICK_INTERVAL = BRIGHTNESS_TICK_INTERVAL_BASE
    BRIGHTNESS_SPEED = 1.0            # 亮度变化速度倍数（控制面板独立可调）

    # ---- 缩放模式（与音量/亮度完全同构，六手势 Six_Up 长按开关） ----
    # 内置分类没有“六”手势（拇指+小指伸出，食指/中指/无名指蜷起），用关键点几何自研判定：
    #   拇指伸直（r4 大）+ 小指伸直（r20 大）+ 食指/中指/无名指蜷起（max(r8,r12,r16) 小）
    #   + 拇指与食指分开（d48 大，排除捏合/OK）。
    # 进入后先捏住食指+拇指激活，保持捏住 = 持续缩小，拉开 = 持续放大，中间距离停止；
    # 速度单独由控制面板「缩放变化速度」调整（ZOOM_TICK_INTERVAL = BASE / 倍数）。
    SIX_UP_GATE_ENABLED = True
    SIX_UP_R20_ON = 1.30              # 小指伸直进入阈值（腕→小指尖 / 掌长）
    SIX_UP_R20_KEEP = 1.18
    SIX_UP_R4_ON = 1.45               # 拇指伸直进入阈值（腕→拇指尖 / 掌长）
    SIX_UP_R4_KEEP = 1.35
    SIX_UP_FOLD_MAX_ON = 1.40         # 食指/中指/无名指蜷起上限（实机六手势约 0.9~1.3，张开手掌约 1.9+）
    SIX_UP_FOLD_MAX_KEEP = 1.55
    SIX_UP_D48_ON = 0.55              # 拇指尖-食指尖分开（排除捏合/OK）
    SIX_UP_D48_KEEP = 0.45
    # 缩放每格是 Ctrl+滚轮，浏览器/Office 单格缩放幅度约 10%~25%，远大于音量/亮度单格（约 2%）；
    # 因此基础间隔不能沿用 0.15s（否则 1 秒连发 6~7 格，缩放会“跳好几级”），单独放宽到 0.60s。
    ZOOM_TICK_INTERVAL_BASE = 0.60    # 1.00× 时每格缩放的重复间隔（秒）
    ZOOM_TICK_INTERVAL = ZOOM_TICK_INTERVAL_BASE
    ZOOM_SPEED = 1.0                  # 缩放变化速度倍数（控制面板独立可调）

    def __init__(self, backend, screen_w: int, screen_h: int,
                 gain: float = 1.25, deadzone: float = 0.0003, smooth: float = 0.55,
                 swipe_min_dist: float = SWIPE_MIN_DIST, swipe_steps: int = 3,
                 swipe_repeat_s: float = SWIPE_REPEAT_S, jitter: float = 0.0,
                 accel: float = 0.0):
        self.backend = backend
        self.takeover_enabled = True
        self.screen_w, self.screen_h = int(screen_w), int(screen_h)
        self.x, self.y = float(backend.x), float(backend.y)
        self.gain = float(gain)
        self.deadzone = float(deadzone)
        self.smooth = float(smooth)
        # 手抖抑制强度 0~1（控制面板「手抖抑制」）：0=关闭（旧行为），越大静止滤波越强；
        # 见 _jitter_params() 与 PointerDenoiser（3 点中值 + One Euro 自适应低通）
        self.jitter = max(0.0, min(1.0, float(jitter)))
        self._jitter_filters = {"_pinch": None, "_drag": None}
        # 速度自适应加速强度 0~1（控制面板「指针加速」）：0=关闭（与旧行为逐位一致），
        # 手慢时降低增益便于精确定位、手快时放大增益快速跨屏；见 _accel_factor()
        self.accel = max(0.0, min(1.0, float(accel)))
        self._accel_t = {"_pinch": None, "_drag": None}
        self.swipe_min_dist = float(swipe_min_dist)
        self.swipe_min_dist_h = max(self.SWIPE_MIN_DIST_H, self.swipe_min_dist * 1.6)
        self.swipe_steps = max(1, int(swipe_steps))
        self.swipe_repeat_s = max(0.05, float(swipe_repeat_s))
        self.aspect = 16.0 / 9.0
        # 个人化自适应：V 几何阈值（可由 VictoryPersonalTuner 动态调整）
        self.victory_thresholds = self.base_victory_thresholds()
        self.adaptive_tuner = None
        # 自定义手势（默认不挂载 = 旧行为不变；正式入口 run() 挂载 CustomGestureRuntime）
        self.custom_runtime = None
        self.custom_gesture_counts = collections.Counter()
        self.last_landmarks = None
        self._custom_engaged = False
        self.camera_active = True

        # 去抖后的稳定状态："None" / "pinch" / "two_finger"
        self._last_raw = "None"
        self._raw_count = 0
        # 退出捏合的“硬判据”计数：stable==pinch 且 raw!=pinch 且 d48_iso>=PINCH_RATIO_OFF（指尖已分开）
        # 的连续帧数（None/two_finger 怎样交替都累计；d48_iso 仍小的抖动不计数）
        self._pinch_out_count = 0
        self.stable_pose = "None"
        self.raw_pose = "None"
        self.metrics = None

        # 捏合移动
        self._pinch_smooth = None
        self._pinch_applied = None
        self.pinch_anchor = None

        # 双指方向保持滚动
        self._swipe_origin = None
        self._swipe_direction = None
        self._swipe_last_fire = -99.0
        self._swipe_peak_x = None
        self._swipe_peak_y = None
        self._swipe_paused = False
        self._swipe_still_since = None
        self._swipe_still_anchor = None
        self.swipe_path = collections.deque(maxlen=48)
        self.swipe_pos = None
        self._two_grace = 0
        self._two_absent_since = None   # 双指过程中手离开画面的起始时刻（宽限内保留滑动原点/方向）
        self._pose_change_has_hand = True

        # 静态手势（内置分类）
        self.static_gesture = "None"    # 去抖后的内置手势名
        self.static_score = 0.0
        self._static_last_raw = "None"
        self._static_raw_count = 0
        self._zoom_active = None        # +1 放大 / -1 缩小 / None 未按住
        self._zoom_next_fire = 0.0
        self._zoom_cand = None          # 当前连续成立的缩放方向候选（+1/-1）
        self._zoom_cand_count = 0       # 候选连续成立帧数
        self._zoom_miss = 0             # 激活期间连续“不成立”帧数（达到 ZOOM_RELEASE_N 退出）
        self.thumb_metrics = None       # 最近一帧点赞/倒赞几何指标（调试用）
        self.zoom_counts = collections.Counter()
        self.click_counts = collections.Counter()
        self.last_click_time = -99.0
        self.last_clicked_gesture = None   # 最近一次点击由哪个手势触发（Victory / ILoveYou），HUD 高亮用
        # 点击锁存：本次按住是否已经点过 / 连续无点击手势证据的起点（重新武装用，见 _update_static）
        self._click_done_gesture = None
        self._click_absent_since = None
        self._thumb_up_since = None     # 点赞连续满足（标签+几何+动态空闲）的起点
        self._rock_since = None         # 摇滚 Rock 连续满足的起点（保持 ROCK_HOLD_S 才发 Enter）
        self._rock_active = False       # 摇滚几何滞回状态
        self._iloveyou_active = False   # 我爱你几何滞回状态
        # 静态手势长按计时（Open_Palm 3s=Win+Tab / Closed_Fist 3s=Win+D）
        self._hold_gesture = None           # 正在计时的长按手势（None=未在计时）
        self._hold_start = 0.0
        self._hold_fired = False            # 本次按住是否已触发过（触发后继续按住不重复）
        self.last_hold_fire_time = -99.0
        self.last_hold_fire_gesture = None
        self.hold_counts = collections.Counter()
        # 四指语音输入（按住开启 Win+H，持续手势期间保持，松开延迟关闭）
        self.voice_input_active = False
        self._voice_hold_since = None    # 连续保持四指手势的起点（开启前计时）
        self._voice_absent_since = None  # 语音输入开启后四指手势消失的起点（松开延迟）
        self.voice_input_counts = collections.Counter()
        self.last_zoom_direction = None
        self.last_zoom_time = -99.0

        # 音量模式（Thumb_Down 倒赞长按开关；捏住/拉开拇指食指持续调音量）
        self.volume_mode = False
        self._volume_armed = False
        self._volume_state = 0          # -1=捏住（音量-），+1=拉开（音量+），0=中间停止
        self._volume_last_tick_time = None
        self.last_volume_direction = None
        self.last_volume_time = -99.0
        self.volume_counts = collections.Counter()

        # 亮度模式（Middle_Up 竖中指长按开关；调节状态复用 _volume_armed/_volume_state/_volume_last_tick_time）
        self.brightness_mode = False
        self.last_brightness_direction = None
        self.last_brightness_time = -99.0
        self.brightness_counts = collections.Counter()
        self._middle_up_active = False

        # 缩放模式（Six_Up 六手势长按开关；调节状态同样复用 _volume_armed/_volume_state/_volume_last_tick_time）
        self.zoom_mode = False
        self._six_up_active = False
        self._four_fingers_active = False

        # 食指指向 → 方向键（Pointing_Up 手型按指尖方向映射 ↑ ↓ ← →）
        self._pointing_active = False
        self._point_dir_cand = None        # 候选方向（连续稳定 POINT_DIR_STABLE_FRAMES 帧才切换）
        self._point_dir_count = 0
        self._point_arrow_last_fire = -99.0
        self.arrow_direction = None        # 当前生效/显示的方向：up/down/left/right/None
        self.last_arrow_direction = None
        self.last_arrow_time = -99.0
        self.arrow_counts = collections.Counter()

        # 五指捏合拖动（左键按住）
        self._five_grace = 0                # 五指捏合中 raw 抖动的宽限帧数
        self._drag_active = False           # 左键按住中（拖动选取）
        self._drag_smooth = None
        self._drag_applied = None
        self.gather_metrics = None          # 最近一帧五指聚拢几何指标（调试用）
        self.drag_counts = collections.Counter()
        self.last_drag_time = -99.0

        # 状态 / 日志 / HUD
        self.last_swipe_direction = None
        self.last_swipe_time = -99.0
        self.swipe_counts = collections.Counter()
        self.action_log = []
        self.toast_msg = ""
        self.toast_color = CYAN
        self.toast_time = -99.0
        self.clock = 0.0
        self.ui_lang = "zh"          # 界面语言（控制面板 / 托盘 / 悬浮胶囊同步）：zh / en
        # 单次手势 → 单次动作映射（默认=类属性 STATIC_CLICK；可在托盘「修改映射…」窗口里互换）
        self.STATIC_CLICK = dict(DEFAULT_MAPPING)

    def set_frame_size(self, w: int, h: int):
        if w > 0 and h > 0:
            self.aspect = float(w) / float(h)

    def _log(self, clock, action, **kw):
        entry = {"t": round(clock, 2), "action": action}
        entry.update(kw)
        self.action_log.append(entry)

    def _toast(self, msg, color, clock):
        self.toast_msg = tr_toast(msg, getattr(self, "ui_lang", "zh"))
        self.toast_color = color
        self.toast_time = clock

    def set_takeover(self, enabled: bool, clock=None):
        """运行时取消 / 恢复系统接管（托盘右键“取消接管 / 恢复接管”）。

        取消接管：先停止语音输入（发 Win+H 关闭）、结束调节模式、抬起左键，再让后端拦截所有
        系统注入；主循环随后释放摄像头并停止采集/推理（见 run() 的暂停分支），不再移动鼠标 /
        点击 / 滚动 / 发快捷键。恢复接管：重新打开摄像头，开启后端注入，并把控制器位置同步回
        当前真实光标，避免指针跳变。
        """
        enabled = bool(enabled)
        if enabled == self.takeover_enabled:
            return
        clock = self.clock if clock is None else float(clock)
        if not enabled:
            # 此时后端仍未关闭，Win+H 才能真正关掉正在进行的语音输入
            self._stop_voice_input(clock, "takeover_off")
            self._reset_mode_gesture_states(clock, "takeover_off")
            self.volume_mode = False
            self.brightness_mode = False
            self.zoom_mode = False
            self._middle_up_active = False
            self._six_up_active = False
            self._four_fingers_active = False
            try:
                if callable(getattr(self.backend, "left_up", None)):
                    self.backend.left_up()
            except Exception:
                pass
            self._hold_gesture = None
            self._hold_start = 0.0
            self._hold_fired = False
            self._voice_hold_since = None
            self._voice_absent_since = None
            self._thumb_up_since = None
            self._rock_since = None
            self._rock_active = False
            self._iloveyou_active = False
            self._click_done_gesture = None
            self._click_absent_since = None
            self.static_gesture = "None"
            self.static_score = 0.0
            self._static_last_raw = "None"
            self._static_raw_count = 0
            self.stable_pose = "None"
            self.raw_pose = "None"
            self._last_raw = "None"
            self._raw_count = 0
            self._pinch_out_count = 0
            self._two_grace = 0
            self._five_grace = 0
            self._reset_swipe_state()
            self._reset_pointing_arrows()
            self._two_absent_since = None
            if self.custom_runtime is not None:
                self.custom_runtime.reset()
            self._custom_engaged = False
            self.last_landmarks = None
            self.camera_active = False
            setter = getattr(self.backend, "set_takeover", None)
            if callable(setter):
                setter(False)
            self.takeover_enabled = False
            self._toast("已取消接管 · 手势控制已暂停", GRAY, clock)
            self._log(clock, "takeover_off",
                      x=int(round(self.x)), y=int(round(self.y)))
        else:
            setter = getattr(self.backend, "set_takeover", None)
            if callable(setter):
                setter(True)
            sync = getattr(self.backend, "sync_cursor", None)
            if callable(sync):
                sync()
            bx = getattr(self.backend, "x", None)
            by = getattr(self.backend, "y", None)
            if bx is not None and by is not None:
                self.x, self.y = float(bx), float(by)
            self._pinch_smooth = None
            self._pinch_applied = None
            self.pinch_anchor = None
            self._drag_smooth = None
            self._drag_applied = None
            self._last_raw = "None"
            self._raw_count = 0
            self._pinch_out_count = 0
            self._two_grace = 0
            self._five_grace = 0
            self._reset_swipe_state()
            self._reset_pointing_arrows()
            if self.custom_runtime is not None:
                self.custom_runtime.reset()
            self._custom_engaged = False
            self.takeover_enabled = True
            self._toast("已恢复接管 · 手势控制已开启", CYAN, clock)
            self._log(clock, "takeover_on",
                      x=int(round(self.x)), y=int(round(self.y)))

    def _release_for_custom(self, clock: float):
        """自定义手势命中期间：只在本轮首次进入时清理一次内置连续状态，之后锁定抑制。"""
        if self._custom_engaged:
            return
        self._custom_engaged = True
        if self.voice_input_active:
            self._stop_voice_input(clock, "custom_gesture")
        if self._drag_active:
            self._stop_drag(clock, "custom_gesture")
        try:
            self.backend.left_up()
        except Exception:
            pass
        self._stop_zoom(clock, "custom_gesture")
        self._pinch_smooth = self._pinch_applied = self.pinch_anchor = None
        self._drag_smooth = self._drag_applied = None
        self._reset_swipe_state()
        self._reset_pointing_arrows()
        self._hold_gesture = None
        self._hold_fired = False
        self._voice_hold_since = None
        self._voice_absent_since = None
        self._thumb_up_since = None
        self._rock_since = None
        self._rock_active = False
        self._iloveyou_active = False
        self._click_done_gesture = None
        self._click_absent_since = None
        self._static_last_raw = "None"
        self._static_raw_count = 0
        self._last_raw = "None"
        self._raw_count = 0
        self._pinch_out_count = 0
        self._two_grace = 0
        self._five_grace = 0
        self._two_absent_since = None
        self.stable_pose = "None"
        self.raw_pose = "None"
        self.static_gesture = "None"
        self.static_score = 0.0

    def _fire_custom_action(self, fired: dict, clock: float):
        """执行自定义手势绑定的离散动作（left / right / double / enter）并反馈气泡。"""
        name = str(fired.get("name") or "")
        action = str(fired.get("action") or "left")
        if action == "right":
            self.backend.right_click()
        elif action == "double":
            self.backend.double_click()
        elif action == "enter":
            self.backend.enter_key()
        else:
            action = "left"
            self.backend.left_click()
        self.custom_gesture_counts[name] += 1
        self.custom_gesture_counts[f"action:{action}"] += 1
        self._toast(custom_toast_zh(name, action), CYAN, clock)
        self._log(clock, "custom_gesture", name=name, mapped_action=action,
                  x=int(round(self.x)), y=int(round(self.y)))

    def detect_pose(self, lms):
        """返回 (raw_pose, metrics)。只看 21 个关键点的几何关系，不依赖内置手势分类。"""
        if not lms or len(lms) < 21:
            return "None", None
        palm = _dist2(lms[0], lms[9])
        if palm < 1e-5:
            return "None", None
        r4 = _dist2(lms[0], lms[4]) / palm
        r8 = _dist2(lms[0], lms[8]) / palm
        r12 = _dist2(lms[0], lms[12]) / palm
        r16 = _dist2(lms[0], lms[16]) / palm
        r20 = _dist2(lms[0], lms[20]) / palm
        d48 = _dist2(lms[4], lms[8]) / palm
        # 捏合判据用的各向同性指尖距离（x 轴先乘画面宽高比，与五指捏合 _id 一致）：
        # d48 是归一化坐标（x/画面宽、y/画面高），16:9 摄像头下拇指-食指横向分开会被压缩成
        # 真实比例的 9/16，视觉上已明显分开时 d48 仍可能 < PINCH_RATIO_OFF 被继续判捏合。
        asp_iso = self.aspect if self.aspect > 1e-3 else 16.0 / 9.0
        palm_iso = math.hypot((lms[0][0] - lms[9][0]) * asp_iso, lms[0][1] - lms[9][1])
        d48_iso = math.hypot((lms[4][0] - lms[8][0]) * asp_iso,
                             lms[4][1] - lms[8][1]) / max(palm_iso, 1e-6)
        sep = _dist2(lms[8], lms[12]) / palm
        mcp_sep = _dist2(lms[5], lms[9]) / palm
        sep_ratio = sep / max(mcp_sep, 1e-5)
        # 无名指/小指里离腕更近的那根，相对中指指尖的距离（张开手掌≈1.0，双指并拢≈0.5）
        ring_ratio = min(r16, r20) / max(r12, 1e-6)
        metrics = {"palm": palm, "r4": r4, "r8": r8, "r12": r12, "r16": r16, "r20": r20,
                   "d48": d48, "d48_iso": d48_iso, "sep": sep,
                   "sep_ratio": sep_ratio, "ring_ratio": ring_ratio}

        # 0) 五指捏合（拇指+其余四指指尖全部聚拢）：内置分类没有这一类，纯关键点几何。
        #    排在“捏合”之前：五指聚拢时拇指+食指必然靠拢，不先判出来会被当成捏合去移动指针。
        #    指标（各向同性坐标：x * 画面宽高比，单位=画面高度，再除以各向同性掌长）：与宽高比无关，
        #    竖图/横图/摄像头帧可比；t_spread 五指尖两两最大距离、d4max 拇指尖到其余四指尖最大距离、
        #    reach 五指尖到腕平均距离（握拳缩回掌内 ≈0.86）、t2m 指尖到自身指根平均距离（握拳折叠 ≈0.19）
        five_enter = five_keep = gathered = False
        if self.FIVE_PINCH_ENABLED:
            asp = self.aspect

            def _id(a, b):
                return math.hypot((a[0] - b[0]) * asp, a[1] - b[1])

            p_iso = _id(lms[0], lms[9])
            if p_iso > 1e-6:
                tips = [lms[k] for k in (4, 8, 12, 16, 20)]
                cx = sum(t[0] for t in tips) / 5.0
                cy = sum(t[1] for t in tips) / 5.0
                c_iso = (cx, cy)
                t_spread = max(_id(a, c) for i, a in enumerate(tips) for c in tips[i + 1:]) / p_iso
                t_rad = max(_id(a, c_iso) for a in tips) / p_iso
                d4max = max(_id(lms[4], lms[k]) for k in (8, 12, 16, 20)) / p_iso
                reach_mean = sum(_id(lms[0], t) for t in tips) / 5.0 / p_iso
                t2m_mean = sum(_id(lms[t], lms[m]) for t, m in ((8, 5), (12, 9), (16, 13), (20, 17))) / 4.0 / p_iso
                gm = {"t_spread": round(t_spread, 3), "t_rad": round(t_rad, 3), "d4max": round(d4max, 3),
                      "reach": round(reach_mean, 3), "t2m": round(t2m_mean, 3)}
                self.gather_metrics = gm
                five_enter = (t_spread <= self.GATHER_SPREAD_ON and d4max <= self.GATHER_D4MAX_ON
                              and reach_mean >= self.GATHER_REACH_ON and t2m_mean >= self.GATHER_T2M_ON)
                five_keep = (t_spread <= self.GATHER_SPREAD_KEEP and d4max <= self.GATHER_D4MAX_KEEP
                             and reach_mean >= self.GATHER_REACH_KEEP and t2m_mean >= self.GATHER_T2M_KEEP)
                gathered = five_enter or five_keep
                if (self.stable_pose == "five_pinch" and five_keep) or (
                        self.stable_pose != "five_pinch" and five_enter):
                    return "five_pinch", metrics
        else:
            self.gather_metrics = None
        metrics["gather"] = self.gather_metrics

        # 1) 拇指+食指捏合，但先排除“食指+中指明显伸直并拢”的双指手势，以及“五指聚拢”手型：
        #    做双指滚动时拇指常会靠近/碰到食指，若只看 d48 会被误判成捏合去移动鼠标。
        #    进入：原 d48 < 0.45 且各向同性 d48_iso < 0.45（实机松开悬停位 d48≈0.41 会从原门限混进来，
        #          但 d48_iso≈0.52~0.58，加上 iso 门限后松开的悬停位/半松位不会再被锁回捏合）；
        #    保持：各向同性 d48_iso < 0.50（松开悬停 0.52~0.58 必然退出，真捏合 ≤0.41 远离边界）。
        r8_r12_ratio = r8 / max(r12, 1e-6)
        two_strong = (r8 > self.TWO_STRONG_REACH and r12 > self.TWO_STRONG_REACH
                      and sep_ratio < self.TWO_STRONG_SEP
                      and 0.60 <= r8_r12_ratio <= 1.60
                      and (ring_ratio < self.TWO_RING_RATIO or r12 > self.TWO_STRONG_MID))
        if self.stable_pose == "pinch":
            pinch = (d48_iso < self.PINCH_RATIO_OFF and r8 > self.PINCH_REACH_OFF
                     and not two_strong and not gathered)
        else:
            pinch = (d48 < self.PINCH_RATIO_ON and d48_iso < self.PINCH_RATIO_ON_ISO
                     and r8 > self.PINCH_REACH_ON
                     and not two_strong and not gathered)
        if pinch:
            return "pinch", metrics

        # 1.5) 点赞手型（拇指伸+四指蜷）绝不算双指滚动：手背朝镜头时点赞的食/中指
        #      从腕看 r8/r12 可能到 1.0~1.2，加上四指蜷起的 ring_ratio≈0.65，会满足双指门限；
        #      排除后点赞不会再被误锁成双指并随着手放下触发“向下滚动”。
        if self._thumb_up_geometry(lms, metrics):
            return "None", metrics

        # 1.6) 四指伸直+拇指贴掌（语音输入手势）：四指并拢时双指规则也可能命中，先排除
        if self._four_fingers_geometry(lms, metrics):
            return "None", metrics

        # 2) 食指+中指伸直并拢（无名指/小指只做相对长度门限）；已进入双指状态时用更宽的保持门限防抖
        if self.stable_pose == "two_finger":
            reach_lim, sep_lim = self.TWO_REACH_KEEP, self.TWO_SEP_KEEP
        else:
            reach_lim, sep_lim = self.TWO_REACH, self.TWO_SEP
        two = (r8 > reach_lim and r12 > reach_lim and sep_ratio < sep_lim
               and ring_ratio < self.TWO_RING_RATIO)
        if two:
            return "two_finger", metrics
        return "None", metrics

    def _on_pose_change(self, prev, new, clock):
        # 音量/亮度/缩放模式：只跟踪捏合手型用于捏住/拉开调节，不触发鼠标移动/拖动/滚动/点击。
        # 调节手势是否就绪/结束由 _update_level_adjust 按 VOLUME_D48/R8/R12 判定，这里不做 toast，
        # 避免张开手指超过捏合阈值（pose 变 None）时误报“已松开”。
        if self.volume_mode or self.brightness_mode or self.zoom_mode:
            self._pinch_smooth = None
            self._pinch_applied = None
            self.pinch_anchor = None
            if new == "pinch":
                kind = ("zoom" if self.zoom_mode else
                        ("brightness" if self.brightness_mode else "volume"))
                self._log(clock, f"{kind}_pinch_start")
            self._log(clock, f"pose:{prev}->{new}")
            return

        if prev == "pinch" and new != "pinch":
            self._pinch_smooth = None
            self._pinch_applied = None
            self.pinch_anchor = None
            self._toast("松开 · 停止移动鼠标", GRAY, clock)
            self._log(clock, "pinch_end", x=int(round(self.x)), y=int(round(self.y)))
        if new == "pinch":
            self._pinch_smooth = None
            self._pinch_applied = None
            self._toast("捏合 · 控制鼠标移动", MINT, clock)
            self._log(clock, "pinch_start", x=int(round(self.x)), y=int(round(self.y)))
        if prev == "two_finger" and new != "two_finger":
            if (self.TWO_ABSENT_KEEP_S > 0 and new == "None"
                    and not getattr(self, "_pose_change_has_hand", True)
                    and self._swipe_origin is not None):
                # 手短暂离开画面：先保留原点/方向，回到画面或超过 TWO_ABSENT_KEEP_S 再清（见 update）
                self._two_absent_since = clock
            else:
                self._reset_swipe_state()
                self._two_absent_since = None
            self._log(clock, "two_finger_end")
        if new == "two_finger":
            if self._two_absent_since is not None:
                # 宽限期内回到画面：沿用原滑动原点/方向继续判定，不重置
                self._two_absent_since = None
            else:
                self._reset_swipe_state()
            self._toast("双指并拢 · 朝方向移动并保持", AMBER, clock)
            self._log(clock, "two_finger_start")
        if new == "five_pinch":
            # 五指捏合 = 左键按住（拖动选取）；松开/换成别的动态手势 = 抬起
            self._start_drag(clock)
        if prev == "five_pinch" and new != "five_pinch":
            self._stop_drag(clock, "released")
        self._log(clock, f"pose:{prev}->{new}")

    def _reset_volume_tracking(self):
        self._volume_armed = False
        self._volume_state = 0
        self._volume_last_tick_time = None

    def _reset_pointing_arrows(self):
        """清空食指指向方向键的候选/连发状态（退出指向手势或切换模式时调用）。"""
        self._pointing_active = False
        self._point_dir_cand = None
        self._point_dir_count = 0
        self._point_arrow_last_fire = -99.0
        self.arrow_direction = None

    def _reset_mode_gesture_states(self, clock, reason: str):
        """进入/退出音量、亮度或缩放模式时清掉指针/点击/滚动/缩放松开状态，保证模式内鼠标完全暂停。"""
        self._reset_volume_tracking()
        self._pinch_smooth = None
        self._pinch_applied = None
        self.pinch_anchor = None
        self._click_done_gesture = None
        self._click_absent_since = None
        self._thumb_up_since = None
        self._rock_since = None
        self._rock_active = False
        self._iloveyou_active = False
        self._stop_zoom(clock, reason)
        if self._drag_active:
            self._stop_drag(clock, reason)
        self._reset_swipe_state()
        self._reset_pointing_arrows()
        self._two_absent_since = None

    def _toggle_volume_mode(self, clock):
        """Thumb_Down 倒赞长按 1 秒：开启/退出音量模式。

        音量模式与捏合移动鼠标互斥：开启时先清掉指针捏合/拖动/滚动状态，
        模式内只在拇指+食指捏住后按 d48 开合调系统音量，不会移动鼠标指针。
        """
        self.volume_mode = not self.volume_mode
        if self.volume_mode:
            self.brightness_mode = False
            self.zoom_mode = False
        self._reset_mode_gesture_states(clock, "volume_mode")
        if self.volume_mode:
            hint = ("捏住加音量 / 拉开减音量" if self.VOLUME_INVERT
                    else "捏住减音量 / 拉开加音量")
            self._toast(f"音量模式已开启 · {hint} · 倒赞退出", CYAN, clock)
            self._log(clock, "volume_mode_on", x=int(round(self.x)), y=int(round(self.y)))
        else:
            self._toast("音量模式已关闭 · 恢复鼠标手势控制", GRAY, clock)
            self._log(clock, "volume_mode_off", x=int(round(self.x)), y=int(round(self.y)))

    def _toggle_brightness_mode(self, clock):
        """Middle_Up 竖中指长按 1 秒：开启/退出亮度模式。

        亮度模式与音量模式互斥；调节方式与音量完全一致（先捏住拇指+食指激活，
        保持捏住=亮度持续减、拉开=亮度持续加、中间距离停止），模式内鼠标指针/点击/滚动/拖动全部暂停。
        """
        if not self.brightness_mode:
            has_b = getattr(self.backend, "has_brightness", None)
            if callable(has_b):
                try:
                    if not has_b():
                        self._toast("当前显示器不支持亮度调节", ORANGE, clock)
                        self._log(clock, "brightness_unavailable")
                        return
                except Exception:
                    pass
        self.brightness_mode = not self.brightness_mode
        if self.brightness_mode:
            self.volume_mode = False
            self.zoom_mode = False
        self._reset_mode_gesture_states(clock, "brightness_mode")
        if self.brightness_mode:
            hint = ("捏住加亮度 / 拉开减亮度" if self.VOLUME_INVERT
                    else "捏住减亮度 / 拉开加亮度")
            self._toast(f"亮度模式已开启 · {hint} · 竖中指退出", AMBER, clock)
            self._log(clock, "brightness_mode_on", x=int(round(self.x)), y=int(round(self.y)))
        else:
            self._toast("亮度模式已关闭 · 恢复鼠标手势控制", GRAY, clock)
            self._log(clock, "brightness_mode_off", x=int(round(self.x)), y=int(round(self.y)))

    def _toggle_zoom_mode(self, clock):
        """Six_Up 六手势长按 1 秒：开启/退出缩放模式。

        缩放模式与音量/亮度模式互斥；调节方式与音量完全一致（先捏住拇指+食指激活，
        保持捏住=持续缩小、拉开=持续放大、中间距离停止），模式内鼠标指针/点击/滚动/拖动全部暂停。
        每格通过 Ctrl+滚轮发给指针所在窗口。
        """
        self.zoom_mode = not self.zoom_mode
        if self.zoom_mode:
            self.volume_mode = False
            self.brightness_mode = False
        self._reset_mode_gesture_states(clock, "zoom_mode")
        if self.zoom_mode:
            hint = ("捏住放大 / 拉开缩小" if self.VOLUME_INVERT
                    else "捏住缩小 / 拉开放大")
            self._toast(f"缩放模式已开启 · {hint} · 六手势退出", MINT, clock)
            self._log(clock, "zoom_mode_on", x=int(round(self.x)), y=int(round(self.y)))
        else:
            self._toast("缩放模式已关闭 · 恢复鼠标手势控制", GRAY, clock)
            self._log(clock, "zoom_mode_off", x=int(round(self.x)), y=int(round(self.y)))

    def _update_volume(self, lms, metrics, clock):
        """音量模式内调节（与亮度/缩放共用 _update_level_adjust 状态机）。"""
        self._update_level_adjust(lms, metrics, clock, "volume")

    def _update_brightness(self, lms, metrics, clock):
        """亮度模式内调节：捏住=亮度持续减，拉开=亮度持续加，中间停止（同音量）。"""
        self._update_level_adjust(lms, metrics, clock, "brightness")

    def _update_zoom(self, lms, metrics, clock):
        """缩放模式内调节：捏住=持续缩小，拉开=持续放大，中间停止（同音量）。"""
        self._update_level_adjust(lms, metrics, clock, "zoom")

    def _update_level_adjust(self, lms, metrics, clock, kind: str):
        """音量/亮度/缩放共用状态机：食指+拇指捏住 = 持续减；拉开 = 持续加（中间距离停止）。

        - 进入模式后先捏住一次激活，避免进入时的手型被当成“拉开”让数值突然增大；
        - 激活后保持捏住 → 按各自速度间隔（VOLUME/BRIGHTNESS/ZOOM_TICK_INTERVAL）发一格减；
          拉开 → 立即发一格并持续加；
        - 两指距离处在中间区间时停止，不需要反复开合；
        - 手离开画面或握拳（r8 过小）解除激活，回来重新捏住即可；
        - VOLUME_INVERT=True 时方向反转（控制面板「开合反转」，音量/亮度/缩放共用）。
        """
        is_brightness = (kind == "brightness")
        is_zoom = (kind == "zoom")
        label = "亮度" if is_brightness else ("缩放" if is_zoom else "音量")
        base_color = AMBER if is_brightness else (MINT if is_zoom else CYAN)
        if not lms or not metrics:
            self._reset_volume_tracking()
            return
        d48 = float(metrics.get("d48", 0.0))
        r8 = float(metrics.get("r8", 0.0))
        if r8 < self.VOLUME_R8_MIN:
            self._volume_state = 0
            self._volume_last_tick_time = None
            return
        pinch_pose = (self.raw_pose == "pinch" or self.stable_pose == "pinch")
        pinch_enter = pinch_pose and d48 <= self.VOLUME_PINCH_D48
        if not self._volume_armed:
            if not pinch_enter:
                return
            # 首次捏住：只激活，不立刻生效（过一个间隔再开始减，避免想调大时轻捏先减一格）
            self._volume_armed = True
            self._volume_state = -1
            self._volume_last_tick_time = clock
            self._toast(f"已捏住 · 保持即调{label}", base_color, clock)
            self._log(clock, f"{kind}_ready", d48=round(d48, 3))
            return

        state = self._volume_state
        if state == -1:
            if d48 <= self.VOLUME_PINCH_RELEASE_D48:
                new_state = -1
            elif d48 >= self.VOLUME_OPEN_D48:
                new_state = 1
            else:
                new_state = 0
        elif state == 1:
            if d48 >= self.VOLUME_OPEN_RELEASE_D48:
                new_state = 1
            elif pinch_enter or (pinch_pose and d48 <= self.VOLUME_PINCH_RELEASE_D48):
                new_state = -1
            else:
                new_state = 0
        else:
            if pinch_enter:
                new_state = -1
            elif d48 >= self.VOLUME_OPEN_D48:
                new_state = 1
            else:
                new_state = 0

        if new_state != state:
            self._volume_state = new_state
            if new_state == -1:
                self._volume_last_tick_time = clock
                self._log(clock, f"{kind}_down_hold", d48=round(d48, 3))
                return
            if new_state == 1:
                self._volume_last_tick_time = None   # 拉开后立即触发第一格
                self._log(clock, f"{kind}_up_hold", d48=round(d48, 3))
            else:
                self._volume_last_tick_time = None
                return
        if self._volume_state == 0:
            return

        if is_brightness:
            interval = max(0.03, float(self.BRIGHTNESS_TICK_INTERVAL))
        elif is_zoom:
            interval = max(0.03, float(self.ZOOM_TICK_INTERVAL))
        else:
            interval = max(0.03, float(self.VOLUME_TICK_INTERVAL))
        now = clock
        last = self._volume_last_tick_time
        if last is None:
            ticks = 1
            self._volume_last_tick_time = now
        else:
            elapsed = now - last
            if elapsed < interval:
                return
            ticks = max(1, min(2, int(elapsed / interval)))
            self._volume_last_tick_time = last + ticks * interval
            if now - self._volume_last_tick_time > interval:
                # 暂停/卡顿后只补当前格，不在恢复瞬间连续爆发
                self._volume_last_tick_time = now
        action_dir = -self._volume_state if self.VOLUME_INVERT else self._volume_state
        if is_brightness:
            key = "up" if action_dir > 0 else "down"
            self.backend.brightness(action_dir, ticks)
            self.brightness_counts[key] += ticks
            self.last_brightness_direction = key
            self.last_brightness_time = now
            self._toast(f"亮度 {'+' if action_dir > 0 else '-'}",
                        AMBER if action_dir > 0 else ORANGE, now)
            self._log(now, f"{kind}_{key}", ticks=ticks, d48=round(d48, 3))
        elif is_zoom:
            key = "in" if action_dir > 0 else "out"
            self.backend.zoom(action_dir, ticks)
            self.zoom_counts[key] += ticks
            self.last_zoom_direction = key
            self.last_zoom_time = now
            self._toast("放大" if action_dir > 0 else "缩小",
                        MINT if action_dir > 0 else ORANGE, now)
            self._log(now, f"zoom_{key}", ticks=ticks, d48=round(d48, 3))
        else:
            key = "up" if action_dir > 0 else "down"
            self.backend.volume(action_dir, ticks)
            self.volume_counts[key] += ticks
            self.last_volume_direction = key
            self.last_volume_time = now
            self._toast(f"音量 {'+' if action_dir > 0 else '-'}", MINT if action_dir > 0 else ORANGE, now)
            self._log(now, f"{kind}_{key}", ticks=ticks, d48=round(d48, 3))

    def _update_pinch_move(self, lms):
        fx = (lms[4][0] + lms[8][0]) / 2.0
        fy = (lms[4][1] + lms[8][1]) / 2.0
        self.pinch_anchor = (fx, fy)
        self._follow_pointer(fx, fy, "_pinch")

    # ---- 手抖抑制参数映射（控制面板「手抖抑制」0~1）----
    # 阻尼只作用在“手停/慢动”时的抖动上：静止截止频率随强度下降（1.0 时 1.2Hz，几乎不动），
    # 手一动速度项 beta*|v| 立刻把截止频率抬上去（0.05 归一化/帧·30fps≈1.5/s → +60Hz），不拖影。
    JITTER_MIN_CUTOFF_LOW = 1.2    # 强度 1.0 时的静止截止频率(Hz)
    JITTER_MIN_CUTOFF_HIGH = 5.0   # 强度 →0+ 时的静止截止频率(Hz)
    JITTER_BETA = 40.0             # 速度自适应系数（归一化坐标 1/s）
    JITTER_SPIKE = 0.005           # 中值去尖刺阈值（归一化坐标，≈画面宽度 0.5%，约 6px@1280）

    def _jitter_params(self, j: float):
        j = max(0.0, min(1.0, float(j)))
        min_cutoff = self.JITTER_MIN_CUTOFF_HIGH * (
            (self.JITTER_MIN_CUTOFF_LOW / self.JITTER_MIN_CUTOFF_HIGH) ** j)
        return min_cutoff, self.JITTER_BETA

    # ---- 速度自适应增益（控制面板「指针加速」0~1）----
    # 思路参考 Gesture-Controlled-Virtual-Mouse 的 Controller.get_position：手慢时降低增益便于精确定位，
    # 手快时放大增益快速跨屏（它按单帧屏幕像素分段：<5px 不动、5~30px 线性升到 2.1×、>30px 固定 2.1×）。
    # 这里换算成「屏幕宽度/秒」的手速（单帧指针像素位移 / 屏幕宽 / 帧间隔 dt），与分辨率、帧率无关：
    #   1080p@30fps 下 5px/帧 ≈ 0.08 屏宽/秒，30px/帧 ≈ 0.47 屏宽/秒，正好对上参考项目的 5px / 30px 分段点。
    # 慢速端 → low_k，快速端 → fast_k，中间 smoothstep 平滑过渡，避免速度在阈值附近抖动时增益跳变。
    # 强度 a=0 时直接返回 1.0（与旧行为逐位一致）。
    ACCEL_V_LO = 0.08        # 慢速端阈值（屏宽/秒）：30fps 1080p 横向约 5px/帧
    ACCEL_V_HI = 0.50        # 快速端阈值（屏宽/秒）：30fps 1080p 横向约 30px/帧
    ACCEL_SLOW_DROP = 0.65   # 强度 1.0 时慢速增益 1 - 0.65 = 0.35×
    ACCEL_FAST_BOOST = 1.10  # 强度 1.0 时快速增益 1 + 1.10 = 2.10×
    ACCEL_DT_DEFAULT = 1.0 / 30.0
    ACCEL_DT_MAX = 0.15      # 掉帧/切后台后不放大速度

    def _accel_factor(self, dx: float, dy: float, prefix: str) -> float:
        """按当前指针位移（归一化画面坐标）算速度自适应增益倍数。"""
        a = float(getattr(self, "accel", 0.0))
        if a <= 1e-6:
            return 1.0
        a = max(0.0, min(1.0, a))
        now = float(getattr(self, "clock", 0.0))
        last = self._accel_t.get(prefix)
        self._accel_t[prefix] = now
        dt = self.ACCEL_DT_DEFAULT if last is None else (now - last)
        if dt <= 1e-4:
            dt = self.ACCEL_DT_DEFAULT
        dt = min(dt, self.ACCEL_DT_MAX)
        v = math.hypot(dx * self.screen_w, dy * self.screen_h) / max(1.0, float(self.screen_w)) / dt
        t = (v - self.ACCEL_V_LO) / (self.ACCEL_V_HI - self.ACCEL_V_LO)
        t = 0.0 if t <= 0.0 else (1.0 if t >= 1.0 else t)
        t = t * t * (3.0 - 2.0 * t)   # smoothstep
        slow_k = 1.0 - self.ACCEL_SLOW_DROP * a
        fast_k = 1.0 + self.ACCEL_FAST_BOOST * a
        return slow_k + (fast_k - slow_k) * t

    def _follow_pointer(self, fx, fy, prefix: str):
        """指针跟随 (fx, fy)（归一化画面坐标）：相对位移 * 增益，带平滑与死区。

        捏合移动（prefix="_pinch"）与五指捏合拖动（prefix="_drag"）共用同一套手感参数。
        首次调用只建立锚点不移动，避免进入/切换手势时指针跳一下。
        「手抖抑制」>0 时，原始指尖坐标先过中值去尖刺 + One Euro 自适应低通（PointerDenoiser）再进平滑链；
        =0 时完全绕过（与旧行为逐位一致）。滤镜状态挂在各 prefix 上，平滑锚点被清空时一并重置。
        「指针加速」>0 时按手速再乘一个自适应系数（慢 = 精调、快 = 加速），见 _accel_factor()；=0 时与旧行为逐位一致。
        """
        smooth = getattr(self, prefix + "_smooth")
        if smooth is None:
            setattr(self, prefix + "_smooth", (fx, fy))
            setattr(self, prefix + "_applied", (fx, fy))
            self._jitter_filters[prefix] = None
            if prefix in self._accel_t:
                self._accel_t[prefix] = None
            return
        jit = float(getattr(self, "jitter", 0.0))
        if jit > 1e-6:
            denoiser = self._jitter_filters.get(prefix)
            if denoiser is None:
                denoiser = PointerDenoiser()
                self._jitter_filters[prefix] = denoiser
            mc, beta = self._jitter_params(jit)
            fx, fy = denoiser.update(fx, fy, float(getattr(self, "clock", 0.0)), mc, beta,
                                     spike=self.JITTER_SPIKE)
        else:
            self._jitter_filters[prefix] = None
        px, py = smooth
        a = self.smooth
        sx = px + a * (fx - px)
        sy = py + a * (fy - py)
        setattr(self, prefix + "_smooth", (sx, sy))
        ax, ay = getattr(self, prefix + "_applied")
        dx, dy = sx - ax, sy - ay
        if abs(dx) < self.deadzone:
            dx = 0.0
        if abs(dy) < self.deadzone:
            dy = 0.0
        if dx == 0.0 and dy == 0.0:
            return
        setattr(self, prefix + "_applied", (ax + dx, ay + dy))
        k = self._accel_factor(dx, dy, prefix)
        nx = self.x + dx * self.screen_w * self.gain * k
        ny = self.y + dy * self.screen_h * self.gain * k
        nx = max(0.0, min(float(self.screen_w - 1), nx))
        ny = max(0.0, min(float(self.screen_h - 1), ny))
        # self.x/y 保留浮点位置（sub-pixel 累积），避免低速移动时每帧 round 丢掉零头 → 走几帧跳一下
        self.x, self.y = nx, ny
        ix, iy = int(round(nx)), int(round(ny))
        if ix != self.backend.x or iy != self.backend.y:
            self.backend.move(ix, iy)

    def _fire_swipe(self, direction, clock):
        self.backend.scroll(direction, self.swipe_steps)
        self.swipe_counts[direction] += 1
        self.last_swipe_direction = direction
        self.last_swipe_time = clock
        self._toast(SWIPE_LABELS[direction], SWIPE_COLORS[direction], clock)
        self._log(clock, "swipe_" + direction, steps=self.swipe_steps,
                  x=int(round(self.x)), y=int(round(self.y)))

    def _reset_swipe_state(self, clear_origin: bool = True):
        if clear_origin:
            self._swipe_origin = None
        self._swipe_direction = None
        self._swipe_last_fire = -99.0
        self._swipe_peak_x = None
        self._swipe_peak_y = None
        self._swipe_paused = False
        self._swipe_still_since = None
        self._swipe_still_anchor = None
        self.swipe_path.clear()
        self.swipe_pos = None

    def _stop_swipe_at(self, ux, uy):
        """回到中心：停止当前方向，并把中心重置到当前手的位置（下一次手势无陈旧原点）。"""
        self._swipe_direction = None
        self._swipe_last_fire = -99.0
        self._swipe_peak_x = None
        self._swipe_peak_y = None
        self._swipe_paused = False
        self._swipe_origin = (ux, uy)
        self._swipe_still_since = None
        self._swipe_still_anchor = (ux, uy)

    def _update_swipe(self, lms, clock):
        """双指方向保持：
        - 从起始中心向某方向偏移超过阈值后锁定方向并连续滚动；
        - 上下锁定后只由纵向位移决定：横向漂移不切左右，回到中心行停止；
        - 左右保持时横向移动只更新最远点，纵向从最远点上抬/下压超过阈值才被上下接管；
        - 沿当前方向回拉超过阈值时先暂停滚动，避免“手往回收、仍朝原方向滚”；
        - 回到中心清除方向并把中心重置到当前位置；静止未触发时中心自动跟随，避免原点陈旧。
        """
        fx = (lms[8][0] + lms[12][0]) / 2.0
        fy = (lms[8][1] + lms[12][1]) / 2.0
        ux, uy = fx * self.aspect, fy
        self.swipe_pos = (ux, uy)
        self.swipe_path.append((ux, uy))
        if self._swipe_origin is None:
            self._swipe_origin = (ux, uy)
            self._swipe_direction = None
            self._swipe_peak_x = self._swipe_peak_y = None
            self._swipe_paused = False
            self._swipe_still_since = None
            self._swipe_still_anchor = (ux, uy)
            return
        ox, oy = self._swipe_origin
        dx, dy = ux - ox, uy - oy
        adx, ady = abs(dx), abs(dy)
        active = self._swipe_direction

        # ---- 上下保持：只看纵向，横向只做锁定不切左右 ----
        if active in ("up", "down"):
            release_v = self.swipe_min_dist * self.SWIPE_RELEASE_RATIO
            if ady < release_v:
                self._stop_swipe_at(ux, uy)
                return
            if active == "up":
                if self._swipe_peak_y is None or uy < self._swipe_peak_y:
                    self._swipe_peak_x, self._swipe_peak_y = ux, uy
            else:
                if self._swipe_peak_y is None or uy > self._swipe_peak_y:
                    self._swipe_peak_x, self._swipe_peak_y = ux, uy
            # 越过中心线到另一侧足够远：直接换向（不受横向漂移影响）
            flipped = (dy >= self.swipe_min_dist) if active == "up" else (dy <= -self.swipe_min_dist)
            if flipped:
                active = "down" if active == "up" else "up"
                self._swipe_direction = active
                self._swipe_last_fire = -99.0
                self._swipe_peak_x, self._swipe_peak_y = ux, uy
                self._swipe_paused = False
            else:
                peak_y = self._swipe_peak_y if self._swipe_peak_y is not None else uy
                retrace = (uy - peak_y) if active == "up" else (peak_y - uy)
                if self._swipe_paused:
                    if retrace <= self.SWIPE_RESUME_RETRACE:
                        self._swipe_paused = False
                elif retrace >= self.SWIPE_PAUSE_RETRACE:
                    self._swipe_paused = True
                if self._swipe_paused:
                    return
            if clock - self._swipe_last_fire >= self.swipe_repeat_s:
                self._fire_swipe(active, clock)
                self._swipe_last_fire = clock
            return

        # ---- 左右保持：横向用最远点判断回拉/反向，纵向从最远点上抬/下压可切上下 ----
        if active in ("left", "right"):
            release_h = self.swipe_min_dist_h * self.SWIPE_RELEASE_H_RATIO
            if adx < release_h:
                self._stop_swipe_at(ux, uy)
                return
            if active == "left":
                if self._swipe_peak_x is None or ux < self._swipe_peak_x:
                    self._swipe_peak_x, self._swipe_peak_y = ux, uy
            else:
                if self._swipe_peak_x is None or ux > self._swipe_peak_x:
                    self._swipe_peak_x, self._swipe_peak_y = ux, uy
            px = self._swipe_peak_x if self._swipe_peak_x is not None else ux
            py = self._swipe_peak_y if self._swipe_peak_y is not None else uy
            local_dx, local_dy = ux - px, uy - py
            # 从水平保持位置明显上抬/下压：上下优先接管（横向漂移不参与）
            if (abs(local_dy) >= self.swipe_min_dist
                    and abs(local_dy) >= self.SWIPE_DOMINANCE_V * abs(local_dx)):
                active = "down" if local_dy > 0 else "up"
                self._swipe_direction = active
                self._swipe_last_fire = clock
                self._swipe_peak_x, self._swipe_peak_y = ux, uy
                self._swipe_paused = False
                self._fire_swipe(active, clock)
                return
            # 水平反向：回拉超过阈值且手已经越过中心线到另一侧
            if active == "left":
                retrace = ux - px
                crossed = dx > self.SWIPE_CROSS_MARGIN
            else:
                retrace = px - ux
                crossed = dx < -self.SWIPE_CROSS_MARGIN
            if crossed and retrace >= self.SWIPE_SWITCH_DIST_H:
                active = "right" if active == "left" else "left"
                self._swipe_direction = active
                self._swipe_last_fire = clock
                self._swipe_peak_x, self._swipe_peak_y = ux, uy
                self._swipe_paused = False
                self._fire_swipe(active, clock)
                return
            if self._swipe_paused:
                if retrace <= self.SWIPE_RESUME_RETRACE:
                    self._swipe_paused = False
            elif retrace >= self.SWIPE_PAUSE_RETRACE:
                self._swipe_paused = True
            if self._swipe_paused:
                return
            if clock - self._swipe_last_fire >= self.swipe_repeat_s:
                self._fire_swipe(active, clock)
                self._swipe_last_fire = clock
            return

        # ---- 未锁定方向：从起始中心判断方向 ----
        vertical = ady >= self.swipe_min_dist and ady >= self.SWIPE_DOMINANCE_V * adx
        horizontal = adx >= self.swipe_min_dist_h and adx >= self.SWIPE_DOMINANCE_H * ady
        direction = None
        if vertical:
            direction = "up" if dy < 0 else "down"
        elif horizontal:
            direction = "right" if dx > 0 else "left"

        if direction is None:
            # 手在原地停稳片刻就把中心移到当前位置（处理握姿调整/边缘够不到阈值）
            if (self._swipe_still_anchor is None
                    or abs(ux - self._swipe_still_anchor[0]) + abs(uy - self._swipe_still_anchor[1])
                    > self.SWIPE_IDLE_EPS):
                self._swipe_still_anchor = (ux, uy)
                self._swipe_still_since = clock
            elif (self._swipe_still_since is not None
                  and clock - self._swipe_still_since >= self.SWIPE_IDLE_RECENTER_S):
                self._swipe_origin = (ux, uy)
                self._swipe_still_anchor = (ux, uy)
                self._swipe_still_since = clock
            return

        # 首次进入某方向：立即触发一次
        self._swipe_direction = direction
        self._swipe_last_fire = clock
        self._swipe_peak_x, self._swipe_peak_y = ux, uy
        self._swipe_paused = False
        self._fire_swipe(direction, clock)

    def base_victory_thresholds(self) -> dict:
        """默认 Victory 几何阈值（也作为个人化自适应边界/回退基准）。"""
        return {
            "r8_min": float(self.VICTORY_R8_MIN),
            "r12_min": float(self.VICTORY_R12_MIN),
            "ring_max": float(self.VICTORY_RING_MAX),
            "d48_min": float(self.VICTORY_D48_MIN),
            "sep_min": float(self.VICTORY_SEP_MIN),
            "ratio_min": float(self.VICTORY_RATIO_MIN),
            "ratio_max": float(self.VICTORY_RATIO_MAX),
        }

    def set_victory_thresholds(self, thresholds: dict | None = None):
        """应用个人化阈值；传 None/空 时恢复默认阈值。"""
        out = self.base_victory_thresholds()
        if thresholds:
            for k in out:
                if k in thresholds:
                    try:
                        out[k] = float(thresholds[k])
                    except (TypeError, ValueError):
                        pass
        self.victory_thresholds = out

    def _victory_geometry(self, metrics) -> bool:
        """剪刀手（Victory）关键点几何校验：食指+中指伸直并张开，无名指/小指蜷起，拇指不贴食指。

        指标均以掌长归一化（见 detect_pose 的 metrics）：
          r8/r12   食指/中指伸出长度（伸直 ≥1.4，蜷起/捏合 ≤1.0）
          ring_ratio = min(r16, r20) / r12   无名指/小指蜷起 ≤0.55（张开手掌 ≈0.7~1.0）
          d48      拇指尖-食指尖距离，排除捏合/五指捏合（≥0.60）
          sep_ratio 食指尖-中指尖间距 / 食指根-中指根间距，两指张开 ≥1.40（双指并拢 ≈0.7）
        实机 44 分钟日志（40369 帧）：Victory 标签帧 734/773 通过，其余静态手势标签 6909 帧仅 12 帧通过；
        标签 None 但通过者 2017 帧（多为在做 V、分类器没给 Victory 的帧）。
        阈值默认取类常量；启用个人化自适应后由 victory_thresholds 覆盖。
        """
        if not metrics:
            return False
        thr = self.victory_thresholds
        r8 = float(metrics.get("r8", 0.0))
        r12 = float(metrics.get("r12", 0.0))
        if r8 < thr["r8_min"] or r12 < thr["r12_min"]:
            return False
        if float(metrics.get("ring_ratio", 9.0)) > thr["ring_max"]:
            return False
        if float(metrics.get("d48", 0.0)) < thr["d48_min"]:
            return False
        if float(metrics.get("sep_ratio", 0.0)) < thr["sep_min"]:
            return False
        ratio = r8 / max(r12, 1e-6)
        return thr["ratio_min"] <= ratio <= thr["ratio_max"]

    def _middle_up_geometry(self, lms, metrics, allowed: bool = True) -> bool:
        """竖起中指 Middle_Up 关键点几何判定（内置分类没有该标签，自研）。

        要求：动态手势空闲（allowed=True，排除捏合移动时中指也常伸直造成的误判）；
        中指伸直朝上（r12 大，且中指尖 y 明显高于中指根 MCP9，排除横向中指）；
        食指/无名指/小指蜷起（r8/r16/r20 的最大值小）；拇指不做限制。
        进入/保持用两组阈值滞回，避免边缘抖动；结果写入 _middle_up_active。
        """
        ok = False
        if (allowed and self.MIDDLE_UP_GATE_ENABLED and lms is not None
                and len(lms) >= 21 and metrics):
            palm = max(float(metrics.get("palm", 0.0)), 1e-6)
            r12 = float(metrics.get("r12", 0.0))
            fold_max = max(float(metrics.get("r8", 0.0)),
                           float(metrics.get("r16", 0.0)),
                           float(metrics.get("r20", 0.0)))
            up_dy = (float(lms[9][1]) - float(lms[12][1])) / palm
            if self._middle_up_active:
                ok = (r12 >= self.MIDDLE_UP_R12_KEEP
                      and fold_max <= self.MIDDLE_UP_FOLD_MAX_KEEP
                      and up_dy >= self.MIDDLE_UP_DY_MIN * 0.6)
            else:
                ok = (r12 >= self.MIDDLE_UP_R12_ON
                      and fold_max <= self.MIDDLE_UP_FOLD_MAX_ON
                      and up_dy >= self.MIDDLE_UP_DY_MIN)
        self._middle_up_active = bool(ok)
        return bool(ok)

    def _six_up_geometry(self, lms, metrics, allowed: bool = True) -> bool:
        """六手势 Six_Up 关键点几何判定（内置分类没有该标签，自研）。

        要求：动态手势空闲（allowed=True）；拇指伸直（r4 大）+ 小指伸直（r20 大）+
        食指/中指/无名指蜷起（max(r8,r12,r16) 小）+ 拇指与食指分开（d48 大，排除捏合/OK）。
        不用朝向限制：手心/手背、横向/竖向的“六”都按相对长度判定；进入/保持两组阈值滞回。
        结果写入 _six_up_active。
        """
        ok = False
        if (allowed and self.SIX_UP_GATE_ENABLED and lms is not None
                and len(lms) >= 21 and metrics):
            r4 = float(metrics.get("r4", 0.0))
            r20 = float(metrics.get("r20", 0.0))
            d48 = float(metrics.get("d48", 0.0))
            fold_max = max(float(metrics.get("r8", 0.0)),
                           float(metrics.get("r12", 0.0)),
                           float(metrics.get("r16", 0.0)))
            if self._six_up_active:
                ok = (r20 >= self.SIX_UP_R20_KEEP
                      and r4 >= self.SIX_UP_R4_KEEP
                      and fold_max <= self.SIX_UP_FOLD_MAX_KEEP
                      and d48 >= self.SIX_UP_D48_KEEP
                      and r20 >= fold_max * 1.02)
            else:
                ok = (r20 >= self.SIX_UP_R20_ON
                      and r4 >= self.SIX_UP_R4_ON
                      and fold_max <= self.SIX_UP_FOLD_MAX_ON
                      and d48 >= self.SIX_UP_D48_ON
                      and r20 >= fold_max * 1.10)
        self._six_up_active = bool(ok)
        return bool(ok)

    def _four_fingers_geometry(self, lms, metrics) -> bool:
        """四指伸直 + 大拇指贴合掌心的几何判定（自研，用于触发 Win+H 语音输入）。

        四指（食/中/无名/小指）都伸直，且拇指尖靠近中指根/掌心（thumb tuck）。
        进入/保持两组阈值滞回；同时用于 detect_pose 排除双指滚动误判（四指并拢时
        ring_ratio 也可能低于 0.95，不能只靠双指规则）。
        """
        if (not self.FOUR_FINGERS_GATE_ENABLED or not lms or len(lms) < 21
                or not metrics):
            self._four_fingers_active = False
            return False
        palm = max(float(metrics.get("palm", _dist2(lms[0], lms[9]))), 1e-6)
        r8 = float(metrics.get("r8", _dist2(lms[0], lms[8]) / palm))
        r12 = float(metrics.get("r12", _dist2(lms[0], lms[12]) / palm))
        r16 = float(metrics.get("r16", _dist2(lms[0], lms[16]) / palm))
        r20 = float(metrics.get("r20", _dist2(lms[0], lms[20]) / palm))
        cx = sum(float(lms[k][0]) for k in (0, 5, 9, 13, 17)) / 5.0
        cy = sum(float(lms[k][1]) for k in (0, 5, 9, 13, 17)) / 5.0
        tmid = _dist2(lms[4], lms[9]) / palm
        tcen = _dist2(lms[4], (cx, cy)) / palm
        if self._four_fingers_active:
            ok = (r8 >= self.FOUR_FINGERS_R8_KEEP
                  and r12 >= self.FOUR_FINGERS_R12_KEEP
                  and r16 >= self.FOUR_FINGERS_R16_KEEP
                  and r20 >= self.FOUR_FINGERS_R20_KEEP
                  and tmid <= self.FOUR_FINGERS_THUMB_MID_KEEP
                  and tcen <= self.FOUR_FINGERS_THUMB_CENTER_KEEP)
        else:
            ok = (r8 >= self.FOUR_FINGERS_R8_ON
                  and r12 >= self.FOUR_FINGERS_R12_ON
                  and r16 >= self.FOUR_FINGERS_R16_ON
                  and r20 >= self.FOUR_FINGERS_R20_ON
                  and tmid <= self.FOUR_FINGERS_THUMB_MID_ON
                  and tcen <= self.FOUR_FINGERS_THUMB_CENTER_ON)
        self._four_fingers_active = bool(ok)
        return bool(ok)

    def _thumb_fist_shape(self, lms, metrics):
        """点赞 Thumb_Up / 倒赞 Thumb_Down 共用的手型形状校验，返回拇指竖直方向 t_dy。

        拇指伸直、其余四指蜷起、拇指尖与食指尖分开；方向仅由 t_dy 正负区分：
        朝上 <= -THUMB_UP_DIR_MIN，朝下 >= +THUMB_DOWN_DIR_MIN。失败返回 None。
        全部用相对距离与图像竖直方向判断，不依赖手心/手背朝向和内置分类标签。
        """
        if not lms or len(lms) < 21 or not metrics:
            return None
        palm = max(float(metrics.get("palm", _dist2(lms[0], lms[9]))), 1e-6)
        r4 = _dist2(lms[0], lms[4]) / palm
        f4max = max(_dist2(lms[0], lms[k]) / palm for k in (8, 12, 16, 20))
        d48 = float(metrics.get("d48", _dist2(lms[4], lms[8]) / palm))
        t_len = max(_dist2(lms[0], lms[4]), 1e-6)
        t_dy = (float(lms[4][1]) - float(lms[0][1])) / t_len
        if r4 < self.THUMB_UP_R4_MIN or f4max > self.THUMB_UP_F4_MAX:
            return None
        if f4max > r4 * self.THUMB_UP_F4_RATIO_MAX:
            return None
        if d48 < self.THUMB_UP_D48_MIN or d48 < r4 * self.THUMB_UP_D48_RATIO_MIN:
            return None
        return t_dy

    def _thumb_up_geometry(self, lms, metrics, gesture: str = "Thumb_Up") -> bool:
        """点赞 Thumb_Up 几何校验：形状同 _thumb_fist_shape 且拇指朝上。"""
        if not self.THUMB_UP_GATE_ENABLED:
            return False
        t_dy = self._thumb_fist_shape(lms, metrics)
        return t_dy is not None and t_dy <= -self.THUMB_UP_DIR_MIN

    def _thumb_down_geometry(self, lms, metrics, gesture: str = "Thumb_Down") -> bool:
        """倒赞 Thumb_Down 几何校验：形状同 _thumb_fist_shape 且拇指朝下（音量模式开关）。"""
        if not self.THUMB_DOWN_GATE_ENABLED:
            return False
        t_dy = self._thumb_fist_shape(lms, metrics)
        return t_dy is not None and t_dy >= self.THUMB_DOWN_DIR_MIN

    def _pointing_direction(self, lms, metrics):
        """食指指向方向：MCP5 → 指尖8 的各向同性向量，返回 up/down/left/right 或 None。"""
        if not lms or len(lms) < 21:
            return None
        palm = max(float((metrics or {}).get("palm", _dist2(lms[0], lms[9]))), 1e-6)
        asp = self.aspect if self.aspect > 1e-3 else 16.0 / 9.0
        dx = (float(lms[8][0]) - float(lms[5][0])) * asp
        dy = float(lms[8][1]) - float(lms[5][1])
        if math.hypot(dx, dy) < self.POINT_DIR_MIN * palm:
            return None
        if abs(dx) >= abs(dy):
            return "right" if dx > 0 else "left"
        return "down" if dy > 0 else "up"

    def _pointing_geometry(self, lms, metrics, allowed: bool = True) -> bool:
        """食指指向手型几何：食指伸直、其余三指蜷起、与拇指分开；不限制方向。

        内置分类只覆盖朝上的 Pointing_Up，左右/朝下用同一套关键点几何识别；
        进入/保持两组阈值滞回，结果写入 _pointing_active。
        """
        ok = False
        if (allowed and self.POINT_GATE_ENABLED and lms is not None
                and len(lms) >= 21 and metrics):
            r8 = float(metrics.get("r8", 0.0))
            fold_max = max(float(metrics.get("r12", 0.0)),
                           float(metrics.get("r16", 0.0)),
                           float(metrics.get("r20", 0.0)))
            d48 = float(metrics.get("d48", 0.0))
            if self._pointing_active:
                ok = (r8 >= self.POINT_R8_KEEP
                      and fold_max <= self.POINT_FOLD_MAX_KEEP
                      and d48 >= self.POINT_D48_MIN)
            else:
                ok = (r8 >= self.POINT_R8_ON
                      and fold_max <= self.POINT_FOLD_MAX_ON
                      and d48 >= self.POINT_D48_MIN)
            if ok:
                ok = self._pointing_direction(lms, metrics) is not None
        self._pointing_active = bool(ok)
        return bool(ok)

    def _horns_vals(self, lms, metrics):
        """摇滚 Rock / 我爱你 ILoveYou 共用手型指标：食指+小指伸直、中指+无名指蜷起。

        返回 (r8, r20, fold_max, r4, tmid, tcen)，不满足基本形状返回 None；
        r8/r20/r4 为腕到指尖/掌长，fold_max=max(r12,r16)，tmid=拇指尖到中指根/掌长，
        tcen=拇指尖到掌心（腕+四个指根质心）/掌长，用于判断拇指是否明显外伸。
        """
        if not lms or len(lms) < 21 or not metrics:
            return None
        palm = max(float(metrics.get("palm", _dist2(lms[0], lms[9]))), 1e-6)
        r8 = float(metrics.get("r8", _dist2(lms[0], lms[8]) / palm))
        r20 = float(metrics.get("r20", _dist2(lms[0], lms[20]) / palm))
        r12 = float(metrics.get("r12", _dist2(lms[0], lms[12]) / palm))
        r16 = float(metrics.get("r16", _dist2(lms[0], lms[16]) / palm))
        r4 = _dist2(lms[0], lms[4]) / palm
        pts = (0, 5, 9, 13, 17)
        cx = sum(float(lms[k][0]) for k in pts) / float(len(pts))
        cy = sum(float(lms[k][1]) for k in pts) / float(len(pts))
        tmid = _dist2(lms[4], lms[9]) / palm
        tcen = _dist2(lms[4], (cx, cy)) / palm
        return r8, r20, max(r12, r16), r4, tmid, tcen

    def _horns_gestures(self, lms, metrics):
        """判定 Rock（食指+小指竖起、拇指收拢→Enter）与 ILoveYou（拇指外伸→右键）。

        两者共用食指/小指伸直 + 中指/无名指蜷起的手型；仅靠拇指是否明显外伸区分：
        拇指外伸 = ILoveYou，拇指收拢 = Rock。返回 (rock_ok, iloveyou_ok)，互斥。
        进入/保持用两组阈值滞回，结果写入 _rock_active / _iloveyou_active。
        """
        vals = self._horns_vals(lms, metrics)
        rock_ok = False
        il_ok = False
        if vals:
            r8, r20, fold_max, r4, tmid, tcen = vals
            if self._iloveyou_active:
                il_shape = (r8 >= self.ILOVEYOU_R8_KEEP
                            and r20 >= self.ILOVEYOU_R20_KEEP
                            and fold_max <= self.ILOVEYOU_FOLD_MAX_KEEP)
                il_thumb = (r4 >= self.ILOVEYOU_R4_MIN_KEEP
                            and (tmid >= self.ILOVEYOU_THUMB_TMID_KEEP
                                 or tcen >= self.ILOVEYOU_THUMB_TCEN_KEEP))
            else:
                il_shape = (r8 >= self.ILOVEYOU_R8_ON
                            and r20 >= self.ILOVEYOU_R20_ON
                            and fold_max <= self.ILOVEYOU_FOLD_MAX_ON)
                il_thumb = (r4 >= self.ILOVEYOU_R4_MIN_ON
                            and (tmid >= self.ILOVEYOU_THUMB_TMID_ON
                                 or tcen >= self.ILOVEYOU_THUMB_TCEN_ON))
            if self.ILOVEYOU_GATE_ENABLED:
                il_ok = bool(il_shape and il_thumb)
            if self.ROCK_GATE_ENABLED:
                if self._rock_active:
                    rock_shape = (r8 >= self.ROCK_R8_KEEP
                                  and r20 >= self.ROCK_R20_KEEP
                                  and fold_max <= self.ROCK_FOLD_MAX_KEEP)
                else:
                    rock_shape = (r8 >= self.ROCK_R8_ON
                                  and r20 >= self.ROCK_R20_ON
                                  and fold_max <= self.ROCK_FOLD_MAX_ON)
                # 拇指收拢（不满足外伸）：与 ILoveYou 严格互斥
                rock_ok = bool(rock_shape and not il_thumb)
            if il_ok:
                rock_ok = False
        self._iloveyou_active = bool(il_ok)
        self._rock_active = bool(rock_ok)
        return bool(rock_ok), bool(il_ok)

    def _update_pointing_arrows(self, lms, metrics, clock, active: bool):
        """食指保持指向 → 按指尖方向连续发送 ↑/↓/←/→；离开指向手势/切换模式立即停止。"""
        if not active:
            self._reset_pointing_arrows()
            return
        d = self._pointing_direction(lms, metrics)
        if d is None:
            self._reset_pointing_arrows()
            return
        if d == self._point_dir_cand:
            self._point_dir_count += 1
        else:
            self._point_dir_cand = d
            self._point_dir_count = 1
        if self._point_dir_count < self.POINT_DIR_STABLE_FRAMES:
            return
        if self.arrow_direction != d:
            self.arrow_direction = d
            self._point_arrow_last_fire = -99.0
            self._toast(f"方向键 {SWIPE_ARROWS.get(d, '')} · 食指指向", CYAN, clock)
            self._log(clock, "pointing_direction", direction=d)
        if (clock - self._point_arrow_last_fire) >= self.POINT_ARROW_REPEAT_S:
            self._point_arrow_last_fire = clock
            self.last_arrow_direction = d
            self.last_arrow_time = clock
            self.arrow_counts[d] += 1
            sender = getattr(self.backend, "arrow_key", None)
            if callable(sender):
                sender(d)
            self._log(clock, "arrow_key", direction=d,
                      x=int(round(self.x)), y=int(round(self.y)))

    def _fire_static_click(self, click_btn: str, gesture: str, clock):
        """单次手势动作：按当前映射（self.STATIC_CLICK）触发 左键单击 / 右键单击 / 左键双击 / Enter 回车。"""
        if click_btn == "right":
            self.backend.right_click()
            self.click_counts["right"] += 1
            log_action, color = "right_click", ROSE
        elif click_btn == "double":
            self.backend.double_click()
            self.click_counts["double"] += 1
            log_action, color = "double_click", MINT
        elif click_btn == "enter":
            self.backend.enter_key()
            self.click_counts["enter"] += 1
            log_action, color = "enter_key", ORANGE
        else:
            self.backend.left_click()
            self.click_counts["left"] += 1
            log_action, color = "left_click", VIOLET
        self.last_click_time = clock
        self.last_clicked_gesture = gesture
        # 中文原文给 _toast 翻译：手势名 · 动作名（例如「点赞 · 左键双击」「剪刀手 · 右键单击」）
        self._toast(f"{gesture_label(gesture)} · {action_label(click_btn)}", color, clock)
        self._log(clock, log_action, gesture=gesture,
                  x=int(round(self.x)), y=int(round(self.y)))

    def _start_voice_input(self, clock):
        """四指手势保持达到时长：发送一次 Win+H 打开 Windows 语音输入。"""
        if self.voice_input_active:
            return
        self.backend.win_h()
        self.voice_input_active = True
        self._voice_hold_since = None
        self._voice_absent_since = None
        self.voice_input_counts["start"] += 1
        self._toast("语音输入 · 开始（Win+H）", SKY, clock)
        self._log(clock, "voice_input_start", hotkey="Win+H")
        if getattr(self.backend, "debug", False):
            print("VOICEDBG start hotkey=Win+H", flush=True)

    def _stop_voice_input(self, clock, reason: str = "released"):
        """结束四指语音输入：再发一次 Win+H 关闭语音输入。"""
        if not self.voice_input_active:
            return
        self.backend.win_h()
        self.voice_input_active = False
        self._voice_hold_since = None
        self._voice_absent_since = None
        self.voice_input_counts["stop"] += 1
        self._toast("语音输入 · 已停止", GRAY, clock)
        self._log(clock, "voice_input_stop", reason=reason, hotkey="Win+H")
        if getattr(self.backend, "debug", False):
            print(f"VOICEDBG stop reason={reason} hotkey=Win+H", flush=True)

    def _stop_zoom(self, clock, reason: str):
        if self._zoom_active is not None:
            self._log(clock, "zoom_end", direction=self.last_zoom_direction, reason=reason)
        self._zoom_active = None
        self._zoom_cand = None
        self._zoom_cand_count = 0
        self._zoom_miss = 0

    def _update_drag_move(self, lms):
        """五指捏合拖动中：光标跟随五指尖质心（与捏合移动同一套平滑/增益/死区）。"""
        if not lms or len(lms) < 21:
            return
        fx = (lms[4][0] + lms[8][0] + lms[12][0] + lms[16][0] + lms[20][0]) / 5.0
        fy = (lms[4][1] + lms[8][1] + lms[12][1] + lms[16][1] + lms[20][1]) / 5.0
        self._follow_pointer(fx, fy, "_drag")

    def _start_drag(self, clock):
        """五指捏合稳定进入：左键按下，开始拖动选取（锚点在第一帧 _update_drag_move 里建立，不跳）。"""
        self._drag_smooth = None
        self._drag_applied = None
        self._drag_active = True
        self.backend.left_down()
        self.drag_counts["start"] += 1
        self.last_drag_time = clock
        self._toast("五指捏合 · 左键按下 · 移动拖动", VIOLET, clock)
        self._log(clock, "drag_start", x=int(round(self.x)), y=int(round(self.y)))
        self._log(clock, "five_pinch_start")

    def _stop_drag(self, clock, reason: str):
        """结束五指捏合拖动：抬起左键。reason: released（松开/换手势）/ grip_lost（握拳等）。"""
        if not self._drag_active:
            return
        self._drag_active = False
        self._drag_smooth = None
        self._drag_applied = None
        self.backend.left_up()
        self.drag_counts["end"] += 1
        self._log(clock, "drag_end", reason=reason,
                  x=int(round(self.x)), y=int(round(self.y)))
        self._toast("松开 · 结束拖动", GRAY, clock)

    def hold_duration_s(self, gesture=None) -> float:
        """指定长按动作的触发保持时间（秒）；未单独设置时回退到 STATIC_HOLD_S。"""
        g = gesture if gesture is not None else self._hold_gesture
        spec = self.STATIC_HOLD.get(g)
        attr = spec.get("hold_attr") if spec else None
        if attr:
            value = getattr(self, attr, None)
            if value is not None:
                return max(1e-6, float(value))
        return max(1e-6, float(self.STATIC_HOLD_S))

    def hold_progress(self) -> float:
        """当前静态长按计时进度 0..1（未在计时返回 0；按当前动作自己的保持时间计算）。"""
        if not self._hold_gesture:
            return 0.0
        duration = self.hold_duration_s(self._hold_gesture)
        return max(0.0, min(1.0, (self.clock - self._hold_start) / duration))

    def _update_static(self, info, clock, allowed: bool):
        """静态手势：标签 2 帧去抖（None 3 帧）；剪刀手左键单击，我爱你手势右键单击，摇滚 Rock 发送 Enter，点赞左键双击；
        张开手掌（Open_Palm）按住 OPEN_PALM_HOLD_S 秒 = Win+Tab 展示后台任务，握拳（Closed_Fist）按住 CLOSED_FIST_HOLD_S 秒 = Win+D 显示桌面；
        倒赞（Thumb_Down，自研几何）按住 VOLUME_MODE_HOLD_S 秒 = 开启/退出音量模式；
        食指指向（Pointing_Up，自研几何，不限方向）保持 → 按指向映射 ↑/↓/←/→ 方向键；
        竖起中指（Middle_Up，自研几何）按住 BRIGHTNESS_MODE_HOLD_S 秒 = 开启/退出亮度模式；
        六手势（Six_Up，自研几何：拇指+小指伸出）按住 ZOOM_MODE_HOLD_S 秒 = 开启/退出缩放模式；
        四指伸直+拇指贴掌（Four_Fingers，自研几何）按住 FOUR_FINGERS_HOLD_S 秒 = 开启 Windows 语音输入（Win+H），
        持续保持手势期间一直输入，松开后延迟 FOUR_FINGERS_RELEASE_S 停止。
        音量/亮度/缩放模式下只保留各自的开关手势长按退出；点击/其他长按/动态鼠标手势全部暂停。
        """
        g = (info.get("gesture", "None") if info else "None") or "None"
        lms = info.get("landmarks") if info else None
        self.static_score = float(info.get("score", 0.0)) if info else 0.0
        mode_active = self.volume_mode or self.brightness_mode or self.zoom_mode
        # 剪刀手几何校验：标签 None 时用 V 几何补位；内置标签 Victory 且 V 几何通过时可用于
        # 双指占位（allowed=False）下的点击豁免（见 VICTORY_TRUST_LABEL）。
        vic_geo = bool(self.VICTORY_GATE_ENABLED and self._victory_geometry(self.metrics))
        thumb_geo = bool(self._thumb_up_geometry(lms, self.metrics, g))
        thumb_down_geo = bool(self._thumb_down_geometry(lms, self.metrics, g))
        # 摇滚 Rock / 我爱你 ILoveYou：食指+小指竖起、中指+无名指蜷起；拇指收拢=Rock(Enter)，外伸=ILoveYou(右键)
        rock_geo, il_geo = self._horns_gestures(lms, self.metrics)
        # 食指指向：不限制方向（朝上/下/左/右都走同一套几何）；调节模式内不参与，避免抢占模式退出长按
        point_geo = bool((not mode_active) and self._pointing_geometry(lms, self.metrics, allowed=allowed))
        four_geo = bool(self._four_fingers_geometry(lms, self.metrics))
        # 竖中指/六手势几何（自研）：内置分类没有这两个标签，命中时直接覆盖 eff；
        # 两者与剪刀手互斥（剪刀手要求食指伸直，竖中指要求食指蜷起，六手势要求食指+中指+无名指蜷起）。
        middle_geo = bool(self._middle_up_geometry(lms, self.metrics, allowed=allowed))
        six_geo = bool(self._six_up_geometry(lms, self.metrics, allowed=allowed))
        if self.adaptive_tuner is not None and not self.volume_mode and not self.brightness_mode and not self.zoom_mode:
            try:
                changed = self.adaptive_tuner.observe_frame(
                    self.metrics, g, allowed=allowed, has_hand=bool(lms),
                    now=clock, confirmed=(g == "Victory" and vic_geo))
                if changed:
                    self.set_victory_thresholds(self.adaptive_tuner.controller_thresholds())
            except Exception:
                pass
        v_geo = bool(vic_geo and g == "None")
        # 点赞/倒赞/Pointing_Up/ILoveYou 标签必须通过各自几何校验才算有效（避免分类残留/手型过渡误触发）；
        # 手背朝镜头时内置标签可能漏成 None 或把 Rock 错判成 ILoveYou，只要几何明确就直接覆盖 eff。
        g_eff = "None" if (
            (g == "Thumb_Up" and self.THUMB_UP_GATE_ENABLED and not thumb_geo)
            or (g == "Thumb_Down" and self.THUMB_DOWN_GATE_ENABLED and not thumb_down_geo)
            or (g == "Pointing_Up" and self.POINT_GATE_ENABLED and not point_geo)
            or (g == "ILoveYou" and self.ILOVEYOU_GATE_ENABLED and not il_geo)
        ) else g
        eff = ("Four_Fingers" if (four_geo and not mode_active) else
               ("Six_Up" if six_geo else ("Middle_Up" if middle_geo else
                ("Victory" if v_geo else ("Thumb_Up" if thumb_geo else
                 ("Thumb_Down" if thumb_down_geo else
                  ("Pointing_Up" if point_geo else
                   ("Rock" if rock_geo else ("ILoveYou" if il_geo else g_eff)))))))))
        if eff == self._static_last_raw:
            self._static_raw_count += 1
        else:
            self._static_last_raw = eff
            self._static_raw_count = 1
        need = 3 if eff == "None" else 2
        if self._static_raw_count >= need and self.static_gesture != eff:
            self.static_gesture = eff

        # ---- 剪刀手左键 / 我爱你手势右键 / 点赞左键双击：点击“待发锁存” ----
        # 旧逻辑只在 static_gesture 跳变那一帧尝试点击：那一帧若动态手势占用（allowed=False，如
        # 双指宽限期 / raw=two_finger 的过渡帧）或冷却中，这次点击就被永久吞掉（实机日志 21/41 个
        # V 保持段因此没点）。现在条件不满足时先挂起，allowed 恢复且冷却结束立即点；
        # 一次按住只点一次，连续无手势证据 ≥ CLICK_REARM_S（松开/放下手）后才重新武装。
        click_btn = None if (self.volume_mode or self.brightness_mode or self.zoom_mode) else self.STATIC_CLICK.get(self.static_gesture)
        if click_btn:
            if self.static_gesture in ("Thumb_Up", "Rock", "ILoveYou"):
                # 点赞/摇滚/我爱你都按几何证据判定（手心/手背、内置标签误判/漏检都适用）
                has_ev = {"Thumb_Up": thumb_geo, "Rock": rock_geo, "ILoveYou": il_geo}[self.static_gesture]
            else:
                has_ev = (g == self.static_gesture) or (
                    self.static_gesture == "Victory" and v_geo)
            # 点赞/摇滚确认：必须动态层空闲（allowed）下连续保持 THUMB_UP_HOLD_S / ROCK_HOLD_S；
            # 双指/捏合松手瞬间的短暂误报不累计，避免误双击/误回车。
            thumb_ready = False
            if self.static_gesture == "Thumb_Up":
                if has_ev and allowed:
                    if self._thumb_up_since is None:
                        self._thumb_up_since = clock
                    thumb_ready = (clock - self._thumb_up_since) >= self.THUMB_UP_HOLD_S
                else:
                    self._thumb_up_since = None
            else:
                self._thumb_up_since = None
            rock_ready = False
            if self.static_gesture == "Rock":
                if has_ev and allowed:
                    if self._rock_since is None:
                        self._rock_since = clock
                    rock_ready = (clock - self._rock_since) >= self.ROCK_HOLD_S
                else:
                    self._rock_since = None
            else:
                self._rock_since = None
            if has_ev:
                if (self._click_done_gesture == self.static_gesture
                        and self._click_absent_since is not None
                        and clock - self._click_absent_since >= self.CLICK_REARM_S):
                    self._click_done_gesture = None
                self._click_absent_since = None
                # 双指占位豁免：内置标签明确是 Victory + V 几何通过 → 即使动态层还占着 two_finger
                # （滚动保持/宽限期），也允许左键单击（见 VICTORY_TRUST_LABEL 注释里的日志标定）
                trusted = bool(self.VICTORY_TRUST_LABEL and self.static_gesture == "Victory"
                               and g == "Victory" and vic_geo)
                # 就绪判定按「手势」而不是按「动作」：映射互换后（例如点赞→左键单击 / 剪刀手→左键双击）
                # 点赞/摇滚仍然走各自的几何保持时间，剪刀手/我爱你仍然走 allowed（或 trusted）。
                allow_fire = trusted or allowed
                if self.static_gesture == "Thumb_Up":
                    allow_fire = allow_fire and thumb_ready
                elif self.static_gesture == "Rock":
                    allow_fire = allow_fire and rock_ready
                if (self._click_done_gesture != self.static_gesture and allow_fire
                        and clock - self.last_click_time >= self.CLICK_COOLDOWN_S):
                    self._fire_static_click(click_btn, self.static_gesture, clock)
                    self._click_done_gesture = self.static_gesture
            elif self._click_done_gesture is not None and self._click_absent_since is None:
                self._click_absent_since = clock
        else:
            self._click_done_gesture = None
            self._click_absent_since = None
            self._thumb_up_since = None
            self._rock_since = None

        # ---- 食指指向 → 映射方向键（保持方向连续发送；调节模式/动态手势占用/语音输入时不触发）----
        pointing_ev = bool(point_geo and self.static_gesture == "Pointing_Up"
                           and not mode_active and allowed
                           and not self.voice_input_active)
        self._update_pointing_arrows(lms, self.metrics, clock, pointing_ev)

        # ---- 四指伸直 + 拇指贴掌：按住开启 Windows 语音输入（Win+H），保持手势持续输入，松开停止 ----
        # 只在动态空闲（allowed）时开始计时；开启后若手势短暂抖动/丢帧，用 FOUR_FINGERS_RELEASE_S 容忍，
        # 超时才发第二次 Win+H 关闭；若切换成其它静态手势或动态手势则立即停止。
        four_ev = bool(four_geo and self.static_gesture == "Four_Fingers"
                       and not mode_active and (allowed or self.voice_input_active))
        if four_ev:
            self._voice_absent_since = None
            if self.voice_input_active:
                self._voice_hold_since = None
            else:
                if self._voice_hold_since is None:
                    self._voice_hold_since = clock
                # 触发时间=0 时当帧直接触发（不再等下一帧）；>0 时保持满该时长才触发
                if (clock - self._voice_hold_since) >= self.FOUR_FINGERS_HOLD_S:
                    self._start_voice_input(clock)
        else:
            self._voice_hold_since = None
            if self.voice_input_active:
                if mode_active or not allowed or self.static_gesture not in ("None", "Four_Fingers"):
                    self._stop_voice_input(clock, "gesture_changed")
                elif self._voice_absent_since is None:
                    self._voice_absent_since = clock
                elif (clock - self._voice_absent_since) >= self.FOUR_FINGERS_RELEASE_S:
                    self._stop_voice_input(clock, "released")

        # ---- 静态手势长按 → 系统快捷键 / 音量·亮度·缩放模式开关 ----
        # 音量模式内只允许 Thumb_Down 倒赞长按退出；亮度模式内只允许 Middle_Up 长按退出；
        # 缩放模式内只允许 Six_Up 长按退出；都不依赖 allowed（避免退出时被手型分类挡住）；
        # 正常模式下上述手势长按 1 秒进入对应模式，Open_Palm/Closed_Fist 长按保持原动作。
        if self.volume_mode:
            hold_g = "Thumb_Down" if self.static_gesture == "Thumb_Down" else None
        elif self.brightness_mode:
            hold_g = "Middle_Up" if self.static_gesture == "Middle_Up" else None
        elif self.zoom_mode:
            hold_g = "Six_Up" if self.static_gesture == "Six_Up" else None
        else:
            hold_g = self.static_gesture if allowed else None
        hold_spec = self.STATIC_HOLD.get(hold_g) if hold_g else None
        if hold_spec is not None:
            if self._hold_gesture != self.static_gesture:
                self._hold_gesture = self.static_gesture
                self._hold_start = clock
                self._hold_fired = False
            elif (not self._hold_fired) and (clock - self._hold_start) >= self.hold_duration_s(self.static_gesture):
                self._hold_fired = True
                self.last_hold_fire_time = clock
                self.last_hold_fire_gesture = self.static_gesture
                action = hold_spec["action"]
                self.hold_counts[action] += 1
                if action == "toggle_volume_mode":
                    self._toggle_volume_mode(clock)
                elif action == "toggle_brightness_mode":
                    self._toggle_brightness_mode(clock)
                elif action == "toggle_zoom_mode":
                    self._toggle_zoom_mode(clock)
                else:
                    getattr(self.backend, action)()
                    self._toast(f"{hold_spec['cn']} · {hold_spec['hotkey']}", hold_spec["color"], clock)
                    self._log(clock, action, gesture=self.static_gesture,
                              x=int(round(self.x)), y=int(round(self.y)))
        else:
            self._hold_gesture = None
            self._hold_start = 0.0
            self._hold_fired = False

        # 旧版点赞/倒赞按住缩放已移除：现在缩放由六手势进入“缩放模式”后用捏合/拉开调节。
        self.thumb_metrics = None

    def update(self, info, ts_ms: int):
        clock = ts_ms / 1000.0
        self.clock = clock
        lms = info["landmarks"] if info else None
        self.last_landmarks = lms
        raw_pose, metrics = self.detect_pose(lms)
        self.metrics = metrics
        # 已取消接管（保底分支；摄像头模式下主循环已释放摄像头并停止推理）：不驱动任何鼠标/键盘/调节模式动作
        if not self.takeover_enabled:
            self._custom_engaged = False
            self.raw_pose = "None"
            self.stable_pose = "None"
            self.static_gesture = "None"
            self.static_score = 0.0
            self._hold_gesture = None
            self._hold_fired = False
            self._voice_hold_since = None
            self._voice_absent_since = None
            return "None"
        self.raw_pose = raw_pose

        # 2 帧去抖
        if raw_pose == self._last_raw:
            self._raw_count += 1
        else:
            self._last_raw = raw_pose
            self._raw_count = 1
        # 退出捏合“硬判据”二值去抖：松开时指尖已分开（d48_iso ≥ PINCH_RATIO_OFF）但关键点
        # 在阈值边缘抖动，raw 会在 None / two_finger 间逐帧跳变，按精确标签计数永远凑不齐连续 2 帧
        # 同标签，stable 会卡在 pinch（手指已分开却仍显示“捏合 · 控制鼠标移动”）。
        # 这里只看“指尖是否已分开”累计：连续 2 帧分开即退；d48_iso 仍小的抖动（如 two_strong
        # 误触发导致 raw=two_finger）不计数，保持原来的标签去抖，不打断真捏合。
        cur_iso = float(metrics.get("d48_iso", 0.0)) if metrics else 0.0
        if (self.stable_pose == "pinch" and raw_pose != "pinch"
                and cur_iso >= self.PINCH_RATIO_OFF):
            self._pinch_out_count += 1
        else:
            self._pinch_out_count = 0
        pinch_exit = (self.stable_pose == "pinch" and raw_pose != "pinch"
                      and self._pinch_out_count >= 2)
        if raw_pose == "two_finger":
            self._two_grace = 0
        if raw_pose == "five_pinch":
            self._five_grace = 0
        need_raw = self.TWO_ENTER_FRAMES if raw_pose == "two_finger" else 2
        if pinch_exit or (self._raw_count >= need_raw and self.stable_pose != raw_pose):
            # 手仍在画面内、只是分类短暂抖动（运动模糊/阈值边缘）时，双指状态保留最多 8 帧；
            # 手离开画面（lms 为空）或变成捏合手型时不宽限，避免状态残留
            if (self.stable_pose == "two_finger" and raw_pose == "None"
                    and lms is not None and self._two_grace < self.TWO_GRACE_FRAMES):
                self._two_grace += 1
            elif (self.stable_pose == "five_pinch"
                  and lms is not None and self._five_grace < self.FIVE_GRACE_FRAMES):
                # 五指捏合拖动中：手仍在画面内、单/双帧几何抖动（raw 变了）先保持按住，不动指针；
                # 超过 FIVE_GRACE_FRAMES 才真正退出（抬左键），避免拖动被抖动切碎
                self._five_grace += 1
            else:
                prev = self.stable_pose
                # 退出捏合：连续 2 帧非捏合即退；若当前 raw 还没攒够进入去抖帧数（如 two_finger 要 3 帧），
                # 先落到 None，等它攒够后再按正常流程进入
                new_pose = raw_pose if (not pinch_exit or self._raw_count >= need_raw) else "None"
                self.stable_pose = new_pose
                if new_pose != "two_finger":
                    self._two_grace = 0
                if new_pose != "five_pinch":
                    self._five_grace = 0
                self._pose_change_has_hand = lms is not None
                self._on_pose_change(prev, new_pose, clock)

        # 手离开画面的宽限超时：超过 TWO_ABSENT_KEEP_S 仍没回到双指状态才真正清空滑动状态
        if (self._two_absent_since is not None
                and clock - self._two_absent_since > self.TWO_ABSENT_KEEP_S):
            self._reset_swipe_state()
            self._two_absent_since = None

        # ---- 音量/亮度/缩放模式：与鼠标指针手势完全互斥 ----
        # 音量模式只跟踪拇指+食指捏住/拉开调音量（Thumb_Down 倒赞长按退出）；
        # 亮度模式用同一套捏住/拉开调亮度（Middle_Up 长按退出）；
        # 缩放模式用同一套捏住/拉开调缩放（Six_Up 长按退出）；
        # 模式内捏合移动鼠标、五指拖动、双指滚动、点击/缩放全部暂停。
        if self.volume_mode or self.brightness_mode or self.zoom_mode:
            mode_name = ("zoom_mode" if self.zoom_mode else
                         ("brightness_mode" if self.brightness_mode else "volume_mode"))
            self._pinch_smooth = None
            self._pinch_applied = None
            self.pinch_anchor = None
            self._drag_smooth = None
            self._drag_applied = None
            if self._drag_active:
                self._stop_drag(clock, mode_name)
            self._reset_swipe_state()
            if self.zoom_mode:
                self._update_zoom(lms, metrics, clock)
            elif self.brightness_mode:
                self._update_brightness(lms, metrics, clock)
            else:
                self._update_volume(lms, metrics, clock)
            if self.STATIC_GESTURES_ENABLED:
                self._update_static(info, clock,
                                    allowed=(self.stable_pose == "None" and raw_pose == "None"))
            if self.custom_runtime is not None:
                self.custom_runtime.reset()
            self._custom_engaged = False
            return self.stable_pose

        # ---- 自定义手势：接管开启且非音量/亮度/缩放模式时生效；命中手型期间抑制内置手势 ----
        if self.custom_runtime is not None and self.custom_runtime.has_gestures():
            cres = self.custom_runtime.update(lms, clock)
            if cres.get("matched"):
                self._release_for_custom(clock)
                fired = cres.get("fired")
                if fired:
                    self._fire_custom_action(fired, clock)
                return self.stable_pose
        if self._custom_engaged:
            self._custom_engaged = False
            self._last_raw = "None"
            self._raw_count = 0

        # 捏合移动只在“稳定捏合 + 当前帧仍是捏合手型”时生效：
        # 松开的第 1 帧就立即停止，避免去抖延迟期间用松开后的手部位置拖动指针
        if self.stable_pose == "pinch" and raw_pose == "pinch" and lms:
            self._update_pinch_move(lms)
        else:
            self._pinch_smooth = None
            self._pinch_applied = None
            self.pinch_anchor = None

        # 五指捏合拖动：只在“稳定五指捏合 + 当前帧仍是五指捏合”时移动光标；
        # 宽限帧里保持左键按住但不动指针；退出（左键抬起）在 _on_pose_change 里处理
        if self.stable_pose == "five_pinch" and raw_pose == "five_pinch" and lms:
            self._update_drag_move(lms)
        elif self.stable_pose != "five_pinch":
            self._drag_smooth = None
            self._drag_applied = None

        if self.stable_pose == "two_finger" and lms and raw_pose == "two_finger":
            self._update_swipe(lms, clock)
        elif (self.stable_pose == "two_finger" and lms and raw_pose == "None"
              and self.TWO_TRACK_IN_GRACE and self._two_grace <= self.TWO_GRACE_FRAMES):
            # 宽限帧（运动模糊/阈值边缘，手仍在画面内）：关键点 8/12 的中点仍可用，继续跟踪滑动
            self._update_swipe(lms, clock)
        elif self.stable_pose != "two_finger":
            if self._two_absent_since is None:
                self._reset_swipe_state()

        # 静态手势（内置分类）：只有动态手势空闲（稳定/原始都是 None）时才响应，
        # 避免双指并拢（食指+中指）被内置分类当成剪刀手 Victory 误点左键
        if self.STATIC_GESTURES_ENABLED:
            self._update_static(info, clock,
                                allowed=(self.stable_pose == "None" and raw_pose == "None"))

        return self.stable_pose

    def summary(self):
        return {
            "cursor": {"x": int(round(self.x)), "y": int(round(self.y)),
                       "screen_w": self.screen_w, "screen_h": self.screen_h},
            "move_events": int(self.backend.move_count),
            "counts": dict(self.backend.counts),
            "swipe_counts": dict(self.swipe_counts),
            "static_gesture": self.static_gesture,
            "six_up_gate": bool(self.SIX_UP_GATE_ENABLED),
            "click_counts": dict(self.click_counts),
            "custom_gesture_counts": dict(self.custom_gesture_counts),
            "hold_counts": dict(self.hold_counts),
            "voice_input_active": bool(self.voice_input_active),
            "voice_input_counts": dict(self.voice_input_counts),
            "zoom_counts": dict(self.zoom_counts),
            "arrow_counts": dict(self.arrow_counts),
            "arrow_direction": self.arrow_direction,
            "volume_mode": bool(self.volume_mode),
            "volume_counts": dict(self.volume_counts),
            "brightness_mode": bool(self.brightness_mode),
            "brightness_counts": dict(self.brightness_counts),
            "zoom_mode": bool(self.zoom_mode),
            "drag_counts": dict(self.drag_counts),
            "five_pinch_enabled": bool(self.FIVE_PINCH_ENABLED),
            "swipe_steps": self.swipe_steps,
            "swipe_repeat_s": self.swipe_repeat_s,
            "sendinput_ok": getattr(self.backend, "last_sendinput_ok", None),
            "gain": self.gain,
            "smooth": self.smooth,
            "deadzone": self.deadzone,
            "accel": self.accel,
            "victory_thresholds": dict(self.victory_thresholds),
            "personal_tuning": self.adaptive_tuner.summary() if self.adaptive_tuner is not None else None,
            "action_log_size": len(self.action_log),
        }


class FallbackHandDetector:
    """主通路（LIVE_STREAM，检测阈值 0.5）没检出人手时的回退，专救手背朝镜头/低对比导致的漏检。

    背景（2026-12-22 用用户 3 张双指朝下截图实测）：把截图贴到 960×540 真实背景上，手部尺寸
    140~520px 时主通路检出率只有 22%（手背朝镜头+指尖朝下时 MediaPipe 手掌检测频繁漏检）；
    漏检帧会不断打断双指状态、清掉滑动原点，表现就是“向下滑不动”。
    做法：低阈值 IMAGE 识别器（0.15/0.15）+ 旋转帧（0°/180°/270°/90° 轮流优先）重检，
    只接受几何判定为 two_finger、点赞 Thumb_Up、倒赞 Thumb_Down、摇滚 Rock、我爱你 ILoveYou、食指指向 Pointing_Up、竖中指 Middle_Up、六手势 Six_Up、四指语音 Four_Fingers（以及调节模式内的 pinch）的结果 —— 低阈值
    误检不会驱动鼠标指针或误触发静态手势。
    手背朝镜头时主通路可能一直漏检，所以无手空闲时也会低频探测（每 IDLE_PROBE_INTERVAL_S 秒一次、
    四个旋转角度全试）；一旦命中就进入常规连续回退窗口。
    """
    ROTATIONS = (0, 180, 270, 90)
    FALLBACK_MAX_TRIES = 2      # 常规回退每帧最多做几次旋转推理（空画面时控制开销）
    FALLBACK_KEEP_S = 1.5       # 主/回退通路最近一次看到手后的有效时长（秒），超过后转入低频空闲探测
    IDLE_PROBE_INTERVAL_S = 0.20  # 最近没有手时的低频探测间隔（秒）

    def __init__(self, model_path: str, det_conf: float = 0.10, pres_conf: float = 0.10):
        options = vision.GestureRecognizerOptions(
            base_options=mp_tasks.BaseOptions(model_asset_path=model_path),
            running_mode=vision.RunningMode.IMAGE,
            num_hands=1,
            min_hand_detection_confidence=det_conf,
            min_hand_presence_confidence=pres_conf,
        )
        self._rec = vision.GestureRecognizer.create_from_options(options)
        # 只借用它的 detect_pose 做几何判定（stable_pose 恒为 "None"，用进入门限），不喂 update
        self._judge = DynamicMouseController(DryRunBackend(4, 4), 4, 4)
        self._pref = 0
        self.calls = 0          # 触发回退的帧数
        self.inferences = 0     # 回退推理次数
        self.hits = 0           # 回退成功接管的帧数
        self.middle_up_hits = 0 # 回退救回的竖中指帧数
        self.six_up_hits = 0    # 回退救回的六手势帧数
        self.thumb_up_hits = 0  # 回退救回的点赞（手背朝镜头）帧数
        self.thumb_down_hits = 0  # 回退救回的倒赞（音量模式开关）帧数
        self.pointing_hits = 0    # 回退救回的食指指向（方向键）帧数
        self.rock_hits = 0        # 回退救回的摇滚手势（Enter）帧数
        self.iloveyou_hits = 0    # 回退救回的我爱你手势（右键）帧数
        self.four_fingers_hits = 0  # 回退救回的四指语音输入手势帧数
        self.pinch_hits = 0     # 调节模式内回退救回的捏合帧数

    @staticmethod
    def _rotate(frame: np.ndarray, rot: int) -> np.ndarray:
        if rot == 90:
            return cv2.rotate(frame, cv2.ROTATE_90_CLOCKWISE)
        if rot == 180:
            return cv2.rotate(frame, cv2.ROTATE_180)
        if rot == 270:
            return cv2.rotate(frame, cv2.ROTATE_90_COUNTERCLOCKWISE)
        return frame

    @staticmethod
    def _map_back(lms, rot: int):
        """把旋转帧里的归一化关键点映射回原帧坐标系。"""
        if not rot:
            return lms
        out = []
        for x, y, z in lms:
            if rot == 90:      # 顺时针 90：x' = 1 - y, y' = x
                x, y = y, 1.0 - x
            elif rot == 180:
                x, y = 1.0 - x, 1.0 - y
            else:              # 逆时针 90：x' = y, y' = 1 - x
                x, y = 1.0 - y, x
            out.append((x, y, z))
        return out

    def detect(self, frame: np.ndarray, ts: int, max_tries: int | None = None,
               accept_pinch: bool = False):
        """返回与 rs.parse_result 同结构的 info（two_finger / Pinch 模式 / 倒赞音量开关 / 食指方向键 / Middle_Up / Six_Up / Four_Fingers）或 None。"""
        self.calls += 1
        if frame is not None and getattr(frame, "shape", None) is not None and len(frame.shape) >= 2:
            self._judge.set_frame_size(frame.shape[1], frame.shape[0])
        n = len(self.ROTATIONS)
        tries = self.FALLBACK_MAX_TRIES if max_tries is None else max(1, min(int(max_tries), n))
        order = [(self._pref + k) % n for k in range(tries)]
        hit = None
        for idx in order:
            rot = self.ROTATIONS[idx]
            img = self._rotate(frame, rot)
            rgb = np.ascontiguousarray(cv2.cvtColor(img, cv2.COLOR_BGR2RGB))
            self.inferences += 1
            res = self._rec.recognize(mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb))
            if not res.hand_landmarks:
                continue
            lms = [(float(p.x), float(p.y), float(p.z)) for p in res.hand_landmarks[0]]
            mapped = self._map_back(lms, rot)
            raw, metrics = self._judge.detect_pose(mapped)
            is_two = (raw == "two_finger")
            is_pinch = bool(accept_pinch and raw == "pinch")
            is_thumb = False
            is_thumb_down = False
            is_rock = False
            is_iloveyou = False
            is_pointing = False
            is_middle = False
            is_six = False
            is_four = False
            if not is_two and not is_pinch:
                # 四指伸直+拇指贴掌（语音输入手势）：手背视角也复用它，命中后返回 gesture=None，
                # 由 controller._update_static 用同一套几何复核并驱动语音输入状态机。
                is_four = self._judge._four_fingers_geometry(mapped, metrics)
            if not is_two and not is_pinch and not is_four:
                # 手背朝镜头时关键点位置略偏/内置标签会漏成 None 或 Thumb_Down：
                # 先用纯几何判断点赞/倒赞（拇指伸+四指蜷+拇指朝上/朝下），再判食指指向/竖中指/六手势。
                is_thumb = self._judge._thumb_up_geometry(mapped, metrics)
                if not is_thumb:
                    is_thumb_down = self._judge._thumb_down_geometry(mapped, metrics)
            if not is_two and not is_pinch and not is_four and not is_thumb and not is_thumb_down:
                # 摇滚 Rock / 我爱你 ILoveYou：食指+小指竖起、拇指收拢/外伸
                is_rock, is_iloveyou = self._judge._horns_gestures(mapped, metrics)
            if not is_two and not is_pinch and not is_four and not is_thumb and not is_thumb_down \
                    and not is_rock and not is_iloveyou:
                # 食指指向（不限方向）→ 方向键；竖中指/六手势几何（带滞回）只在非指向时判定
                is_pointing = self._judge._pointing_geometry(mapped, metrics, allowed=True)
                if not is_pointing:
                    is_middle = self._judge._middle_up_geometry(mapped, metrics, allowed=True)
                    if not is_middle:
                        is_six = self._judge._six_up_geometry(mapped, metrics, allowed=True)
                    else:
                        self._judge._six_up_active = False
            else:
                self._judge._middle_up_active = False
                self._judge._six_up_active = False
            if is_thumb or is_thumb_down:
                self._judge._pointing_active = False
            if not (is_two or is_middle or is_six or is_pinch or is_thumb
                    or is_thumb_down or is_rock or is_iloveyou or is_pointing or is_four):
                continue
            hit = (idx, rot, mapped, res, raw, metrics, is_middle, is_six, is_pinch,
                   is_thumb, is_thumb_down, is_rock, is_iloveyou, is_pointing, is_four)
            break
        if hit is None:
            self._judge._middle_up_active = False
            self._judge._six_up_active = False
            # 都没命中：优先旋转往后挪一格，下次先试别的角度（不锁死在失败角度上）
            self._pref = (self._pref + 1) % n
            return None
        idx, rot, mapped, res, raw, metrics, is_middle, is_six, is_pinch, is_thumb, is_thumb_down, is_rock, is_iloveyou, is_pointing, is_four = hit
        self.hits += 1
        self._pref = idx
        g = res.gestures[0][0].category_name if (res.gestures and res.gestures[0]) else "None"
        sc = float(res.gestures[0][0].score) if (res.gestures and res.gestures[0]) else 0.0
        if is_four:
            # gesture 留 None：让 controller._update_static 用自己的几何复核四指语音输入手势
            gesture = "None"
            kind = "four_fingers"
            self.four_fingers_hits += 1
        elif is_thumb:
            # 回退已用几何确认是点赞，直接给 Thumb_Up 标签（后续 controller 还会用几何复核+保持0.3s）
            gesture = "Thumb_Up"
            kind = "thumb_up"
            self.thumb_up_hits += 1
        elif is_thumb_down:
            # 回退已用几何确认是倒赞，给 Thumb_Down 标签（controller 仍会用几何复核+长按1秒进/退音量模式）
            gesture = "Thumb_Down"
            kind = "thumb_down"
            self.thumb_down_hits += 1
        elif is_pointing:
            # gesture 留 None：controller._update_static 用 Pointing_Up 几何复核并按指向映射方向键
            gesture = "None"
            kind = "pointing"
            self.pointing_hits += 1
        elif is_rock:
            gesture = "Rock"
            kind = "rock"
            self.rock_hits += 1
        elif is_iloveyou:
            gesture = "ILoveYou"
            kind = "iloveyou"
            self.iloveyou_hits += 1
        elif is_middle:
            # gesture 留 None：让 controller._update_static 用自己的几何复核，避免低阈值标签直接触发别的静态手势
            gesture = "None"
            kind = "middle_up"
            self.middle_up_hits += 1
        elif is_six:
            gesture = "None"
            kind = "six_up"
            self.six_up_hits += 1
        elif is_pinch:
            gesture = "None"
            kind = "pinch"
            self.pinch_hits += 1
        else:
            gesture = g or "None"
            kind = "two_finger"
        return {"ts": ts, "gesture": gesture, "score": sc, "landmarks": mapped,
                "hands": 1, "fallback_rot": rot, "fallback_kind": kind}

    def summary(self):
        return {"calls": self.calls, "inferences": self.inferences, "hits": self.hits,
                "middle_up_hits": self.middle_up_hits, "six_up_hits": self.six_up_hits,
                "thumb_up_hits": self.thumb_up_hits,
                "thumb_down_hits": self.thumb_down_hits,
                "rock_hits": self.rock_hits,
                "iloveyou_hits": self.iloveyou_hits,
                "pointing_hits": self.pointing_hits,
                "four_fingers_hits": self.four_fingers_hits,
                "pinch_hits": self.pinch_hits,
                "idle_probe_interval_s": self.IDLE_PROBE_INTERVAL_S}


# ---------------------------------------------------------------------------
# 标注 HUD
# ---------------------------------------------------------------------------

def _clamp01(v: float) -> float:
    return 0.0 if v < 0.0 else (1.0 if v > 1.0 else float(v))


def _hud_guide_btn_rect(w: int, h: int):
    """预览窗右上角手势说明按钮（图像像素坐标）。"""
    s = w / 960.0
    x1 = w - int(18 * s)
    y0 = int(16 * s)
    bw = int(34 * s)
    pad = int(6 * s)
    return (x1 - bw - pad, y0 - pad, x1 + pad, y0 + bw + pad)


def _fit_pil_text(draw, text: str, font, max_w: int) -> str:
    """PIL 文本放不下时截断加省略号（防止 HUD / 手势说明 / 英文长文案溢出）。"""
    text = str(text or "")
    if not text:
        return ""
    if draw.textbbox((0, 0), text, font=font)[2] <= max_w:
        return text
    ell = "…"
    while text and draw.textbbox((0, 0), text + ell, font=font)[2] > max_w:
        text = text[:-1]
    text = text.rstrip()
    return (text + ell) if text else ""


def annotate_dynamic(frame: np.ndarray, info, controller: DynamicMouseController,
                     frame_idx: int, fps_val: float, latency_ms: float,
                     control_enabled: bool, show_guide: bool = False,
                     debug_metrics: bool = False, lang: str = "zh") -> np.ndarray:
    lang = normalize_lang(lang)
    h, w = frame.shape[:2]
    # 以宽度为基准缩放界面（960x540 时 s=1，避免 540p 下文字过小）
    s = w / 960.0
    out = frame
    pose = controller.stable_pose
    accent = (MINT if pose == "pinch" else (AMBER if pose == "two_finger"
              else (VIOLET if pose == "five_pinch" else CYAN)))

    # ---- 双指滑动轨迹 ----
    if pose == "two_finger" and len(controller.swipe_path) >= 2:
        pts = []
        for ux, uy in controller.swipe_path:
            px = int(round(ux * h))
            py = int(round(uy * h))
            pts.append((px, py))
        n = len(pts)
        for i in range(1, n):
            col = rs.bgr_of(AMBER)
            thick = max(2, int(round((2 + 5 * i / max(1, n - 1)) * s)))
            cv2.line(out, pts[i - 1], pts[i], (10, 14, 20), thick + max(2, int(3 * s)), cv2.LINE_AA)
            cv2.line(out, pts[i - 1], pts[i], col, thick, cv2.LINE_AA)

    # ---- 手部骨架 ----
    if info and info.get("landmarks"):
        pts = [(int(round(x * w)), int(round(y * h))) for x, y, _ in info["landmarks"]]
        c = rs.bgr_of(accent)
        glow = np.zeros_like(out)
        for a, b in rs.HAND_CONNECTIONS:
            cv2.line(glow, pts[a], pts[b], c, max(4, int(round(11 * s))), cv2.LINE_AA)
        glow = cv2.GaussianBlur(glow, (0, 0), max(1.0, 7 * s))
        out = cv2.addWeighted(out, 1.0, glow, 0.52, 0)
        for a, b in rs.HAND_CONNECTIONS:
            cv2.line(out, pts[a], pts[b], (10, 14, 20), max(3, int(round(8 * s))), cv2.LINE_AA)
        for a, b in rs.HAND_CONNECTIONS:
            cv2.line(out, pts[a], pts[b], c, max(2, int(round(4 * s))), cv2.LINE_AA)
        tips = {0, 4, 8, 12, 16, 20}
        for j, p in enumerate(pts):
            r = max(2, int(round((6 if j in tips else 4) * s)))
            fill = (255, 255, 255) if j in tips else c
            cv2.circle(out, p, r + max(2, int(round(3 * s))), (10, 14, 20), -1, cv2.LINE_AA)
            cv2.circle(out, p, r, fill, -1, cv2.LINE_AA)

    # ---- 捏合定位环 ----
    if pose == "pinch" and controller.pinch_anchor is not None:
        fx, fy = controller.pinch_anchor
        px, py = int(round(fx * w)), int(round(fy * h))
        c = rs.bgr_of(MINT)
        r = int(26 * s)
        cv2.circle(out, (px, py), r + 3, (10, 14, 20), max(3, int(5 * s)), cv2.LINE_AA)
        cv2.circle(out, (px, py), r, c, max(2, int(3 * s)), cv2.LINE_AA)
        cv2.circle(out, (px, py), max(3, int(4 * s)), (255, 255, 255), -1, cv2.LINE_AA)
        for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            cv2.line(out, (px + int(dx * (r - 8 * s)), py + int(dy * (r - 8 * s))),
                     (px + int(dx * (r + 9 * s)), py + int(dy * (r + 9 * s))),
                     c, max(2, int(3 * s)), cv2.LINE_AA)

    # ---- 五指捏合抓取环（五指尖质心；左键按住/拖动中） ----
    if pose == "five_pinch" and info and info.get("landmarks"):
        lm = info["landmarks"]
        fx = (lm[4][0] + lm[8][0] + lm[12][0] + lm[16][0] + lm[20][0]) / 5.0
        fy = (lm[4][1] + lm[8][1] + lm[12][1] + lm[16][1] + lm[20][1]) / 5.0
        px, py = int(round(fx * w)), int(round(fy * h))
        c = rs.bgr_of(VIOLET)
        r = int(20 * s)
        cv2.circle(out, (px, py), r + 3, (10, 14, 20), max(3, int(5 * s)), cv2.LINE_AA)
        cv2.circle(out, (px, py), r, c, max(2, int(3 * s)), cv2.LINE_AA)
        cv2.circle(out, (px, py), max(3, int(4 * s)), (255, 255, 255), -1, cv2.LINE_AA)

    pil = Image.fromarray(cv2.cvtColor(out, cv2.COLOR_BGR2RGB)).convert("RGBA")
    ov = Image.new("RGBA", pil.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(ov)

    # ---- 当前动作：短标题 + 可选副提示 / 长按进度 ----
    volume_mode = bool(getattr(controller, "volume_mode", False))
    brightness_mode = bool(getattr(controller, "brightness_mode", False))
    zoom_mode = bool(getattr(controller, "zoom_mode", False))
    st_now = controller.static_gesture
    hold_key = controller._hold_gesture
    card_accent = accent
    click_recent = (controller.clock - controller.last_click_time) <= 0.7
    volume_recent = (controller.clock - controller.last_volume_time) <= 0.7
    brightness_recent = (controller.clock - controller.last_brightness_time) <= 0.7
    zoom_recent = (controller.clock - getattr(controller, "last_zoom_time", -99.0)) <= 0.7
    sub = ""
    show_bar = False
    prog = 0.0

    if not control_enabled and not (volume_mode or brightness_mode or zoom_mode):
        big = tr("已暂停", lang)
        card_accent = (150, 160, 172)
    elif volume_mode:
        card_accent = CYAN
        if volume_recent and controller.last_volume_direction == "up":
            big = tr("音量 +", lang)
        elif volume_recent and controller.last_volume_direction == "down":
            big = tr("音量 -", lang)
        else:
            big = tr("音量模式", lang)
            sub = "" if controller._volume_armed else tr("先捏合", lang)
    elif brightness_mode:
        card_accent = AMBER
        if brightness_recent and controller.last_brightness_direction == "up":
            big = tr("亮度 +", lang)
        elif brightness_recent and controller.last_brightness_direction == "down":
            big = tr("亮度 -", lang)
        else:
            big = tr("亮度模式", lang)
            sub = "" if controller._volume_armed else tr("先捏合", lang)
    elif zoom_mode:
        card_accent = MINT
        last_zd = getattr(controller, "last_zoom_direction", None)
        if zoom_recent and last_zd == "in":
            big = tr("放大", lang)
        elif zoom_recent and last_zd == "out":
            big, card_accent = tr("缩小", lang), ORANGE
        else:
            big = tr("缩放模式", lang)
            sub = "" if controller._volume_armed else tr("先捏合", lang)
    elif getattr(controller, "voice_input_active", False):
        card_accent = SKY
        big = tr("语音输入中", lang)
        show_bar, prog = True, 1.0
    elif getattr(controller, "_voice_hold_since", None) is not None and st_now == "Four_Fingers":
        card_accent = SKY
        hold_s = max(controller.FOUR_FINGERS_HOLD_S, 1e-6)
        held = max(0.0, min(hold_s, controller.clock - controller._voice_hold_since))
        big, sub = tr("开启语音", lang), f"{held:.1f}s"
        show_bar, prog = True, held / hold_s
    elif pose == "pinch":
        big = tr("捏合移动", lang)
    elif pose == "two_finger":
        recent_dir = controller.last_swipe_direction if (controller.clock - controller.last_swipe_time) <= 0.7 else None
        if recent_dir:
            scroll_word = "Scroll" if lang == "en" else "滚动"
            big = f"{scroll_word} {SWIPE_ARROWS[recent_dir]}"
        else:
            big = tr("双指滚动", lang)
        card_accent = AMBER
    elif pose == "five_pinch":
        big = tr("拖动中" if controller._drag_active else "五指抓取", lang)
        card_accent = VIOLET
    elif st_now == "Pointing_Up":
        card_accent = CYAN
        arrow_d = getattr(controller, "arrow_direction", None)
        big = f"{tr('方向键', lang)} {SWIPE_ARROWS.get(arrow_d, '')}" if arrow_d else tr("食指指向", lang)
    elif hold_key in controller.STATIC_HOLD:
        hs = controller.STATIC_HOLD[hold_key]
        card_accent = hs["color"]
        hold_s = max(controller.hold_duration_s(hold_key), 1e-6)
        held = max(0.0, min(hold_s, controller.clock - controller._hold_start))
        short_text = {"Open_Palm": "展示后台", "Closed_Fist": "显示桌面"}.get(hold_key, hs["cn"])
        big = tr(short_text, lang)
        sub = f"{held:.1f}s" if not controller._hold_fired else ""
        show_bar = not controller._hold_fired
        prog = held / hold_s
    elif click_recent and controller.last_clicked_gesture in ("Thumb_Up", "Victory", "ILoveYou", "Rock"):
        # 文案按「当前映射」生成：同一个手势被改绑后，HUD 显示的是它现在触发的动作
        _click_act = normalize_mapping(getattr(controller, "STATIC_CLICK", None)).get(
            controller.last_clicked_gesture, "left")
        click_text, card_accent = {
            "left": ("左键单击", VIOLET), "right": ("右键单击", ROSE),
            "double": ("左键双击", MINT), "enter": ("Enter", ORANGE),
        }[_click_act]
        big = tr(click_text, lang)
    elif st_now == "Rock":
        _rock_act = normalize_mapping(getattr(controller, "STATIC_CLICK", None)).get("Rock", "enter")
        _rock_sub = {"left": "左键单击", "right": "右键单击",
                     "double": "左键双击", "enter": "Enter"}[_rock_act]
        big, sub, card_accent = tr("摇滚手势", lang), tr(_rock_sub, lang), ORANGE
    else:
        big = tr("等待手势", lang)

    # ---- 左上：单颗胶囊状态条 ----
    x0, y0 = int(18 * s), int(16 * s)
    ph = int(50 * s)
    bf = rs.font(rs.FONT_BOLD, 22 * s)
    bb = d.textbbox((0, 0), big, font=bf)
    bw, bbo = bb[2] - bb[0], bb[1]
    sf = rs.font(rs.FONT_REG, 13 * s)
    sw = 0
    sbb = None
    if sub:
        sbb = d.textbbox((0, 0), sub, font=sf)
        sw = sbb[2] - sbb[0]
    gx1 = w - int(18 * s)
    gx0 = gx1 - int(34 * s)
    max_pw = max(int(112 * s), gx0 - x0 - int(14 * s))
    extra_w = (int(12 * s) + sw) if sub else 0
    max_bw = max(int(36 * s), max_pw - int(36 * s) - int(20 * s) - extra_w)
    if bw > max_bw:
        # 文案过长（尤其英文）时截断加省略号，避免超出胶囊边界
        big = _fit_pil_text(d, big, bf, max_bw)
        bb = d.textbbox((0, 0), big, font=bf)
        bw, bbo = bb[2] - bb[0], bb[1]
    pw = int(36 * s) + bw + extra_w + int(20 * s)
    pw = max(int(112 * s), min(pw, max_pw))
    d.rounded_rectangle([x0, y0, x0 + pw, y0 + ph], radius=int(ph // 2),
                        fill=(10, 13, 18, 205), outline=(255, 255, 255, 48), width=max(1, int(1.2 * s)))
    dot_x, dot_y = x0 + int(20 * s), y0 + ph // 2
    dr = max(3, int(5 * s))
    d.ellipse([dot_x - dr, dot_y - dr, dot_x + dr, dot_y + dr], fill=(*card_accent, 255))
    tx = x0 + int(35 * s)
    ty = y0 + (ph - (bb[3] - bb[1])) // 2 - bbo
    d.text((tx, ty), big, font=bf, fill=(255, 255, 255, 255))
    if sub and tx + bw + int(12 * s) + sw < x0 + pw - int(6 * s):
        st_h = sbb[3] - sbb[1]
        d.text((tx + bw + int(12 * s), y0 + (ph - st_h) // 2 - sbb[1]), sub, font=sf,
               fill=(190, 204, 218, 255))
    if show_bar:
        bx0, bx1 = x0 + int(18 * s), x0 + pw - int(18 * s)
        by0, by1 = y0 + ph - int(7 * s), y0 + ph - int(4 * s)
        d.rounded_rectangle([bx0, by0, bx1, by1], radius=max(1, int(1.5 * s)), fill=(40, 50, 62, 230))
        fill_x = bx0 + max(int(3 * s), int((bx1 - bx0) * _clamp01(prog)))
        d.rounded_rectangle([bx0, by0, fill_x, by1], radius=max(1, int(1.5 * s)), fill=(235, 235, 235, 255))

    # ---- 右上：手势说明按钮（点击或按 H 切换） ----
    gy0, gy1 = int(16 * s), int(16 * s) + int(34 * s)
    g_fill = (24, 24, 26, 225) if show_guide else (10, 13, 18, 180)
    g_line = (235, 235, 235, 215) if show_guide else (170, 170, 170, 110)
    d.rounded_rectangle([gx0, gy0, gx1, gy1], radius=int(17 * s), fill=g_fill, outline=g_line,
                        width=max(1, int(1.2 * s)))
    qf = rs.font(rs.FONT_BOLD, 17 * s)
    qb = d.textbbox((0, 0), "?", font=qf)
    d.text(((gx0 + gx1 - (qb[2] - qb[0])) // 2 - qb[0], (gy0 + gy1 - (qb[3] - qb[1])) // 2 - qb[1]),
           "?", font=qf, fill=(230, 238, 246, 255))

    if debug_metrics:
        mf = rs.font(rs.FONT_REG, 12 * s)
        mtxt = f"{fps_val:.0f} FPS · {latency_ms:.0f} ms"
        mb = d.textbbox((0, 0), mtxt, font=mf)
        mw = mb[2] - mb[0]
        mx1 = gx0 - int(10 * s)
        mx0 = mx1 - mw - int(16 * s)
        d.rounded_rectangle([mx0, int(18 * s), mx1, int(48 * s)], radius=int(15 * s), fill=(10, 13, 18, 165))
        d.text((mx0 + int(8 * s), int(18 * s) + (int(30 * s) - (mb[3] - mb[1])) // 2 - mb[1]),
               mtxt, font=mf, fill=(180, 196, 212, 240))

    # ---- 手势说明浮层（默认隐藏） ----
    if show_guide:
        open_hold_s = controller.hold_duration_s("Open_Palm")
        fist_hold_s = controller.hold_duration_s("Closed_Fist")
        # 4 个单次手势的动作文案跟随当前映射（「修改映射」里改绑后，说明浮层同步变化）
        _guide_map = normalize_mapping(getattr(controller, "STATIC_CLICK", None))
        _guide_act_en = {"left": "Left click", "right": "Right click",
                         "double": "Left double-click", "enter": "Enter"}
        _guide_act_zh = {"left": "左键单击", "right": "右键单击",
                         "double": "左键双击", "enter": "Enter 回车"}
        if lang == "en":
            items = [
                ("Pinch", "Move cursor", "pinch"),
                ("Two fingers", "Scroll by direction", "two_finger"),
                ("Five-finger pinch", "Drag / select", "five_pinch"),
                (gesture_label("Thumb_Up", "en"), _guide_act_en[_guide_map["Thumb_Up"]], "Thumb_Up"),
                (gesture_label("Victory", "en"), _guide_act_en[_guide_map["Victory"]], "Victory"),
                (gesture_label("ILoveYou", "en"), _guide_act_en[_guide_map["ILoveYou"]], "ILoveYou"),
                (gesture_label("Rock", "en"), _guide_act_en[_guide_map["Rock"]], "Rock"),
                ("Open palm", f"Hold {open_hold_s:g}s: Task view", "Open_Palm"),
                ("Fist", f"Hold {fist_hold_s:g}s: Show desktop", "Closed_Fist"),
                ("Thumbs down hold", "Volume mode", "Thumb_Down"),
                ("Middle up hold", "Brightness mode", "Middle_Up"),
                ("Six hold", "Zoom mode", "Six_Up"),
                ("Pointing", "Arrow keys", "Pointing_Up"),
                ("Four fingers", "Voice input", "Four_Fingers"),
            ]
        else:
            items = [
                ("捏合", "移动鼠标", "pinch"),
                ("双指并拢", "方向滚动", "two_finger"),
                ("五指捏合", "拖动 / 框选", "five_pinch"),
                (gesture_label("Thumb_Up", "zh"), _guide_act_zh[_guide_map["Thumb_Up"]], "Thumb_Up"),
                (gesture_label("Victory", "zh"), _guide_act_zh[_guide_map["Victory"]], "Victory"),
                (gesture_label("ILoveYou", "zh"), _guide_act_zh[_guide_map["ILoveYou"]], "ILoveYou"),
                (gesture_label("Rock", "zh"), _guide_act_zh[_guide_map["Rock"]], "Rock"),
                ("张开手掌", f"长按 {open_hold_s:g}s 任务视图", "Open_Palm"),
                ("握拳", f"长按 {fist_hold_s:g}s 显示桌面", "Closed_Fist"),
                ("倒赞长按", "音量模式", "Thumb_Down"),
                ("竖中指长按", "亮度模式", "Middle_Up"),
                ("六手势长按", "缩放模式", "Six_Up"),
                ("食指指向", "方向键", "Pointing_Up"),
                ("四指按住", "语音输入", "Four_Fingers"),
            ]
        # 英文文案更长，说明浮层略加宽，保证左右两列不重叠
        pw2 = int((356 if lang == "en" else 320) * s)
        px1 = w - int(18 * s)
        px0 = max(int(12 * s), px1 - pw2)
        py0 = int(64 * s)
        row_h2 = int(27 * s)
        ph2 = min(int(44 * s) + len(items) * row_h2 + int(22 * s), h - py0 - int(14 * s))
        d.rounded_rectangle([px0, py0, px1, py0 + ph2], radius=int(16 * s),
                            fill=(8, 12, 18, 224), outline=(120, 150, 176, 140), width=max(1, int(1.2 * s)))
        d.text((px0 + int(18 * s), py0 + int(12 * s)), tr("手势说明", lang),
               font=rs.font(rs.FONT_BOLD, 17 * s), fill=(255, 255, 255, 255))
        hint_txt = tr("H 关闭", lang)
        hfnt = rs.font(rs.FONT_REG, 12 * s)
        hb = d.textbbox((0, 0), hint_txt, font=hfnt)
        d.text((px1 - int(18 * s) - (hb[2] - hb[0]), py0 + int(14 * s)), hint_txt,
               font=hfnt, fill=(160, 180, 198, 255))
        active_keys = {controller.stable_pose, st_now, hold_key}
        iy = py0 + int(44 * s)
        act_max = int(pw2 * 0.48)
        gname_max = max(int(40 * s), pw2 - int(36 * s) - act_max - int(10 * s))
        for idx, (gname, act, gkey) in enumerate(items):
            yy = iy + idx * row_h2
            if yy + row_h2 > py0 + ph2 - int(22 * s):
                break
            is_on = gkey in active_keys
            if is_on:
                d.rounded_rectangle([px0 + int(10 * s), yy + int(1 * s), px1 - int(10 * s), yy + row_h2 - int(2 * s)],
                                    radius=int(7 * s), fill=(30, 48, 64, 230))
            nf = rs.font(rs.FONT_BOLD if is_on else rs.FONT_REG, 12.5 * s)
            af = rs.font(rs.FONT_REG, 12 * s)
            gname_s = _fit_pil_text(d, gname, nf, gname_max)
            act_s = _fit_pil_text(d, act, af, act_max)
            d.text((px0 + int(18 * s), yy + int(4 * s)), gname_s, font=nf,
                   fill=(255, 255, 255, 255) if is_on else (222, 230, 238, 255))
            ab = d.textbbox((0, 0), act_s, font=af)
            d.text((px1 - int(18 * s) - (ab[2] - ab[0]), yy + int(4 * s)), act_s, font=af,
                   fill=(*CYAN, 255) if is_on else (168, 186, 204, 255))

    # ---- 右下：短暂操作反馈（与状态胶囊重复时不画） ----
    age = controller.clock - controller.toast_time
    if controller.toast_msg and 0.0 <= age <= 0.9 and controller.toast_msg != big:
        alpha = int(255 * min(1.0, max(0.0, (0.9 - age) / 0.25)))
        tf = rs.font(rs.FONT_BOLD, 16 * s)
        tb = d.textbbox((0, 0), controller.toast_msg, font=tf)
        tw, th = tb[2] - tb[0], tb[3] - tb[1]
        tx1 = w - int(18 * s)
        tx0 = tx1 - tw - int(28 * s)
        ty0 = h - int(20 * s) - th - int(16 * s)
        d.rounded_rectangle([tx0, ty0, tx1, ty0 + th + int(16 * s)], radius=int((th + int(16 * s)) // 2),
                            fill=(10, 13, 18, int(alpha * 0.88)),
                            outline=(*controller.toast_color, alpha), width=max(1, int(1.5 * s)))
        d.text((tx0 + int(14 * s), ty0 + 8 * s - tb[1]), controller.toast_msg, font=tf,
               fill=(255, 255, 255, alpha))

    pil = Image.alpha_composite(pil, ov).convert("RGB")
    return cv2.cvtColor(np.array(pil), cv2.COLOR_RGB2BGR)


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------

PREVIEW_TITLE = "QuickFinger"

# 悬浮胶囊：当前手势图标 / 操作名称 / 长按进度（None 表示不显示光圈）
CAPSULE_HOLD_INFO = {
    "Open_Palm": ("open_palm", "任务视图"),
    "Closed_Fist": ("closed_fist", "显示桌面"),
    "Thumb_Down": ("thumb_down", "音量模式"),
    "Middle_Up": ("middle_up", "亮度模式"),
    "Six_Up": ("six_up", "缩放模式"),
}
CAPSULE_POINTING_INFO = {
    "up": ("pointing_up", "方向键 ↑"),
    "down": ("pointing_down", "方向键 ↓"),
    "left": ("pointing_left", "方向键 ←"),
    "right": ("pointing_right", "方向键 →"),
}
CAPSULE_SWIPE_TEXT = {
    "up": "向上滚动",
    "down": "向下滚动",
    "left": "向左滚动",
    "right": "向右滚动",
}
# 双指滚动按方向切换图标：未滑动/向上复用 two_fingers，其余方向用旋转后的对应图标
CAPSULE_SWIPE_ICONS = {
    "up": "two_fingers",
    "down": "two_fingers_down",
    "left": "two_fingers_left",
    "right": "two_fingers_right",
}
CAPSULE_STATIC_INFO = {
    "Thumb_Up": ("thumb_up", "左键双击"),
    "Victory": ("victory", "左键单击"),
    "ILoveYou": ("iloveyou", "右键单击"),
    "Rock": ("rock", "Enter 回车"),
    "Open_Palm": ("open_palm", "任务视图"),
    "Closed_Fist": ("closed_fist", "显示桌面"),
    "Thumb_Down": ("thumb_down", "倒赞"),
    "Middle_Up": ("middle_up", "亮度模式"),
    "Six_Up": ("six_up", "缩放模式"),
    "Four_Fingers": ("four_fingers", "语音输入"),
}


def capsule_display_state(controller, lang: str = "zh"):
    """根据控制器当前状态返回 (手势图标名, 操作名称, 长按进度或 None)。

    优先级：音量/亮度模式（含退出长按）> 动态手势（五指捏合拖动 > 捏合移动 > 双指滚动）> 长按计时（带光圈）
    > 静态手势（点击/缩放/张开手掌/握拳）> 待机。长按动作的进度与控制器触发
    快捷键使用该动作自己的保持时间（hold_duration_s），进度到 1 的瞬间正好触发。
    lang: "zh" 中文 / "en" English（悬浮胶囊文案随界面语言切换）。
    """
    lang = normalize_lang(lang)

    def _cap(icon_key, text, progress):
        return (icon_key, tr_capsule(text, lang), progress)

    volume_mode = bool(getattr(controller, "volume_mode", False))
    if volume_mode:
        hold_g = getattr(controller, "_hold_gesture", None)
        if hold_g == "Thumb_Down":
            if getattr(controller, "_hold_fired", False):
                return _cap("volume", "关闭音量模式", 1.0)
            try:
                progress = float(controller.hold_progress())
            except Exception:
                progress = 0.0
            return _cap("volume", "退出音量模式", max(0.0, min(1.0, progress)))
        recent = (controller.clock - getattr(controller, "last_volume_time", -99.0)) <= 0.7
        if recent and getattr(controller, "last_volume_direction", None) == "up":
            return _cap("volume_up", "音量 +", None)
        if recent and getattr(controller, "last_volume_direction", None) == "down":
            return _cap("volume_down", "音量 -", None)
        if getattr(controller, "_volume_armed", False):
            return _cap("volume", "音量模式 · 调节中", None)
        return _cap("volume", "音量模式", None)

    brightness_mode = bool(getattr(controller, "brightness_mode", False))
    if brightness_mode:
        hold_g = getattr(controller, "_hold_gesture", None)
        if hold_g == "Middle_Up":
            if getattr(controller, "_hold_fired", False):
                return _cap("brightness", "关闭亮度模式", 1.0)
            try:
                progress = float(controller.hold_progress())
            except Exception:
                progress = 0.0
            return _cap("brightness", "退出亮度模式", max(0.0, min(1.0, progress)))
        recent = (controller.clock - getattr(controller, "last_brightness_time", -99.0)) <= 0.7
        if recent and getattr(controller, "last_brightness_direction", None) == "up":
            return _cap("brightness_up", "亮度 +", None)
        if recent and getattr(controller, "last_brightness_direction", None) == "down":
            return _cap("brightness_down", "亮度 -", None)
        if getattr(controller, "_volume_armed", False) or getattr(controller, "_brightness_armed", False):
            return _cap("brightness", "亮度模式 · 调节中", None)
        return _cap("brightness", "亮度模式", None)

    zoom_mode = bool(getattr(controller, "zoom_mode", False))
    if zoom_mode:
        hold_g = getattr(controller, "_hold_gesture", None)
        if hold_g == "Six_Up":
            if getattr(controller, "_hold_fired", False):
                return _cap("zoom", "关闭缩放模式", 1.0)
            try:
                progress = float(controller.hold_progress())
            except Exception:
                progress = 0.0
            return _cap("zoom", "退出缩放模式", max(0.0, min(1.0, progress)))
        recent = (controller.clock - getattr(controller, "last_zoom_time", -99.0)) <= 0.7
        if recent and getattr(controller, "last_zoom_direction", None) == "in":
            return _cap("zoom_up", "放大 +", None)
        if recent and getattr(controller, "last_zoom_direction", None) == "out":
            return _cap("zoom_down", "缩小 -", None)
        if getattr(controller, "_volume_armed", False) or getattr(controller, "_zoom_armed", False):
            return _cap("zoom", "缩放模式 · 调节中", None)
        return _cap("zoom", "缩放模式", None)

    if getattr(controller, "voice_input_active", False):
        return _cap("four_fingers", "语音输入中", None)
    voice_since = getattr(controller, "_voice_hold_since", None)
    if voice_since is not None and getattr(controller, "static_gesture", "None") == "Four_Fingers":
        hold_s = max(float(getattr(controller, "FOUR_FINGERS_HOLD_S", 0.0)), 1e-6)
        progress = max(0.0, min(1.0, (controller.clock - voice_since) / hold_s))
        return _cap("four_fingers", "开启语音输入", progress)

    pose = getattr(controller, "stable_pose", "None")
    if pose == "five_pinch" or getattr(controller, "_drag_active", False):
        return _cap("five_pinch", "按住拖动" if getattr(controller, "_drag_active", False) else "五指捏合", None)
    if pose == "pinch":
        return _cap("pinch", "移动指针", None)
    if pose == "two_finger":
        direction = getattr(controller, "_swipe_direction", None)
        icon_key = CAPSULE_SWIPE_ICONS.get(direction, "two_fingers")
        return _cap(icon_key, CAPSULE_SWIPE_TEXT.get(direction, "双指滚动"), None)

    hold_g = getattr(controller, "_hold_gesture", None)
    if hold_g in CAPSULE_HOLD_INFO:
        icon_key, text = CAPSULE_HOLD_INFO[hold_g]
        if getattr(controller, "_hold_fired", False):
            progress = 1.0
        else:
            try:
                progress = float(controller.hold_progress())
            except Exception:
                progress = 0.0
        return _cap(icon_key, text, max(0.0, min(1.0, progress)))

    sg = getattr(controller, "static_gesture", "None")
    if sg == "Pointing_Up":
        arrow_d = getattr(controller, "arrow_direction", None)
        icon_key, text = CAPSULE_POINTING_INFO.get(arrow_d, ("pointing_up", "食指指向"))
        return _cap(icon_key, text, None)
    if sg in CAPSULE_STATIC_INFO:
        icon_key, text = CAPSULE_STATIC_INFO[sg]
        if sg in MAPPABLE_GESTURES:
            # 4 个单次手势的动作名跟随当前映射（改绑后胶囊显示它现在触发的动作）
            _act = normalize_mapping(getattr(controller, "STATIC_CLICK", None)).get(sg, DEFAULT_MAPPING[sg])
            text = {"left": "左键单击", "right": "右键单击",
                    "double": "左键双击", "enter": "Enter 回车"}[_act]
        return _cap(icon_key, text, None)
    return _cap("ready", "等待手势", None)


def _enable_dpi_awareness():
    """让 OpenCV 窗口在缩放屏幕上按物理像素显示，避免文字发虚/窗口被系统拉伸。"""
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass


def _pin_window_topmost(title: str):
    """让指定标题的 OpenCV 窗口保持置顶。"""
    try:
        u = ctypes.windll.user32
        u.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
        u.FindWindowW.restype = wintypes.HWND
        u.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                                   ctypes.c_int, ctypes.c_int, wintypes.UINT]
        u.SetWindowPos.restype = wintypes.BOOL
        hwnd = u.FindWindowW(None, title)
        if hwnd:
            u.SetWindowPos(hwnd, wintypes.HWND(-1), 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010)
    except Exception:
        pass


def _pin_preview_topmost():
    """让预览窗保持置顶，避免滚动时激活目标窗口后把预览窗盖住。"""
    _pin_window_topmost(PREVIEW_TITLE)


def _window_exists(title: str) -> bool:
    """判断指定标题的 OpenCV 窗口当前是否存在（用于同步托盘菜单状态）。"""
    if os.name == "nt":
        try:
            u = ctypes.windll.user32
            u.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
            u.FindWindowW.restype = wintypes.HWND
            return bool(u.FindWindowW(None, title))
        except Exception:
            pass
    try:
        return cv2.getWindowProperty(title, cv2.WND_PROP_VISIBLE) >= 1
    except Exception:
        return False


def _position_windows(preview_visible: bool, panel_visible: bool,
                      preview_w: int, screen_w: int, screen_h: int,
                      mapping_visible: bool = False):
    """按当前可见窗口排版并置顶（预览在左，控制面板在右，映射窗口再往右；放不下时居中）。"""
    px, py = 36, 70
    actual_pw = int(preview_w or 960)
    panel_w, panel_h = PANEL_W, PANEL_H
    map_w, map_h = MAP_W, MAP_H
    try:
        if preview_visible:
            _, _, rw, _ = cv2.getWindowImageRect(PREVIEW_TITLE)
            if rw > 0:
                actual_pw = int(rw)
    except Exception:
        pass
    try:
        if panel_visible:
            _, _, rw, rh = cv2.getWindowImageRect(PANEL_TITLE)
            if rw > 0 and rh > 0:
                panel_w, panel_h = int(rw), int(rh)
    except Exception:
        pass
    try:
        if mapping_visible:
            _, _, rw, rh = cv2.getWindowImageRect(MAPPING_TITLE)
            if rw > 0 and rh > 0:
                map_w, map_h = int(rw), int(rh)
    except Exception:
        pass
    if preview_visible:
        try:
            cv2.moveWindow(PREVIEW_TITLE, px, py)
        except Exception:
            pass
        _pin_preview_topmost()
    panel_x = None
    if panel_visible:
        panel_y = max(12, min(py, screen_h - panel_h - 56))
        if preview_visible:
            panel_x = px + actual_pw + 24
            if panel_x + panel_w > screen_w - 12:
                panel_x = max(12, screen_w - panel_w - 16)
        else:
            panel_x = max(12, (screen_w - panel_w) // 2)
        try:
            cv2.moveWindow(PANEL_TITLE, panel_x, panel_y)
        except Exception:
            pass
        _pin_window_topmost(PANEL_TITLE)
    if mapping_visible:
        map_y = max(12, min(py, screen_h - map_h - 56))
        if panel_visible and panel_x is not None and panel_x + panel_w + 24 + map_w <= screen_w - 12:
            map_x = panel_x + panel_w + 24
        elif (not panel_visible) and preview_visible and px + actual_pw + 24 + map_w <= screen_w - 12:
            map_x = px + actual_pw + 24
        else:
            # 屏幕放不下三列：居中显示（可自行拖动/缩放窗口）
            map_x = max(12, (screen_w - map_w) // 2)
            map_y = max(12, (screen_h - map_h) // 2 - 40)
        try:
            cv2.moveWindow(MAPPING_TITLE, map_x, map_y)
        except Exception:
            pass
        _pin_window_topmost(MAPPING_TITLE)


def _make_paused_frame(base_bgr):
    """取消接管后预览窗的静态底图（压暗；状态文字由 HUD 胶囊绘制）。"""
    if base_bgr is None:
        return np.full((540, 960, 3), (18, 16, 14), dtype=np.uint8)
    return (base_bgr.astype(np.float32) * 0.30).astype(np.uint8)


def run(args):
    # 单实例保护：正常 GUI/托盘模式只允许一个实例接管摄像头与鼠标；第二实例唤起首实例设置面板后退出
    inst_lock = None
    _show_requested = threading.Event()
    if not bool(getattr(args, "no_show", False)) and os.name == "nt":
        allow_multi = (bool(getattr(args, "allow_multiple", False))
                       or os.environ.get("QUICKFINGER_ALLOW_MULTIPLE") == "1")
        if not allow_multi:
            inst_lock = SingleInstanceLock()
            if not inst_lock.acquire():
                is_startup_launch = bool(getattr(args, "startup", False))
                if not is_startup_launch:
                    inst_lock.signal_show_existing()
                inst_lock.close()
                print("QuickFinger 已在运行，" + (
                    "开机自启动静默退出" if is_startup_launch
                    else "已唤起现有实例（--allow-multiple 可强制多开）"), flush=True)
                return None
            inst_lock.start_listener(lambda: _show_requested.set())

    src = args.source
    is_camera = src.isdigit()

    def _open_camera():
        """打开摄像头（1280x720）；失败返回 None。取消接管后再恢复接管时复用同一入口。"""
        c = cv2.VideoCapture(int(src))
        if not c.isOpened():
            c.release()
            c = cv2.VideoCapture(int(src), cv2.CAP_DSHOW)
        c.set(cv2.CAP_PROP_FRAME_WIDTH, 1280)
        c.set(cv2.CAP_PROP_FRAME_HEIGHT, 720)
        if not c.isOpened():
            c.release()
            return None
        return c

    cam_guard = CameraGuard() if is_camera else None
    if is_camera:
        cap = _open_camera()
        src_fps = 30.0
        if cap is None:
            # 启动时摄像头被占用/未插好/驱动异常：不抛异常闪退，进入后台自动重连
            cam_guard.mark_offline(time.monotonic(), delay_s=1.0)
            print(f"CAMERA -> 启动时无法打开摄像头 {src}，程序保持驻留并自动重连", flush=True)
    else:
        cap = cv2.VideoCapture(src)
        src_fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
        if src_fps <= 1 or src_fps > 240:
            src_fps = 30.0
        if cap is None:
            raise RuntimeError(f"无法打开输入源：{src}")

    # 加载持久化用户设置（控制面板滑块/开关），优先级：显式 CLI > 设置文件 > 默认值
    settings_path = getattr(args, "settings", None) or os.path.join(OUTPUTS, "user_settings.json")
    if not os.path.isabs(settings_path):
        settings_path = os.path.join(ROOT, settings_path)
    settings = UserSettings(settings_path)

    def _eff(arg_val, key):
        if arg_val is not None:
            settings.set(key, arg_val)
        return settings.get(key)

    eff_gain = _eff(getattr(args, "gain", None), "gain")
    eff_deadzone = _eff(getattr(args, "deadzone", None), "deadzone")
    eff_smooth = _eff(getattr(args, "smooth", None), "smooth")
    eff_jitter = _eff(getattr(args, "jitter", None), "jitter")
    eff_accel = _eff(getattr(args, "accel", None), "accel")
    eff_swipe_min = _eff(getattr(args, "swipe_min", None), "swipe_min_dist")
    eff_swipe_steps = _eff(getattr(args, "swipe_steps", None), "swipe_steps")
    eff_swipe_repeat = _eff(getattr(args, "swipe_repeat", None), "swipe_repeat_s")

    if args.control:
        backend = WinMouseBackend(debug=args.debug_metrics)
    else:
        sw, sh = get_screen_size()
        backend = DryRunBackend(sw, sh)
    # 真实接管运行时可从托盘右键“取消接管 / 恢复接管”；纯模拟（DryRunBackend）不支持切换
    # 接管状态持久化：仅对真实接管 + 摄像头场景持久化（重启/更新重启后保持用户上次选择），
    # 离线视频与 --no-control 模拟测试不读写持久化状态，避免互相污染。
    runtime_state_path = getattr(args, "runtime_state", None) or os.path.join(OUTPUTS, "runtime_state.json")
    if not os.path.isabs(runtime_state_path):
        runtime_state_path = os.path.join(ROOT, runtime_state_path)
    control_toggleable = callable(getattr(backend, "set_takeover", None))
    persist_takeover = bool(args.control and is_camera and control_toggleable)
    control_live = (load_takeover_enabled(runtime_state_path)
                    if persist_takeover else bool(args.control))
    if persist_takeover:
        save_takeover_enabled(runtime_state_path, control_live)

    controller = DynamicMouseController(
        backend, backend.screen_w, backend.screen_h,
        gain=eff_gain, deadzone=eff_deadzone, smooth=eff_smooth, jitter=eff_jitter,
        accel=eff_accel,
        swipe_min_dist=eff_swipe_min, swipe_steps=eff_swipe_steps,
        swipe_repeat_s=eff_swipe_repeat,
    )
    controller.CLICK_COOLDOWN_S = float(settings.get("click_cooldown_s"))
    controller.OPEN_PALM_HOLD_S = float(settings.get("win_tab_hold_s"))
    controller.CLOSED_FIST_HOLD_S = float(settings.get("win_d_hold_s"))
    controller.FOUR_FINGERS_HOLD_S = float(settings.get("voice_hold_s"))
    controller.FIVE_PINCH_ENABLED = bool(settings.get("five_pinch_enabled"))
    controller.VOLUME_SPEED = float(settings.get("volume_speed"))
    controller.VOLUME_TICK_INTERVAL = controller.VOLUME_TICK_INTERVAL_BASE / max(0.1, controller.VOLUME_SPEED)
    controller.BRIGHTNESS_SPEED = float(settings.get("brightness_speed"))
    controller.BRIGHTNESS_TICK_INTERVAL = controller.BRIGHTNESS_TICK_INTERVAL_BASE / max(0.1, controller.BRIGHTNESS_SPEED)
    controller.ZOOM_SPEED = float(settings.get("zoom_speed"))
    controller.ZOOM_TICK_INTERVAL = controller.ZOOM_TICK_INTERVAL_BASE / max(0.1, controller.ZOOM_SPEED)
    controller.VOLUME_INVERT = bool(settings.get("volume_invert"))
    controller.ui_lang = normalize_lang(settings.get("language"))
    controller.STATIC_CLICK = normalize_mapping(settings.get("mapping"))
    # 自定义手势运行时：模板存用户数据目录（打包版 %APPDATA%/QuickFinger，源码版 outputs/）
    custom_gestures_path = getattr(args, "custom_gestures", None) or os.path.join(OUTPUTS, "custom_gestures.json")
    if not os.path.isabs(custom_gestures_path):
        custom_gestures_path = os.path.join(ROOT, custom_gestures_path)
    controller.custom_runtime = CustomGestureRuntime(custom_gestures_path)
    if persist_takeover and not control_live:
        # 用户上次退出/更新前选择了“取消接管”：本次启动同样保持取消接管
        controller.set_takeover(False, 0.0)
    if getattr(args, "no_five_pinch", False):
        controller.FIVE_PINCH_ENABLED = False
        settings.set("five_pinch_enabled", False)

    # 个人化自适应（Victory 几何阈值学习/校准），持久化到 outputs/personal_tuning.json
    tuning_path = getattr(args, "personal_tuning", None) or os.path.join(OUTPUTS, "personal_tuning.json")
    if not os.path.isabs(tuning_path):
        tuning_path = os.path.join(ROOT, tuning_path)
    tuner = VictoryPersonalTuner(tuning_path, defaults=controller.base_victory_thresholds())
    if getattr(args, "no_adaptive", False):
        tuner.set_enabled(False, save=False)
    controller.adaptive_tuner = tuner
    controller.set_victory_thresholds(tuner.controller_thresholds())

    model_path = args.model if os.path.isabs(args.model) else os.path.join(ROOT, args.model)
    state = rs.StreamState()
    options = vision.GestureRecognizerOptions(
        base_options=mp_tasks.BaseOptions(model_asset_path=model_path),
        running_mode=vision.RunningMode.LIVE_STREAM,
        num_hands=1,
        min_hand_detection_confidence=0.5,
        min_hand_presence_confidence=0.5,
        result_callback=rs.make_callback(state),
    )

    save_path = None
    raw_path = None
    if args.save and not args.no_save:
        save_path = args.save if os.path.isabs(args.save) else os.path.join(ROOT, args.save)
        os.makedirs(os.path.dirname(save_path), exist_ok=True)
        raw_path = save_path + ".raw.mp4"
    out_fps = src_fps if not is_camera else 30.0

    writer = None
    out_size = None
    show = not args.no_show
    if show:
        _enable_dpi_awareness()
        if os.name == "nt":
            set_process_app_user_model_id()

    # 系统托盘：摄像头模式默认“只驻留托盘、桌面不弹任何窗口”；离线视频默认保持旧行为
    args_tray = bool(getattr(args, "tray", False))
    args_no_tray = bool(getattr(args, "no_tray", False))
    tray_enabled = bool(show and not args_no_tray and os.name == "nt"
                        and (is_camera or args_tray))
    if tray_enabled:
        # 托盘模式下启动时桌面不显示任何窗口；可用 --panel / --preview 显式指定初始显示
        preview_visible = bool(getattr(args, "preview", False))
        want_panel = bool(getattr(args, "panel", False) and not getattr(args, "no_panel", False))
    else:
        preview_visible = bool(show)
        # 旧窗口行为：显式 --panel 或摄像头模式默认显示控制面板；离线视频默认不显示
        want_panel = bool(show and (getattr(args, "panel", False)
                                    or (is_camera and not getattr(args, "no_panel", False))))
    if getattr(args, "startup", False):
        # 开机自启动入口：强制静默进托盘，不弹任何桌面窗口
        preview_visible = False
        want_panel = False

    updater = UpdateManager() if show else None
    if updater is not None:
        try:
            from updater import sync_installer_metadata
            sync_installer_metadata()   # 自更新只换 exe 不走安装包：同步「应用和功能」里的版本号显示
        except Exception:
            pass
    panel = ControlPanel(controller, settings, tuner, control_enabled=control_live,
                         updater=updater) if show else None
    panel_visible = bool(want_panel and panel is not None)
    # 修改映射窗口：只在托盘菜单「修改映射…」/ 收起时开关，默认不显示
    mapping_panel = MappingPanel(controller, settings,
                                 icon_dir=os.path.join(ASSETS, "gesture_icons")) if show else None
    mapping_visible = False
    preview_pinned = False
    panel_pinned = False
    mapping_pinned = False
    # 是否已经由 cv2.imshow 真正创建过窗口：用于先检测“点 X 关闭”再决定是否渲染，
    # 避免窗口已关闭时仍多渲染一帧（甚至被 imshow 重新建出来）。
    preview_window_live = False
    ui_state = {"guide": False, "size": (int(out_size[0]) if out_size else 960,
                                         int(out_size[1]) if out_size else 540)}

    def _preview_mouse_cb(event, x, y, flags, param=None):
        if event == cv2.EVENT_LBUTTONDOWN:
            fw, fh = ui_state.get("size", (960, 540))
            bx0, by0, bx1, by1 = _hud_guide_btn_rect(fw, fh)
            if bx0 <= x <= bx1 and by0 <= y <= by1:
                ui_state["guide"] = not ui_state["guide"]

    def _show_preview_image(img):
        """以可调整大小的 WINDOW_NORMAL 显示预览；窗口不存在时自动重建。"""
        if not _window_exists(PREVIEW_TITLE):
            cv2.namedWindow(PREVIEW_TITLE, cv2.WINDOW_NORMAL)
            cv2.resizeWindow(PREVIEW_TITLE, int(out_size[0]) if out_size else 960,
                             int(out_size[1]) if out_size else 540)
            cv2.setMouseCallback(PREVIEW_TITLE, _preview_mouse_cb)
        ui_state["size"] = (int(img.shape[1]), int(img.shape[0]))
        cv2.imshow(PREVIEW_TITLE, img)
    panel_window_live = False
    mapping_window_live = False
    # OpenCV 窗口默认使用 HighGUI 图标；每个新窗口首次显示后写入 QuickFinger 应用图标
    preview_icon_applied = False
    panel_icon_applied = False
    mapping_icon_applied = False
    # 仅在窗口真正可见时才渲染/绘制（写入统计，便于验证后台没有空转渲染）
    preview_render_frames = 0
    panel_render_frames = 0
    mapping_render_frames = 0
    needs_position = bool(preview_visible or panel_visible)
    tray_state = None
    tray = None
    tray_started = False
    if tray_enabled:
        tray_state = TrayState(control_enabled=control_live,
                               control_toggleable=control_toggleable)
        tray_state.set_language(normalize_lang(settings.get("language")))
        tray_state.set_panel_visible(panel_visible)
        tray_state.set_preview_visible(preview_visible)
        tray_state.set_mapping_visible(mapping_visible)
        if updater is not None:
            _usnap = updater.snapshot()
            tray_state.set_update_info(tr_updater(_usnap.get("menu_label", "检查更新"),
                                                  settings.get("language")),
                                       bool(_usnap.get("busy", False))
                                       and _usnap.get("primary_action") != "cancel_download")
        tray = TrayApp(tray_state, icon_path=APP_ICON_PATH)
        try:
            tray_started = tray.start()
        except Exception as exc:
            print("TRAY   -> 系统托盘启动异常：", exc)
            tray_started = False
        if not tray_started:
            err = getattr(tray, "error", None) if tray is not None else None
            print("TRAY   -> 系统托盘启动失败，回退为普通窗口模式", err or "")
            tray = None
            tray_state = None
            tray_enabled = False
            # 回退：恢复与旧行为一致（显示预览；摄像头模式显示面板）
            preview_visible = bool(show)
            if panel is not None and not getattr(args, "no_panel", False) and (
                    getattr(args, "panel", False) or is_camera):
                panel_visible = True
            needs_position = bool(preview_visible or panel_visible)
        else:
            print("TRAY   -> 已驻留系统托盘（右键菜单可打开设置面板 / 实时预览 / 退出）")
    if panel is not None and panel_visible:
        try:
            panel.open_window()
            panel.render(force=True)
            panel_icon_applied = apply_window_icon(PANEL_TITLE, APP_ICON_PATH)
        except Exception as exc:
            print("PANEL  -> 控制面板打开失败：", exc)
            panel_visible = False
            if tray_state is not None:
                tray_state.set_panel_visible(False)
    # 托盘桌面模式启动后在后台检查最新版；常驻期间每 AUTO_UPDATE_INTERVAL_S 复检；--no-update-check 关闭
    _last_auto_update_check = time.monotonic()
    _last_up_notify_sig = None
    _last_up_state = [None]
    if tray_enabled and updater is not None and not getattr(args, "no_update_check", False):
        updater.start_check()
    # 悬浮胶囊：默认关闭，在控制面板「悬浮胶囊」开关开启；延迟到开启时才创建窗口线程
    capsule = None
    if show and os.name == "nt":
        capsule = FloatingCapsule(os.path.join(ASSETS, "gesture_icons"))
    capsule_used = False

    frame_idx = 0
    last_ts = -1
    last_latency = 0.0
    fps_ema = src_fps
    last_wall = time.perf_counter()
    start = time.perf_counter()
    latest_info = None
    last_frame_bgr = None      # 最近一帧画面：取消接管时用来生成预览窗的“已关闭”占位图
    paused_frame = None        # 取消接管期间预览窗显示的静态占位帧（恢复接管时清空）

    print(f"DYNAMIC CONTROL | source={src} | control={'ON' if control_live else 'DRY-RUN'} | "
          f"screen={backend.screen_w}x{backend.screen_h} | fps={out_fps:.1f} | "
          f"fallback={'OFF' if args.no_detect_fallback else 'ON'} | "
          f"six_zoom={'OFF' if not controller.SIX_UP_GATE_ENABLED else 'ON'} | "
          f"five_pinch={'OFF' if not controller.FIVE_PINCH_ENABLED else 'ON'} | "
          f"tray={'ON' if tray_started else 'OFF'} | "
          f"capsule={'ON' if settings.get('capsule_enabled') else 'OFF'} | save={save_path}")

    t_loop0 = None
    t_loop1 = None
    # 注：mediapipe 1.5.0 的 LIVE_STREAM recognizer.close() 在 Windows 上会阻塞约 42 秒，
    # 因此不使用 with / close()，保存完结果后用 os._exit(0) 直接退出进程。
    recognizer = vision.GestureRecognizer.create_from_options(options)
    fallback = None
    if not args.no_detect_fallback:
        fallback = FallbackHandDetector(model_path)
    last_hand_wall = -1e9
    last_fallback_probe_wall = -1e9
    t_loop0 = time.perf_counter()
    cam_offline_notified = False
    cam_open_q = queue.Queue(maxsize=1)
    cam_open_busy = threading.Event()

    def _request_camera_reopen() -> bool:
        """非阻塞发起一次后台摄像头重连；上一次后台重连未结束时直接跳过，主线程 UI/托盘永不卡死。"""
        if cam_open_busy.is_set():
            return False
        cam_open_busy.set()

        def _worker():
            c = None
            try:
                c = _open_camera()
            except Exception:
                c = None
            try:
                cam_open_q.put_nowait(c)
            except queue.Full:
                if c is not None:
                    try:
                        c.release()
                    except Exception:
                        pass
            finally:
                cam_open_busy.clear()

        threading.Thread(target=_worker, name="QuickFingerCameraReopen", daemon=True).start()
        return True

    def _poll_cam_reopen(current_cap, allow_assign: bool):
        """非阻塞收取后台重连结果；不需要摄像头（如取消接管中）时立即释放多余句柄并推进退避。"""
        try:
            new_cap = cam_open_q.get_nowait()
        except queue.Empty:
            return current_cap
        if new_cap is not None:
            if allow_assign and current_cap is None:
                current_cap = new_cap
                print("CAMERA -> 后台线程已成功打开摄像头句柄，等待有效画面…", flush=True)
            else:
                try:
                    new_cap.release()
                except Exception:
                    pass
        elif current_cap is None and cam_guard is not None and allow_assign:
            delay_s = cam_guard.on_attempt_failed(time.monotonic())
            print(f"CAMERA -> 后台重连尝试未成功，{delay_s:.0f}s 后重试", flush=True)
        return current_cap

    def _camera_offline_tick() -> bool:
        """摄像头掉线/重连期间的一帧：不推理、不触发手势，照常维护窗口与托盘响应。

        返回 True 表示用户请求退出（q/Esc）或到达 --duration 时限，主循环应 break。
        """
        nonlocal preview_window_live, panel_window_live, mapping_window_live
        nonlocal preview_icon_applied, panel_icon_applied, mapping_icon_applied
        nonlocal preview_render_frames, panel_render_frames, mapping_render_frames
        nonlocal needs_position, preview_pinned, panel_pinned, mapping_pinned
        nonlocal panel_visible

        lang = normalize_lang(settings.get("language"))
        controller.last_landmarks = None
        controller.camera_active = False
        if show:
            if preview_visible:
                base = _make_paused_frame(last_frame_bgr)
                pil_im = Image.fromarray(cv2.cvtColor(base, cv2.COLOR_BGR2RGB))
                dr = ImageDraw.Draw(pil_im)
                iw, ih = pil_im.size
                f1, f2 = rs.font(rs.FONT_BOLD, 24), rs.font(rs.FONT_REG, 18)
                t1, t2 = tr("摄像头连接中断", lang), tr("正在后台自动重连摄像头…", lang)
                b1, b2 = dr.textbbox((0, 0), t1, font=f1), dr.textbbox((0, 0), t2, font=f2)
                w1, w2 = b1[2] - b1[0], b2[2] - b2[0]
                bw = max(w1, w2) + 56
                bx0, by0 = (iw - bw) // 2, int(ih * 0.36)
                dr.rounded_rectangle((bx0, by0, bx0 + bw, by0 + 88), radius=14,
                                     fill=(22, 22, 22), outline=(100, 100, 100), width=2)
                dr.text(((iw - w1) // 2 - b1[0], by0 + 14), t1, font=f1, fill=(238, 238, 238))
                dr.text(((iw - w2) // 2 - b2[0], by0 + 50), t2, font=f2, fill=(186, 186, 186))
                cam_view = cv2.cvtColor(np.array(pil_im), cv2.COLOR_RGB2BGR)
                _show_preview_image(annotate_dynamic(
                    cam_view, None, controller, frame_idx, fps_ema,
                    0.0, False, show_guide=ui_state["guide"], lang=lang))
                preview_window_live = True
                preview_render_frames += 1
                if not preview_icon_applied:
                    preview_icon_applied = apply_window_icon(PREVIEW_TITLE, APP_ICON_PATH)
            if panel is not None and panel_visible:
                cv2.imshow(PANEL_TITLE, panel.render())
                panel_window_live = True
                panel_render_frames += 1
                if not panel_icon_applied:
                    panel_icon_applied = apply_window_icon(PANEL_TITLE, APP_ICON_PATH)
            if mapping_panel is not None and mapping_visible:
                cv2.imshow(MAPPING_TITLE, mapping_panel.render())
                mapping_window_live = True
                mapping_render_frames += 1
                if not mapping_icon_applied:
                    mapping_icon_applied = apply_window_icon(MAPPING_TITLE, APP_ICON_PATH)
            active_windows = bool(preview_visible or (panel is not None and panel_visible)
                                  or (mapping_panel is not None and mapping_visible))
            key = 0xFF
            if active_windows:
                if needs_position:
                    sw, sh = get_screen_size()
                    pw = int(out_size[0]) if out_size else args.max_width
                    _position_windows(preview_visible, panel is not None and panel_visible,
                                      pw, sw, sh,
                                      mapping_visible=bool(mapping_panel is not None and mapping_visible))
                    needs_position = False
                    preview_pinned = bool(preview_visible)
                    panel_pinned = bool(panel is not None and panel_visible)
                    mapping_pinned = bool(mapping_panel is not None and mapping_visible)
                else:
                    if preview_visible and not preview_pinned:
                        _pin_preview_topmost()
                        preview_pinned = True
                    if panel is not None and panel_visible and not panel_pinned:
                        _pin_window_topmost(PANEL_TITLE)
                        panel_pinned = True
                    if mapping_panel is not None and mapping_visible and not mapping_pinned:
                        _pin_window_topmost(MAPPING_TITLE)
                        mapping_pinned = True
                key = cv2.waitKey(30) & 0xFF
            else:
                time.sleep(0.05)
            if key in (ord("q"), 27):
                return True
            if key in (ord("h"), ord("H")) and preview_visible:
                ui_state["guide"] = not ui_state["guide"]
            if key in (ord("c"), ord("C")) and panel is not None:
                panel_visible = not panel_visible
                if panel_visible:
                    try:
                        panel.open_window()
                        panel.render(force=True)
                        panel_pinned = False
                        panel_window_live = False
                        panel_icon_applied = False
                        needs_position = True
                    except Exception:
                        panel_visible = False
                else:
                    try:
                        cv2.destroyWindow(PANEL_TITLE)
                    except Exception:
                        pass
                    panel_pinned = False
                    panel_window_live = False
                    panel_icon_applied = False
                if tray_state is not None:
                    tray_state.set_panel_visible(panel_visible)
        else:
            time.sleep(0.05)
        if is_camera and args.duration and (time.perf_counter() - start) >= args.duration:
            return True
        return False

    boot_notified = False
    try:
        while True:
            # 自更新健康检查回执：主循环真正跑起来后立刻回写一次性令牌，避免模态框挂起被误判为启动成功
            if not boot_notified:
                boot_notified = True
                try:
                    notify_update_boot_ok()
                except Exception:
                    pass
            # ---- 同步用户直接点窗口 X 关闭的状态 ----
            # 先检测窗口是否仍在，再决定本帧要不要渲染预览/面板；
            # 关闭后立即把 visible 置 False，后续帧不会继续绘制，也不会把窗口重新显示出来。
            if show:
                if (preview_visible and preview_window_live
                        and not _window_exists(PREVIEW_TITLE)):
                    preview_visible = False
                    preview_pinned = False
                    preview_window_live = False
                    preview_icon_applied = False
                    try:
                        cv2.destroyWindow(PREVIEW_TITLE)
                    except Exception:
                        pass
                    if tray_state is not None:
                        tray_state.set_preview_visible(False)
                if (panel is not None and panel_visible and panel_window_live
                        and not _window_exists(PANEL_TITLE)):
                    panel_visible = False
                    panel_pinned = False
                    panel_window_live = False
                    panel_icon_applied = False
                    try:
                        cv2.destroyWindow(PANEL_TITLE)
                    except Exception:
                        pass
                    if tray_state is not None:
                        tray_state.set_panel_visible(False)
                if (mapping_panel is not None and mapping_visible and mapping_window_live
                        and not _window_exists(MAPPING_TITLE)):
                    mapping_visible = False
                    mapping_pinned = False
                    mapping_window_live = False
                    mapping_icon_applied = False
                    try:
                        cv2.destroyWindow(MAPPING_TITLE)
                    except Exception:
                        pass
                    if tray_state is not None:
                        tray_state.set_mapping_visible(False)

            # ---- 同步托盘里的更新状态/菜单文案（跟随界面语言） ----
            if tray_state is not None:
                _lang = normalize_lang(settings.get("language"))
                if tray_state.set_language(_lang) and tray is not None:
                    tray.refresh_tip()
                if updater is not None:
                    _usnap = updater.snapshot()
                    tray_state.set_update_info(tr_updater(_usnap.get("menu_label", "检查更新"), _lang),
                                               bool(_usnap.get("busy", False))
                                               and _usnap.get("primary_action") != "cancel_download")
                    # 常驻托盘定时复检（每 6 小时一次）
                    if (not getattr(args, "no_update_check", False)
                            and time.monotonic() - _last_auto_update_check >= AUTO_UPDATE_INTERVAL_S):
                        _last_auto_update_check = time.monotonic()
                        updater.start_check()
                    # 更新状态变化时发送气泡通知（发现新版 / 下载完成 / 更新失败原因）
                    if tray is not None and tray_started:
                        _cur_st = _usnap.get("state")
                        _sig = (_cur_st, _usnap.get("latest_version"), _usnap.get("error"))
                        if _sig != _last_up_notify_sig:
                            _prev_st = _last_up_state[0]
                            _last_up_notify_sig = _sig
                            _last_up_state[0] = _cur_st
                            try:
                                if _cur_st == "available" and _usnap.get("asset_url"):
                                    _v = display_version(_usnap.get("latest_version") or "")
                                    tray.notify(tr("QuickFinger 更新", _lang),
                                                tr_updater(f"发现新版本 {_v} · 下载并安装", _lang))
                                elif _cur_st == "ready" and _prev_st == "downloading":
                                    _v = display_version(_usnap.get("latest_version") or "")
                                    _done_txt = (f"更新包 {_v} 已下载，可安装并重启"
                                                 if updater.can_self_update else
                                                 f"更新包 {_v} 已下载（源码模式请使用发布版手动替换）")
                                    tray.notify(tr("QuickFinger 更新", _lang),
                                                tr_updater(_done_txt, _lang))
                                elif _cur_st == "error" and (
                                        _prev_st in (None, "downloading", "checking",
                                                     "installing", "ready")):
                                    _err_txt = str(_usnap.get("error") or _usnap.get("message") or "")
                                    tray.notify(tr("QuickFinger 更新", _lang),
                                                tr_updater(_err_txt, _lang), is_error=True)
                            except Exception:
                                pass

            # 第二实例启动时请求打开设置面板（统一在主线程创建/显示 OpenCV 窗口）
            if _show_requested.is_set():
                _show_requested.clear()
                if panel is not None and not panel_visible:
                    panel_visible = True
                    try:
                        panel.open_window()
                        panel.render(force=True)
                        panel_pinned = False
                        panel_window_live = False
                        panel_icon_applied = False
                        needs_position = True
                    except Exception as exc:
                        print("PANEL  -> 控制面板显示失败：", exc)
                        panel_visible = False
                        panel_window_live = False
                    if tray_state is not None:
                        tray_state.set_panel_visible(panel_visible)

            # ---- 托盘菜单动作（主线程统一开关窗口/退出） ----
            if tray is not None:
                quit_now = False
                for action in tray.poll_actions():
                    if action == "quit":
                        quit_now = True
                    elif action == "toggle_panel":
                        if panel is None:
                            continue
                        panel_visible = not panel_visible
                        if panel_visible:
                            try:
                                panel.open_window()
                                panel.render(force=True)
                                panel_pinned = False
                                panel_window_live = False   # 等本帧 imshow 后再标记为已显示
                                panel_icon_applied = False
                                needs_position = True
                            except Exception as exc:
                                print("PANEL  -> 控制面板显示失败：", exc)
                                panel_visible = False
                                panel_window_live = False
                                panel_icon_applied = False
                        else:
                            try:
                                cv2.destroyWindow(PANEL_TITLE)
                            except Exception:
                                pass
                            panel_pinned = False
                            panel_window_live = False
                            panel_icon_applied = False
                        if tray_state is not None:
                            tray_state.set_panel_visible(panel_visible)
                    elif action == "toggle_preview":
                        preview_visible = not preview_visible
                        if preview_visible:
                            preview_pinned = False
                            preview_window_live = False   # 等本帧 imshow 后再标记为已显示
                            preview_icon_applied = False
                            needs_position = True
                        else:
                            try:
                                cv2.destroyWindow(PREVIEW_TITLE)
                            except Exception:
                                pass
                            preview_pinned = False
                            preview_window_live = False
                            preview_icon_applied = False
                        if tray_state is not None:
                            tray_state.set_preview_visible(preview_visible)
                    elif action == "toggle_mapping":
                        if mapping_panel is None:
                            continue
                        mapping_visible = not mapping_visible
                        if mapping_visible:
                            try:
                                mapping_panel.open_window()
                                mapping_panel.render(force=True)
                                mapping_pinned = False
                                mapping_window_live = False   # 等本帧 imshow 后再标记为已显示
                                mapping_icon_applied = False
                                needs_position = True
                            except Exception as exc:
                                print("MAPPING-> 映射窗口显示失败：", exc)
                                mapping_visible = False
                                mapping_window_live = False
                                mapping_icon_applied = False
                        else:
                            try:
                                cv2.destroyWindow(MAPPING_TITLE)
                            except Exception:
                                pass
                            mapping_pinned = False
                            mapping_window_live = False
                            mapping_icon_applied = False
                        if tray_state is not None:
                            tray_state.set_mapping_visible(mapping_visible)
                    elif action == "toggle_control":
                        if not control_toggleable:
                            continue
                        want_control = not control_live
                        try:
                            controller.set_takeover(want_control, controller.clock)
                        except Exception as exc:
                            print("CONTROL-> 切换接管失败：", exc, flush=True)
                            continue
                        control_live = want_control
                        if persist_takeover:
                            save_takeover_enabled(runtime_state_path, control_live)
                        if not control_live:
                            # 取消接管：直接释放摄像头，主循环进入低占空比等待（不采集、不推理，省电省 CPU）
                            if is_camera and cap is not None:
                                try:
                                    cap.release()
                                except Exception:
                                    pass
                                cap = None
                                with state.cond:
                                    state.results_by_ts.clear()
                                    state.sent_at.clear()
                                    state.latest = None
                                last_hand_wall = -1e9
                                last_fallback_probe_wall = -1e9
                                controller.last_landmarks = None
                                controller.camera_active = False
                                if cam_guard is not None:
                                    cam_guard.reset()
                                if paused_frame is None:
                                    paused_frame = _make_paused_frame(last_frame_bgr)
                                print("CAMERA -> 已释放摄像头（取消接管期间不采集、不推理）", flush=True)
                        else:
                            # 恢复接管：不在主线程同步打开摄像头（避免摄像头异常时卡死托盘与窗口）；
                            # 交给主循环既有的后台非阻塞重连流水线立即打开，打不开按退避自动重试。
                            if is_camera and cap is None:
                                controller.last_landmarks = None
                                controller.camera_active = False
                                paused_frame = _make_paused_frame(last_frame_bgr)
                                if cam_guard is not None:
                                    cam_guard.mark_offline(time.monotonic(), delay_s=0.0)
                                print("CAMERA -> 恢复接管，后台立即重新连接摄像头（不阻塞界面）", flush=True)
                        if panel is not None:
                            panel.control_enabled = control_live
                            panel._force_render = True
                        if tray_state is not None:
                            tray_state.set_control_enabled(control_live)
                        if capsule is not None and not control_live:
                            try:
                                capsule.hide()
                            except Exception:
                                pass
                        print("CONTROL-> " + (
                            "已取消接管（鼠标/键盘手势控制已暂停）" if not control_live
                            else "已恢复接管（手势控制已开启）"), flush=True)
                    elif action == "toggle_autostart":
                        _lang = normalize_lang(settings.get("language"))
                        try:
                            _cur_auto = autostart_mod.is_autostart_enabled()
                            _ok_auto, _err_auto = autostart_mod.set_autostart(not _cur_auto)
                            if _ok_auto:
                                if tray is not None and tray_started:
                                    tray.notify(tr("QuickFinger", _lang),
                                                tr("已开启开机自启动" if not _cur_auto else "已关闭开机自启动", _lang))
                                print("AUTOSTART-> " + ("已开启开机自启动" if not _cur_auto else "已关闭开机自启动"),
                                      flush=True)
                            else:
                                if tray is not None and tray_started:
                                    tray.notify(tr("QuickFinger", _lang),
                                                tr("开机自启动设置失败，请检查权限", _lang), is_error=True)
                                print("AUTOSTART-> 设置失败：" + str(_err_auto), flush=True)
                        except Exception as exc:
                            print("AUTOSTART-> 切换异常：", exc, flush=True)
                    elif action == "update_primary":
                        if updater is not None:
                            updater.primary_action()
                if not tray.is_alive():
                    # 托盘线程/图标异常消亡（含外部销毁隐藏窗口）：主程序同步退出，不留后台幽灵进程
                    quit_now = True
                if quit_now:
                    break

            # 安装并重启：主线程退出循环，保存统计后 os._exit(0)，由更新脚本等待退出并替换 exe
            if updater is not None and updater.consume_restart_request():
                break

            # ---- 已取消接管（摄像头模式）：摄像头已释放，不采集、不推理，低占空比等待 ----
            # 只轮询托盘动作（上面已处理）与窗口事件；恢复接管时重新打开摄像头再回到正常循环。
            if is_camera and args.control and not control_live:
                cap = _poll_cam_reopen(cap, allow_assign=False)
                controller.last_landmarks = None
                controller.camera_active = False
                if show:
                    if preview_visible and paused_frame is not None:
                        _show_preview_image(annotate_dynamic(
                                paused_frame, None, controller, frame_idx, fps_ema,
                                0.0, False, show_guide=ui_state["guide"],
                                lang=normalize_lang(settings.get("language"))))
                        preview_window_live = True
                        if not preview_icon_applied:
                            preview_icon_applied = apply_window_icon(PREVIEW_TITLE, APP_ICON_PATH)
                    if panel is not None and panel_visible:
                        cv2.imshow(PANEL_TITLE, panel.render())
                        panel_window_live = True
                        panel_render_frames += 1
                        if not panel_icon_applied:
                            panel_icon_applied = apply_window_icon(PANEL_TITLE, APP_ICON_PATH)
                    if mapping_panel is not None and mapping_visible:
                        cv2.imshow(MAPPING_TITLE, mapping_panel.render())
                        mapping_window_live = True
                        mapping_render_frames += 1
                        if not mapping_icon_applied:
                            mapping_icon_applied = apply_window_icon(MAPPING_TITLE, APP_ICON_PATH)
                    active_windows = bool(preview_visible or (panel is not None and panel_visible)
                                          or (mapping_panel is not None and mapping_visible))
                    key = 0xFF
                    if active_windows:
                        if needs_position:
                            sw, sh = get_screen_size()
                            pw = int(out_size[0]) if out_size else args.max_width
                            _position_windows(preview_visible, panel is not None and panel_visible,
                                              pw, sw, sh,
                                              mapping_visible=bool(mapping_panel is not None and mapping_visible))
                            needs_position = False
                            preview_pinned = bool(preview_visible)
                            panel_pinned = bool(panel is not None and panel_visible)
                            mapping_pinned = bool(mapping_panel is not None and mapping_visible)
                        else:
                            if preview_visible and not preview_pinned:
                                _pin_preview_topmost()
                                preview_pinned = True
                            if panel is not None and panel_visible and not panel_pinned:
                                _pin_window_topmost(PANEL_TITLE)
                                panel_pinned = True
                            if mapping_panel is not None and mapping_visible and not mapping_pinned:
                                _pin_window_topmost(MAPPING_TITLE)
                                mapping_pinned = True
                        key = cv2.waitKey(30) & 0xFF
                    else:
                        time.sleep(0.05)
                    if key in (ord("q"), 27):
                        break
                    if key in (ord("h"), ord("H")) and preview_visible:
                        ui_state["guide"] = not ui_state["guide"]
                    if key in (ord("c"), ord("C")) and panel is not None:
                        panel_visible = not panel_visible
                        if panel_visible:
                            try:
                                panel.open_window()
                                panel.render(force=True)
                                panel_pinned = False
                                panel_window_live = False
                                panel_icon_applied = False
                                needs_position = True
                            except Exception as exc:
                                print("PANEL  -> 显示失败：", exc)
                                panel_visible = False
                                panel_window_live = False
                                panel_icon_applied = False
                        else:
                            try:
                                cv2.destroyWindow(PANEL_TITLE)
                            except Exception:
                                pass
                            panel_pinned = False
                            panel_window_live = False
                            panel_icon_applied = False
                        if tray_state is not None:
                            tray_state.set_panel_visible(panel_visible)
                else:
                    time.sleep(0.05)
                if is_camera and args.duration and (time.perf_counter() - start) >= args.duration:
                    break
                continue

            if is_camera:
                now_cam = time.monotonic()
                # 收取后台重连结果（非阻塞）；无句柄且退避到点时发起下一次后台重连
                cap = _poll_cam_reopen(cap, allow_assign=True)
                if cap is None and cam_guard.should_attempt(now_cam):
                    _request_camera_reopen()
                if cap is None:
                    if not cam_offline_notified:
                        cam_offline_notified = True
                        if tray is not None and tray_started:
                            try:
                                _lang = normalize_lang(settings.get("language"))
                                tray.notify(tr("摄像头连接中断", _lang),
                                            tr("正在后台自动重连摄像头…", _lang), is_error=True)
                            except Exception:
                                pass
                    if capsule is not None:
                        try:
                            capsule.hide()
                        except Exception:
                            pass
                    if _camera_offline_tick():
                        break
                    continue

                ok, frame = cap.read()
                if not (ok and frame is not None):
                    # 读帧失败：宽限期内继续等待（不闪退），连续超宽限判掉线并释放设备重连
                    was_offline_before = bool(cam_guard.offline)
                    st_cam = cam_guard.note_frame_fail(now_cam)
                    controller.last_landmarks = None
                    controller.camera_active = False
                    if st_cam == "dropped":
                        if was_offline_before:
                            # 已在重连态中拿到的句柄仍读不出画面：按退避节奏重试，防高频开关句柄
                            cam_guard.on_attempt_failed(now_cam)
                        if cap is not None:
                            try:
                                cap.release()
                            except Exception:
                                pass
                            cap = None
                        with state.cond:
                            state.results_by_ts.clear()
                            state.sent_at.clear()
                            state.latest = None
                        last_hand_wall = -1e9
                        last_fallback_probe_wall = -1e9
                        paused_frame = _make_paused_frame(last_frame_bgr)
                        if not cam_offline_notified:
                            cam_offline_notified = True
                            if tray is not None and tray_started:
                                try:
                                    _lang = normalize_lang(settings.get("language"))
                                    tray.notify(tr("摄像头连接中断", _lang),
                                                tr("正在后台自动重连摄像头…", _lang), is_error=True)
                                except Exception:
                                    pass
                        if not was_offline_before:
                            print("CAMERA -> 连续读取失败判定摄像头掉线，已释放设备并后台重连", flush=True)
                        if capsule is not None:
                            try:
                                capsule.hide()
                            except Exception:
                                pass
                        if _camera_offline_tick():
                            break
                    else:
                        time.sleep(0.03)
                    if is_camera and args.duration and (time.perf_counter() - start) >= args.duration:
                        break
                    continue

                # 成功读到有效画面：若此前处于掉线状态则恢复并重置状态
                if cam_guard.note_frame_ok(now_cam):
                    with state.cond:
                        state.results_by_ts.clear()
                        state.sent_at.clear()
                        state.latest = None
                    latest_info = None
                    paused_frame = None
                    last_wall = time.perf_counter()
                    fps_ema = src_fps
                    last_hand_wall = -1e9
                    last_fallback_probe_wall = -1e9
                    try:
                        sync_fn = getattr(backend, "sync_cursor", None)
                        if callable(sync_fn):
                            sync_fn()
                        _bx, _by = getattr(backend, "x", None), getattr(backend, "y", None)
                        if _bx is not None and _by is not None:
                            controller.x, controller.y = float(_bx), float(_by)
                        controller._pinch_smooth = None
                        controller._pinch_applied = None
                        controller.pinch_anchor = None
                    except Exception:
                        pass
                    if cam_offline_notified and tray is not None and tray_started:
                        try:
                            _lang = normalize_lang(settings.get("language"))
                            tray.notify(tr("摄像头已恢复", _lang),
                                        tr("摄像头已重新连接，继续手势控制", _lang))
                        except Exception:
                            pass
                    cam_offline_notified = False
                    print("CAMERA -> 摄像头画面已恢复，继续手势控制", flush=True)
                else:
                    cam_offline_notified = False
                controller.camera_active = True
            else:
                ok, frame = cap.read()
                if not ok:
                    break
            # 镜像画面：手向右移动 -> 指针向右移动；手向上移动 -> 上滑
            frame = cv2.flip(frame, 1)
            h0, w0 = frame.shape[:2]
            if w0 > args.max_width:
                nh = int(round(h0 * args.max_width / w0))
                frame = cv2.resize(frame, (args.max_width, nh), interpolation=cv2.INTER_AREA)
            if frame_idx == 0:
                out_size = (frame.shape[1], frame.shape[0])
            controller.set_frame_size(frame.shape[1], frame.shape[0])
            last_frame_bgr = frame

            now = time.perf_counter()
            dt_wall = now - last_wall
            last_wall = now
            if dt_wall > 1e-4:
                fps_ema = 0.9 * fps_ema + 0.1 * (1.0 / dt_wall)

            if is_camera:
                ts = int((now - start) * 1000.0)
            else:
                ts = int(round(frame_idx * 1000.0 / out_fps))
            if ts <= last_ts:
                ts = last_ts + 1
            last_ts = ts

            rgb = np.ascontiguousarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
            mp_img = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb)
            with state.cond:
                state.sent_at[ts] = time.perf_counter()
            recognizer.recognize_async(mp_img, ts)

            fresh_info = False
            if is_camera:
                # 摄像头模式：不等本帧结果，把已到达的结果按时间顺序依次喂给 controller，
                # 让采集/绘制/预览与异步推理重叠；否则每帧等结果+绘制会把循环拖到 15~20 FPS，
                # 指针表现为“一卡一卡”。
                with state.cond:
                    ready_ts = sorted(state.results_by_ts)
                    ready = [state.results_by_ts.pop(k) for k in ready_ts]
                    if state.latencies:
                        last_latency = state.latencies[-1]
                for ri, rinfo in enumerate(ready):
                    rts = int(rinfo.get("ts", ts))
                    if rinfo.get("landmarks"):
                        last_hand_wall = time.perf_counter()
                    elif fallback is not None:
                        fb_now = time.perf_counter()
                        recent_hand = (fb_now - last_hand_wall) <= fallback.FALLBACK_KEEP_S
                        fb_info = None
                        if recent_hand:
                            # 主通路漏检期间：本批每个无手结果都用回退连续补齐，避免静态手势去抖被打断
                            fb_info = fallback.detect(
                                frame, rts, accept_pinch=bool(controller.volume_mode or controller.brightness_mode or controller.zoom_mode))
                        elif ri == len(ready) - 1:
                            idle_due = (fb_now - last_fallback_probe_wall) >= fallback.IDLE_PROBE_INTERVAL_S
                            if idle_due:
                                last_fallback_probe_wall = fb_now
                                fb_info = fallback.detect(
                                    frame, rts, max_tries=len(fallback.ROTATIONS),
                                    accept_pinch=bool(controller.volume_mode or controller.brightness_mode or controller.zoom_mode))
                        if fb_info is not None:
                            rinfo = fb_info
                            last_hand_wall = time.perf_counter()
                    controller.update(rinfo, rts)
                    latest_info = rinfo
                    fresh_info = True
                if not ready and state.latest is not None:
                    latest_info = state.latest   # 只给 HUD 显示，不重复 update
            else:
                timeout = 0.12
                deadline = time.perf_counter() + timeout
                with state.cond:
                    while ts not in state.results_by_ts:
                        rem = deadline - time.perf_counter()
                        if rem <= 0:
                            break
                        state.cond.wait(rem)
                    if ts in state.results_by_ts:
                        latest_info = state.results_by_ts.pop(ts)
                    elif state.latest is not None:
                        latest_info = state.latest
                    if state.latencies:
                        last_latency = state.latencies[-1]

                # 主通路没检出人手时的回退：最近看到过手时连续回退；手背朝镜头导致主通路一直漏检时，
                # 也按 IDLE_PROBE_INTERVAL_S 低频探测（四个旋转角度全试），命中后进入连续回退窗口。
                fb_now = time.perf_counter()
                if latest_info and latest_info.get("landmarks"):
                    last_hand_wall = fb_now
                elif fallback is not None:
                    recent_hand = (fb_now - last_hand_wall) <= fallback.FALLBACK_KEEP_S
                    idle_due = (fb_now - last_fallback_probe_wall) >= fallback.IDLE_PROBE_INTERVAL_S
                    if recent_hand or idle_due:
                        if not recent_hand:
                            last_fallback_probe_wall = fb_now
                        fb_info = fallback.detect(
                            frame, ts,
                            max_tries=None if recent_hand else len(fallback.ROTATIONS),
                            accept_pinch=bool(controller.volume_mode or controller.brightness_mode or controller.zoom_mode))
                        if fb_info is not None:
                            latest_info = fb_info
                            last_hand_wall = time.perf_counter()

                controller.update(latest_info, ts)
                fresh_info = True

            # ---- 悬浮胶囊（设置面板里开启，独立置顶透明窗口，不影响手势控制） ----
            if capsule is not None:
                cap_on = bool(settings.get("capsule_enabled")) and (control_live or not args.control)
                if cap_on:
                    if not capsule.is_started():
                        try:
                            started = capsule.start((int(settings.get("capsule_x")),
                                                     int(settings.get("capsule_y"))))
                        except Exception as exc:
                            started = False
                            print("CAPSULE-> 悬浮胶囊启动异常：", exc)
                        if not started:
                            print("CAPSULE-> 悬浮胶囊启动失败，已自动关闭开关：", capsule.error or "")
                            settings.set("capsule_enabled", False)
                            settings.save()
                            cap_on = False
                        else:
                            print("CAPSULE-> 悬浮胶囊已显示（设置面板里可开关 / 调大小 / 拖动）")
                            capsule_used = True
                    if cap_on:
                        cap_icon, cap_text, cap_progress = capsule_display_state(
                            controller, normalize_lang(settings.get("language")))
                        capsule.show(cap_icon, cap_text, cap_progress,
                                     float(settings.get("capsule_size")))
                else:
                    capsule.hide()
                # 用户拖动胶囊结束后保存位置，下次启动沿用
                moved = capsule.consume_position()
                if moved is not None:
                    settings.set("capsule_x", int(moved[0]))
                    settings.set("capsule_y", int(moved[1]))
                    settings.save()

            if args.debug_metrics and fresh_info and latest_info and latest_info.get("landmarks"):
                m = controller.metrics or {}
                keys = ("r4", "r8", "r12", "r16", "r20", "d48", "d48_iso", "sep", "sep_ratio", "ring_ratio")
                pos_txt = ""
                if controller.swipe_pos is not None:
                    pos_txt = (f" pos={controller.swipe_pos[0]:.3f},{controller.swipe_pos[1]:.3f}"
                               f" dir={controller._swipe_direction}")
                # 内置分类标签 + 置信度 + 点赞/倒赞几何指标 + 五指聚拢几何指标（排查/标定用）
                g_txt = (f" g={latest_info.get('gesture')} sc={float(latest_info.get('score', 0.0)):.2f}"
                         f" zmode={int(bool(getattr(controller, 'zoom_mode', False)))}"
                         f" drag={int(controller._drag_active)}")
                if latest_info.get("fallback_kind"):
                    g_txt += f" fb={latest_info.get('fallback_kind')}@{latest_info.get('fallback_rot')}"
                tm = controller.thumb_metrics
                if tm:
                    g_txt += " " + " ".join(f"th_{k}={float(v):.3f}" for k, v in tm.items())
                gm = controller.gather_metrics
                if gm:
                    g_txt += " " + " ".join(f"ga_{k}={float(v):.3f}" for k, v in gm.items())
                print(f"DBG t={int(round(controller.clock * 1000))} stable={controller.stable_pose} raw={controller.raw_pose} "
                      f"mid={int(bool(getattr(controller, '_middle_up_active', False)))} "
                      f"six={int(bool(getattr(controller, '_six_up_active', False)))} "
                      + " ".join(f"{k}={float(m.get(k, 0.0)):.3f}" for k in keys) + pos_txt + g_txt,
                      flush=True)

            frame_out = None
            if preview_visible:
                # 实时预览可见时才绘制预览帧；预览未打开时完全不调用 annotate_dynamic
                frame_out = annotate_dynamic(frame, latest_info, controller, frame_idx,
                                             fps_ema, last_latency, control_live,
                                             show_guide=bool(preview_visible and ui_state["guide"]),
                                             lang=normalize_lang(settings.get("language")))
                preview_render_frames += 1
            elif raw_path:
                # 仅当用户显式要求保存标注视频时才渲染输出帧（与预览窗口无关）
                frame_out = annotate_dynamic(frame, latest_info, controller, frame_idx,
                                             fps_ema, last_latency, control_live,
                                             lang=normalize_lang(settings.get("language")))

            if raw_path:
                if writer is None:
                    writer = cv2.VideoWriter(raw_path, cv2.VideoWriter_fourcc(*"mp4v"),
                                             out_fps, out_size)
                    if not writer.isOpened():
                        raise RuntimeError("VideoWriter 打开失败")
                writer.write(frame_out)

            if show:
                if preview_visible and frame_out is not None:
                    _show_preview_image(frame_out)
                    preview_window_live = True
                    if not preview_icon_applied:
                        preview_icon_applied = apply_window_icon(PREVIEW_TITLE, APP_ICON_PATH)
                if panel is not None and panel_visible:
                    cv2.imshow(PANEL_TITLE, panel.render())
                    panel_window_live = True
                    panel_render_frames += 1
                    if not panel_icon_applied:
                        panel_icon_applied = apply_window_icon(PANEL_TITLE, APP_ICON_PATH)
                if mapping_panel is not None and mapping_visible:
                    cv2.imshow(MAPPING_TITLE, mapping_panel.render())
                    mapping_window_live = True
                    mapping_render_frames += 1
                    if not mapping_icon_applied:
                        mapping_icon_applied = apply_window_icon(MAPPING_TITLE, APP_ICON_PATH)
                active_windows = bool(preview_visible or (panel is not None and panel_visible)
                                      or (mapping_panel is not None and mapping_visible))
                if active_windows:
                    if needs_position:
                        sw, sh = get_screen_size()
                        pw = int(out_size[0]) if out_size else args.max_width
                        _position_windows(preview_visible, panel is not None and panel_visible,
                                          pw, sw, sh,
                                          mapping_visible=bool(mapping_panel is not None and mapping_visible))
                        needs_position = False
                        preview_pinned = bool(preview_visible)
                        panel_pinned = bool(panel is not None and panel_visible)
                        mapping_pinned = bool(mapping_panel is not None and mapping_visible)
                    else:
                        if preview_visible and not preview_pinned:
                            _pin_preview_topmost()
                            preview_pinned = True
                        if panel is not None and panel_visible and not panel_pinned:
                            _pin_window_topmost(PANEL_TITLE)
                            panel_pinned = True
                        if mapping_panel is not None and mapping_visible and not mapping_pinned:
                            _pin_window_topmost(MAPPING_TITLE)
                            mapping_pinned = True
                    key = cv2.waitKey(1) & 0xFF
                    if key in (ord("q"), 27):
                        break
                    if key in (ord("h"), ord("H")) and preview_visible:
                        ui_state["guide"] = not ui_state["guide"]
                    if key in (ord("c"), ord("C")) and panel is not None:
                        panel_visible = not panel_visible
                        if panel_visible:
                            try:
                                panel.open_window()
                                panel.render(force=True)
                                panel_pinned = False
                                panel_window_live = False
                                panel_icon_applied = False
                                needs_position = True
                            except Exception as exc:
                                print("PANEL  -> 显示失败：", exc)
                                panel_visible = False
                                panel_window_live = False
                        else:
                            try:
                                cv2.destroyWindow(PANEL_TITLE)
                            except Exception:
                                pass
                            panel_pinned = False
                            panel_window_live = False
                            panel_icon_applied = False
                        if tray_state is not None:
                            tray_state.set_panel_visible(panel_visible)

            frame_idx += 1
            if is_camera and args.duration and (time.perf_counter() - start) >= args.duration:
                break
            if not is_camera and not args.fast:
                target = start + frame_idx / out_fps
                delay = target - time.perf_counter()
                if delay > 0:
                    time.sleep(delay)
    finally:
        try:
            tuner.save_if_dirty()
        except Exception:
            pass
        if capsule is not None:
            try:
                moved = capsule.consume_position()
                if moved is not None:
                    settings.set("capsule_x", int(moved[0]))
                    settings.set("capsule_y", int(moved[1]))
                    settings.save()
            except Exception:
                pass
            try:
                capsule.stop()
            except Exception:
                pass
        if tray is not None:
            try:
                tray.stop()
            except Exception:
                pass
        try:
            if getattr(controller, "voice_input_active", False):
                controller._stop_voice_input(controller.clock, "exit")
        except Exception:
            pass
        backend.cleanup()
        if cap is not None:
            cap.release()
        if writer is not None:
            writer.release()
        if show:
            cv2.destroyAllWindows()
        if inst_lock is not None:
            try:
                inst_lock.close()
            except Exception:
                pass
    t_loop1 = time.perf_counter()

    elapsed = time.perf_counter() - start
    t_transcode0 = time.perf_counter()
    if raw_path and os.path.exists(raw_path):
        try:
            rs.transcode_h264(raw_path, save_path)
            os.remove(raw_path)
        except Exception as exc:
            # 转码失败时保留已录制的 raw 文件，不影响主流程正常退出
            print(f"VIDEO SAVE -> H.264 转码跳过（保留 {raw_path}）：{exc}", flush=True)
    t_transcode1 = time.perf_counter()

    lat = list(state.latencies)
    lat_sorted = sorted(lat)
    p95 = lat_sorted[min(len(lat_sorted) - 1, int(round(0.95 * (len(lat_sorted) - 1))))] if lat else 0.0
    summary = {
        "mode": "LIVE_STREAM_DYNAMIC",
        "control": "ON" if args.control else "DRY_RUN",
        "takeover_live": bool(control_live),
        "mediapipe": mp.__version__,
        "model": "gesture_recognizer.task",
        "source": src,
        "camera": is_camera,
        "frames": frame_idx,
        "callbacks": state.callbacks,
        "duration_s": round(elapsed, 2),
        "fps": round(out_fps, 2),
        "timing_s": {
            "setup": round(t_loop0 - start, 2) if t_loop0 else None,
            "loop": round(t_loop1 - t_loop0, 2) if t_loop0 and t_loop1 else None,
            "transcode": round(t_transcode1 - t_transcode0, 2),
        },
        "latency_ms": {
            "mean": round(statistics.mean(lat), 2) if lat else None,
            "p95": round(p95, 2) if lat else None,
            "max": round(max(lat), 2) if lat else None,
        },
        "controller": controller.summary(),
        "personal_tuning": tuner.summary(),
        "panel_settings": settings.as_dict(),
        "panel": {"available": bool(panel is not None), "visible": bool(panel_visible),
                  "frames_rendered": int(panel_render_frames)},
        "mapping": {"available": bool(mapping_panel is not None), "visible": bool(mapping_visible),
                    "frames_rendered": int(mapping_render_frames),
                    "current": normalize_mapping(settings.get("mapping"))},
        "preview": {"visible": bool(preview_visible),
                    "frames_rendered": int(preview_render_frames)},
        "tray": {"enabled": bool(tray_started)},
        "capsule": {
            "enabled": bool(settings.get("capsule_enabled")),
            "size": round(float(settings.get("capsule_size")), 2),
            "started": bool(capsule_used),
            "position": [int(settings.get("capsule_x")), int(settings.get("capsule_y"))],
        },
        "updater": (updater.snapshot() if updater is not None else {"enabled": False}),
        "version": get_current_version(),
        "action_log": controller.action_log,
        "detect_fallback": ({"enabled": True, **fallback.summary()} if fallback is not None
                            else {"enabled": False}),
        "output": save_path,
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))

    stats_path = os.path.join(OUTPUTS, "dynamic_control_stats.json")
    with open(stats_path, "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)
    print("STATS  ->", stats_path)
    if save_path:
        print("OUTPUT ->", save_path)
    import sys
    for stream in (sys.stdout, sys.stderr):
        try:
            if stream is not None:
                stream.flush()
        except Exception:
            pass
    os._exit(0)


def build_arg_parser():
    p = argparse.ArgumentParser(description="MediaPipe 手势操控鼠标（捏合移动 + 双指四向滑动 + 五指捏合拖动/左键 + 点赞双击/倒赞音量/食指方向键 + 剪刀手左键单击 + 我爱你手势右键单击 + 张开手掌按住设定时长 Win+Tab + 握拳按住设定时长 Win+D）")
    p.add_argument("--source", default="0", help="摄像头编号（如 0）或视频文件路径")
    p.add_argument("--model", default=os.path.join("assets", "gesture_recognizer.task"))
    p.add_argument("--max-width", type=int, default=960, help="输入帧最大宽度（默认 960）")
    p.add_argument("--duration", type=float, default=0.0, help="摄像头模式下运行秒数，0 表示不限")
    # 打包版（exe 双击/安装向导启动）默认真正接管鼠标；源码运行保持安全的模拟预览，需显式 --control
    p.set_defaults(control=bool(getattr(sys, "frozen", False)))
    p.add_argument("--control", action="store_true", default=argparse.SUPPRESS,
                   help="真正接管 Windows 鼠标/滚轮/缩放/左键（打包版默认开启；源码运行默认只做模拟预览）")
    p.add_argument("--no-control", dest="control", action="store_false", default=argparse.SUPPRESS,
                   help="强制模拟预览，不注入系统事件")
    p.add_argument("--gain", type=float, default=None, help="捏合移动鼠标的相对增益（默认读取设置文件，初始 1.25）")
    p.add_argument("--deadzone", type=float, default=None, help="捏合移动防抖死区（默认读取设置文件，初始 0.0003）")
    p.add_argument("--smooth", type=float, default=None, help="捏合移动平滑系数（0~1，默认读取设置文件，初始 0.55）")
    p.add_argument("--jitter", type=float, default=None, help="手抖抑制强度（0~1，0=关闭；默认读取设置文件，初始 0.5）")
    p.add_argument("--accel", type=float, default=None,
                   help="指针速度自适应加速强度（0~1，0=关闭；手慢精调、手快加速；默认读取设置文件，初始 0.60）")
    p.add_argument("--swipe-min", type=float, default=None, help="滑动识别最小位移（单位画面高度，默认读取设置文件，初始 0.10）")
    p.add_argument("--swipe-steps", type=int, default=None, help="每次触发滚动的滚轮格数（默认读取设置文件，初始 3）")
    p.add_argument("--swipe-repeat", type=float, default=None,
                   help="保持方向时连续滚动的间隔秒数（默认读取设置文件，初始 0.18）")
    p.add_argument("--settings", default=None,
                   help="控制面板参数持久化文件（默认 outputs/user_settings.json）")
    p.add_argument("--personal-tuning", default=None,
                   help="个人化自适应阈值文件（默认 outputs/personal_tuning.json）")
    p.add_argument("--no-adaptive", action="store_true",
                   help="关闭个人化自适应（不加载/不学习个人 Victory 几何阈值）")
    p.add_argument("--panel", action="store_true",
                   help="启动时打开控制面板（托盘模式下默认隐藏，可从托盘菜单打开）")
    p.add_argument("--no-panel", action="store_true",
                   help="不显示控制面板（非托盘摄像头模式下关闭默认面板）")
    p.add_argument("--preview", action="store_true",
                   help="托盘模式下启动时显示实时预览窗口（默认隐藏，可从托盘菜单打开）")
    p.add_argument("--tray", action="store_true",
                   help="强制使用系统托盘模式（默认摄像头模式启用：启动只显示托盘，桌面不弹窗口）")
    p.add_argument("--no-tray", action="store_true",
                   help="不使用系统托盘（摄像头模式恢复启动即显示预览/面板的旧行为）")
    p.add_argument("--no-update-check", action="store_true",
                   help="启动及驻留期间不自动检查最新发布版本（设置面板/托盘仍可手动检查）")
    p.add_argument("--allow-multiple", action="store_true",
                   help="允许同时运行多个实例（默认单实例，重复启动只唤起已有实例设置面板）")
    p.add_argument("--startup", action="store_true",
                   help="开机自启动入口：静默驻留系统托盘，不弹窗口（已在运行则直接退出，不弹面板）")
    p.add_argument("--runtime-state", default=None,
                   help="接管状态持久化文件路径（默认用户数据目录 runtime_state.json）")
    p.add_argument("--custom-gestures", default=None,
                   help="自定义手势模板文件路径（默认用户数据目录 custom_gestures.json）")
    p.add_argument("--save", default=None, help="保存标注后的视频路径")
    p.add_argument("--no-save", action="store_true")
    p.add_argument("--no-show", action="store_true", help="不显示任何窗口，也不启用系统托盘（离线测试/无界面模式）")
    p.add_argument("--fast", action="store_true", help="视频文件模式不按真实时间节流")
    p.add_argument("--debug-metrics", action="store_true",
                   help="终端打印每帧手部几何指标，便于实机调阈值")
    p.add_argument("--no-detect-fallback", action="store_true",
                   help="关闭“主通路漏检回退”（低阈值+旋转帧重检双指/竖中指/六手势/模式内捏合；默认开启）")
    p.add_argument("--no-five-pinch", action="store_true",
                   help="关闭五指捏合（五指聚拢 = 左键按住拖动；默认开启）")
    return p


def main():
    args = build_arg_parser().parse_args()
    run(args)


if __name__ == "__main__":
    import sys
    import traceback
    try:
        main()
    except Exception:
        traceback.print_exc()
        try:
            if sys.stdout is not None:
                sys.stdout.flush()
            if sys.stderr is not None:
                sys.stderr.flush()
        except Exception:
            pass
        os._exit(1)