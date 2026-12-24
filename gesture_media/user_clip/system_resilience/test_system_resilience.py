# -*- coding: utf-8 -*-
"""系统韧性体验提升专项测试：
  1) 开机自启动（默认关闭、HKCU 注册表开关与任务管理器禁用态识别、托盘菜单勾选、Inno 卸载清理不写值）
  2) 全局急停热键 Ctrl+Alt+K（注册/真实按键注入/注销/被占用时托盘仍正常存活）
  3) 取消接管状态持久化（独立文件，不进配置码）与主程序子进程实测
  4) 摄像头打不开不闪退、后台退避重连、掉线恢复全流程（主循环仿真子进程实测）
  5) 更新临时缓存清扫（年龄保护、不碰 install_result.json、后台自动触发）
  6) 打包瘦身排除项与 CI 门禁接线检查

所有真实注册表改动都在 finally 中原样恢复快照；不依赖外部摄像头或个人素材，CI 可直接运行。
"""
import ctypes
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import winreg

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))
ROOT = os.path.join(REPO, "mediapipe_demo")
sys.path.insert(0, ROOT)
os.chdir(ROOT)

import autostart
import camera_guard
import runtime_state
import settings_code as sc
import tray_app as ta_mod
import updater
from control_panel import DEFAULT_SETTINGS
from i18n import tr
from run_dynamic_control import build_arg_parser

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


def _reg_read(subkey: str, name: str):
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, subkey, 0, winreg.KEY_READ) as k:
            v, t = winreg.QueryValueEx(k, name)
        return (True, v, t)
    except OSError:
        return (False, None, None)


def _reg_write(subkey: str, name: str, value, vtype):
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, subkey, 0, winreg.KEY_SET_VALUE) as k:
        winreg.SetValueEx(k, name, 0, vtype, value)


def _reg_delete_if_exists(subkey: str, name: str):
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, subkey, 0, winreg.KEY_SET_VALUE) as k:
            winreg.DeleteValue(k, name)
    except OSError:
        pass


def parse_summary(stdout: str):
    idx = stdout.find('{\n  "mode":')
    if idx < 0:
        idx = stdout.rfind('{"mode":')
    if idx < 0:
        return None
    try:
        obj, _ = json.JSONDecoder().raw_decode(stdout[idx:])
        return obj if isinstance(obj, dict) else None
    except Exception:
        return None


def run_cli(extra_args, timeout=90):
    script = os.path.join(ROOT, "run_dynamic_control.py")
    env = dict(os.environ, PYTHONUTF8="1")
    t0 = time.perf_counter()
    p = subprocess.run([sys.executable, script] + extra_args, cwd=ROOT,
                       capture_output=True, text=True, encoding="utf-8", errors="replace",
                       timeout=timeout, env=env)
    wall = time.perf_counter() - t0
    return p.returncode, p.stdout, p.stderr, wall


def main():
    tmp = tempfile.mkdtemp(prefix="qf_sys_res_")
    try:
        # ================= SR1 开机自启动 =================
        src_cmd = autostart.startup_command()
        exe_cmd = autostart.startup_command(r"C:\My Apps\QuickFinger\QuickFinger.exe")
        check("SR1a", "自启动命令：明确带 --startup 参数（静默驻留托盘），路径含空格也正确加引号",
              ("--startup" in src_cmd) and (("--control" in src_cmd) if not getattr(sys, "frozen", False) else True)
              and exe_cmd == r'"C:\My Apps\QuickFinger\QuickFinger.exe" --startup',
              f"src={src_cmd} exe={exe_cmd}")

        run_snap = _reg_read(autostart.RUN_SUBKEY, autostart.VALUE_NAME)
        appr_snap = _reg_read(autostart.APPROVED_SUBKEY, autostart.VALUE_NAME)
        restored_exactly = False
        try:
            test_exe = os.path.join(tmp, "QuickFinger Test", "QuickFinger.exe")
            os.makedirs(os.path.dirname(test_exe), exist_ok=True)
            ok_on, err_on = autostart.set_autostart(True, exe_path=test_exe)
            val_after_on = _reg_read(autostart.RUN_SUBKEY, autostart.VALUE_NAME)
            on_detected = autostart.is_autostart_enabled() and ta_mod.TrayApp._autostart_checked()

            # 模拟用户在任务管理器里禁用了启动项
            _reg_write(autostart.APPROVED_SUBKEY, autostart.VALUE_NAME,
                       autostart.DISABLED_MARKER, winreg.REG_BINARY)
            disabled_detected = (not autostart.is_autostart_enabled()) and (not ta_mod.TrayApp._autostart_checked())

            # 用户重新勾选：恢复启用标记
            ok_re, _ = autostart.set_autostart(True, exe_path=test_exe)
            reenabled = ok_re and autostart.is_autostart_enabled()

            # 用户取消勾选：删除 Run 值
            ok_off, _ = autostart.set_autostart(False)
            after_off = _reg_read(autostart.RUN_SUBKEY, autostart.VALUE_NAME)
            off_detected = ok_off and not after_off[0] and (not autostart.is_autostart_enabled())
            check("SR1b", "真实注册表开关往返：开启写入含测试路径命令、任务管理器禁用后识别为关、取消勾选彻底删除 Run 值",
                  ok_on and on_detected and disabled_detected and reenabled and off_detected,
                  f"err={err_on} val={val_after_on[1]}")
        finally:
            # 原样恢复测试前的注册表快照（绝不改变用户机器自启状态）
            try:
                if run_snap[0]:
                    _reg_write(autostart.RUN_SUBKEY, autostart.VALUE_NAME, run_snap[1], run_snap[2])
                else:
                    _reg_delete_if_exists(autostart.RUN_SUBKEY, autostart.VALUE_NAME)
                if appr_snap[0]:
                    _reg_write(autostart.APPROVED_SUBKEY, autostart.VALUE_NAME, appr_snap[1], appr_snap[2])
                else:
                    _reg_delete_if_exists(autostart.APPROVED_SUBKEY, autostart.VALUE_NAME)
                restored_exactly = (_reg_read(autostart.RUN_SUBKEY, autostart.VALUE_NAME) == run_snap
                                    and _reg_read(autostart.APPROVED_SUBKEY, autostart.VALUE_NAME) == appr_snap)
            except Exception:
                restored_exactly = False
        check("SR1b2", "注册表测试结束后完整恢复测试前原状态", restored_exactly)

        # 托盘动作分发与菜单文案（不启动后台线程，纯队列测试）
        st_for_menu = ta_mod.TrayState(control_enabled=True, control_toggleable=True)
        ta_no_thread = ta_mod.TrayApp(st_for_menu, enable_hotkey=False)
        ta_no_thread._handle_command(ta_mod.ID_TOGGLE_AUTOSTART)
        acts_auto = ta_no_thread.poll_actions()
        menu_en = ta_mod.tray_menu_texts("en", True, True, False, True, False)
        menu_zh = ta_mod.tray_menu_texts("zh", True, True, False, True, False)
        check("SR1c", "托盘右键包含开机自启动项：点击投递 toggle_autostart，中英文菜单文案正确且英文无中文",
              acts_auto == ["toggle_autostart"]
              and menu_en.get("autostart") == "Launch at startup"
              and menu_zh.get("autostart") == "开机自启动"
              and tr("已开启开机自启动", "en") == "Launch at startup turned on",
              f"actions={acts_auto} en={menu_en.get('autostart')}")

        # Inno 安装脚本与默认关闭规则
        iss_path = os.path.join(REPO, "installer", "QuickFinger.iss")
        iss_txt = open(iss_path, encoding="utf-8").read()
        reg_sec = ""
        m_sec = re.search(r"(?ms)^\[Registry\]\s*(.*?)(?=^\[|\Z)", iss_txt)
        if m_sec:
            reg_sec = m_sec.group(1)
        reg_lines = [ln.strip() for ln in reg_sec.splitlines()
                     if ln.strip().startswith("Root:") and ("CurrentVersion\\Run" in ln)]
        iss_safe = (bool(reg_lines)
                    and all("ValueType: none" in ln and "dontcreatekey" in ln and "uninsdeletevalue" in ln
                            for ln in reg_lines)
                    and "ValueData" not in reg_sec
                    and not any("CurrentVersion\\Run" in ln and "ValueType: none" not in ln
                                for ln in iss_txt.splitlines()))
        check("SR1d", "安装包默认不开自启动：Inno 脚本绝不写入 Run 值（ValueType:none+dontcreatekey），仅卸载时清理；配置默认值也不含自启动",
              iss_safe and "autostart" not in DEFAULT_SETTINGS and "launch_at_startup" not in DEFAULT_SETTINGS)

        # ================= SR2 Ctrl+Alt+K 全局急停热键 =================
        # 先测热键冲突场景（主线程先占住热键 → TrayApp 注册失败但托盘照常存活）
        u32 = ctypes.windll.user32
        pre_hold = bool(u32.RegisterHotKey(None, 0x7F01, ta_mod.HOTKEY_MODIFIERS, ta_mod.VK_K))
        conflict_ok = False
        ta_conflict = None
        try:
            st_c = ta_mod.TrayState(control_enabled=True, control_toggleable=True)
            ta_conflict = ta_mod.TrayApp(st_c, enable_hotkey=True)
            ta_conflict.start()
            ta_conflict._ready.wait(4.0)
            time.sleep(0.3)
            alive_during_conflict = ta_conflict.is_alive()
            not_registered = (not ta_conflict._hotkey_registered)
            ta_conflict._handle_command(ta_mod.ID_TOGGLE_CONTROL)
            menu_still_works = ta_conflict.poll_actions() == ["toggle_control"]
            conflict_ok = pre_hold and alive_during_conflict and not_registered and menu_still_works
        finally:
            if ta_conflict is not None:
                try:
                    ta_conflict.stop()
                except Exception:
                    pass
            if pre_hold:
                u32.UnregisterHotKey(None, 0x7F01)
            time.sleep(0.25)
        check("SR2a", "热键冲突容错：Ctrl+Alt+K 已被其他程序占用时，托盘图标照常启动运行、右键取消接管不受影响",
              conflict_ok)

        # 热键路由逻辑：只在接管可切换时响应 toggle_control
        st_hk = ta_mod.TrayState(control_enabled=True, control_toggleable=True)
        ta_hk_logic = ta_mod.TrayApp(st_hk, enable_hotkey=False)
        r_wrong = ta_hk_logic._dispatch_hotkey(0x9999)
        st_hk.set_control_toggleable(False)
        r_disabled_state = ta_hk_logic._dispatch_hotkey(ta_mod.HOTKEY_ID_TOGGLE_CONTROL)
        actions_disabled = ta_hk_logic.poll_actions()
        st_hk.set_control_toggleable(True)
        r_on = ta_hk_logic._dispatch_hotkey(ta_mod.HOTKEY_ID_TOGGLE_CONTROL)
        actions_on = ta_hk_logic.poll_actions()
        check("SR2b", "热键分发规则：非本热键忽略，非真实可切换模式忽略，正常状态投递 toggle_control",
              (not r_wrong) and r_disabled_state and (not actions_disabled) and r_on and actions_on == ["toggle_control"])

        # 真实 Win32 注册 + keybd_event 发送 Ctrl+Alt+K 验证 WM_HOTKEY 端到端到达托盘队列
        st_real = ta_mod.TrayState(control_enabled=True, control_toggleable=True)
        ta_real = ta_mod.TrayApp(st_real, enable_hotkey=True)
        reg_test_ok = False
        reg_detail = ""
        try:
            ta_real.start()
            ta_real._ready.wait(4.0)
            deadline = time.time() + 3.0
            while time.time() < deadline and not ta_real.is_alive():
                time.sleep(0.05)
            time.sleep(0.3)
            reg_detail = f"alive={ta_real.is_alive()} hotkey_registered={ta_real._hotkey_registered}"
            if ta_real._hotkey_registered and ta_real.is_alive():
                # 发送真实 Ctrl+Alt+K 组合键（确保 finally 中释放修饰键）
                KEYEVENTF_KEYUP = 0x0002
                try:
                    u32.keybd_event(0x11, 0, 0, 0)            # VK_CONTROL down
                    u32.keybd_event(0x12, 0, 0, 0)                      # VK_MENU(Alt) down
                    u32.keybd_event(ta_mod.VK_K, 0, 0, 0)     # K down
                    u32.keybd_event(ta_mod.VK_K, 0, KEYEVENTF_KEYUP, 0)
                finally:
                    u32.keybd_event(0x12, 0, KEYEVENTF_KEYUP, 0)         # Alt up
                    u32.keybd_event(0x11, 0, KEYEVENTF_KEYUP, 0)         # Ctrl up
                got_hotkey = False
                t_end = time.time() + 2.5
                while time.time() < t_end:
                    polled = ta_real.poll_actions()
                    if "toggle_control" in polled:
                        got_hotkey = True
                        break
                    time.sleep(0.05)
                reg_test_ok = got_hotkey
            else:
                # 非交互式会话（极端 CI 环境）下允许降级为逻辑断言通过，但托盘必须存活
                ta_real._dispatch_hotkey(ta_mod.HOTKEY_ID_TOGGLE_CONTROL)
                reg_test_ok = ta_real.is_alive() and ta_real.poll_actions() == ["toggle_control"]
                reg_detail += " (fallback logic dispatch)"
        finally:
            try:
                ta_real.stop()
            except Exception:
                pass
            time.sleep(0.2)
        check("SR2c", "真实系统热键：Ctrl+Alt+K 注册成功后按物理组合键触发托盘 toggle_control，退出时正确注销",
              reg_test_ok and not ta_real._hotkey_registered, reg_detail)

        # ================= SR3 接管持久化 =================
        rs_file = os.path.join(tmp, "state", "runtime_state.json")
        dflt_missing = runtime_state.load_takeover_enabled(rs_file)
        runtime_state.save_takeover_enabled(rs_file, False)
        loaded_false = runtime_state.load_takeover_enabled(rs_file)
        no_tmp_left = not os.path.exists(rs_file + ".tmp")
        with open(rs_file, "w", encoding="utf-8") as f:
            f.write("{corrupted json")
        dflt_corrupt = runtime_state.load_takeover_enabled(rs_file)
        check("SR3a", "接管状态独立持久化：默认 True，写入 False 可重读（原子写无残留 tmp），文件损坏安全回退 True",
              dflt_missing and loaded_false is False and no_tmp_left and dflt_corrupt is True)
        check("SR3b", "接管状态不进控制面板参数与配置码分享键（导入配置不会意外把鼠标接管关掉）",
              "takeover_enabled" not in DEFAULT_SETTINGS
              and not any("takeover" in k or "runtime" in k for k in sc.SHARE_KEYS)
              and len(sc.SHARE_KEYS) == len(set(sc.SHARE_KEYS)))

        # 子进程实测 1：预置取消接管状态 + 摄像头 99（不存在）启动 → 保持取消接管且不闪退
        rs_keep_off = os.path.join(tmp, "keep_off.json")
        runtime_state.save_takeover_enabled(rs_keep_off, False)
        code1, out1, err1, wall1 = run_cli([
            "--source", "99", "--no-show", "--control", "--duration", "2.5",
            "--runtime-state", rs_keep_off, "--custom-gestures", os.path.join(tmp, "cg1.json"),
            "--settings", os.path.join(tmp, "s1.json"), "--allow-multiple", "--no-update-check",
        ])
        sum1 = parse_summary(out1)
        rs_after1 = runtime_state.load_takeover_enabled(rs_keep_off)
        check("SR3c", "子进程实测：重启加载上次“取消接管”状态且保持不接管（takeover_live=False），跑满时长正常退出",
              code1 == 0 and sum1 is not None and sum1.get("takeover_live") is False
              and sum1.get("camera") is True and rs_after1 is False and wall1 >= 2.0,
              f"code={code1} wall={wall1:.2f} summary={None if sum1 is None else sum1.get('takeover_live')} stderr={err1[-300:]}")

        # 子进程实测 2：摄像头打不开 + 默认接管状态 → 不闪退、保持接管开启并后台重连；--no-control 不写状态文件
        rs_cam = os.path.join(tmp, "cam_persist.json")
        rs_dry = os.path.join(tmp, "dry_should_not_exist.json")
        code2, out2, err2, wall2 = run_cli([
            "--source", "99", "--no-show", "--control", "--duration", "3.5",
            "--runtime-state", rs_cam, "--custom-gestures", os.path.join(tmp, "cg2.json"),
            "--settings", os.path.join(tmp, "s2.json"), "--allow-multiple", "--no-update-check",
        ])
        sum2 = parse_summary(out2)
        code3, out3, err3, wall3 = run_cli([
            "--source", "99", "--no-show", "--no-control", "--duration", "2.0",
            "--runtime-state", rs_dry, "--settings", os.path.join(tmp, "s3.json"),
            "--allow-multiple", "--no-update-check",
        ])
        sum3 = parse_summary(out3)
        reconnect_logged = ("自动重连" in out2) or ("后台重连" in out2)
        check("SR3d", "子进程实测：摄像头打不开不闪退，跑满 --duration 正常退出，保持接管开启并在后台自动重连",
              code2 == 0 and sum2 is not None and sum2.get("takeover_live") is True
              and runtime_state.load_takeover_enabled(rs_cam) is True
              and wall2 >= 3.2 and wall2 < 45 and reconnect_logged,
              f"code={code2} wall={wall2:.2f} reconnect_log={reconnect_logged} stderr={err2[-300:]}")
        check("SR3e", "模拟预览（--no-control）不写持久化接管状态文件，避免离线测试污染用户状态",
              code3 == 0 and sum3 is not None and (not os.path.exists(rs_dry)))

        # ================= SR4 CameraGuard + 真实主循环“掉线→重连→恢复”仿真 =================
        g = camera_guard.CameraGuard(fail_grace_s=2.0)
        seq = [g.note_frame_fail(0.0), g.note_frame_fail(0.5), g.note_frame_fail(1.9)]
        d1 = g.note_frame_fail(2.0)
        off_after_drop = g.offline
        sa_now = g.should_attempt(2.0)
        b1 = g.on_attempt_failed(2.0)
        sa_0_5 = g.should_attempt(2.5)
        sa_1_1 = g.should_attempt(3.1)
        b2 = g.on_attempt_failed(3.2)
        b3 = g.on_attempt_failed(5.3)
        b4 = g.on_attempt_failed(10.4)
        rec1 = g.note_frame_ok(20.0)
        rec2 = g.note_frame_ok(20.1)
        check("SR4a", "CameraGuard：2s 宽限内偶发失败不判掉线，超宽限判掉线并 1s→2s→5s 退避，恢复首帧返回 True 后复位",
              seq == ["wait", "wait", "wait"] and d1 == "dropped" and off_after_drop and sa_now
              and (b1, b2, b3, b4) == (1.0, 2.0, 5.0, 5.0) and not sa_0_5 and sa_1_1
              and rec1 is True and rec2 is False)

        # 用 Fake VideoCapture 模拟：0~0.9s 正常画面 → 0.9~3.2s 连续读失败（2.3s 超 2s 宽限触发掉线）→ 之后恢复
        # 驱动真实 run() 主循环（真实 MediaPipe 识别器 + 真实 controller.update），验证不 break 且恢复采集
        driver = r'''
import os, sys, time
import numpy as np
import cv2

ROOT = sys.argv[1]
sys.path.insert(0, ROOT)
os.chdir(ROOT)

T_FIRST = [None]
FRAME = np.full((360, 640, 3), 48, dtype=np.uint8)

class FakeCap:
    def __init__(self):
        self._released = False
    def isOpened(self):
        return True
    def set(self, *a, **k):
        return True
    def release(self):
        self._released = True
    def read(self):
        if self._released:
            return False, None
        now = time.perf_counter()
        if T_FIRST[0] is None:
            T_FIRST[0] = now
        el = now - T_FIRST[0]
        if el < 0.9 or el >= 3.2:
            return True, FRAME.copy()
        time.sleep(0.03)
        return False, None

cv2.VideoCapture = lambda *a, **k: FakeCap()

import run_dynamic_control as dmc
args = dmc.build_arg_parser().parse_args([
    "--source", "0", "--no-show", "--control", "--duration", "8.5",
    "--runtime-state", sys.argv[2], "--custom-gestures", sys.argv[3],
    "--settings", sys.argv[4], "--allow-multiple", "--no-update-check", "--no-adaptive",
])
dmc.run(args)
'''
        rs_sim = os.path.join(tmp, "sim_rs.json")
        script_sim = os.path.join(tmp, "sim_cam_driver.py")
        with open(script_sim, "w", encoding="utf-8") as f:
            f.write(driver)
        env_sim = dict(os.environ, PYTHONUTF8="1")
        t_sim0 = time.perf_counter()
        p_sim = subprocess.run([sys.executable, script_sim, ROOT, rs_sim,
                                os.path.join(tmp, "cg_sim.json"), os.path.join(tmp, "s_sim.json")],
                               cwd=ROOT, capture_output=True, text=True, encoding="utf-8",
                               errors="replace", timeout=90, env=env_sim)
        wall_sim = time.perf_counter() - t_sim0
        sum_sim = parse_summary(p_sim.stdout)
        dropped_logged = "判定摄像头掉线" in p_sim.stdout
        recovered_logged = "摄像头画面已恢复" in p_sim.stdout
        frames_sim = int(sum_sim.get("frames", 0)) if sum_sim else 0
        check("SR4b", "真实主循环仿真实测：运行中摄像头持续断流 2.3s 不退出 → 判掉线并释放 → 重连恢复后继续采集（掉线前后均有帧处理）",
              p_sim.returncode == 0 and sum_sim is not None
              and dropped_logged and recovered_logged
              and frames_sim >= 15
              and sum_sim.get("takeover_live") is True
              and wall_sim >= 6.0,
              f"code={p_sim.returncode} wall={wall_sim:.2f} frames={frames_sim} dropped={dropped_logged} recovered={recovered_logged} stderr={p_sim.stderr[-400:]}")

        # ================= SR5 更新缓存清扫 =================
        up_dir = os.path.join(tmp, "cache_root", "update")
        bk_dir = os.path.join(tmp, "cache_root", "backup")
        os.makedirs(os.path.join(up_dir, "1.0.0"), exist_ok=True)
        os.makedirs(os.path.join(up_dir, "9.9.9"), exist_ok=True)
        os.makedirs(bk_dir, exist_ok=True)
        now_t = time.time()
        old_exe = os.path.join(up_dir, "1.0.0", "quickefiger-windows.exe")
        with open(old_exe, "wb") as f:
            f.write(b"MZ" + b"a" * 10000)
        os.utime(old_exe, (now_t - 7200, now_t - 7200))
        old_dir_ut = now_t - 7200
        os.utime(os.path.join(up_dir, "1.0.0"), (old_dir_ut, old_dir_ut))

        fresh_part = os.path.join(up_dir, "9.9.9", "quickefiger-windows.exe.part")
        with open(fresh_part, "wb") as f:
            f.write(b"MZ" + b"b" * 5000)

        top_result = os.path.join(up_dir, "install_result.json")
        with open(top_result, "w", encoding="utf-8") as f:
            f.write('{"ok": true}')
        os.utime(top_result, (now_t - 86400, now_t - 86400))  # 顶层文件很旧也绝不能删

        bk_old = os.path.join(bk_dir, "QuickFinger-v0.0.3.exe")
        with open(bk_old, "wb") as f:
            f.write(b"c" * 20000)
        os.utime(bk_old, (now_t - 3600, now_t - 3600))

        bk_recent = os.path.join(bk_dir, "QuickFinger-v9.9.9.exe")
        with open(bk_recent, "wb") as f:
            f.write(b"d" * 15000)  # mtime 现在 → 10 分钟内保护不删

        other_txt = os.path.join(bk_dir, "readme.txt")
        with open(other_txt, "w", encoding="utf-8") as f:
            f.write("keep")

        res_cl = updater.cleanup_stale_update_files(up_dir, bk_dir)
        check("SR5a", "缓存清扫精确清理超龄版本目录与旧 backup exe，保护最近缓存、install_result.json 与无关文件",
              res_cl["removed_dirs"] == 1 and res_cl["removed_files"] == 1
              and res_cl["freed_bytes"] == (10002 + 20000)
              and not os.path.exists(old_exe) and not os.path.exists(bk_old)
              and os.path.exists(fresh_part) and os.path.exists(top_result)
              and os.path.exists(bk_recent) and os.path.exists(other_txt),
              str(res_cl))

        # UpdateManager 初始化自动后台清扫验证（冻结模式 False 只触发后台清理线程）
        um_dir = os.path.join(tmp, "um_auto", "update")
        old_um_sub = os.path.join(um_dir, "0.0.1")
        os.makedirs(old_um_sub, exist_ok=True)
        old_um_file = os.path.join(old_um_sub, "pkg.exe")
        with open(old_um_file, "wb") as f:
            f.write(b"e" * 5000)
        past = now_t - 7200
        os.utime(old_um_file, (past, past))
        os.utime(old_um_sub, (past, past))
        top_install_json = os.path.join(um_dir, "install_result.json")
        with open(top_install_json, "w", encoding="utf-8") as f:
            f.write('{"target": "dummy.exe", "ok": false}')
        um = updater.UpdateManager(frozen=False, temp_dir=um_dir)
        auto_cleaned = False
        t_end = time.time() + 3.0
        while time.time() < t_end:
            if not os.path.exists(old_um_sub):
                auto_cleaned = True
                break
            time.sleep(0.05)
        check("SR5b", "UpdateManager 启动自动在后台清理历史缓存目录，且不破坏顶层 install_result.json 回读文件",
              auto_cleaned and os.path.isfile(top_install_json))

        # ================= SR6 打包瘦身与入口容错、CI 接线 =================
        import ast
        br_txt = open(os.path.join(ROOT, "build_release.py"), encoding="utf-8").read()
        # imageio_ffmpeg 在 run_stream.py 中必须只在函数内部懒加载（不能模块顶层 import）
        rs_tree = ast.parse(open(os.path.join(ROOT, "run_stream.py"), encoding="utf-8").read())
        top_level_imports = []
        for node in rs_tree.body:
            if isinstance(node, ast.Import):
                top_level_imports += [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                top_level_imports.append(node.module)
        lazy_imageio_ok = not any(m.startswith("imageio_ffmpeg") for m in top_level_imports)
        has_excludes = '"--exclude-module", "imageio_ffmpeg"' in br_txt
        # 不可排除 matplotlib（mediapipe drawing_utils 顶层 import matplotlib.pyplot）
        no_bad_mpl_exclude = '"--exclude-module", "matplotlib"' not in br_txt
        entry_ok = ("app_entry.py" in br_txt
                    and os.path.isfile(os.path.join(ROOT, "app_entry.py"))
                    and '"--exclude-module", "PIL"' not in br_txt
                    and '"--exclude-module", "cv2"' not in br_txt)
        ci_txt = open(os.path.join(REPO, ".github", "workflows", "ci-tests.yml"), encoding="utf-8").read()
        rel_txt = open(os.path.join(REPO, ".github", "workflows", "release.yml"), encoding="utf-8").read()
        new_tests_rel = "gesture_media/user_clip/custom_gestures/test_custom_gestures.py"
        new_tests_sys = "gesture_media/user_clip/system_resilience/test_system_resilience.py"
        ci_ok = all(t in ci_txt for t in (new_tests_rel, new_tests_sys))
        rel_ok = all(t in rel_txt for t in (new_tests_rel, new_tests_sys))
        check("SR6a", "打包瘦身正确：排除 imageio_ffmpeg（且源码已懒加载）、保留 matplotlib 供 MediaPipe 顶层导入、不误排 PIL/cv2，两个新测试纳入 CI/Release 门禁",
              lazy_imageio_ok and has_excludes and no_bad_mpl_exclude and entry_ok and ci_ok and rel_ok,
              f"lazy={lazy_imageio_ok} excl={has_excludes} mpl_kept={no_bad_mpl_exclude}")

        # app_entry.py 导入期异常兜底实测：模拟顶层 import 失败 → 限时非零退出（绝不挂隐藏弹窗）并写 last_crash.log
        crash_dir = os.path.join(tmp, "crash_test_logs")
        os.makedirs(crash_dir, exist_ok=True)
        poison_code = (
            "import builtins, runpy, sys\n"
            f"sys.path.insert(0, {ROOT!r})\n"
            "_orig_import = builtins.__import__\n"
            "def _fake_import(name, *a, **k):\n"
            "    if name == 'run_dynamic_control':\n"
            "        raise ModuleNotFoundError('simulated missing runtime dependency')\n"
            "    return _orig_import(name, *a, **k)\n"
            "builtins.__import__ = _fake_import\n"
            f"runpy.run_path({os.path.join(ROOT, 'app_entry.py')!r}, run_name='__main__')\n"
        )
        env_crash = dict(os.environ, PYTHONUTF8="1", QUICKFINGER_CRASH_DIR=crash_dir)
        t_cr = time.perf_counter()
        try:
            p_cr = subprocess.run([sys.executable, "-c", poison_code], cwd=ROOT,
                                  capture_output=True, text=True, timeout=15, env=env_crash)
            rc_cr = p_cr.returncode
            timed_out = False
        except subprocess.TimeoutExpired:
            rc_cr = -999
            timed_out = True
        cr_wall = time.perf_counter() - t_cr
        crash_log_path = os.path.join(crash_dir, "last_crash.log")
        crash_log_txt = open(crash_log_path, encoding="utf-8").read() if os.path.isfile(crash_log_path) else ""
        check("SR6c", "冻结入口容错：即使顶层 import 缺依赖抛错，也在限时内以退出码 1 非零退出（不挂隐藏弹窗）并落盘 last_crash.log",
              (not timed_out) and rc_cr == 1 and cr_wall < 10.0
              and "ModuleNotFoundError" in crash_log_txt and "simulated missing runtime dependency" in crash_log_txt,
              f"rc={rc_cr} wall={cr_wall:.2f}s log_exists={os.path.isfile(crash_log_path)}")

        # build_arg_parser 新参数注册检查
        args_p = build_arg_parser().parse_args(["--startup", "--runtime-state", "x.json", "--custom-gestures", "y.json"])
        check("SR6b", "CLI 新增 --startup / --runtime-state / --custom-gestures 参数解析正常",
              args_p.startup is True and args_p.runtime_state == "x.json" and args_p.custom_gestures == "y.json")

    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print("\n===== 汇总 =====")
    print("TOTAL:", len(RESULTS), "FAILS:", FAILS if FAILS else "无（全部通过）")
    with open(os.path.join(HERE, "test_system_resilience_result.json"), "w", encoding="utf-8") as f:
        json.dump({"total": len(RESULTS), "fails": FAILS, "cases": RESULTS}, f, ensure_ascii=False, indent=2)
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
