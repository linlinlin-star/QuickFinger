# -*- coding: utf-8 -*-
"""QuickFinger 6 项体验改动端到端复测（独立进程 + 真实 Win32 热键 + 真实主循环 + 真实鼠标事件流）。

覆盖用户点名的 6 块：
  RT1 摄像头容错重连（后台慢打开不卡托盘、取消/恢复接管时零空转与后台非阻塞恢复、句柄假死不刷弹窗退避重试）
  RT2 接管状态记忆与 Ctrl+Alt+K（真实物理组合键 → 主循环切换 → 落盘 → 重启恢复）
  RT3 开机自启动（托盘动作开关写真实注册表后精确还原、--startup 无桌面窗口驻留、单实例下 --startup 静默退出不弹面板）
  RT4 更新临时缓存清理（只读/中文目录/占用异常不崩，保护文件不丢，无未捕获线程异常）
  RT5 打包瘦身与冻结入口（最新源码打包 exe 冒烟、自定义手势文件加载、app_entry.py 正常入口）
  RT6 自定义手势接入（真实 run() 主循环经 make_callback 驱动触发/压制/锁定/重武装/取消与恢复接管；
                    映射窗口经真实 on_mouse 点击事件完成切页签/录制/切动作/重录/两步删除）

安全约束：
  - 全程在 debug 分支测试，绝不执行 git 提交/推送/打标签/升版本号/发版。
  - 主循环测试统一注入 SafeBackend（继承 DryRunBackend，绝不向系统注入真实鼠标键盘事件）。
  - 所有 settings/runtime_state/custom_gestures/personal_tuning 均用临时目录独立路径；
    测试前后备份恢复 stats 文件；注册表改动 finally 原样恢复快照并校验。
"""
import ctypes
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
import winreg
from ctypes import wintypes

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))
ROOT = os.path.join(REPO, "mediapipe_demo")
sys.path.insert(0, ROOT)
os.chdir(ROOT)

import cv2
import numpy as np

import autostart as autostart_mod
import custom_gesture_runtime as cgr
import updater
from control_panel import UserSettings
from mapping_panel import (
    CUSTOM_RECORD_RECT,
    TAB_BUILTIN,
    TAB_BUILTIN_RECT,
    TAB_CUSTOM,
    TAB_CUSTOM_RECT,
    MappingPanel,
)

MAP_W, MAP_H = 540, 740
try:
    from mapping_panel import MAP_W as _MW, MAP_H as _MH
    MAP_W, MAP_H = int(_MW), int(_MH)
except Exception:
    pass

FIXTURES = json.load(open(
    os.path.join(REPO, "gesture_media", "user_clip", "fixtures", "landmarks.json"),
    encoding="utf-8"))["letterbox_960x540"]

RESULTS = []
FAILS = []


def check(cid, name, ok, detail=""):
    ok = bool(ok)
    RESULTS.append({"id": cid, "name": name, "ok": ok, "detail": str(detail or "")})
    print(f"[{'PASS' if ok else 'FAIL'}] {cid} {name}" + (f"  | {detail}" if (detail and not ok) else ""), flush=True)
    if not ok:
        FAILS.append(cid)


def write_json_atomic(path, obj):
    tmp_p = path + ".tmp"
    with open(tmp_p, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False)
    os.replace(tmp_p, path)


def read_json(path, default=None):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def wait_for(fn, timeout_s, interval=0.05):
    deadline = time.perf_counter() + float(timeout_s)
    last = None
    while time.perf_counter() < deadline:
        try:
            val = fn()
            if val:
                return True, val
            last = val
        except Exception as exc:
            last = f"exc:{exc}"
        time.sleep(interval)
    return False, last


def send_ctrl_alt_k():
    u32 = ctypes.windll.user32
    KEYUP = 0x0002
    try:
        u32.keybd_event(0x11, 0, 0, 0)
        u32.keybd_event(0x12, 0, 0, 0)
        u32.keybd_event(0x4B, 0, 0, 0)
        u32.keybd_event(0x4B, 0, KEYUP, 0)
    finally:
        u32.keybd_event(0x12, 0, KEYUP, 0)
        u32.keybd_event(0x11, 0, KEYUP, 0)


def visible_window_titles_for_pid(pid: int):
    u32 = ctypes.windll.user32
    titles = []
    WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)

    def _cb(hwnd, lparam):
        if u32.IsWindowVisible(hwnd):
            p = wintypes.DWORD(0)
            u32.GetWindowThreadProcessId(hwnd, ctypes.byref(p))
            if int(p.value) == int(pid):
                n = u32.GetWindowTextLengthW(hwnd)
                buf = ctypes.create_unicode_buffer(max(256, n + 2))
                u32.GetWindowTextW(hwnd, buf, len(buf))
                titles.append(buf.value)
        return True

    cb = WNDENUMPROC(_cb)
    u32.EnumWindows(cb, 0)
    return titles


def _reg_read(subkey, name):
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, subkey, 0, winreg.KEY_READ) as k:
            v, t = winreg.QueryValueEx(k, name)
        return (True, v, t)
    except OSError:
        return (False, None, None)


def _reg_write(subkey, name, value, vtype):
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, subkey, 0, winreg.KEY_SET_VALUE) as k:
        winreg.SetValueEx(k, name, 0, vtype, value)


def _reg_del(subkey, name):
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, subkey, 0, winreg.KEY_SET_VALUE) as k:
            winreg.DeleteValue(k, name)
    except OSError:
        pass


def reap_test_processes(token: str):
    """只结束命令行带本次测试唯一临时目录标记的进程，绝不动用户自己的进程。"""
    if not token:
        return
    cmd = (
        f"Get-CimInstance Win32_Process | Where-Object {{ $_.CommandLine -like '*{token}*' "
        "-and ($_.Name -like '*python*' -or $_.Name -like '*quickefiger*') } "
        "| ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"
    )
    subprocess.run(["powershell", "-NoProfile", "-Command", cmd], capture_output=True, timeout=20)


def kill_proc_tree(p):
    try:
        if p is None or p.poll() is not None:
            return
    except Exception:
        return
    try:
        subprocess.run(["taskkill", "/PID", str(p.pid), "/T", "/F"], capture_output=True, timeout=10)
    except Exception:
        pass


# ---------------------------------------------------------------------------
# 子进程驱动器：真实 dmc.run() + SpyTray（桥接状态与触发文件）+ SafeBackend（零真实键鼠注入）+ 可控摄像头/识别器
# ---------------------------------------------------------------------------

DRIVER_SRC = r'''# -*- coding: utf-8 -*-
import json, os, sys, time, types
import numpy as np
import cv2

ROOT = sys.argv[1]
TMP = sys.argv[2]
MODE = sys.argv[3]
sys.path.insert(0, ROOT)
os.chdir(ROOT)
os.environ["QUICKFINGER_CRASH_DIR"] = os.path.join(TMP, "crash_logs_" + MODE)

STATUS_P = os.path.join(TMP, "status.json")
COUNTS_P = os.path.join(TMP, "safe_counts.json")
NOTIFS_P = os.path.join(TMP, "notifs.json")
CFG_P = os.path.join(TMP, "cam_cfg.json")
OPEN_LOG_P = os.path.join(TMP, "open_log.json")
PHASE_P = os.path.join(TMP, "phase.txt")


def wj(path, obj):
    tmp_p = path + ".tmp"
    with open(tmp_p, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False)
    os.replace(tmp_p, path)


def rj(path, default):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


import run_dynamic_control as dmc

CTRL_REF = None
_OrigCtrl = dmc.DynamicMouseController


class CaptureCtrl(_OrigCtrl):
    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.test_update_calls = 0
        global CTRL_REF
        CTRL_REF = self

    def update(self, info, ts_ms):
        self.test_update_calls += 1
        return super().update(info, ts_ms)


dmc.DynamicMouseController = CaptureCtrl


class SafeBackend(dmc.DryRunBackend):
    """有 set_takeover 能力（视为真实可切换接管）但绝不碰 OS 输入的后端。"""

    def __init__(self, debug=False):
        super().__init__(1920, 1080)
        self.takeover_enabled = True

    def set_takeover(self, enabled):
        self.takeover_enabled = bool(enabled)
        self.counts["set_takeover_" + str(bool(enabled))] += 1
        wj(COUNTS_P, dict(self.counts))

    def sync_cursor(self):
        pass

    def _hit_count(self, key):
        self.counts[key] += 1
        wj(COUNTS_P, dict(self.counts))

    def left_click(self):
        self._hit_count("left_click")

    def right_click(self):
        self._hit_count("right_click")

    def double_click(self):
        self._hit_count("double_click")

    def enter_key(self):
        self._hit_count("enter_key")


dmc.WinMouseBackend = SafeBackend
wj(COUNTS_P, {})

# 摄像头控制
OPEN_STATE = {"count": 0, "in_open": False, "start_wall": 0.0}
FRAME = np.full((360, 640, 3), 56, dtype=np.uint8)


def sync_open_state():
    st = rj(OPEN_LOG_P, {"count": 0, "in_open": False, "start_wall": 0.0})
    st.update(OPEN_STATE)
    wj(OPEN_LOG_P, st)


class FakeCap:
    def __init__(self, opened):
        self._opened = bool(opened)
        self._released = False

    def isOpened(self):
        return self._opened and not self._released

    def set(self, *a, **k):
        return True

    def release(self):
        self._released = True

    def read(self):
        if self._released:
            return False, None
        cfg = rj(CFG_P, {})
        if not self._opened or cfg.get("fail_reads"):
            time.sleep(0.03)
            return False, None
        time.sleep(0.03)
        return True, FRAME.copy()


if MODE != "real_tcp_passthrough":
    def fake_video_capture(*args, **kwargs):
        cfg = rj(CFG_P, {})
        OPEN_STATE["count"] += 1
        OPEN_STATE["in_open"] = True
        OPEN_STATE["start_wall"] = time.perf_counter()
        sync_open_state()
        try:
            sl = float(cfg.get("open_sleep", 0.0))
            if sl > 0:
                time.sleep(sl)
            opened = bool(cfg.get("opened", True))
            return FakeCap(opened)
        finally:
            OPEN_STATE["in_open"] = False
            sync_open_state()
    cv2.VideoCapture = fake_video_capture

# 自定义手势主循环测试：用可控 FakeRecognizer 将真实 fixture 关键点送入真实 result_callback
if MODE == "custom_main_loop":
    FIX = json.load(open(os.path.join(ROOT, "..", "gesture_media", "user_clip", "fixtures", "landmarks.json"),
                         encoding="utf-8"))["letterbox_960x540"]

    def make_fake_result(phase_name):
        if phase_name == "victory":
            lms = FIX["victory"]
            cat = "Victory"
        elif phase_name == "closed_fist":
            lms = FIX["closed_fist"]
            cat = "Closed_Fist"
        else:
            lms = None
            cat = "None"
        if lms is None:
            return types.SimpleNamespace(gestures=[], hand_landmarks=[], handedness=[])
        pts = [types.SimpleNamespace(x=float(p[0]), y=float(p[1]), z=float(p[2])) for p in lms]
        return types.SimpleNamespace(
            gestures=[[types.SimpleNamespace(category_name=cat, score=0.97)]],
            hand_landmarks=[pts],
            handedness=[[types.SimpleNamespace(category_name="Right", score=0.99)]],
        )

    class FakeRecognizer:
        def __init__(self, cb):
            self.cb = cb

        def recognize_async(self, mp_img, ts):
            try:
                with open(PHASE_P, "r", encoding="utf-8") as f:
                    ph = f.read().strip()
            except Exception:
                ph = "none"
            self.cb(make_fake_result(ph), None, ts)

    class FakeVisionRecognizer:
        @staticmethod
        def create_from_options(options):
            return FakeRecognizer(options.result_callback)

    dmc.vision.GestureRecognizer = FakeVisionRecognizer

# SpyTray：真实 Win32 托盘 + 热键，同时把状态写盘并消费外部触发命令文件
TRIGGERS = [
    ("cmd_quit.flag", "quit"),
    ("cmd_toggle_control.flag", "toggle_control"),
    ("cmd_toggle_auto.flag", "toggle_autostart"),
    ("cmd_toggle_panel.flag", "toggle_panel"),
]


class SpyTray(dmc.TrayApp):
    def __init__(self, state, icon_path=None, enable_hotkey=True):
        super().__init__(state, icon_path=icon_path, enable_hotkey=enable_hotkey)
        self._polls = 0
        self._notifs = []

    def notify(self, title, msg, *a, **kw):
        self._notifs.append({"title": str(title), "msg": str(msg), "t": time.perf_counter()})
        try:
            wj(NOTIFS_P, self._notifs)
        except Exception:
            pass
        try:
            return super().notify(title, msg, *a, **kw)
        except Exception:
            return None

    def poll_actions(self):
        acts = list(super().poll_actions())
        for fname, act_name in TRIGGERS:
            p = os.path.join(TMP, fname)
            if os.path.isfile(p):
                try:
                    os.replace(p, p + ".used")
                    acts.append(act_name)
                except OSError:
                    pass
        self._polls += 1
        s_ctrl, s_panel, s_prev = self.state.snapshot()
        c = CTRL_REF
        wj(STATUS_P, {
            "polls": self._polls,
            "control_enabled": bool(s_ctrl),
            "panel_visible": bool(s_panel),
            "preview_visible": bool(s_prev),
            "mapping_visible": bool(self.state.mapping_visible),
            "hotkey_registered": bool(getattr(self, "_hotkey_registered", False)),
            "update_calls": int(getattr(c, "test_update_calls", 0)) if c is not None else 0,
            "camera_active": bool(getattr(c, "camera_active", False)) if c is not None else False,
            "custom_counts": dict(getattr(c, "custom_gesture_counts", {}) or {}) if c is not None else {},
            "click_counts": dict(getattr(c, "click_counts", {}) or {}) if c is not None else {},
            "wall": time.perf_counter(),
        })
        return acts


dmc.TrayApp = SpyTray

argv = [
    "run_dynamic_control.py",
    "--source", "0", "--control", "--duration", "45",
    "--settings", os.path.join(TMP, "user_settings.json"),
    "--runtime-state", os.path.join(TMP, "runtime_state.json"),
    "--custom-gestures", os.path.join(TMP, "custom_gestures.json"),
    "--personal-tuning", os.path.join(TMP, "personal_tuning.json"),
    "--no-update-check", "--no-adaptive", "--no-detect-fallback",
]
extra = os.environ.get("QF_TEST_EXTRA_ARGS", "")
if extra:
    import shlex
    argv += shlex.split(extra)

args = dmc.build_arg_parser().parse_args(argv[1:])
dmc.run(args)
os._exit(0)
'''


class DriverProc:
    """启动并跟踪一个隔离的 run() 驱动子进程。"""

    def __init__(self, base_tmp: str, tag: str, mode: str, extra_args=None,
                 custom_templates=None, init_rs=None, cam_cfg=None):
        self.dir = os.path.join(base_tmp, f"{tag}_{int(time.time()*1000)}")
        os.makedirs(self.dir, exist_ok=True)
        self.token = os.path.basename(self.dir)
        self.status_p = os.path.join(self.dir, "status.json")
        self.counts_p = os.path.join(self.dir, "safe_counts.json")
        self.notifs_p = os.path.join(self.dir, "notifs.json")
        self.rs_p = os.path.join(self.dir, "runtime_state.json")
        self.cg_p = os.path.join(self.dir, "custom_gestures.json")
        self.open_log_p = os.path.join(self.dir, "open_log.json")
        self.cam_cfg_p = os.path.join(self.dir, "cam_cfg.json")
        self.phase_p = os.path.join(self.dir, "phase.txt")
        self.driver_py = os.path.join(self.dir, "driver.py")
        with open(self.driver_py, "w", encoding="utf-8") as f:
            f.write(DRIVER_SRC)

        write_json_atomic(self.cam_cfg_p, cam_cfg or {"opened": True, "open_sleep": 0.0, "fail_reads": False})
        write_json_atomic(self.open_log_p, {"count": 0, "in_open": False})
        if init_rs is not None:
            write_json_atomic(self.rs_p, {"version": 1, "takeover_enabled": bool(init_rs)})
        if custom_templates:
            rt = cgr.CustomGestureRuntime(self.cg_p)
            for feat_lms, act in custom_templates:
                feat = cgr.cg.landmark_features(feat_lms)
                rt.add_gesture(feat, act)

        env = dict(os.environ, PYTHONUTF8="1")
        if extra_args:
            import shlex
            env["QF_TEST_EXTRA_ARGS"] = shlex.join(extra_args)
        self.env = env
        self.log_out = open(os.path.join(self.dir, "stdout.log"), "w", encoding="utf-8")
        self.log_err = open(os.path.join(self.dir, "stderr.log"), "w", encoding="utf-8")
        self.p = subprocess.Popen(
            [sys.executable, self.driver_py, ROOT, self.dir, mode],
            cwd=ROOT, env=env, stdout=self.log_out, stderr=self.log_err,
        )

    def set_cam(self, **kw):
        cfg = read_json(self.cam_cfg_p, {"opened": True, "open_sleep": 0.0, "fail_reads": False})
        cfg.update(kw)
        write_json_atomic(self.cam_cfg_p, cfg)

    def set_phase(self, ph: str):
        with open(self.phase_p, "w", encoding="utf-8") as f:
            f.write(ph)

    def cmd(self, name: str):
        with open(os.path.join(self.dir, f"cmd_{name}.flag"), "w", encoding="utf-8") as f:
            f.write("1")

    def status(self):
        return read_json(self.status_p) or {}

    def counts(self):
        return read_json(self.counts_p) or {}

    def notifs(self):
        return read_json(self.notifs_p) or []

    def open_state(self):
        return read_json(self.open_log_p) or {"count": 0, "in_open": False}

    def rs_value(self):
        d = read_json(self.rs_p, {})
        return d.get("takeover_enabled") if isinstance(d, dict) else None

    def stop_quit(self, timeout=20.0):
        if self.p.poll() is None:
            self.cmd("quit")
            try:
                self.p.wait(timeout=timeout)
            except Exception:
                kill_proc_tree(self.p)
        else:
            # 若已退出但还有同源子进程一并清理
            pass
        self.close_logs()
        return self.p.returncode

    def close_logs(self):
        for f in (self.log_out, self.log_err):
            try:
                if f and not f.closed:
                    f.close()
            except Exception:
                pass

    def cleanup(self):
        kill_proc_tree(self.p)
        reap_test_processes(self.token)
        self.close_logs()


def run_frozen_or_cli(args_list, timeout=50.0, extra_env=None):
    env = dict(os.environ, PYTHONUTF8="1")
    if extra_env:
        env.update(extra_env)
    t0 = time.perf_counter()
    try:
        p = subprocess.run(args_list, cwd=ROOT, timeout=timeout, env=env,
                           capture_output=True, text=True, encoding="utf-8", errors="replace")
        return p.returncode, p.stdout, p.stderr, time.perf_counter() - t0, False
    except subprocess.TimeoutExpired as e:
        return -999, (e.stdout or b"").decode("utf-8", "replace") if isinstance(e.stdout, bytes) else (e.stdout or ""), \
            "TIMEOUT", time.perf_counter() - t0, True


def main():
    tmp_root = tempfile.mkdtemp(prefix="qf_e2e_ux_")
    tmp_token = os.path.basename(tmp_root)
    spawned = []

    # 备份 stats 文件（source outputs 与 frozen %APPDATA%），测试结束原样恢复
    src_stats = os.path.join(ROOT, "outputs", "dynamic_control_stats.json")
    appdata_stats = os.path.join(os.environ.get("APPDATA", ""), "QuickFinger", "dynamic_control_stats.json")
    backups = {}
    for sf in (src_stats, appdata_stats):
        if os.path.isfile(sf):
            bp = os.path.join(tmp_root, "bak_" + ("src" if sf == src_stats else "app") + ".json")
            shutil.copy2(sf, bp)
            backups[sf] = bp

    try:
        py_script = os.path.join(ROOT, "run_dynamic_control.py")

        # =====================================================================
        # RT1 摄像头容错重连（三个真实主循环子进程场景）
        # =====================================================================
        # RT1a：后台重连慢打开（4 秒）不阻塞托盘/界面动作
        d1 = DriverProc(tmp_root, "rt1a_slow_bg_tray", "cam",
                        extra_args=["--source", "0", "--allow-multiple"],
                        cam_cfg={"opened": False, "open_sleep": 4.0, "fail_reads": False})
        spawned.append(d1)
        try:
            ok_ready, _ = wait_for(
                lambda: (d1.status() if d1.status().get("polls", 0) >= 3 and d1.status().get("hotkey_registered") else None),
                35.0)
            # 等到后台重连线程正在慢打开（in_open=True 且第 3 次以上打开，即已进入后台阶段）的时刻
            ok_busy, st_busy = wait_for(
                lambda: (d1.open_state() if d1.open_state().get("in_open") and d1.open_state().get("count", 0) >= 3 else None),
                15.0)
            panel_before = d1.status().get("panel_visible")
            t_click = time.perf_counter()
            open_started = float(d1.open_state().get("start_wall", t_click))
            d1.cmd("toggle_panel")
            ok_flip, _ = wait_for(
                lambda: (d1.status() if d1.status().get("panel_visible") != panel_before else None), 1.5)
            latency = time.perf_counter() - t_click
            in_slow_window = 0.0 <= (t_click - open_started) < 3.2
            check("RT1a", "后台摄像头重连慢打开（单次打开耗时 4s）期间，托盘菜单开关设置面板照常即时响应（<1s）",
                  ok_ready and ok_busy and ok_flip and latency < 1.0 and in_slow_window,
                  f"ready={ok_ready} busy={ok_busy} flip={ok_flip} latency={latency:.2f}s in_slow_window={in_slow_window}")
            rc_q = d1.stop_quit()
            check("RT1a_exit", "慢重连过程中退出软件，正常收尾退出码 0（无残留）",
                  rc_q == 0 and not (os.path.isdir(os.path.join(d1.dir, "crash_logs")) and os.listdir(os.path.join(d1.dir, "crash_logs"))))
        finally:
            d1.cleanup()

        # RT1b：取消接管释放摄像头不空转重连；恢复接管时摄像头慢/坏也不阻塞界面
        d2 = DriverProc(tmp_root, "rt1b_pause_resume", "cam",
                        extra_args=["--source", "0", "--allow-multiple"],
                        cam_cfg={"opened": True, "open_sleep": 0.0, "fail_reads": False})
        spawned.append(d2)
        try:
            wait_for(lambda: (d2.status() if d2.status().get("update_calls", 0) >= 5 else None), 25.0)
            d2.cmd("toggle_control")
            ok_off, _ = wait_for(lambda: (d2.status() if d2.status().get("control_enabled") is False else None), 4.0)
            # 让状态稳定后记录打开次数，再静置 1.8s 看是否还有重连调用
            time.sleep(0.5)
            opens_a = d2.open_state().get("count", 0)
            time.sleep(1.8)
            opens_b = d2.open_state().get("count", 0)
            pause_rs_false = (d2.rs_value() is False)
            # 恢复接管时模拟摄像头驱动很慢（3s 才返回失败）
            d2.set_cam(open_sleep=3.0, opened=False)
            t_res = time.perf_counter()
            d2.cmd("toggle_control")
            ok_on, _ = wait_for(lambda: (d2.status() if d2.status().get("control_enabled") is True else None), 2.0)
            res_latency = time.perf_counter() - t_res
            # 随后摄像头恢复正常（快速打开成功）→ 验证自动重新采集 controller.update
            wait_for(lambda: (d2.open_state() if not d2.open_state().get("in_open") else None), 8.0)
            d2.set_cam(open_sleep=0.0, opened=True, fail_reads=False)
            u_before = d2.status().get("update_calls", 0)
            ok_recover, _ = wait_for(
                lambda: (d2.status() if (d2.status().get("camera_active") and d2.status().get("update_calls", 0) > u_before + 5) else None),
                12.0)
            check("RT1b", "取消接管释放摄像头且暂停期 0 次重连；恢复接管即时返回（后台打开 3s 不卡界面），摄像头恢复后自动继续识别",
                  ok_off and pause_rs_false and opens_a == opens_b and ok_on and res_latency < 1.0 and ok_recover
                  and d2.rs_value() is True,
                  f"opens_pause={opens_a}->{opens_b} res_latency={res_latency:.2f}s recover={ok_recover}")
        finally:
            d2.cleanup()

        # RT1c：句柄能打开但持续读不出画面 → 退避重试且“连接中断”气泡只弹一次（不刷屏、不死循环）
        d3 = DriverProc(tmp_root, "rt1c_open_but_dead", "cam",
                        extra_args=["--source", "0", "--allow-multiple", "--no-show", "--duration", "8.5"],
                        cam_cfg={"opened": True, "open_sleep": 0.0, "fail_reads": True})
        spawned.append(d3)
        # 注意 --no-show 时 args.control=True 且 args.no_show=True：持久化条件 persist_takeover 仅看 control & is_camera，
        # --no-show 不影响摄像头容错主循环；直接等它按 duration 自行退出
        try:
            rc3 = d3.p.wait(timeout=40.0)
            d3.close_logs()
        except Exception:
            rc3 = -1
            d3.cleanup()
        out3 = ""
        try:
            out3 = open(os.path.join(d3.dir, "stdout.log"), encoding="utf-8").read()
        except Exception:
            pass
        total_opens3 = d3.open_state().get("count", 0)
        drop_lines = out3.count("判定摄像头掉线")
        check("RT1c", "句柄能打开但始终无画面：退避节奏重试而非死循环狂开句柄（8.5s 内总打开次数 ≤12），掉线日志不刷屏，按时退出码 0",
              rc3 == 0 and total_opens3 <= 12 and drop_lines == 1,
              f"rc={rc3} total_opens={total_opens3} drop_lines={drop_lines}")

        # =====================================================================
        # RT2 接管状态持久化 + 真实 Ctrl+Alt+K 物理热键联动（含进程重启）
        # =====================================================================
        d4 = DriverProc(tmp_root, "rt2a_hotkey_round1", "cam",
                        extra_args=["--source", "99", "--allow-multiple"],
                        cam_cfg={"opened": False})
        spawned.append(d4)
        rs_shared = d4.rs_p
        hotkey_all_ok = True
        details = []
        try:
            ok_init, _ = wait_for(
                lambda: (d4.status() if (d4.status().get("hotkey_registered") and d4.status().get("control_enabled")
                                         and d4.status().get("polls", 0) >= 10) else None), 25.0)
            details.append(f"init={ok_init}")
            if not ok_init:
                hotkey_all_ok = False
            # 三次物理热键切换：True->False->True->False，每次都校验主循环状态与磁盘 runtime_state 同步
            for expect in (False, True, False):
                if not hotkey_all_ok:
                    break
                time.sleep(0.4)
                t_hk = time.perf_counter()
                send_ctrl_alt_k()
                ok_t, _ = wait_for(lambda e=expect: (d4.status() if d4.status().get("control_enabled") is e else None), 2.0)
                dt_hk = time.perf_counter() - t_hk
                # 等磁盘写入（写入在切换分支内同步完成）
                ok_disk, _ = wait_for(lambda e=expect: (d4.rs_value() is e or None), 1.0)
                details.append(f"exp={expect} dt={dt_hk:.2f}s disk={ok_disk}")
                if not (ok_t and dt_hk < 1.5 and ok_disk):
                    hotkey_all_ok = False
            rc_first = d4.stop_quit(20.0)
            check("RT2a", "真实 Ctrl+Alt+K 物理组合键 → 托盘热键 → 主循环 toggle_control → 实时写盘 runtime_state.json（3 次往返均 <1.5s 生效且一致）",
                  hotkey_all_ok and rc_first == 0,
                  f"details={details} exit={rc_first}")
        finally:
            d4.cleanup()

        # 重启新进程加载同一个 rs 文件（此时文件为 False = 取消接管）→ 验证恢复记忆且热键可恢复接管
        os.makedirs(os.path.join(tmp_root, "rt2b_restart"), exist_ok=True)
        d5_dir = os.path.join(tmp_root, "rt2b_holder")
        os.makedirs(d5_dir, exist_ok=True)
        # 直接用 DriverProc 子目录，把它 rs_p 指向内容复制为 false 后复用：DriverProc 支持 init_rs
        d5 = DriverProc(tmp_root, "rt2b_hotkey_restart", "cam", init_rs=False,
                        extra_args=["--source", "99", "--allow-multiple"],
                        cam_cfg={"opened": False})
        spawned.append(d5)
        try:
            ok_p, _ = wait_for(lambda: (d5.status() if d5.status().get("polls", 0) >= 10 else None), 25.0)
            initial_ctrl = d5.status().get("control_enabled")
            time.sleep(0.3)
            send_ctrl_alt_k()
            ok_res, _ = wait_for(lambda: (d5.status() if d5.status().get("control_enabled") is True else None), 2.0)
            ok_rs_true = (d5.rs_value() is True)
            rc2 = d5.stop_quit(20.0)
            check("RT2b", "重启软件后恢复上次“取消接管”记忆（启动 control_enabled=False），再按 Ctrl+Alt+K 立即恢复接管并写回 True",
                  ok_p and initial_ctrl is False and ok_res and ok_rs_true and rc2 == 0,
                  f"initial={initial_ctrl} resumed={ok_res} rs_true={ok_rs_true} exit={rc2}")
        finally:
            d5.cleanup()

        # =====================================================================
        # RT3 开机自启动（真实托盘动作开关、--startup 无窗口、重复启动静默退出）
        # =====================================================================
        run_snap = _reg_read(autostart_mod.RUN_SUBKEY, autostart_mod.VALUE_NAME)
        appr_snap = _reg_read(autostart_mod.APPROVED_SUBKEY, autostart_mod.VALUE_NAME)
        reg_restored = False
        d6 = None
        try:
            # 若测试前用户本来就没开自启（常规情况），测默认关 → 开启 → 关闭
            initial_auto = autostart_mod.is_autostart_enabled()
            d6 = DriverProc(tmp_root, "rt3a_autostart_tray", "cam",
                            extra_args=["--source", "99", "--allow-multiple"],
                            cam_cfg={"opened": False})
            spawned.append(d6)
            wait_for(lambda: (d6.status() if d6.status().get("polls", 0) >= 8 else None), 25.0)
            d6.cmd("toggle_auto")
            ok_s1, _ = wait_for(lambda: (True if autostart_mod.is_autostart_enabled() == (not initial_auto) else None), 5.0)
            val_1 = _reg_read(autostart_mod.RUN_SUBKEY, autostart_mod.VALUE_NAME)
            reg_match_s1 = (bool(val_1[0]) == (not initial_auto))
            cmd_has_startup = (not initial_auto and val_1[0] and isinstance(val_1[1], str) and "--startup" in val_1[1])
            toast_on = any("已开启开机自启动" in n.get("msg", "") or "已关闭开机自启动" in n.get("msg", "")
                           for n in d6.notifs())
            time.sleep(0.3)
            d6.cmd("toggle_auto")
            ok_s2, _ = wait_for(lambda: (True if autostart_mod.is_autostart_enabled() == initial_auto else None), 5.0)
            reg_match_s2 = (_reg_read(autostart_mod.RUN_SUBKEY, autostart_mod.VALUE_NAME) == run_snap)
            rc6 = d6.stop_quit(20.0)
            check("RT3a", "运行中从托盘队列触发 toggle_autostart：真实写入/删除注册表自启项（含 --startup 参数）、托盘气泡提示成功，往返恢复初始值",
                  ok_s1 and reg_match_s1 and (cmd_has_startup or initial_auto) and toast_on and ok_s2 and reg_match_s2 and rc6 == 0,
                  f"s1={ok_s1}/{reg_match_s1} s2={ok_s2}/{reg_match_s2} toast={toast_on} val1={val_1} exit={rc6}")
        finally:
            if d6 is not None:
                d6.cleanup()
            try:
                if run_snap[0]:
                    _reg_write(autostart_mod.RUN_SUBKEY, autostart_mod.VALUE_NAME, run_snap[1], run_snap[2])
                else:
                    _reg_del(autostart_mod.RUN_SUBKEY, autostart_mod.VALUE_NAME)
                if appr_snap[0]:
                    _reg_write(autostart_mod.APPROVED_SUBKEY, autostart_mod.VALUE_NAME, appr_snap[1], appr_snap[2])
                else:
                    _reg_del(autostart_mod.APPROVED_SUBKEY, autostart_mod.VALUE_NAME)
                reg_restored = (_reg_read(autostart_mod.RUN_SUBKEY, autostart_mod.VALUE_NAME) == run_snap
                                and _reg_read(autostart_mod.APPROVED_SUBKEY, autostart_mod.VALUE_NAME) == appr_snap)
            except Exception:
                reg_restored = False
        check("RT3a_reg_restore", "自启动测试结束后注册表与测试前快照完全一致", reg_restored)

        # RT3b：--startup 静默驻留托盘，无任何可见桌面窗口（使用真实单实例锁，不加 --allow-multiple）
        d7 = DriverProc(tmp_root, "rt3b_startup_silent", "cam",
                        extra_args=["--source", "99", "--startup"],
                        cam_cfg={"opened": False})
        spawned.append(d7)
        try:
            ok_s, _ = wait_for(lambda: (d7.status() if d7.status().get("polls", 0) >= 12 else None), 25.0)
            st7 = d7.status()
            titles_vis = visible_window_titles_for_pid(d7.p.pid)
            forbidden = {"QuickFinger", "QuickFinger Control Panel", "QuickFinger Mapping"}
            bad_titles = [t for t in titles_vis if t in forbidden]
            alive_mid = (d7.p.poll() is None)
            # 同时给实例 1 保持运行以测试 RT3c（第二个实例 --startup 静默退出且不弹面板）
            # 普通第二实例不带 --startup 应唤起面板（校验 signal_show_existing 未破坏正常逻辑）？用户要求只测 --startup 不弹窗：
            # 用纯 CLI 启动第二个实例带 --startup（不加 --allow-multiple，不加 --no-show）
            plain_cli = os.path.join(ROOT, "run_dynamic_control.py")
            inst2_args = [
                sys.executable, plain_cli, "--source", "99", "--startup", "--control",
                "--duration", "8", "--settings", os.path.join(d7.dir, "u2_settings.json"),
                "--runtime-state", os.path.join(d7.dir, "u2_rs.json"),
                "--custom-gestures", os.path.join(d7.dir, "u2_cg.json"),
                "--personal-tuning", os.path.join(d7.dir, "u2_pt.json"),
                "--no-update-check",
            ]
            rc2nd, out2nd, err2nd, wall2nd, to2nd = run_frozen_or_cli(inst2_args, timeout=15.0)
            panel_after_2nd = d7.status().get("panel_visible")
            check("RT3b", "--startup 启动静默驻留系统托盘：桌面 0 个可见 QuickFinger 窗口（预览/面板/映射均不弹）",
                  ok_s and alive_mid and not st7.get("preview_visible") and not st7.get("panel_visible")
                  and not st7.get("mapping_visible") and not bad_titles,
                  f"alive={alive_mid} flags=({st7.get('preview_visible')},{st7.get('panel_visible')},{st7.get('mapping_visible')}) vis_titles={titles_vis}")
            check("RT3c", "已有实例运行时开机自启动再拉起：第二实例快速静默退出（码 0，打印自启静默退出），且不弹已有实例的设置面板",
                  (not to2nd) and rc2nd == 0 and wall2nd < 12.0 and "开机自启动静默退出" in out2nd
                  and (d7.p.poll() is None) and panel_after_2nd is False,
                  f"rc2={rc2nd} wall={wall2nd:.2f} out_tail={out2nd[-160:]!r} panel_vis={panel_after_2nd}")
            rc7 = d7.stop_quit(20.0)
            check("RT3b_exit", "--startup 驻留实例收到退出命令后干净退出码 0", rc7 == 0, f"rc={rc7}")
        finally:
            d7.cleanup()

        # =====================================================================
        # RT4 更新缓存清扫边界（只读文件、中文目录名、锁定文件、不抛异常）
        # =====================================================================
        um_root = os.path.join(tmp_root, "um_cache")
        up_d = os.path.join(um_root, "update")
        bk_d = os.path.join(um_root, "backup")
        os.makedirs(os.path.join(up_d, "旧版本-1.0.0"), exist_ok=True)
        os.makedirs(bk_d, exist_ok=True)
        now_t = time.time()
        past = now_t - 7200
        old_f = os.path.join(up_d, "旧版本-1.0.0", "pkg.exe")
        with open(old_f, "wb") as f:
            f.write(b"x" * 4096)
        os.chmod(old_f, stat.S_IREAD)  # Windows 只读文件
        os.utime(old_f, (past, past))
        os.utime(os.path.join(up_d, "旧版本-1.0.0"), (past, past))
        lock_file = os.path.join(bk_d, "QuickFinger-v1.0.0.exe")
        with open(lock_file, "wb") as f:
            f.write(b"y" * 8192)
        os.utime(lock_file, (past, past))
        top_keep = os.path.join(up_d, "install_result.json")
        write_json_atomic(top_keep, {"ok": False, "reason": "keep"})

        thread_errors = []
        old_excepthook = threading.excepthook
        def _cap_hook(args):
            thread_errors.append(str(args.exc_value))
            old_excepthook(args)
        threading.excepthook = _cap_hook
        try:
            os.utime(lock_file, (past, past))
            um = updater.UpdateManager(frozen=False, temp_dir=up_d)
            # 打开句柄占用 backup exe 模拟正在运行（Windows 锁）
            fh = open(lock_file, "rb")
            try:
                # 重新调一次清理函数（把锁定文件放进 backup_dir 参数测容错）
                res_cl = updater.cleanup_stale_update_files(up_d, bk_d)
            finally:
                fh.close()
            time.sleep(1.2)
        finally:
            threading.excepthook = old_excepthook
            # 恢复写权限便于临时目录整体清理
            if os.path.exists(old_f):
                os.chmod(old_f, stat.S_IWRITE)
        check("RT4", "缓存清理遇到中文目录、只读文件、被进程占用文件时不抛异常、无后台未捕获异常，install_result.json 完整保留",
              os.path.isfile(top_keep) and len(thread_errors) == 0 and isinstance(res_cl, dict)
              and "freed_bytes" in res_cl,
              f"thread_errors={thread_errors} res={res_cl}")

        # =====================================================================
        # RT5 打包瘦身与冻结 exe / app_entry 冒烟（使用最新源码构建产物）
        # =====================================================================
        exe_path = os.path.join(ROOT, "dist", "quickefiger.exe")
        exe_sz = os.path.getsize(exe_path)
        exe_mtime_ok = os.path.getmtime(exe_path) >= os.path.getmtime(os.path.join(ROOT, "run_dynamic_control.py")) - 2
        pyz_txt = open(os.path.join(ROOT, "build", "quickefiger", "PYZ-00.toc"), encoding="utf-8", errors="ignore").read()
        toc_ok = ("'matplotlib" in pyz_txt and "'imageio_ffmpeg" not in pyz_txt and "'PIL." in pyz_txt)

        fr_results = []
        for tag, init_v in (("keep_off", False), ("keep_on", True)):
            fdir = os.path.join(tmp_root, f"frozen_{tag}")
            os.makedirs(fdir, exist_ok=True)
            rs_f = os.path.join(fdir, "rs.json")
            write_json_atomic(rs_f, {"version": 1, "takeover_enabled": init_v})
            # 写入一个自定义手势模板验证冻结版能加载
            cg_f = os.path.join(fdir, "cg.json")
            rt_tmp = cgr.CustomGestureRuntime(cg_f)
            rt_tmp.add_gesture(cgr.cg.landmark_features(FIXTURES["victory"]), "right")
            crash_d = os.path.join(fdir, "crash")
            rc_f, out_f, err_f, wall_f, to_f = run_frozen_or_cli(
                [exe_path, "--source", "99", "--no-show", "--control", "--duration", "3",
                 "--runtime-state", rs_f, "--custom-gestures", cg_f,
                 "--settings", os.path.join(fdir, "s.json"), "--allow-multiple", "--no-update-check"],
                timeout=50.0, extra_env={"QUICKFINGER_CRASH_DIR": crash_d})
            st_after = read_json(rs_f, {}).get("takeover_enabled")
            crash_any = os.path.isdir(crash_d) and bool(os.listdir(crash_d))
            fr_results.append((not to_f and rc_f == 0 and wall_f < 40.0 and st_after is init_v and not crash_any, wall_f))

        # app_entry.py 源码入口正常冒烟（DryRun 不碰鼠标）
        rc_ae, out_ae, err_ae, wall_ae, to_ae = run_frozen_or_cli(
            [sys.executable, os.path.join(ROOT, "app_entry.py"),
             "--source", "99", "--no-show", "--duration", "2.5", "--no-update-check", "--allow-multiple"],
            timeout=40.0, extra_env={"QUICKFINGER_CRASH_DIR": os.path.join(tmp_root, "ae_crash")})
        check("RT5", "打包瘦身与冻结入口实测：单文件 exe 体积缩减（<140 MiB，较旧版 169.56 MiB 明显下降）且包含 matplotlib/PIL、不含 imageio_ffmpeg；"
                     "冻结版两轮冒烟与 app_entry 源码入口均干净退出码 0、无崩溃日志",
              exe_sz < 140 * 1024 * 1024 and exe_mtime_ok and toc_ok
              and all(x[0] for x in fr_results) and (not to_ae) and rc_ae == 0,
              f"size_MiB={exe_sz/1048576:.2f} mtime_ok={exe_mtime_ok} toc={toc_ok} frozen={fr_results} app_entry_rc={rc_ae}")

        # =====================================================================
        # RT6a 自定义手势真实主循环端到端（fixture 关键点 → 主循环 → 动作分发/抑制/锁定/重武装/接管开关）
        # =====================================================================
        d8 = DriverProc(tmp_root, "rt6a_custom_mainloop", "custom_main_loop",
                        extra_args=["--source", "0", "--allow-multiple", "--duration", "60"],
                        custom_templates=[(FIXTURES["victory"], "right"), (FIXTURES["closed_fist"], "enter")],
                        cam_cfg={"opened": True, "open_sleep": 0.0, "fail_reads": False})
        spawned.append(d8)
        cg_ok, cg_detail = False, ""
        try:
            ok_r, _ = wait_for(lambda: (d8.status() if (d8.status().get("polls", 0) >= 10 and d8.status().get("control_enabled")) else None), 30.0)
            d8.set_phase("none")
            base_polls = d8.status().get("polls", 0)
            wait_for(lambda: (True if d8.status().get("polls", 0) >= base_polls + 8 else None), 5.0)

            # 阶段 1：victory 持续按住 → 自定义右键只触发 1 次，内置 Victory 左键为 0
            d8.set_phase("victory")
            ok_c1, _ = wait_for(lambda: (True if d8.counts().get("right_click", 0) >= 1 else None), 8.0)
            polls_hold = d8.status().get("polls", 0)
            time.sleep(1.2)  # 继续按住 1.2s 检验锁定不重发
            wait_for(lambda: (True if d8.status().get("polls", 0) >= polls_hold + 6 else None), 4.0)
            rc_hold = d8.counts().get("right_click", 0)
            lc_hold = d8.counts().get("left_click", 0)
            builtin_victory = (d8.status().get("click_counts", {}) or {}).get("Victory", 0)

            # 阶段 2：手离开（phase none）足够帧数重武装，再伸出 → 第 2 次右键
            d8.set_phase("none")
            p_n = d8.status().get("polls", 0)
            wait_for(lambda: (True if d8.status().get("polls", 0) >= p_n + 10 else None), 5.0)
            d8.set_phase("victory")
            ok_c2, _ = wait_for(lambda: (True if d8.counts().get("right_click", 0) >= 2 else None), 6.0)

            # 阶段 3：切换第二种自定义手势 closed_fist（绑定 enter）→ enter_key 触发 1 次
            d8.set_phase("none")
            p_n2 = d8.status().get("polls", 0)
            wait_for(lambda: (True if d8.status().get("polls", 0) >= p_n2 + 10 else None), 5.0)
            d8.set_phase("closed_fist")
            ok_enter, _ = wait_for(lambda: (True if d8.counts().get("enter_key", 0) >= 1 else None), 6.0)

            # 阶段 4：手势还停在镜头前时按真实 Ctrl+Alt+K 取消接管 → 保持手势不再触发任何自定义动作
            enter_before_off = d8.counts().get("enter_key", 0)
            right_before_off = d8.counts().get("right_click", 0)
            time.sleep(0.3)
            send_ctrl_alt_k()
            ok_tk_off, _ = wait_for(lambda: (True if (d8.status().get("control_enabled") is False and d8.rs_value() is False) else None), 4.0)
            d8.set_phase("victory")
            p_off = d8.status().get("polls", 0)
            time.sleep(0.8)
            wait_for(lambda: (True if d8.status().get("polls", 0) >= p_off + 5 else None), 3.0)
            leak_right = d8.counts().get("right_click", 0) - right_before_off
            leak_enter = d8.counts().get("enter_key", 0) - enter_before_off

            # 阶段 5：再按真实 Ctrl+Alt+K 恢复接管 → 离手重武装后命中自定义 → 重新触发右键（计数到 3）
            time.sleep(0.3)
            send_ctrl_alt_k()
            ok_tk_on, _ = wait_for(lambda: (True if (d8.status().get("control_enabled") is True and d8.rs_value() is True) else None), 4.0)
            # 恢复后重新打开摄像头（FakeCap 健康），等 camera_active 恢复再喂手势
            wait_for(lambda: (True if d8.status().get("camera_active") else None), 10.0)
            d8.set_phase("none")
            p_n3 = d8.status().get("polls", 0)
            wait_for(lambda: (True if d8.status().get("polls", 0) >= p_n3 + 12 else None), 5.0)
            d8.set_phase("victory")
            ok_c3, _ = wait_for(lambda: (True if d8.counts().get("right_click", 0) >= 3 else None), 8.0)

            rc8 = d8.stop_quit(20.0)
            cg_ok = (ok_r and ok_c1 and rc_hold == 1 and lc_hold == 0 and builtin_victory == 0
                     and ok_c2 and ok_enter and ok_tk_off and leak_right == 0 and leak_enter == 0
                     and ok_tk_on and ok_c3 and rc8 == 0)
            cg_detail = (f"hold=(r={rc_hold},l={lc_hold},builtinV={builtin_victory}) rearm2={ok_c2} enter={ok_enter} "
                         f"off=(tk={ok_tk_off},leak_r={leak_right},leak_e={leak_enter}) on=(tk={ok_tk_on},c3={ok_c3}) rc={rc8}")
        finally:
            d8.cleanup()
        check("RT6a", "自定义手势真实 run() 主循环端到端：victory 触发右键且内置左键=0、长按 1.2s 不连发、松手重武装再触发、第二手势分发 Enter、"
                      "取消接管期 0 触发且落盘 False、热键恢复接管后再次触发",
              cg_ok, cg_detail)

        # =====================================================================
        # RT6b 映射面板真实 on_mouse 鼠标事件流（缩放视口下坐标换算 + 命中）
        # =====================================================================
        panel_ok, panel_detail = False, ""
        p_tmp = os.path.join(tmp_root, "panel_rt")
        os.makedirs(p_tmp, exist_ok=True)
        try:
            cg_file_p = os.path.join(p_tmp, "panel_cg.json")
            settings_file_p = os.path.join(p_tmp, "panel_settings.json")
            st_obj = UserSettings(settings_file_p)
            st_obj.set("language", "zh")

            class PCtrl:
                def __init__(self):
                    self.clock = 500.0
                    self.stable_pose = "None"
                    self.custom_runtime = cgr.CustomGestureRuntime(cg_file_p)
                    self.last_landmarks = None

            pc = PCtrl()
            mpanel = MappingPanel(pc, st_obj)
            mpanel.set_view_size(MAP_W, MAP_H)  # scale=1，验证 to_client_point/_to_logical 一致

            def click_l(lx, ly):
                cx, cy = mpanel.to_client_point(lx, ly)
                mpanel.on_mouse(cv2.EVENT_MOUSEMOVE, cx, cy, 0)
                mpanel.on_mouse(cv2.EVENT_LBUTTONDOWN, cx, cy, 0)

            # 默认在内置页 → 点击“自定义手势”页签
            assert mpanel._tab == TAB_BUILTIN
            click_l(sum(TAB_CUSTOM_RECT[0::2]) / 2, sum(TAB_CUSTOM_RECT[1::2]) / 2)
            tab_ok = (mpanel._tab == TAB_CUSTOM)

            # 点击“+ 录制新手势” → 喂 14 帧 thumb_up 自动完成录制并落盘
            click_l(sum(CUSTOM_RECORD_RECT[0::2]) / 2, sum(CUSTOM_RECORD_RECT[1::2]) / 2)
            rec_started = mpanel._recording is not None
            for _ in range(16):
                if mpanel._recording is None:
                    break
                pc.clock += 0.05
                pc.last_landmarks = FIXTURES["thumb_up"]
                mpanel.render(force=True)
            items_after_rec = mpanel.custom_items()
            rec_saved = (rec_started and mpanel._recording is None and len(items_after_rec) == 1
                         and cgr.CustomGestureRuntime(cg_file_p).list_items() and
                         len(cgr.CustomGestureRuntime(cg_file_p).list_items()) == 1)

            # 点击动作按钮 1 次（left → right），重录按钮切回 pinch 手型重录（数量不变、动作保留）
            r0 = mpanel.custom_row_rect(0)
            ba, br, bd = mpanel._custom_btn_rects(r0)
            click_l((ba[0] + ba[2]) / 2, (ba[1] + ba[3]) / 2)
            action_after_cycle = mpanel.custom_items()[0]["action_key"] if mpanel.custom_items() else None

            name_before_re = mpanel.custom_items()[0]["name"] if mpanel.custom_items() else None
            click_l((br[0] + br[2]) / 2, (br[1] + br[3]) / 2)
            for _ in range(16):
                if mpanel._recording is None:
                    break
                pc.clock += 0.05
                pc.last_landmarks = FIXTURES["pinch"]
                mpanel.render(force=True)
            items_after_re = mpanel.custom_items()
            rerecord_ok = (len(items_after_re) == 1 and items_after_re[0]["name"] == name_before_re
                           and items_after_re[0]["action_key"] == action_after_cycle)

            # 删除按钮点 1 次进入“确认?”（仍在列表），2.5s 内点第 2 次才真正删除且磁盘同步
            click_l((bd[0] + bd[2]) / 2, (bd[1] + bd[3]) / 2)
            confirm_pending = (len(mpanel.custom_items()) == 1 and mpanel._pending_delete is not None)
            click_l((bd[0] + bd[2]) / 2, (bd[1] + bd[3]) / 2)
            deleted_ok = (len(mpanel.custom_items()) == 0
                          and len(cgr.CustomGestureRuntime(cg_file_p).list_items()) == 0)

            # 切回内置页正常
            click_l(sum(TAB_BUILTIN_RECT[0::2]) / 2, sum(TAB_BUILTIN_RECT[1::2]) / 2)
            back_builtin = (mpanel._tab == TAB_BUILTIN)
            panel_ok = (tab_ok and rec_saved and action_after_cycle == "right" and rerecord_ok and confirm_pending
                        and deleted_ok and back_builtin)
            panel_detail = (f"tab={tab_ok} rec={rec_saved} cycle={action_after_cycle} re={rerecord_ok} "
                            f"confirm={confirm_pending} del={deleted_ok} back={back_builtin}")
        except Exception as exc:
            panel_detail = f"exc={exc!r}"
        check("RT6b", "映射面板真实鼠标事件流（on_mouse + 视口坐标换算）：切自定义页 → 点录制保持手型自动保存 → 切绑定动作 → 重录替换保动作 → 删除二次确认 → 回内置页",
              panel_ok, panel_detail)

    finally:
        # 全局兜底清理与状态恢复
        for d in spawned:
            try:
                d.cleanup()
            except Exception:
                pass
        reap_test_processes(tmp_token)
        time.sleep(0.8)
        for sf, bp in backups.items():
            try:
                if os.path.isfile(bp):
                    shutil.copy2(bp, sf)
            except Exception:
                pass
        shutil.rmtree(tmp_root, ignore_errors=True)
        # 校验系统里没有遗留我们测试进程或孤儿托盘
        left_ps = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             f"(Get-CimInstance Win32_Process | Where-Object {{ $_.CommandLine -like '*{tmp_token}*' }} | Measure-Object).Count"],
            capture_output=True, text=True, timeout=15).stdout.strip()
        print(f"[CHECK] 测试结束后残留测试相关进程数={left_ps}", flush=True)

    print("\n================ 复测汇总 ================", flush=True)
    print(f"TOTAL={len(RESULTS)}  PASSED={len(RESULTS)-len(FAILS)}  FAILED={len(FAILS)}  FAIL_IDS={FAILS}", flush=True)
    write_json_atomic(os.path.join(HERE, "test_e2e_ux_retest_result.json"),
                      {"total": len(RESULTS), "passed": len(RESULTS) - len(FAILS), "fails": FAILS, "cases": RESULTS})
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
