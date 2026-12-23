# -*- coding: utf-8 -*-
"""Windows 窗口应用图标工具：给 OpenCV 窗口设置 QuickFinger 图标与任务栏标识。"""

from __future__ import annotations

import ctypes
import os
from ctypes import wintypes

APP_USER_MODEL_ID = "QuickFinger.Desktop"

WM_SETICON = 0x0080
ICON_SMALL = 0
ICON_BIG = 1
IMAGE_ICON = 1
LR_LOADFROMFILE = 0x0010
SM_CXICON = 11
SM_CYICON = 12
SM_CXSMICON = 49
SM_CYSMICON = 50
GCLP_HICON = -14
GCLP_HICONSM = -34

_ICON_CACHE: dict[tuple[str, bool], int] = {}


def set_process_app_user_model_id(app_id: str = APP_USER_MODEL_ID) -> bool:
    """为当前进程设置 AppUserModelID，让任务栏按 QuickFinger 分组并显示其窗口图标。"""
    if os.name != "nt":
        return False
    try:
        shell32 = ctypes.windll.shell32
        fn = shell32.SetCurrentProcessExplicitAppUserModelID
        fn.argtypes = [wintypes.LPCWSTR]
        fn.restype = ctypes.c_long
        return int(fn(app_id)) == 0
    except Exception:
        return False


def _load_icon(path: str, small: bool) -> int:
    """加载 ICO 为 HICON（缓存，进程退出前不销毁）。"""
    key = (os.path.normcase(os.path.abspath(path)), bool(small))
    cached = _ICON_CACHE.get(key)
    if cached:
        return cached
    if not path or not os.path.isfile(path):
        return 0
    try:
        u = ctypes.windll.user32
        u.GetSystemMetrics.argtypes = [ctypes.c_int]
        u.GetSystemMetrics.restype = ctypes.c_int
        cx = int(u.GetSystemMetrics(SM_CXSMICON if small else SM_CXICON)) or (16 if small else 32)
        cy = int(u.GetSystemMetrics(SM_CYSMICON if small else SM_CYICON)) or (16 if small else 32)
        u.LoadImageW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT,
                                 ctypes.c_int, ctypes.c_int, wintypes.UINT]
        u.LoadImageW.restype = wintypes.HANDLE
        hicon = int(u.LoadImageW(None, path, IMAGE_ICON, cx, cy, LR_LOADFROMFILE) or 0)
    except Exception:
        return 0
    if hicon:
        _ICON_CACHE[key] = hicon
    return hicon


def find_window(title: str) -> int:
    """按精确标题查找顶层窗口句柄。"""
    if os.name != "nt" or not title:
        return 0
    try:
        u = ctypes.windll.user32
        u.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
        u.FindWindowW.restype = wintypes.HWND
        return int(u.FindWindowW(None, title) or 0)
    except Exception:
        return 0


def apply_icon_to_hwnd(hwnd: int, icon_path: str) -> bool:
    """给指定窗口设置大/小图标（任务栏、Alt+Tab、标题栏都会使用）。"""
    if os.name != "nt" or not hwnd or not icon_path or not os.path.isfile(icon_path):
        return False
    big = _load_icon(icon_path, small=False)
    small = _load_icon(icon_path, small=True)
    if not big and not small:
        return False
    ok = False
    try:
        u = ctypes.windll.user32
        u.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        u.SendMessageW.restype = wintypes.LPARAM
        if big:
            u.SendMessageW(hwnd, WM_SETICON, ICON_BIG, big)
            ok = True
        if small:
            u.SendMessageW(hwnd, WM_SETICON, ICON_SMALL, small)
            ok = True
    except Exception:
        pass
    # 同步设置窗口类图标，供之后重建的 OpenCV 窗口与任务栏兜底使用
    try:
        u = ctypes.windll.user32
        set_class = u.SetClassLongPtrW
        set_class.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_void_p]
        set_class.restype = ctypes.c_void_p
        if big:
            set_class(hwnd, GCLP_HICON, ctypes.c_void_p(big))
        if small:
            set_class(hwnd, GCLP_HICONSM, ctypes.c_void_p(small))
    except Exception:
        pass
    return ok


def apply_window_icon(title: str, icon_path: str) -> bool:
    """按窗口标题给顶层窗口设置应用图标。"""
    hwnd = find_window(title)
    if not hwnd:
        return False
    return apply_icon_to_hwnd(hwnd, icon_path)