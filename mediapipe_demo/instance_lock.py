# -*- coding: utf-8 -*-
"""Windows 单实例互斥锁（命名 Mutex + 命名 Event 唤起首实例）。

- 防止安装向导 / 用户双击快捷方式同时启动两个 QuickFinger 抢同一个摄像头与系统鼠标；
- 第二个实例检测到已有实例时，触发命名 Event 通知首实例打开设置面板，然后自己退出；
- 非 Windows 或 Win32 调用异常时静默放行（绝不因锁机制故障导致软件起不来）。
"""

from __future__ import annotations

import os
import threading

_MUTEX_NAME = r"Local\QuickFingerSingleInstanceMutex"
_EVENT_NAME = r"Local\QuickFingerSingleInstanceShowEvent"


class SingleInstanceLock:
    def __init__(self, mutex_name: str = _MUTEX_NAME, event_name: str = _EVENT_NAME):
        self.mutex_name = str(mutex_name)
        self.event_name = str(event_name)
        self._handle = None
        self._event_handle = None
        self._thread = None
        self._stop = threading.Event()
        self._is_primary = False
        self._on_show = None

    def acquire(self) -> bool:
        """返回 True 表示本进程是首实例（已持有锁）；False 表示已有实例在运行。"""
        if os.name != "nt":
            self._is_primary = True
            return True
        import ctypes
        from ctypes import wintypes
        try:
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
            kernel32.CreateMutexW.restype = wintypes.HANDLE
            kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
            kernel32.CloseHandle.restype = wintypes.BOOL
            handle = kernel32.CreateMutexW(None, True, self.mutex_name)
            if not handle:
                self._is_primary = True   # 创建失败时放行，避免误拦截正常启动
                return True
            last_err = ctypes.get_last_error()
            ERROR_ALREADY_EXISTS = 183
            if last_err == ERROR_ALREADY_EXISTS:
                kernel32.CloseHandle(handle)
                self._is_primary = False
                return False
            self._handle = handle
            self._kernel32 = kernel32
            self._is_primary = True
            return True
        except Exception:
            self._is_primary = True
            return True

    def start_listener(self, on_show) -> bool:
        """首实例启动后台监听：收到第二实例的 Event 信号后回调 on_show()（线程内只置标志即可）。"""
        if not self._is_primary:
            return False
        if os.name != "nt":
            return False
        if self._thread is not None and self._thread.is_alive():
            return True
        self._on_show = on_show
        self._stop.clear()
        # 同步先创建命名 Event 再启动线程，消除首实例刚启动时第二实例 signal 找不到事件的毫秒级竞态
        try:
            import ctypes
            from ctypes import wintypes
            k = ctypes.WinDLL("kernel32", use_last_error=True)
            k.CreateEventW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
            k.CreateEventW.restype = wintypes.HANDLE
            h_ev = k.CreateEventW(None, True, False, self.event_name)
            if not h_ev:
                return False
            self._event_handle = h_ev
        except Exception:
            return False
        self._thread = threading.Thread(target=self._listen_loop,
                                        name="QuickFingerInstanceEvent", daemon=True)
        self._thread.start()
        return True

    def _listen_loop(self):
        import ctypes
        from ctypes import wintypes
        h_ev = self._event_handle
        try:
            k = ctypes.WinDLL("kernel32", use_last_error=True)
            k.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
            k.WaitForSingleObject.restype = wintypes.DWORD
            k.ResetEvent.argtypes = [wintypes.HANDLE]
            k.ResetEvent.restype = wintypes.BOOL
            k.CloseHandle.argtypes = [wintypes.HANDLE]
            k.CloseHandle.restype = wintypes.BOOL
            try:
                while h_ev and not self._stop.is_set():
                    rc = k.WaitForSingleObject(h_ev, 500)
                    if self._stop.is_set():
                        break
                    if rc == 0:  # WAIT_OBJECT_0
                        k.ResetEvent(h_ev)
                        cb = self._on_show
                        if cb is not None:
                            try:
                                cb()
                            except Exception:
                                pass
            finally:
                try:
                    if h_ev:
                        k.CloseHandle(h_ev)
                except Exception:
                    pass
                if self._event_handle == h_ev:
                    self._event_handle = None
        except Exception:
            return

    def signal_show_existing(self) -> bool:
        """第二实例调用：通过命名 Event 通知已运行的首实例显示窗口。"""
        if os.name != "nt":
            return False
        import ctypes
        from ctypes import wintypes
        try:
            k = ctypes.WinDLL("kernel32", use_last_error=True)
            k.OpenEventW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
            k.OpenEventW.restype = wintypes.HANDLE
            k.SetEvent.argtypes = [wintypes.HANDLE]
            k.SetEvent.restype = wintypes.BOOL
            k.CloseHandle.argtypes = [wintypes.HANDLE]
            k.CloseHandle.restype = wintypes.BOOL
            h_ev = k.OpenEventW(0x0002, False, self.event_name)  # EVENT_MODIFY_STATE
            if not h_ev:
                return False
            try:
                return bool(k.SetEvent(h_ev))
            finally:
                k.CloseHandle(h_ev)
        except Exception:
            return False

    def close(self):
        self._stop.set()
        t = self._thread
        if t is not None and t.is_alive() and t is not threading.current_thread():
            t.join(timeout=1.5)
        if self._handle is not None and os.name == "nt":
            try:
                import ctypes
                k = self._kernel32 or ctypes.WinDLL("kernel32", use_last_error=True)
                k.CloseHandle.argtypes = [ctypes.c_void_p]
                k.CloseHandle.restype = ctypes.c_bool
                k.CloseHandle(self._handle)
            except Exception:
                pass
            self._handle = None
        self._is_primary = False
