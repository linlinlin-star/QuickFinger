# -*- coding: utf-8 -*-
"""QuickFinger 桌面悬浮胶囊（Windows 分层透明置顶窗口 + 自绘胶囊）。

功能：
  - 在控制面板开启后显示在桌面最上层，不占任务栏、不抢焦点；
  - 显示当前控制手势的图标与操作名称；
  - 尺寸由设置里的「胶囊大小」控制，较小时自动只显示图标（圆形胶囊）；
  - 鼠标按住胶囊可拖动，位置会回调给主循环保存；
  - 需要保持一段时间的长按动作（张开手掌 / 握拳）在胶囊外围显示一圈细光环绕满进度。
"""

from __future__ import annotations

import ctypes
import math
import os
import threading

from PIL import Image, ImageDraw
import numpy as np

import run_stream as rs
from gesture_mapping import ensure_circle_alpha

if os.name == "nt":
    from ctypes import wintypes
else:  # pragma: no cover
    wintypes = None

MIN_SCALE = 0.35             # 最小 0.35×：圆形胶囊约 32px（主体 24px + 光圈留边）
MAX_SCALE = 1.40
COMPACT_THRESHOLD = 0.80     # scale <= 0.80 时进入只显示图标的圆形胶囊模式
BASE_HEIGHT = 68.0           # scale=1.0 时胶囊主体高度（px）
MAX_TEXT_W = 196.0           # scale=1.0 时文字可用最大宽度（超出用省略号，避免过长/溢出）
ICON_SIZE = 128

# 单色暗黑胶囊配色（RGBA）
CAP_BG = (13, 13, 15, 238)
CAP_BORDER = (66, 66, 72, 255)
CAP_TEXT = (247, 247, 249, 255)
RING_TRACK = (72, 72, 78, 230)
RING_PROGRESS = (244, 244, 247, 255)


def fit_capsule_text(draw, text: str, font, max_w: int) -> str:
    """文字超出最大宽度时截断并加省略号，保证胶囊内文字不溢出 / 不过宽。"""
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


def render_capsule(icon_dir: str, icon_key: str, action_text: str,
                   progress: float | None = None, scale: float = 1.0,
                   icon_cache: dict | None = None) -> Image.Image:
    """绘制胶囊 RGBA 图像（透明背景，供 UpdateLayeredWindow 使用）。"""
    scale = max(MIN_SCALE, min(MAX_SCALE, float(scale)))
    compact = scale <= COMPACT_THRESHOLD
    body_h = max(24, int(round(BASE_HEIGHT * scale)))
    rim_pad = max(4, int(round(5 * scale)))
    pad_y = max(4, int(round(6 * scale)))
    icon_size = max(24, body_h - 2 * pad_y)

    if compact:
        icon_size = max(16, body_h - 2 * max(3, int(round(6 * scale))))
        body_w = body_h
    else:
        font_px = max(15, int(round(17 * scale)))
        font = rs.font(rs.FONT_BOLD, font_px)
        tmp = ImageDraw.Draw(Image.new("RGBA", (8, 8)))
        max_text_w = max(24, int(round(MAX_TEXT_W * scale)))
        action_text = fit_capsule_text(tmp, action_text, font, max_text_w)
        bb = tmp.textbbox((0, 0), action_text, font=font)
        text_w = max(1, bb[2] - bb[0])
        pad_x = max(8, int(round(12 * scale)))
        gap = max(8, int(round(10 * scale)))
        body_w = pad_x * 2 + icon_size + gap + text_w

    total_w = body_w + rim_pad * 2
    total_h = body_h + rim_pad * 2
    canvas = Image.new("RGBA", (total_w, total_h), (0, 0, 0, 0))
    d = ImageDraw.Draw(canvas)

    # 胶囊主体（带一点底部阴影）
    bx0, by0 = rim_pad, rim_pad
    bx1, by1 = rim_pad + body_w - 1, rim_pad + body_h - 1
    radius = body_h // 2
    d.rounded_rectangle([bx0, by0 + 2, bx1, by1 + 2], radius=radius,
                        fill=(0, 0, 0, 70))
    d.rounded_rectangle([bx0, by0, bx1, by1], radius=radius,
                        fill=CAP_BG, outline=CAP_BORDER, width=1)

    # 手势图标
    icon = None
    if icon_cache is not None:
        icon = icon_cache.get(icon_key)
    if icon is None:
        path = os.path.join(icon_dir, icon_key + ".png")
        try:
            icon = Image.open(path).convert("RGBA")
            # 方形不透明图标（缺透明通道）裁圆，避免亮色方角在胶囊里溢出
            icon = ensure_circle_alpha(icon)
            if icon.size != (ICON_SIZE, ICON_SIZE):
                icon = icon.resize((ICON_SIZE, ICON_SIZE), Image.Resampling.LANCZOS)
        except Exception:
            # 缺失图标时的兜底：深色圆底 + 白色圆点
            icon = Image.new("RGBA", (ICON_SIZE, ICON_SIZE), (0, 0, 0, 0))
            fd = ImageDraw.Draw(icon)
            fd.ellipse([0, 0, ICON_SIZE - 1, ICON_SIZE - 1], fill=(30, 30, 33, 255))
            fd.ellipse([42, 42, ICON_SIZE - 43, ICON_SIZE - 43], fill=(225, 225, 229, 255))
        if icon_cache is not None:
            icon_cache[icon_key] = icon

    icon_img = icon.resize((icon_size, icon_size), Image.Resampling.LANCZOS)
    if compact:
        ix = bx0 + (body_w - icon_size) // 2
    else:
        ix = bx0 + pad_x
    iy = by0 + (body_h - icon_size) // 2
    canvas.alpha_composite(icon_img, (ix, iy))

    # 操作名称
    d = ImageDraw.Draw(canvas)
    if not compact and action_text:
        tx = bx0 + pad_x + icon_size + gap
        ty = by0 + (body_h - (bb[3] - bb[1])) // 2 - bb[1]
        d.text((tx, ty), action_text, font=font, fill=CAP_TEXT)

    # 计时长按动作：胶囊外围细细的光圈，按进度绕一圈
    if progress is not None:
        frac = max(0.0, min(1.0, float(progress)))
        m = 2.0
        x0, y0, x1, y1 = m, m, total_w - m - 1, total_h - m - 1
        rr = (y1 - y0) / 2.0
        straight = max(0.0, (x1 - x0) - 2.0 * rr)
        arc_len = math.pi * rr
        perimeter = 2.0 * straight + 2.0 * arc_len

        def point_at(s: float):
            s = max(0.0, min(perimeter, s))
            if s <= straight:
                return (x0 + rr + s, y0)
            s -= straight
            if s <= arc_len:
                ang = -math.pi / 2.0 + (s / arc_len) * math.pi
                return ((x1 - rr) + rr * math.cos(ang), (y0 + y1) / 2.0 + rr * math.sin(ang))
            s -= arc_len
            if s <= straight:
                return (x1 - rr - s, y1)
            s -= straight
            ang = math.pi / 2.0 + min(1.0, s / max(arc_len, 1e-6)) * math.pi
            return ((x0 + rr) + rr * math.cos(ang), (y0 + y1) / 2.0 + rr * math.sin(ang))

        ring_w = max(2, int(round(2.1 * scale)))
        n = 120
        if perimeter > 0:
            track = [point_at(perimeter * i / n) for i in range(n + 1)]
            d.line(track, fill=RING_TRACK, width=ring_w, joint="curve")
            if frac > 0:
                steps = max(2, int(math.ceil(n * frac)))
                pts = [point_at(perimeter * frac * i / steps) for i in range(steps + 1)]
                d.line(pts, fill=RING_PROGRESS, width=ring_w, joint="curve")
    return canvas


# ---------------------------------------------------------------------------
# Win32 分层窗口
# ---------------------------------------------------------------------------
if os.name == "nt":
    WM_CLOSE = 0x0010
    WM_DESTROY = 0x0002
    WM_MOUSEMOVE = 0x0200
    WM_LBUTTONDOWN = 0x0201
    WM_LBUTTONUP = 0x0202
    WM_MOUSEACTIVATE = 0x0021
    WM_CAPTURECHANGED = 0x0215
    WM_SETCURSOR = 0x0020
    WM_APP = 0x8000
    WM_CAPSULE_UPDATE = WM_APP + 11

    MA_NOACTIVATE = 3
    WS_POPUP = 0x80000000
    WS_EX_TOPMOST = 0x00000008
    WS_EX_TOOLWINDOW = 0x00000080
    WS_EX_LAYERED = 0x00080000
    WS_EX_NOACTIVATE = 0x08000000
    SW_HIDE = 0
    SW_SHOWNOACTIVATE = 4
    HWND_TOPMOST = -1
    SWP_NOSIZE = 0x0001
    SWP_NOACTIVATE = 0x0010
    SWP_SHOWWINDOW = 0x0040
    ULW_ALPHA = 0x00000002
    AC_SRC_OVER = 0
    AC_SRC_ALPHA = 1
    DIB_RGB_COLORS = 0
    IDC_ARROW = 32512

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

    class BLENDFUNCTION(ctypes.Structure):
        _fields_ = [
            ("BlendOp", wintypes.BYTE),
            ("BlendFlags", wintypes.BYTE),
            ("SourceConstantAlpha", wintypes.BYTE),
            ("AlphaFormat", wintypes.BYTE),
        ]

    class BITMAPINFOHEADER(ctypes.Structure):
        _fields_ = [
            ("biSize", wintypes.DWORD),
            ("biWidth", wintypes.LONG),
            ("biHeight", wintypes.LONG),
            ("biPlanes", wintypes.WORD),
            ("biBitCount", wintypes.WORD),
            ("biCompression", wintypes.DWORD),
            ("biSizeImage", wintypes.DWORD),
            ("biXPelsPerMeter", wintypes.LONG),
            ("biYPelsPerMeter", wintypes.LONG),
            ("biClrUsed", wintypes.DWORD),
            ("biClrImportant", wintypes.DWORD),
        ]

    class BITMAPINFO(ctypes.Structure):
        _fields_ = [
            ("bmiHeader", BITMAPINFOHEADER),
            ("bmiColors", wintypes.DWORD * 3),
        ]

    class SIZE(ctypes.Structure):
        _fields_ = [("cx", wintypes.LONG), ("cy", wintypes.LONG)]

    WNDCLASSW_TYPE = WNDCLASSW
    WNDPROC_TYPE = WNDPROC
else:  # pragma: no cover
    WNDCLASSW_TYPE = None
    WNDPROC_TYPE = None


class FloatingCapsule:
    """管理悬浮胶囊窗口线程、分层渲染与拖动。"""

    def __init__(self, icon_dir: str):
        self.icon_dir = icon_dir
        self._lock = threading.Lock()
        self._pending = {"visible": False, "icon": "ready", "text": "等待手势",
                         "progress": None, "scale": 1.0}
        self._visible_requested = False
        self._last_sig = None
        self._post_pending = False
        self._pending_pos = None
        self._initial_pos = (-1, -1)
        self._thread: threading.Thread | None = None
        self._ready = threading.Event()
        self._hwnd = None
        self._started = False
        self._error = None
        self._stopping = False
        self._class_name = f"QuickFingerCapsule_{os.getpid()}_{id(self):x}"
        self._user32 = None
        self._gdi32 = None
        self._kernel32 = None
        self._wndproc = None

    # ------------------------------------------------------------------ 对外接口
    def is_started(self) -> bool:
        return bool(self._started and self._thread is not None and self._thread.is_alive())

    def start(self, pos: tuple[int, int] = (-1, -1)) -> bool:
        if os.name != "nt":
            return False
        if self.is_started():
            return True
        try:
            ix, iy = int(pos[0]), int(pos[1])
        except Exception:
            ix, iy = -1, -1
        self._initial_pos = (ix, iy) if (ix >= 0 and iy >= 0) else (-1, -1)
        self._ready.clear()
        self._stopping = False
        self._error = None
        self._thread = threading.Thread(target=self._run, name="QuickFingerCapsule", daemon=True)
        self._thread.start()
        self._ready.wait(timeout=5.0)
        return self.is_started()

    def show(self, icon_key: str, action_text: str,
             progress: float | None, scale: float):
        progress_n = None if progress is None else round(max(0.0, min(1.0, float(progress))), 3)
        scale_n = round(max(MIN_SCALE, min(MAX_SCALE, float(scale))), 2)
        sig = (str(icon_key), str(action_text), progress_n, scale_n)
        with self._lock:
            self._pending = {"visible": True, "icon": str(icon_key), "text": str(action_text),
                             "progress": progress_n, "scale": scale_n}
            changed = (not self._visible_requested) or (sig != self._last_sig)
            self._visible_requested = True
            self._last_sig = sig
            post = bool(changed and not self._post_pending and self._hwnd)
            if post:
                self._post_pending = True
            hwnd = self._hwnd
        if post:
            self._post_update(hwnd)

    def hide(self):
        with self._lock:
            if not self._visible_requested:
                return
            self._visible_requested = False
            self._pending["visible"] = False
            self._last_sig = None
            post = bool(not self._post_pending and self._hwnd)
            if post:
                self._post_pending = True
            hwnd = self._hwnd
        if post:
            self._post_update(hwnd)

    def consume_position(self):
        with self._lock:
            pos = self._pending_pos
            self._pending_pos = None
            return pos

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

    @property
    def error(self):
        return self._error

    def _post_update(self, hwnd):
        try:
            self._user32.PostMessageW(hwnd, WM_CAPSULE_UPDATE, 0, 0)
        except Exception:
            pass

    # ------------------------------------------------------------------ Win32 绑定
    def _bind_winapi(self):
        u = ctypes.WinDLL("user32", use_last_error=True)
        g = ctypes.WinDLL("gdi32", use_last_error=True)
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
        u.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        u.PostMessageW.restype = wintypes.BOOL
        u.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
        u.ShowWindow.restype = wintypes.BOOL
        u.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                                   ctypes.c_int, ctypes.c_int, wintypes.UINT]
        u.SetWindowPos.restype = wintypes.BOOL
        u.GetSystemMetrics.argtypes = [ctypes.c_int]
        u.GetSystemMetrics.restype = ctypes.c_int
        u.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
        u.GetCursorPos.restype = wintypes.BOOL
        u.SetCapture.argtypes = [wintypes.HWND]
        u.SetCapture.restype = wintypes.HWND
        u.ReleaseCapture.argtypes = []
        u.ReleaseCapture.restype = wintypes.BOOL
        u.LoadCursorW.argtypes = [wintypes.HINSTANCE, ctypes.c_void_p]
        u.LoadCursorW.restype = wintypes.HANDLE
        u.SetCursor.argtypes = [wintypes.HANDLE]
        u.SetCursor.restype = wintypes.HANDLE
        u.GetDC.argtypes = [wintypes.HWND]
        u.GetDC.restype = wintypes.HDC
        u.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
        u.ReleaseDC.restype = ctypes.c_int
        u.UpdateLayeredWindow.argtypes = [
            wintypes.HWND, wintypes.HDC, ctypes.POINTER(wintypes.POINT), ctypes.POINTER(SIZE),
            wintypes.HDC, ctypes.POINTER(wintypes.POINT), wintypes.DWORD,
            ctypes.POINTER(BLENDFUNCTION), wintypes.DWORD,
        ]
        u.UpdateLayeredWindow.restype = wintypes.BOOL

        g.CreateCompatibleDC.argtypes = [wintypes.HDC]
        g.CreateCompatibleDC.restype = wintypes.HDC
        g.DeleteDC.argtypes = [wintypes.HDC]
        g.DeleteDC.restype = wintypes.BOOL
        g.CreateDIBSection.argtypes = [
            wintypes.HDC, ctypes.POINTER(BITMAPINFO), wintypes.UINT,
            ctypes.POINTER(ctypes.c_void_p), wintypes.HANDLE, wintypes.DWORD,
        ]
        g.CreateDIBSection.restype = wintypes.HANDLE
        g.SelectObject.argtypes = [wintypes.HDC, wintypes.HANDLE]
        g.SelectObject.restype = wintypes.HANDLE
        g.DeleteObject.argtypes = [wintypes.HANDLE]
        g.DeleteObject.restype = wintypes.BOOL
        g.GdiFlush.argtypes = []
        g.GdiFlush.restype = wintypes.BOOL

        k.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
        k.GetModuleHandleW.restype = wintypes.HMODULE
        self._user32 = u
        self._gdi32 = g
        self._kernel32 = k

    # ------------------------------------------------------------------ 线程主体
    def _run(self):
        try:
            self._bind_winapi()
            u = self._user32
            self._hinst = self._kernel32.GetModuleHandleW(None)
            self._cursor = u.LoadCursorW(None, ctypes.c_void_p(IDC_ARROW))
            self._wndproc = WNDPROC_TYPE(self._window_proc)
            wc = WNDCLASSW_TYPE()
            wc.lpfnWndProc = self._wndproc
            wc.hInstance = self._hinst
            wc.hCursor = self._cursor
            wc.lpszClassName = self._class_name
            self._class_atom = int(u.RegisterClassW(ctypes.byref(wc)))
            if not self._class_atom:
                raise OSError(f"RegisterClassW failed: {ctypes.get_last_error()}")
            ex_style = WS_EX_LAYERED | WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE
            hwnd = u.CreateWindowExW(ex_style, self._class_name, "QuickFinger Capsule", WS_POPUP,
                                     0, 0, 1, 1, None, None, self._hinst, None)
            if not hwnd:
                raise OSError(f"CreateWindowExW failed: {ctypes.get_last_error()}")
            self._hwnd = hwnd
            self._screen_w = u.GetSystemMetrics(0) or 1920
            self._screen_h = u.GetSystemMetrics(1) or 1080
            self._screen_dc = u.GetDC(None)
            self._dib = None
            self._dib_bits = None
            self._dib_w = 0
            self._dib_h = 0
            self._mem_dc = None
            self._old_bmp = None
            self._icons = {}
            self._window_visible = False
            self._dragging = False
            self._drag_cursor = (0, 0)
            self._drag_win = (0, 0)
            self._w = 1
            self._h = 1
            ix, iy = self._initial_pos
            if ix >= 0 and iy >= 0:
                self._x, self._y = ix, iy
                self._auto_pos = False
            else:
                self._x, self._y = 0, 0
                self._auto_pos = True
            self._started = True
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
            self._started = False
            self._cleanup()

    def _cleanup(self):
        u = self._user32
        g = self._gdi32
        try:
            if g is not None:
                if self._mem_dc is not None and self._old_bmp is not None:
                    try:
                        g.SelectObject(self._mem_dc, self._old_bmp)
                    except Exception:
                        pass
                if self._dib is not None:
                    try:
                        g.DeleteObject(self._dib)
                    except Exception:
                        pass
                if self._mem_dc is not None:
                    try:
                        g.DeleteDC(self._mem_dc)
                    except Exception:
                        pass
            self._dib = None
            self._mem_dc = None
            self._old_bmp = None
            self._dib_bits = None
            if u is not None:
                if getattr(self, "_screen_dc", None) is not None:
                    try:
                        u.ReleaseDC(None, self._screen_dc)
                    except Exception:
                        pass
                self._screen_dc = None
                hwnd = self._hwnd
                if hwnd:
                    try:
                        if u.IsWindow(hwnd):
                            u.DestroyWindow(hwnd)
                    except Exception:
                        pass
                self._hwnd = None
                if getattr(self, "_class_atom", 0):
                    try:
                        u.UnregisterClassW(self._class_name, self._hinst)
                    except Exception:
                        pass
                self._class_atom = 0
        finally:
            self._ready.set()

    # ------------------------------------------------------------------ 分层渲染
    def _ensure_surface(self, w: int, h: int):
        if self._dib is not None and self._dib_w == w and self._dib_h == h:
            return
        g = self._gdi32
        if self._mem_dc is not None:
            if self._old_bmp is not None:
                try:
                    g.SelectObject(self._mem_dc, self._old_bmp)
                except Exception:
                    pass
            try:
                g.DeleteDC(self._mem_dc)
            except Exception:
                pass
            self._mem_dc = None
        if self._dib is not None:
            try:
                g.DeleteObject(self._dib)
            except Exception:
                pass
            self._dib = None
        self._mem_dc = g.CreateCompatibleDC(self._screen_dc)
        if not self._mem_dc:
            raise OSError(f"CreateCompatibleDC failed: {ctypes.get_last_error()}")
        bmi = BITMAPINFO()
        bmi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        bmi.bmiHeader.biWidth = int(w)
        bmi.bmiHeader.biHeight = -int(h)
        bmi.bmiHeader.biPlanes = 1
        bmi.bmiHeader.biBitCount = 32
        bmi.bmiHeader.biCompression = 0
        bits = ctypes.c_void_p()
        dib = g.CreateDIBSection(self._screen_dc, ctypes.byref(bmi), DIB_RGB_COLORS,
                                 ctypes.byref(bits), None, 0)
        if not dib:
            raise OSError(f"CreateDIBSection failed: {ctypes.get_last_error()}")
        self._dib = dib
        self._dib_bits = bits
        self._dib_w, self._dib_h = int(w), int(h)
        self._old_bmp = g.SelectObject(self._mem_dc, dib)

    def _present(self, img: Image.Image, x: int, y: int):
        u = self._user32
        g = self._gdi32
        w, h = img.size
        self._ensure_surface(w, h)
        rgba = np.asarray(img.convert("RGBA"), dtype=np.uint8)
        alpha = rgba[..., 3:4].astype(np.uint16)
        prem = ((rgba[..., :3].astype(np.uint16) * alpha) // 255).astype(np.uint8)
        bgra = np.empty((h, w, 4), dtype=np.uint8)
        bgra[..., 0] = prem[..., 2]
        bgra[..., 1] = prem[..., 1]
        bgra[..., 2] = prem[..., 0]
        bgra[..., 3] = rgba[..., 3]
        ctypes.memmove(self._dib_bits, bgra.ctypes.data, w * h * 4)
        g.GdiFlush()
        size_changed = (w != self._w or h != self._h)
        self._w, self._h = w, h
        if size_changed or not self._window_visible:
            u.SetWindowPos(self._hwnd, wintypes.HWND(HWND_TOPMOST), int(x), int(y),
                           int(w), int(h), SWP_NOACTIVATE | SWP_SHOWWINDOW)
        pt_dst = wintypes.POINT(int(x), int(y))
        size = SIZE(int(w), int(h))
        pt_src = wintypes.POINT(0, 0)
        blend = BLENDFUNCTION(AC_SRC_OVER, 0, 255, AC_SRC_ALPHA)
        u.UpdateLayeredWindow(self._hwnd, self._screen_dc, ctypes.byref(pt_dst),
                              ctypes.byref(size), self._mem_dc, ctypes.byref(pt_src),
                              0, ctypes.byref(blend), ULW_ALPHA)
        if not self._window_visible:
            u.ShowWindow(self._hwnd, SW_SHOWNOACTIVATE)
            self._window_visible = True

    def _on_update_request(self):
        with self._lock:
            self._post_pending = False
            st = dict(self._pending)
        if not st["visible"]:
            if self._window_visible:
                self._user32.ShowWindow(self._hwnd, SW_HIDE)
                self._window_visible = False
            return
        img = render_capsule(self.icon_dir, st["icon"], st["text"],
                             st["progress"], st["scale"], self._icons)
        w, h = img.size
        if self._auto_pos:
            x = max(0, self._screen_w - w - 28)
            y = 80
        else:
            x = max(0, min(int(self._x), max(0, self._screen_w - w)))
            y = max(0, min(int(self._y), max(0, self._screen_h - h)))
        size_changed = (w != self._w or h != self._h)
        self._x, self._y = int(x), int(y)
        self._present(img, self._x, self._y)
        if size_changed and self._window_visible:
            # UpdateLayeredWindow 已带新尺寸；再确保位置在最上层
            self._user32.SetWindowPos(self._hwnd, wintypes.HWND(HWND_TOPMOST),
                                      self._x, self._y, w, h, SWP_NOACTIVATE)

    # ------------------------------------------------------------------ 拖动
    def _on_lbutton_down(self):
        if not self._window_visible:
            return
        pt = wintypes.POINT()
        self._user32.GetCursorPos(ctypes.byref(pt))
        self._dragging = True
        self._drag_cursor = (int(pt.x), int(pt.y))
        self._drag_win = (int(self._x), int(self._y))
        self._user32.SetCapture(self._hwnd)

    def _on_drag_move(self):
        if not self._dragging:
            return
        pt = wintypes.POINT()
        self._user32.GetCursorPos(ctypes.byref(pt))
        nx = self._drag_win[0] + (int(pt.x) - self._drag_cursor[0])
        ny = self._drag_win[1] + (int(pt.y) - self._drag_cursor[1])
        nx = max(0, min(nx, max(0, self._screen_w - self._w)))
        ny = max(0, min(ny, max(0, self._screen_h - self._h)))
        if nx != self._x or ny != self._y:
            self._x, self._y = nx, ny
            self._auto_pos = False
            self._user32.SetWindowPos(self._hwnd, wintypes.HWND(HWND_TOPMOST), nx, ny,
                                      0, 0, SWP_NOSIZE | SWP_NOACTIVATE)

    def _finish_drag(self):
        if not self._dragging:
            return
        self._dragging = False
        try:
            self._user32.ReleaseCapture()
        except Exception:
            pass
        if self._window_visible:
            self._auto_pos = False
            with self._lock:
                self._pending_pos = (int(self._x), int(self._y))

    # ------------------------------------------------------------------ 窗口过程
    def _window_proc(self, hwnd, msg, wparam, lparam):
        u = self._user32
        try:
            if msg == WM_CAPSULE_UPDATE:
                self._on_update_request()
                return 0
            if msg == WM_LBUTTONDOWN:
                self._on_lbutton_down()
                return 0
            if msg == WM_MOUSEMOVE:
                if self._dragging:
                    self._on_drag_move()
                return 0
            if msg == WM_LBUTTONUP:
                if self._dragging:
                    self._finish_drag()
                return 0
            if msg == WM_CAPTURECHANGED:
                if self._dragging:
                    self._finish_drag()
                return 0
            if msg == WM_MOUSEACTIVATE:
                return MA_NOACTIVATE
            if msg == WM_SETCURSOR:
                if getattr(self, "_cursor", None):
                    u.SetCursor(self._cursor)
                return 1
            if msg == WM_CLOSE:
                u.DestroyWindow(hwnd)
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