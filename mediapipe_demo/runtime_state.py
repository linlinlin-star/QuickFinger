# -*- coding: utf-8 -*-
"""运行时开关状态持久化（独立于控制面板参数/配置码）。

保存“用户是否希望接管鼠标”（takeover_enabled）：
  - 默认 True（保持原行为）；
  - 用户手动取消接管后写 False，重启软件或自更新重启后仍保持取消接管；
  - 单独小文件存放，不进入配置码分享（避免把别人的配置导入后把鼠标关掉），
    也不参与控制面板滑块 round-trip。
"""

from __future__ import annotations

import json
import os


def load_takeover_enabled(path: str) -> bool:
    if not path:
        return True
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict) and "takeover_enabled" in data:
            return bool(data["takeover_enabled"])
    except Exception:
        pass
    return True


def save_takeover_enabled(path: str, enabled: bool) -> bool:
    if not path:
        return False
    try:
        parent = os.path.dirname(os.path.abspath(path))
        os.makedirs(parent, exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"version": 1, "takeover_enabled": bool(enabled)}, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
        return True
    except Exception:
        return False
