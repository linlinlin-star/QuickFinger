# -*- coding: utf-8 -*-
"""控制面板设置的「配置码」：把整套参数打包成可复制、可分享、可备份的短码，并能解析还原。

码格式：QF1-XXXXX-XXXXX-XXXXX-XXXXX-XXXX（前缀 + 24 个 Crockford Base32 字符）
  - 前缀 QF1 = QuickFinger 配置码 v1；
  - 字母表去掉了易混淆的 I、L、O、U，解码时还容错 O→0、I/L→1；
  - 二进制内容：各参数按其滑杆步长量化后的定长位域（共 97 bit）+ 16 bit CRC 校验；
  - 抄错 / 复制不全会被 CRC 拦下（SettingsCodeError），不会把设置改乱。

不包含哪些设置：
  - language：界面语言跟使用人走，分享时不该把别人的语言带过来；
  - capsule_x / capsule_y：悬浮胶囊在屏幕上的坐标跟分辨率绑定，换台机器可能跑出屏幕。
其余控制面板里的全部设置（灵敏度、平滑、防抖、加速、死区、滚动、长按与冷却、
音量/亮度/缩放速度及反转、五指捏合/胶囊开关、胶囊大小、4 个手势映射等）都包含。
"""

from __future__ import annotations

import ctypes
import itertools
import os
import time

from gesture_mapping import DEFAULT_MAPPING, MAPPABLE_ACTIONS, MAPPABLE_GESTURES, normalize_mapping

CODE_PREFIX = "QF1"
CODE_VERSION = "1"

# Crockford Base32：0-9 + 去掉 I L O U 的大写字母（共 32 个字符）
ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
_DECODE_MAP = {ch: i for i, ch in enumerate(ALPHABET)}
_DECODE_MAP.update({"O": 0, "I": 1, "L": 1})  # 手抄 / OCR 常见混淆字符容错
_ALIAS = {"O": "0", "I": "1", "L": "1"}

# 不进入配置码的设置项
EXCLUDED_KEYS = ("language", "capsule_x", "capsule_y")

# 字段规格（按顺序写入位流）：(key, kind, min, max, step, bits)
#   kind: "float" | "int" | "bool" | "mapping"
# 上/下限与步长必须与控制面板 SETTING_LIMITS / SLIDERS 一致（test_settings_code 会校验）。
FIELDS = (
    ("gain", "float", 0.4, 3.0, 0.05, 6),
    ("smooth", "float", 0.10, 0.95, 0.01, 7),
    ("jitter", "float", 0.0, 1.0, 0.05, 5),
    ("accel", "float", 0.0, 1.0, 0.05, 5),
    ("deadzone", "float", 0.0001, 0.0020, 0.0001, 5),
    ("swipe_steps", "int", 1, 10, 1, 4),
    ("swipe_repeat_s", "float", 0.08, 0.40, 0.01, 6),
    ("swipe_min_dist", "float", 0.05, 0.25, 0.005, 6),
    ("click_cooldown_s", "float", 0.15, 1.20, 0.05, 5),
    ("win_tab_hold_s", "float", 1.0, 5.0, 0.25, 5),
    ("win_d_hold_s", "float", 1.0, 5.0, 0.25, 5),
    ("voice_hold_s", "float", 0.0, 3.0, 0.05, 6),
    ("volume_speed", "float", 0.25, 3.0, 0.05, 6),
    ("brightness_speed", "float", 0.25, 3.0, 0.05, 6),
    ("zoom_speed", "float", 0.25, 3.0, 0.05, 6),
    ("volume_invert", "bool", 0, 1, 1, 1),
    ("five_pinch_enabled", "bool", 0, 1, 1, 1),
    ("zoom_gate_enabled", "bool", 0, 1, 1, 1),
    ("capsule_enabled", "bool", 0, 1, 1, 1),
    ("capsule_size", "float", 0.35, 1.40, 0.05, 5),
    ("mapping", "mapping", 0, len(MAPPABLE_ACTIONS) - 1, 1, 5),
)

SHARE_KEYS = tuple(f[0] for f in FIELDS)

# 4 个单次手势的一一对应共 4! = 24 种，按 action 枚举顺序编号
MAPPING_PERMS = tuple(itertools.permutations(MAPPABLE_ACTIONS))
DEFAULT_PERM = tuple(DEFAULT_MAPPING[g] for g in MAPPABLE_GESTURES)

_TOTAL_BITS = sum(f[5] for f in FIELDS)           # 97
PAYLOAD_BYTES = (_TOTAL_BITS + 7) // 8            # 13
CRC_BYTES = 2
RAW_BYTES = PAYLOAD_BYTES + CRC_BYTES             # 15
BODY_LEN = (RAW_BYTES * 8 + 4) // 5               # 24 个 Base32 字符（120 bit 正好整除 5）


class SettingsCodeError(ValueError):
    """配置码无效。reason: "format"（格式/长度/字符不对）、"checksum"（校验失败）、"version"（前缀版本不支持）。"""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = str(reason)


# ---------------------------------------------------------------------------
# 位打包 / 解包
# ---------------------------------------------------------------------------
def _clamp(v, lo, hi):
    return max(lo, min(hi, v))


def _quantize(spec, value) -> int:
    key, kind, lo, hi, step, bits = spec
    if kind == "bool":
        return 1 if value else 0
    if kind == "mapping":
        m = normalize_mapping(value)
        perm = tuple(m[g] for g in MAPPABLE_GESTURES)
        try:
            return MAPPING_PERMS.index(perm)
        except ValueError:
            return MAPPING_PERMS.index(DEFAULT_PERM)
    try:
        f = float(value)
    except (TypeError, ValueError):
        f = lo
    f = _clamp(f, lo, hi)
    q = int(round((f - lo) / step))
    return int(_clamp(q, 0, (1 << bits) - 1))


def _dequantize(spec, code: int):
    key, kind, lo, hi, step, bits = spec
    code = int(code)
    if kind == "bool":
        return bool(code)
    if kind == "mapping":
        perm = MAPPING_PERMS[code]
        return {g: a for g, a in zip(MAPPABLE_GESTURES, perm)}
    max_q = int(round((hi - lo) / step))
    q = max(0, min(code, max_q))
    val = lo + q * step
    if kind == "int":
        return int(round(val))
    return round(val, 6)  # 消掉 0.0001 / 0.05 这类步长的浮点尾差


def _pack(values: dict) -> bytes:
    acc = 0
    shift = 0
    for spec in FIELDS:
        bits = spec[5]
        code = _quantize(spec, values.get(spec[0]))
        acc |= (code & ((1 << bits) - 1)) << shift
        shift += bits
    return acc.to_bytes(PAYLOAD_BYTES, "little")


def _unpack(payload: bytes) -> dict:
    acc = int.from_bytes(payload, "little")
    out = {}
    shift = 0
    for spec in FIELDS:
        bits = spec[5]
        code = (acc >> shift) & ((1 << bits) - 1)
        shift += bits
        if spec[1] == "mapping" and code >= len(MAPPING_PERMS):
            raise SettingsCodeError("format")
        out[spec[0]] = _dequantize(spec, code)
    return out


# ---------------------------------------------------------------------------
# CRC16 / Base32
# ---------------------------------------------------------------------------
def _crc16(data: bytes) -> int:
    """CRC-16/CCITT-FALSE（poly 0x1021, init 0xFFFF）。"""
    crc = 0xFFFF
    for b in data:
        crc ^= b << 8
        for _ in range(8):
            if crc & 0x8000:
                crc = ((crc << 1) ^ 0x1021) & 0xFFFF
            else:
                crc = (crc << 1) & 0xFFFF
    return crc


def _b32_encode(raw: bytes) -> str:
    val = int.from_bytes(raw, "big")
    nchars = (len(raw) * 8 + 4) // 5
    return "".join(ALPHABET[(val >> (5 * i)) & 31] for i in range(nchars - 1, -1, -1))


def _b32_decode(body: str) -> bytes:
    val = 0
    for ch in body:
        val = (val << 5) | _DECODE_MAP[ch]
    nbytes = len(body) * 5 // 8
    return (val >> (len(body) * 5 - nbytes * 8)).to_bytes(nbytes, "big")


# ---------------------------------------------------------------------------
# 对外接口
# ---------------------------------------------------------------------------
def normalize_text(text) -> str:
    """去掉空白与连字符并转大写（粘贴容错，如多空格、小写、换行）。"""
    return "".join(ch for ch in str(text or "").upper() if not ch.isspace() and ch not in "-_")


def format_code(body: str) -> str:
    """把 24 位 Base32 主体排成 QF1-XXXXX-XXXXX-XXXXX-XXXXX-XXXX。"""
    body = str(body).upper()
    groups = [body[i:i + 5] for i in range(0, len(body), 5)]
    return CODE_PREFIX + "-" + "-".join(groups)


def encode_settings(values: dict | None = None) -> str:
    """把一套设置编码成配置码字符串（QF1-...）。values 缺项时按默认设置补齐。"""
    from control_panel import DEFAULT_SETTINGS  # 延迟导入，避免模块循环依赖

    src = dict(DEFAULT_SETTINGS)
    if isinstance(values, dict):
        for k in SHARE_KEYS:
            if k in values:
                src[k] = values[k]
    payload = _pack(src)
    crc = _crc16(payload)
    raw = payload + bytes([crc & 0xFF, (crc >> 8) & 0xFF])
    return format_code(_b32_encode(raw))


def decode_settings(code) -> dict:
    """解析配置码 → 设置字典（只含 SHARE_KEYS）。无效时抛 SettingsCodeError。"""
    norm = normalize_text(code)
    if not norm:
        raise SettingsCodeError("format")
    # O→0、I/L→1 混淆容错（前缀和内容都按规范化后的字符判断）
    canon = "".join(_ALIAS.get(ch, ch) for ch in norm)
    if len(canon) == len(CODE_PREFIX) + BODY_LEN and canon.startswith(CODE_PREFIX):
        body = canon[len(CODE_PREFIX):]
    elif len(norm) == len(CODE_PREFIX) + BODY_LEN and norm[:2] == "QF" and norm[2].isdigit() \
            and norm[2] != CODE_VERSION:
        raise SettingsCodeError("version")
    elif len(canon) == BODY_LEN:
        body = canon
    else:
        raise SettingsCodeError("format")
    if any(ch not in _DECODE_MAP for ch in body):
        raise SettingsCodeError("format")
    raw = _b32_decode(body)
    if len(raw) != RAW_BYTES:
        raise SettingsCodeError("format")
    payload, crc_bytes = raw[:PAYLOAD_BYTES], raw[PAYLOAD_BYTES:]
    crc = crc_bytes[0] | (crc_bytes[1] << 8)
    if _crc16(payload) != crc:
        raise SettingsCodeError("checksum")
    return _unpack(payload)


def is_settings_code(text) -> bool:
    """判断一段文本是否是合法的配置码。"""
    try:
        decode_settings(text)
        return True
    except SettingsCodeError:
        return False


# ---------------------------------------------------------------------------
# Windows 剪贴板（ctypes，不依赖第三方库；非 Windows 一律返回失败 / 空串）
# ---------------------------------------------------------------------------
_CF_UNICODETEXT = 13
_GMEM_MOVEABLE = 0x0002


def _win_clipboard_apis():
    from ctypes import wintypes

    u = ctypes.windll.user32
    k = ctypes.windll.kernel32
    k.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
    k.GlobalAlloc.restype = ctypes.c_void_p
    k.GlobalLock.argtypes = [ctypes.c_void_p]
    k.GlobalLock.restype = ctypes.c_void_p
    k.GlobalUnlock.argtypes = [ctypes.c_void_p]
    k.GlobalUnlock.restype = wintypes.BOOL
    k.GlobalFree.argtypes = [ctypes.c_void_p]
    k.GlobalFree.restype = ctypes.c_void_p
    u.OpenClipboard.argtypes = [ctypes.c_void_p]
    u.OpenClipboard.restype = wintypes.BOOL
    u.EmptyClipboard.restype = wintypes.BOOL
    u.CloseClipboard.restype = wintypes.BOOL
    u.SetClipboardData.argtypes = [wintypes.UINT, ctypes.c_void_p]
    u.SetClipboardData.restype = ctypes.c_void_p
    u.GetClipboardData.argtypes = [wintypes.UINT]
    u.GetClipboardData.restype = ctypes.c_void_p
    return u, k


def _open_clipboard(u, tries: int = 10) -> bool:
    for _ in range(tries):
        if u.OpenClipboard(None):
            return True
        time.sleep(0.02)
    return False


def copy_to_clipboard(text: str) -> bool:
    """把文本写入 Windows 剪贴板；成功返回 True。"""
    if os.name != "nt":
        return False
    try:
        u, k = _win_clipboard_apis()
        if not _open_clipboard(u):
            return False
        try:
            u.EmptyClipboard()
            data = (str(text) + "\0").encode("utf-16-le")
            handle = k.GlobalAlloc(_GMEM_MOVEABLE, len(data))
            if not handle:
                return False
            ptr = k.GlobalLock(handle)
            if not ptr:
                k.GlobalFree(handle)
                return False
            ctypes.memmove(ptr, data, len(data))
            k.GlobalUnlock(handle)
            if not u.SetClipboardData(_CF_UNICODETEXT, handle):
                k.GlobalFree(handle)
                return False
        finally:
            u.CloseClipboard()
        return True
    except Exception:
        return False


def read_clipboard() -> str:
    """读取 Windows 剪贴板里的文本；没有文本或失败返回空串。"""
    if os.name != "nt":
        return ""
    try:
        u, k = _win_clipboard_apis()
        if not _open_clipboard(u):
            return ""
        try:
            handle = u.GetClipboardData(_CF_UNICODETEXT)
            if not handle:
                return ""
            ptr = k.GlobalLock(handle)
            if not ptr:
                return ""
            try:
                return str(ctypes.wstring_at(ptr))
            finally:
                k.GlobalUnlock(handle)
        finally:
            u.CloseClipboard()
    except Exception:
        return ""