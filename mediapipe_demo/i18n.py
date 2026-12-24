# -*- coding: utf-8 -*-
"""QuickFinger 界面多语言（中文 / English）。

以中文原文为 key 做精确翻译；带变量的动态文案（更新提示、动作反馈）用规则表处理。
控制面板 / 预览 HUD / 悬浮胶囊 / 系统托盘共用这里的 tr() 等函数。
"""

from __future__ import annotations

import re

DEFAULT_LANG = "zh"
LANG_OPTIONS = (("zh", "中文"), ("en", "EN"))


def normalize_lang(value) -> str:
    """把设置值 / 别名统一成 'zh' 或 'en'（无法识别时回退中文）。"""
    if isinstance(value, str):
        v = value.strip().lower()
        if v in ("en", "en-us", "en_us", "english"):
            return "en"
        if v in ("zh", "zh-cn", "zh_cn", "chinese", "中文"):
            return "zh"
    return DEFAULT_LANG


def is_en(lang) -> bool:
    return normalize_lang(lang) == "en"


# ---------------------------------------------------------------------------
# 静态文案（中文原文 -> English）
# ---------------------------------------------------------------------------
EN = {
    # ---- 控制面板：顶栏 / 分组 / 滑块 ----
    "接管中": "Active",
    "已暂停": "Paused",
    "指针": "Pointer",
    "滚动": "Scrolling",
    "长按与冷却": "Hold & cooldown",
    "调节速度": "Adjust speed",
    "开关": "Toggles",
    "个人校准": "Personal calibration",
    "反转": "Invert",
    "灵敏度": "Sensitivity",
    "平滑": "Smoothing",
    "防抖": "Anti-jitter",
    "加速": "Acceleration",
    "死区": "Dead zone",
    "步数": "Steps",
    "间隔": "Interval",
    "触发距离": "Trigger distance",
    "点击冷却": "Click cooldown",
    "展示后台": "Task view",
    "显示桌面": "Show desktop",
    "音量": "Volume",
    "亮度": "Brightness",
    "缩放": "Zoom",
    "胶囊大小": "Capsule size",
    "五指捏合": "Five-finger pinch",
    "悬浮胶囊": "Floating capsule",
    "校准中": "Calibrating",
    "取消校准": "Cancel",
    "校准剪刀手": "Calibrate victory",
    "重置": "Reset",
    "更新": "Updates",
    "检查更新": "Check for updates",
    "打开发布页": "Open release page",
    "发布页": "Releases",
    # ---- 悬浮胶囊 / 预览 HUD：动作名称 ----
    "等待手势": "Ready",
    "移动指针": "Move cursor",
    "捏合移动": "Move cursor",
    "五指抓取": "Grab",
    "按住拖动": "Dragging",
    "拖动中": "Dragging",
    "双指滚动": "Two-finger scroll",
    "向上滚动": "Scroll up",
    "向下滚动": "Scroll down",
    "向左滚动": "Scroll left",
    "向右滚动": "Scroll right",
    "任务视图": "Task view",
    "方向键": "Arrow",
    "方向键 ↑": "Arrow ↑",
    "方向键 ↓": "Arrow ↓",
    "方向键 ←": "Arrow ←",
    "方向键 →": "Arrow →",
    "食指指向": "Pointing",
    "倒赞": "Thumbs down",
    "左键双击": "Left double-click",
    "左键单击": "Left click",
    "右键单击": "Right click",
    "Enter 回车": "Enter",
    "摇滚手势": "Rock",
    "语音输入": "Voice input",
    "语音输入中": "Voice input",
    "开启语音": "Voice input",
    "开启语音输入": "Start voice input",
    "音量模式": "Volume mode",
    "亮度模式": "Brightness mode",
    "缩放模式": "Zoom mode",
    "音量模式 · 调节中": "Volume · adjusting",
    "亮度模式 · 调节中": "Brightness · adjusting",
    "缩放模式 · 调节中": "Zoom · adjusting",
    "关闭音量模式": "Volume mode off",
    "关闭亮度模式": "Brightness mode off",
    "关闭缩放模式": "Zoom mode off",
    "退出音量模式": "Exit volume",
    "退出亮度模式": "Exit brightness",
    "退出缩放模式": "Exit zoom",
    "音量 +": "Volume +",
    "音量 -": "Volume -",
    "亮度 +": "Brightness +",
    "亮度 -": "Brightness -",
    "放大 +": "Zoom in +",
    "缩小 -": "Zoom out -",
    "放大": "Zoom in",
    "缩小": "Zoom out",
    "先捏合": "Pinch first",
    "手势说明": "Gesture guide",
    "H 关闭": "H to close",
    # ---- 系统托盘 ----
    "QuickFinger · 接管中": "QuickFinger · Active",
    "QuickFinger · 已取消接管（摄像头已关）": "QuickFinger · Takeover paused (camera off)",
    "QuickFinger · 模拟模式": "QuickFinger · Dry-run mode",
    "取消接管": "Pause takeover",
    "恢复接管": "Resume takeover",
    "打开设置面板": "Open settings panel",
    "收起设置面板": "Hide settings panel",
    "打开实时预览": "Open live preview",
    "收起实时预览": "Hide live preview",
    "退出 QuickFinger": "Quit QuickFinger",
    "QuickFinger 手势控制（右键菜单）": "QuickFinger gesture control (right-click menu)",
    "修改映射…": "Edit mapping…",
    "收起映射窗口": "Hide mapping window",
    # ---- 手势映射窗口（QuickFinger Mapping）----
    "剪刀手": "Victory",
    "我爱你": "I love you",
    "点赞": "Thumbs up",
    "摇滚": "Rock",
    "手势映射": "Gesture mapping",
    "点一行动作，再为它选一个手势": "Tap an action, then pick its gesture",
    "已被占用的手势会自动互换 · 修改立即生效": "Taken gestures swap automatically · Applies instantly",
    "修改 ›": "Change ›",
    "点上面任意一行开始修改": "Tap any row above to change it",
    "固定手势（不可修改）": "Fixed gestures (not editable)",
    "当前为默认映射": "Default mapping in use",
    "已自定义映射": "Custom mapping in use",
    "恢复默认": "Restore defaults",
    # ---- 配置码（控制面板）----
    "配置码": "Settings code",
    "生成并复制": "Generate & copy",
    "导入": "Import",
    "已复制到剪贴板": "Copied to clipboard",
    "已导入并应用": "Imported & applied",
    "复制失败 · 请重试": "Copy failed · Try again",
    "剪贴板里没有配置码": "No settings code in clipboard",
    "配置码无效": "Invalid settings code",
    "配置码校验失败": "Settings code checksum failed",
    "配置码版本不支持": "Unsupported settings code version",
    "当前设置未生成配置码": "No code generated yet",
}

# 英文里更短的动作名（给悬浮胶囊用，避免过长）：中文原文 -> 胶囊专用英文
CAPSULE_EN = {
    "移动指针": "Cursor",
    "五指捏合": "Five-finger",
    "音量模式 · 调节中": "Volume · set",
    "亮度模式 · 调节中": "Brightness · set",
    "缩放模式 · 调节中": "Zoom · set",
    "关闭音量模式": "Volume off",
    "关闭亮度模式": "Brightness off",
    "关闭缩放模式": "Zoom off",
    "退出音量模式": "Exit volume",
    "退出亮度模式": "Exit brightness",
    "退出缩放模式": "Exit zoom",
    "开启语音输入": "Start voice",
}


def tr(text: str, lang: str = DEFAULT_LANG) -> str:
    """静态文案翻译（找不到译文时原样返回）。"""
    if is_en(lang):
        return EN.get(text, text)
    return text


def tr_capsule(text: str, lang: str = DEFAULT_LANG) -> str:
    """悬浮胶囊文案：英文模式下优先用更紧凑的短标签，防止胶囊过宽 / 截断。"""
    if is_en(lang):
        return CAPSULE_EN.get(text, EN.get(text, text))
    return text


# ---------------------------------------------------------------------------
# 更新模块文案（updater.py 内部保持中文，展示层按语言翻译）
# ---------------------------------------------------------------------------
_UPDATER_RULES = [
    (re.compile(r"^正在检查更新…$"), "Checking for updates…"),
    (re.compile(r"^正在检查…$"), "Checking…"),
    (re.compile(r"^正在下载更新 (.+)…$"), "Downloading {0}…"),
    (re.compile(r"^正在下载更新 (\d+%)$"), "Downloading update {0}"),
    (re.compile(r"^下载中 (\d+%)$"), "Downloading {0}"),
    (re.compile(r"^正在安装更新 (.+)…$"), "Installing {0}…"),
    (re.compile(r"^正在安装…$"), "Installing…"),
    (re.compile(r"^发现新版本 (.+) · 下载并安装$"), "New version {0} · Download & install"),
    (re.compile(r"^发现新版本 (.+) · 打开发布页$"), "New version {0} · Open release page"),
    (re.compile(r"^发现新版本 (.+)（该版本暂无 Windows 发布包）$"), "New version {0} (no Windows package yet)"),
    (re.compile(r"^发现新版本 (.+)$"), "New version {0} available"),
    (re.compile(r"^安装并重启 (.+)$"), "Install & restart {0}"),
    (re.compile(r"^更新包 (.+) 已下载 · 打开目录$"), "Update {0} downloaded · Open folder"),
    (re.compile(r"^更新包 (.+) 已下载，可安装并重启$"), "{0} downloaded · Ready to install and restart"),
    (re.compile(r"^更新包 (.+) 已下载（源码模式请使用发布版手动替换）$"),
     "{0} downloaded (source mode: replace files manually)"),
    (re.compile(r"^已是最新版本 (.+)$"), "Up to date ({0})"),
    (re.compile(r"^当前版本 (.+)$"), "Current version {0}"),
    (re.compile(r"^检查更新失败：(.+)$"), "Update check failed: {0}"),
    (re.compile(r"^下载更新失败：(.+)$"), "Download failed: {0}"),
    (re.compile(r"^启动更新程序失败：(.+)$"), "Failed to launch updater: {0}"),
    (re.compile(r"^更新包不存在，请重新下载$"), "Update package missing, please download again"),
    (re.compile(r"^找不到当前程序所在目录$"), "Cannot locate the app folder"),
    (re.compile(r"^程序目录不可写，无法自动更新，请打开发布页手动下载$"),
     "App folder is not writable · Open the release page to download manually"),
    (re.compile(r"^GitCode 上暂无已发布的版本$"), "No releases published on GitCode yet"),
    (re.compile(r"^GitCode 与 GitHub 均暂无已发布的版本$"),
     "No releases published on GitCode or GitHub yet"),
    (re.compile(r"^GitCode 仓库或 Release 不存在（HTTP 404）$"),
     "GitCode repository or release not found (HTTP 404)"),
    (re.compile(r"^GitCode 请求过于频繁，请稍后重试$"),
     "GitCode rate limit reached, please try again later"),
    (re.compile(r"^无法访问 GitCode Releases（HTTP (\d+)）$"),
     "Cannot access GitCode Releases (HTTP {0})"),
    (re.compile(r"^无法连接 GitCode，请检查网络或代理$"),
     "Cannot reach GitCode. Check your network or proxy"),
    (re.compile(r"^无法连接更新源（GitHub / GitCode），请检查网络或代理$"),
     "Cannot reach update source (GitHub / GitCode). Check your network or proxy"),
    (re.compile(r"^GitCode Release 数据解析失败$"), "Failed to parse GitCode release data"),
    (re.compile(r"^GitCode Release 数据格式异常$"), "Unexpected GitCode release data"),
    (re.compile(r"^无法连接下载服务器，请检查网络或代理$"),
     "Cannot reach download server. Check your network or proxy"),
]


def tr_updater(text: str, lang: str = DEFAULT_LANG) -> str:
    """翻译更新模块的按钮 / 菜单 / 状态文案。"""
    if not is_en(lang):
        return text
    s = str(text or "")
    if s in EN:
        return EN[s]
    for rx, repl in _UPDATER_RULES:
        m = rx.match(s)
        if m:
            return repl.format(*m.groups())
    return s


def tr_update_button(label: str, lang: str = DEFAULT_LANG) -> str:
    """控制面板更新主按钮的短文案。"""
    label = str(label or "")
    if is_en(lang):
        return {"检查更新": "Check", "打开发布页": "Releases"}.get(label, tr_updater(label, lang))
    return {"检查更新": "检查", "打开发布页": "发布页"}.get(label, label)


# ---------------------------------------------------------------------------
# 动作反馈（controller._toast 的中文原文 -> English）
# ---------------------------------------------------------------------------
_VOLUME_HINTS = {
    "捏住加音量 / 拉开减音量": "pinch to raise / spread to lower",
    "捏住减音量 / 拉开加音量": "pinch to lower / spread to raise",
}
_BRIGHTNESS_HINTS = {
    "捏住加亮度 / 拉开减亮度": "pinch to brighten / spread to dim",
    "捏住减亮度 / 拉开加亮度": "pinch to dim / spread to brighten",
}
_ZOOM_HINTS = {
    "捏住放大 / 拉开缩小": "pinch to zoom in / spread to zoom out",
    "捏住缩小 / 拉开放大": "pinch to zoom out / spread to zoom in",
}
_TOAST_ADJUST_LABELS = {"音量": "volume", "亮度": "brightness", "缩放": "zoom"}

_TOAST_EXACT = {
    "已取消接管 · 手势控制已暂停": "Takeover paused · Gesture control off",
    "已恢复接管 · 手势控制已开启": "Takeover resumed · Gesture control on",
    "松开 · 停止移动鼠标": "Released · Cursor stopped",
    "捏合 · 控制鼠标移动": "Pinch · Move cursor",
    "双指并拢 · 朝方向移动并保持": "Two fingers · Swipe and hold",
    "音量模式已关闭 · 恢复鼠标手势控制": "Volume mode off · Mouse control restored",
    "亮度模式已关闭 · 恢复鼠标手势控制": "Brightness mode off · Mouse control restored",
    "缩放模式已关闭 · 恢复鼠标手势控制": "Zoom mode off · Mouse control restored",
    "当前显示器不支持亮度调节": "Brightness control is not supported on this display",
    "我爱你手势 · 右键单击": "I love you · Right click",
    "点赞 · 左键双击": "Thumbs up · Left double-click",
    "摇滚手势 · Enter 回车": "Rock · Enter",
    "剪刀手 · 左键单击": "Victory · Left click",
    "语音输入 · 开始（Win+H）": "Voice input · Start (Win+H)",
    "语音输入 · 已停止": "Voice input · Stopped",
    "五指捏合 · 左键按下 · 移动拖动": "Five-finger pinch · Left button down · Drag",
    "松开 · 结束拖动": "Released · Drag ended",
    "展示后台任务 · Win+Tab": "Task view · Win+Tab",
    "显示桌面 · Win+D": "Show desktop · Win+D",
    "↑ 向上保持 · 连续滚动": "↑ Hold to scroll up",
    "↓ 向下保持 · 连续滚动": "↓ Hold to scroll down",
    "← 向左保持 · 连续滚动": "← Hold to scroll left",
    "→ 向右保持 · 连续滚动": "→ Hold to scroll right",
    "放大": "Zoom in",
    "缩小": "Zoom out",
}

_TOAST_RULES = [
    # 单次手势动作（手势 → 动作可在「修改映射」里互换）：任意 4 手势 × 4 动作组合
    (re.compile(r"^(剪刀手|我爱你|点赞|摇滚) · (左键单击|右键单击|左键双击|Enter 回车)$"),
     lambda m: ({"剪刀手": "Victory", "我爱你": "I love you", "点赞": "Thumbs up", "摇滚": "Rock"}
                .get(m.group(1), m.group(1)) + " · "
                + {"左键单击": "Left click", "右键单击": "Right click",
                   "左键双击": "Left double-click", "Enter 回车": "Enter"}
                .get(m.group(2), m.group(2)))),
    (re.compile(r"^音量模式已开启 · (.+) · 倒赞退出$"),
     lambda m: "Volume mode on · " + _VOLUME_HINTS.get(m.group(1), m.group(1)) + " · Thumbs down to exit"),
    (re.compile(r"^亮度模式已开启 · (.+) · 竖中指退出$"),
     lambda m: "Brightness mode on · " + _BRIGHTNESS_HINTS.get(m.group(1), m.group(1)) + " · Middle finger to exit"),
    (re.compile(r"^缩放模式已开启 · (.+) · 六手势退出$"),
     lambda m: "Zoom mode on · " + _ZOOM_HINTS.get(m.group(1), m.group(1)) + " · Six gesture to exit"),
    (re.compile(r"^已捏住 · 保持即调(.+)$"),
     lambda m: "Pinched · Hold to adjust " + _TOAST_ADJUST_LABELS.get(m.group(1), m.group(1))),
    (re.compile(r"^方向键 (.) · 食指指向$"), lambda m: "Arrow " + m.group(1) + " · Pointing"),
]


def tr_toast(text: str, lang: str = DEFAULT_LANG) -> str:
    """翻译动作反馈（toast）文案。"""
    if not is_en(lang):
        return text
    s = str(text or "")
    if s in _TOAST_EXACT:
        return _TOAST_EXACT[s]
    for rx, repl in _TOAST_RULES:
        m = rx.match(s)
        if m:
            return repl(m)
    return tr(s, lang)