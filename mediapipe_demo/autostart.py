# -*- coding: utf-8 -*-
"""开机自启动（当前用户 HKCU，无需管理员权限）。

设计约束：
  - 默认关闭：安装包不写开机启动项，只有用户在托盘右键菜单主动勾选才写入；
  - 识别 Windows 任务管理器「启动应用」里的禁用状态（StartupApproved 首字节 0x03 = 禁用）；
  - 取消勾选时删除 Run 值并同步禁用标记，卸载时由 Inno 脚本清理残留 Run 值；
  - 所有公开函数捕获 OSError，绝不因注册表权限/异常导致程序崩溃。
"""

from __future__ import annotations

import os
import sys

VALUE_NAME = "QuickFinger"
RUN_SUBKEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
APPROVED_SUBKEY = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run"

ENABLED_MARKER = b"\x02\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00"
DISABLED_MARKER = b"\x03\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00"


def startup_command(exe_path: str | None = None) -> str:
    """生成开机自启命令：带 --startup 参数静默进托盘。"""
    if exe_path:
        return f'"{exe_path}" --startup'
    if bool(getattr(sys, "frozen", False)):
        return f'"{sys.executable}" --startup'
    script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "run_dynamic_control.py")
    return f'"{sys.executable}" "{script}" --startup --control'


def _is_approved_disabled(data) -> bool:
    """StartupApproved 二进制数据首字节 0x03 表示被任务管理器禁用（04 亦为部分版本禁用态）。"""
    if isinstance(data, (bytes, bytearray)) and len(data) >= 1:
        return int(data[0]) in (0x03, 0x04)
    return False


def is_autostart_enabled() -> bool:
    """读取当前是否已开启开机自启动（含未被任务管理器禁用）。"""
    if sys.platform != "win32":
        return False
    try:
        import winreg
    except Exception:
        return False
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_SUBKEY, 0, winreg.KEY_READ) as rk:
            val, vtype = winreg.QueryValueEx(rk, VALUE_NAME)
        if vtype not in (winreg.REG_SZ, winreg.REG_EXPAND_SZ) or not str(val or "").strip():
            return False
    except OSError:
        return False
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, APPROVED_SUBKEY, 0, winreg.KEY_READ) as ak:
            adata, _ = winreg.QueryValueEx(ak, VALUE_NAME)
        if _is_approved_disabled(adata):
            return False
    except OSError:
        pass
    return True


def set_autostart(enabled: bool, exe_path: str | None = None) -> tuple[bool, str]:
    """开启或关闭开机自启动，返回 (是否成功, 错误信息)。

    开启时写入带 --startup 的命令，并把 StartupApproved 标记重置为启用，
    避免之前被任务管理器禁用后勾选了也无法自启的情况。
    """
    if sys.platform != "win32":
        return False, "Only supported on Windows"
    try:
        import winreg
    except Exception as exc:
        return False, str(exc)

    try:
        if enabled:
            cmd = startup_command(exe_path)
            with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, RUN_SUBKEY, 0,
                                    winreg.KEY_SET_VALUE) as rk:
                winreg.SetValueEx(rk, VALUE_NAME, 0, winreg.REG_SZ, cmd)
            try:
                with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, APPROVED_SUBKEY, 0,
                                        winreg.KEY_SET_VALUE) as ak:
                    winreg.SetValueEx(ak, VALUE_NAME, 0, winreg.REG_BINARY, ENABLED_MARKER)
            except OSError:
                pass
        else:
            try:
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_SUBKEY, 0,
                                    winreg.KEY_SET_VALUE) as rk:
                    winreg.DeleteValue(rk, VALUE_NAME)
            except OSError as exc:
                if getattr(exc, "winerror", None) != 2:
                    raise
            try:
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, APPROVED_SUBKEY, 0,
                                    winreg.KEY_SET_VALUE) as ak:
                    adata, _ = winreg.QueryValueEx(ak, VALUE_NAME)
                    if isinstance(adata, (bytes, bytearray)) and len(adata) >= 12:
                        winreg.SetValueEx(ak, VALUE_NAME, 0, winreg.REG_BINARY, DISABLED_MARKER)
            except OSError:
                pass
        return True, ""
    except OSError as exc:
        return False, str(exc)
