# -*- coding: utf-8 -*-
"""QuickFinger 系统托盘（Windows 原生 Win32 API，不依赖额外第三方包）。

托盘图标运行在独立线程的隐藏窗口消息循环里；菜单点击只把动作放进线程安全队列，
由主循环在主线程统一开关 OpenCV 窗口 / 退出，避免跨线程操作窗口。
"""

from __future__ import annotations

import ctypes
import os
import queue
import threading
import time

from i18n import normalize_lang, tr
import autostart as autostart_mod

if os.name == "nt":
    from ctypes import wintypes
else:  # pragma: no cover - 仅保证非 Windows 环境可 import/编译
    wintypes = None


# ---- Win32 常量 ----
WM_NULL = 0x0000
WM_DESTROY = 0x0002
WM_CLOSE = 0x0010
WM_COMMAND = 0x0111
WM_LBUTTONUP = 0x0202
WM_LBUTTONDBLCLK = 0x0203
WM_RBUTTONUP = 0x0205
WM_CONTEXTMENU = 0x007B
WM_APP = 0x8000
WM_TRAYICON = WM_APP + 1
WM_TRAY_REFRESH = WM_APP + 2
WM_HOTKEY = 0x0312

NIM_ADD = 0
NIM_MODIFY = 1
NIM_DELETE = 2
NIF_MESSAGE = 0x0001
NIF_ICON = 0x0002
NIF_TIP = 0x0004
NIF_INFO = 0x0010
NIIF_INFO = 0x0001
NIIF_WARNING = 0x0002
NIIF_ERROR = 0x0003

MF_STRING = 0x0000
MF_GRAYED = 0x0001
MF_CHECKED = 0x0008
MF_SEPARATOR = 0x0800
TPM_RETURNCMD = 0x0100
TPM_RIGHTBUTTON = 0x0002

IMAGE_ICON = 1
LR_LOADFROMFILE = 0x0010

ID_TOGGLE_PANEL = 1001
ID_TOGGLE_PREVIEW = 1002
ID_QUIT = 1003
ID_UPDATE = 1004
ID_TOGGLE_CONTROL = 1005
ID_TOGGLE_MAPPING = 1006
ID_TOGGLE_AUTOSTART = 1007

# 全局键盘急停：Ctrl+Alt+K 切换取消/恢复接管（MOD_NOREPEAT 防止长按连发反复切换）
HOTKEY_ID_TOGGLE_CONTROL = 0x5146
MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_NOREPEAT = 0x4000
VK_K = 0x4B
HOTKEY_MODIFIERS = MOD_CONTROL | MOD_ALT | MOD_NOREPEAT

SM_CXSMICON = 49
SM_CYSMICON = 50
IDI_APPLICATION = 32512


class TrayState:
    """主循环与托盘线程共享的窗口可见状态。"""

    def __init__(self, control_enabled: bool = False, control_toggleable: bool = True):
        self._lock = threading.Lock()
        self.control_enabled = bool(control_enabled)
        # 只有真正接管系统（WinMouseBackend）时才显示“取消接管 / 恢复接管”菜单项；
        # 纯模拟运行（--control 未开启）时该菜单项不出现。
        self.control_toggleable = bool(control_toggleable)
        self.panel_visible = False
        self.preview_visible = False
        self.mapping_visible = False
        self.update_label = "检查更新"
        self.update_busy = False
        self.language = "zh"

    def snapshot(self):
        with self._lock:
            return self.control_enabled, self.panel_visible, self.preview_visible

    def set_language(self, lang: str) -> bool:
        """设置托盘菜单语言，返回是否发生了变化（变化时主循环会刷新托盘提示）。"""
        lang = normalize_lang(lang)
        with self._lock:
            changed = (lang != self.language)
            self.language = lang
            return changed

    def get_language(self) -> str:
        with self._lock:
            return self.language

    def set_control_enabled(self, enabled: bool):
        with self._lock:
            self.control_enabled = bool(enabled)

    def can_toggle_control(self) -> bool:
        with self._lock:
            return self.control_toggleable

    def set_control_toggleable(self, toggleable: bool):
        with self._lock:
            self.control_toggleable = bool(toggleable)

    def set_panel_visible(self, visible: bool):
        with self._lock:
            self.panel_visible = bool(visible)

    def set_preview_visible(self, visible: bool):
        with self._lock:
            self.preview_visible = bool(visible)

    def set_mapping_visible(self, visible: bool):
        with self._lock:
            self.mapping_visible = bool(visible)

    def get_mapping_visible(self) -> bool:
        with self._lock:
            return self.mapping_visible

    def set_update_info(self, label: str, busy: bool = False):
        with self._lock:
            self.update_label = str(label or "检查更新")
            self.update_busy = bool(busy)

    def update_snapshot(self):
        with self._lock:
            return self.update_label, self.update_busy


if os.name == "nt":
    WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT,
                                 wintypes.WPARAM, wintypes.LPARAM)

    class WNDCLASSW(ctypes.Structure):
        _fields_ = [
            ("style", wintypes.UINT),
            ("lpfnWndProc", WNDPROC),
            ("cbClsExtra", ctypes.c_int),
            ("cbWndExtra", ctypes.c_int),
            ("hInstance", wintypes.HINSTANCE),
            ("hIcon", wintypes.HICON),
            ("hCursor", wintypes.HANDLE),
            ("hbrBackground", wintypes.HBRUSH),
            ("lpszMenuName", wintypes.LPCWSTR),
            ("lpszClassName", wintypes.LPCWSTR),
        ]

    class NOTIFYICONDATAW(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD),
            ("hWnd", wintypes.HWND),
            ("uID", wintypes.UINT),
            ("uFlags", wintypes.UINT),
            ("uCallbackMessage", wintypes.UINT),
            ("hIcon", wintypes.HICON),
            ("szTip", wintypes.WCHAR * 128),
            ("dwState", wintypes.DWORD),
            ("dwStateMask", wintypes.DWORD),
            ("szInfo", wintypes.WCHAR * 256),
            ("uVersion", wintypes.UINT),
            ("szInfoTitle", wintypes.WCHAR * 64),
            ("dwInfoFlags", wintypes.DWORD),
            ("guidItem", ctypes.c_byte * 16),
            ("hBalloonIcon", wintypes.HICON),
        ]

    WNDPROC_TYPE = WNDPROC
    WNDCLASSW_TYPE = WNDCLASSW
    NOTIFYICONDATAW_TYPE = NOTIFYICONDATAW
else:  # pragma: no cover
    WNDPROC_TYPE = None
    WNDCLASSW_TYPE = None
    NOTIFYICONDATAW_TYPE = None


def tray_menu_texts(lang: str, control_on: bool, toggleable: bool,
                    panel_vis: bool, preview_vis: bool, mapping_vis: bool = False) -> dict:
    """托盘右键菜单 / 提示文案（按语言本地化，纯函数便于测试）。"""
    if control_on:
        status = tr("QuickFinger · 接管中", lang)
    elif toggleable:
        status = tr("QuickFinger · 已取消接管（摄像头已关）", lang)
    else:
        status = tr("QuickFinger · 模拟模式", lang)
    texts = {
        "status": status,
        "control": None,
        "panel": tr("收起设置面板", lang) if panel_vis else tr("打开设置面板", lang),
        "preview": tr("收起实时预览", lang) if preview_vis else tr("打开实时预览", lang),
        "mapping": tr("收起映射窗口", lang) if mapping_vis else tr("修改映射…", lang),
        "autostart": tr("开机自启动", lang),
        "quit": tr("退出 QuickFinger", lang),
        "tooltip": tr("QuickFinger 手势控制（右键菜单）", lang),
    }
    if toggleable:
        texts["control"] = tr("取消接管", lang) if control_on else tr("恢复接管", lang)
    return texts


class TrayApp:
    """Windows 系统托盘图标与右键菜单。

    菜单：
      - QuickFinger · 接管中 / 已取消接管 / 模拟模式（状态行，不可点击）
      - 取消接管 / 恢复接管（仅真实接管模式下显示）
      - 打开/收起设置面板
      - 打开/收起实时预览
      - 修改映射… / 收起映射窗口（4 个单次手势 ↔ 4 个单次动作）
      - 检查更新 / 发现新版本·下载 / 安装并重启（由更新状态动态变化）
      - 退出 QuickFinger
    左键单击（含双击去抖）托盘图标 = 打开/收起设置面板。
    """

    ICON_UID = 1

    def __init__(self, state: TrayState, icon_path: str | None = None, enable_hotkey: bool = True):
        self.state = state
        self.icon_path = icon_path
        self._enable_hotkey = bool(enable_hotkey)
        self._hotkey_id = HOTKEY_ID_TOGGLE_CONTROL
        self._hotkey_registered = False
        self._actions: queue.Queue[str] = queue.Queue()
        self._thread: threading.Thread | None = None
        self._ready = threading.Event()
        self._hwnd = None
        self._hinst = None
        self._hicon = None
        self._icon_owned = False
        self._icon_added = False
        self._class_atom = 0
        self._class_name = f"QuickFingerTray_{os.getpid()}_{id(self):x}"
        self._error: Exception | None = None
        self._user32 = None
        self._shell32 = None
        self._kernel32 = None
        self._wndproc = None
        self._stopping = False
        self._quit_queued = False
        self._last_left_click = 0.0

    # ------------------------------------------------------------------ 对外接口
    def start(self) -> bool:
        if os.name != "nt":
            return False
        if self._thread is not None and self._thread.is_alive():
            return self._icon_added
        self._stopping = False
        self._error = None
        self._ready.clear()
        self._thread = threading.Thread(target=self._run, name="QuickFingerTray", daemon=True)
        self._thread.start()
        self._ready.wait(timeout=6.0)
        return bool(self._icon_added)

    def stop(self, timeout: float = 2.0):
        self._stopping = True
        hwnd = self._hwnd
        if hwnd and self._user32 is not None:
            try:
                self._user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
            except Exception:
                pass
        thread = self._thread
        if thread is not None and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=timeout)

    def is_alive(self) -> bool:
        return bool(self._icon_added and self._thread is not None and self._thread.is_alive())

    def poll_actions(self) -> list[str]:
        """主循环每帧调用：取出托盘菜单触发的动作（toggle_panel / toggle_preview / toggle_control / update_primary / quit）。"""
        actions = []
        while True:
            try:
                actions.append(self._actions.get_nowait())
            except queue.Empty:
                break
        return actions

    def refresh_tip(self):
        """语言切换后刷新托盘图标悬停提示（线程安全：投递消息到托盘窗口线程）。"""
        hwnd = self._hwnd
        if hwnd and self._user32 is not None:
            try:
                self._user32.PostMessageW(hwnd, WM_TRAY_REFRESH, 0, 0)
            except Exception:
                pass

    def notify(self, title: str, message: str, is_error: bool = False) -> bool:
        """在托盘图标旁弹出气泡通知（用于新版本提醒 / 下载完成 / 更新失败详情）。"""
        if not (self._icon_added and self._hwnd and self._shell32 is not None):
            return False
        try:
            nid = self._make_nid(self._hwnd, self._hicon)
            nid.uFlags |= NIF_INFO
            nid.szInfo = str(message or "")[:250]
            nid.szInfoTitle = str(title or "QuickFinger")[:60]
            nid.dwInfoFlags = NIIF_ERROR if is_error else NIIF_INFO
            return bool(self._shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(nid)))
        except Exception:
            return False

    @property
    def error(self):
        return self._error

    # ------------------------------------------------------------------ Win32 绑定
    def _bind_winapi(self):
        u = ctypes.WinDLL("user32", use_last_error=True)
        s = ctypes.WinDLL("shell32", use_last_error=True)
        k = ctypes.WinDLL("kernel32", use_last_error=True)

        u.RegisterClassW.argtypes = [ctypes.POINTER(WNDCLASSW_TYPE)]
        u.RegisterClassW.restype = wintypes.ATOM
        u.UnregisterClassW.argtypes = [wintypes.LPCWSTR, wintypes.HINSTANCE]
        u.UnregisterClassW.restype = wintypes.BOOL
        u.CreateWindowExW.argtypes = [
            wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
            ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
            wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID,
        ]
        u.CreateWindowExW.restype = wintypes.HWND
        u.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        u.DefWindowProcW.restype = ctypes.c_ssize_t
        u.DestroyWindow.argtypes = [wintypes.HWND]
        u.DestroyWindow.restype = wintypes.BOOL
        u.IsWindow.argtypes = [wintypes.HWND]
        u.IsWindow.restype = wintypes.BOOL
        u.PostQuitMessage.argtypes = [ctypes.c_int]
        u.PostQuitMessage.restype = None
        u.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND,
                                  wintypes.UINT, wintypes.UINT]
        u.GetMessageW.restype = ctypes.c_int
        u.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
        u.TranslateMessage.restype = wintypes.BOOL
        u.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
        u.DispatchMessageW.restype = ctypes.c_ssize_t
        u.LoadImageW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT,
                                 ctypes.c_int, ctypes.c_int, wintypes.UINT]
        u.LoadImageW.restype = wintypes.HANDLE
        u.LoadIconW.argtypes = [wintypes.HINSTANCE, ctypes.c_void_p]
        u.LoadIconW.restype = wintypes.HANDLE
        u.DestroyIcon.argtypes = [wintypes.HICON]
        u.DestroyIcon.restype = wintypes.BOOL
        u.GetSystemMetrics.argtypes = [ctypes.c_int]
        u.GetSystemMetrics.restype = ctypes.c_int
        u.CreatePopupMenu.argtypes = []
        u.CreatePopupMenu.restype = wintypes.HMENU
        u.AppendMenuW.argtypes = [wintypes.HMENU, wintypes.UINT, ctypes.c_size_t, wintypes.LPCWSTR]
        u.AppendMenuW.restype = wintypes.BOOL
        u.TrackPopupMenu.argtypes = [wintypes.HMENU, wintypes.UINT, ctypes.c_int, ctypes.c_int,
                                     ctypes.c_int, wintypes.HWND, ctypes.c_void_p]
        u.TrackPopupMenu.restype = ctypes.c_int
        u.DestroyMenu.argtypes = [wintypes.HMENU]
        u.DestroyMenu.restype = wintypes.BOOL
        u.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
        u.GetCursorPos.restype = wintypes.BOOL
        u.SetForegroundWindow.argtypes = [wintypes.HWND]
        u.SetForegroundWindow.restype = wintypes.BOOL
        u.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        u.PostMessageW.restype = wintypes.BOOL
        u.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
        u.RegisterHotKey.restype = wintypes.BOOL
        u.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
        u.UnregisterHotKey.restype = wintypes.BOOL

        s.Shell_NotifyIconW.argtypes = [wintypes.DWORD, ctypes.POINTER(NOTIFYICONDATAW_TYPE)]
        s.Shell_NotifyIconW.restype = wintypes.BOOL

        k.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
        k.GetModuleHandleW.restype = wintypes.HMODULE
        self._user32 = u
        self._shell32 = s
        self._kernel32 = k

    # ------------------------------------------------------------------ 线程主体
    def _run(self):
        try:
            self._bind_winapi()
            u = self._user32
            self._hinst = self._kernel32.GetModuleHandleW(None)
            self._wndproc = WNDPROC_TYPE(self._window_proc)
            wc = WNDCLASSW_TYPE()
            wc.lpfnWndProc = self._wndproc
            wc.hInstance = self._hinst
            wc.lpszClassName = self._class_name
            self._class_atom = int(u.RegisterClassW(ctypes.byref(wc)))
            if not self._class_atom:
                raise OSError(f"RegisterClassW failed: {ctypes.get_last_error()}")
            hwnd = u.CreateWindowExW(0, self._class_name, "QuickFinger Tray", 0,
                                     0, 0, 0, 0, None, None, self._hinst, None)
            if not hwnd:
                raise OSError(f"CreateWindowExW failed: {ctypes.get_last_error()}")
            self._hwnd = hwnd
            if self._enable_hotkey:
                try:
                    self._hotkey_registered = bool(u.RegisterHotKey(
                        hwnd, self._hotkey_id, HOTKEY_MODIFIERS, VK_K))
                except Exception:
                    self._hotkey_registered = False
                if not self._hotkey_registered:
                    print("TRAY -> Ctrl+Alt+K 已被其他程序占用或未注册，托盘照常运行", flush=True)
            self._hicon = self._load_icon()
            nid = self._make_nid(hwnd, self._hicon)
            if not self._shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid)):
                raise OSError(f"Shell_NotifyIconW(NIM_ADD) failed: {ctypes.get_last_error()}")
            self._icon_added = True
            self._ready.set()

            msg = wintypes.MSG()
            while not self._stopping:
                ret = u.GetMessageW(ctypes.byref(msg), None, 0, 0)
                if ret <= 0:
                    break
                u.TranslateMessage(ctypes.byref(msg))
                u.DispatchMessageW(ctypes.byref(msg))
        except Exception as exc:
            self._error = exc
            self._ready.set()
        finally:
            self._cleanup()

    def _cleanup(self):
        if self._hotkey_registered and self._user32 is not None and self._hwnd:
            try:
                self._user32.UnregisterHotKey(self._hwnd, self._hotkey_id)
            except Exception:
                pass
        self._hotkey_registered = False
        self._icon_added = False
        if self._shell32 is not None and self._hwnd:
            try:
                nid = NOTIFYICONDATAW_TYPE()
                nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW_TYPE)
                nid.hWnd = self._hwnd
                nid.uID = self.ICON_UID
                self._shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(nid))
            except Exception:
                pass
        if self._user32 is not None:
            if self._hicon and self._icon_owned:
                try:
                    self._user32.DestroyIcon(self._hicon)
                except Exception:
                    pass
            self._hicon = None
            if self._hwnd:
                try:
                    if self._user32.IsWindow(self._hwnd):
                        self._user32.DestroyWindow(self._hwnd)
                except Exception:
                    pass
            self._hwnd = None
            if self._class_atom and self._hinst is not None:
                try:
                    self._user32.UnregisterClassW(self._class_name, self._hinst)
                except Exception:
                    pass
            self._class_atom = 0
        self._ready.set()

    def _load_icon(self):
        u = self._user32
        path = self.icon_path
        if path and os.path.isfile(path):
            cx = u.GetSystemMetrics(SM_CXSMICON) or 32
            cy = u.GetSystemMetrics(SM_CYSMICON) or 32
            hicon = u.LoadImageW(None, path, IMAGE_ICON, cx, cy, LR_LOADFROMFILE)
            if not hicon:
                hicon = u.LoadImageW(None, path, IMAGE_ICON, 32, 32, LR_LOADFROMFILE)
            if hicon:
                self._icon_owned = True
                return hicon
        hicon = u.LoadIconW(None, ctypes.c_void_p(IDI_APPLICATION))
        self._icon_owned = False
        return hicon

    def _make_nid(self, hwnd, hicon):
        nid = NOTIFYICONDATAW_TYPE()
        nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW_TYPE)
        nid.hWnd = hwnd
        nid.uID = self.ICON_UID
        nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
        nid.uCallbackMessage = WM_TRAYICON
        nid.hIcon = hicon
        nid.szTip = tr("QuickFinger 手势控制（右键菜单）", self.state.get_language())
        return nid

    def _apply_tip(self):
        """按当前语言更新托盘图标悬停提示。"""
        if not self._icon_added or not self._hwnd or self._shell32 is None:
            return
        try:
            nid = self._make_nid(self._hwnd, self._hicon)
            self._shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(nid))
        except Exception:
            pass

    # ------------------------------------------------------------------ 菜单/窗口过程
    def _handle_command(self, cmd: int):
        if cmd == ID_TOGGLE_PANEL:
            self._actions.put("toggle_panel")
        elif cmd == ID_TOGGLE_PREVIEW:
            self._actions.put("toggle_preview")
        elif cmd == ID_UPDATE:
            self._actions.put("update_primary")
        elif cmd == ID_TOGGLE_CONTROL:
            self._actions.put("toggle_control")
        elif cmd == ID_TOGGLE_MAPPING:
            self._actions.put("toggle_mapping")
        elif cmd == ID_TOGGLE_AUTOSTART:
            self._actions.put("toggle_autostart")
        elif cmd == ID_QUIT:
            self._actions.put("quit")

    @staticmethod
    def _autostart_checked() -> bool:
        try:
            return bool(autostart_mod.is_autostart_enabled())
        except Exception:
            return False

    def _dispatch_hotkey(self, hotkey_id: int) -> bool:
        """WM_HOTKEY 分发：仅在真实接管模式下投递 toggle_control（模拟模式忽略）。"""
        if int(hotkey_id) != self._hotkey_id:
            return False
        if self.state.can_toggle_control():
            self._actions.put("toggle_control")
        return True

    def _left_click_toggle(self):
        """托盘图标左键单击 = 打开/收起设置面板；短时间内去抖，避免双击触发两次。"""
        now = time.monotonic()
        if now - self._last_left_click < 0.35:
            return
        self._last_left_click = now
        self._handle_command(ID_TOGGLE_PANEL)

    def _show_menu(self, hwnd):
        u = self._user32
        menu = u.CreatePopupMenu()
        if not menu:
            return
        try:
            self._apply_tip()
            control_on, panel_vis, preview_vis = self.state.snapshot()
            mapping_vis = self.state.get_mapping_visible()
            toggleable = self.state.can_toggle_control()
            texts = tray_menu_texts(self.state.get_language(), control_on, toggleable,
                                    panel_vis, preview_vis, mapping_vis)
            u.AppendMenuW(menu, MF_STRING | MF_GRAYED, 0, texts["status"])
            if toggleable:
                u.AppendMenuW(menu, MF_STRING, ID_TOGGLE_CONTROL, texts["control"])
            u.AppendMenuW(menu, MF_SEPARATOR, 0, None)
            update_label, update_busy = self.state.update_snapshot()
            u.AppendMenuW(menu, MF_STRING, ID_TOGGLE_PANEL, texts["panel"])
            u.AppendMenuW(menu, MF_STRING, ID_TOGGLE_PREVIEW, texts["preview"])
            u.AppendMenuW(menu, MF_STRING, ID_TOGGLE_MAPPING, texts["mapping"])
            auto_flags = MF_STRING | (MF_CHECKED if self._autostart_checked() else 0)
            u.AppendMenuW(menu, auto_flags, ID_TOGGLE_AUTOSTART, texts["autostart"])
            u.AppendMenuW(menu, MF_SEPARATOR, 0, None)
            update_flags = MF_STRING | (MF_GRAYED if update_busy else 0)
            u.AppendMenuW(menu, update_flags, ID_UPDATE, update_label)
            u.AppendMenuW(menu, MF_SEPARATOR, 0, None)
            u.AppendMenuW(menu, MF_STRING, ID_QUIT, texts["quit"])
            pt = wintypes.POINT()
            u.GetCursorPos(ctypes.byref(pt))
            u.SetForegroundWindow(hwnd)
            cmd = u.TrackPopupMenu(menu, TPM_RETURNCMD | TPM_RIGHTBUTTON,
                                   pt.x, pt.y, 0, hwnd, None)
            if cmd:
                self._handle_command(int(cmd))
            u.PostMessageW(hwnd, WM_NULL, 0, 0)
        finally:
            u.DestroyMenu(menu)

    def _window_proc(self, hwnd, msg, wparam, lparam):
        u = self._user32
        try:
            if msg == WM_TRAYICON:
                event = int(lparam) & 0xFFFF
                if event in (WM_RBUTTONUP, WM_CONTEXTMENU):
                    self._show_menu(hwnd)
                elif event in (WM_LBUTTONUP, WM_LBUTTONDBLCLK):
                    self._left_click_toggle()
                return 0
            if msg == WM_COMMAND:
                self._handle_command(int(wparam) & 0xFFFF)
                return 0
            if msg == WM_TRAY_REFRESH:
                self._apply_tip()
                return 0
            if msg == WM_HOTKEY:
                if self._dispatch_hotkey(int(wparam)):
                    return 0
            if msg == WM_CLOSE:
                if self._stopping:
                    u.DestroyWindow(hwnd)
                elif not self._quit_queued:
                    # 外部 WM_CLOSE（如安装程序 Restart Manager 请求关闭）：
                    # 不能仅销毁托盘窗口留下主进程继续锁 exe；交给主循环走完整退出流程。
                    self._quit_queued = True
                    self._actions.put("quit")
                return 0
            if msg == WM_DESTROY:
                u.PostQuitMessage(0)
                return 0
            return u.DefWindowProcW(hwnd, msg, wparam, lparam)
        except Exception:
            try:
                return u.DefWindowProcW(hwnd, msg, wparam, lparam)
            except Exception:
                return 0