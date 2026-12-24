# -*- coding: utf-8 -*-
"""QuickFinger 更新模块：从 GitHub / GitCode Releases 检查最新版，下载 Windows 发布包并自更新。

设计要点：
  - 检查/下载都在后台线程执行，不阻塞手势主循环；
  - 打包版（PyInstaller onefile exe）下载完成后可一键替换当前 exe 并重启（带备份与回滚）；
  - 源码运行时不替换源码，只下载更新包并提示手动使用发布版；
  - 更新源支持 auto / gitcode / github：auto 并发实测 GitCode 与 GitHub 的 Releases 接口，
    先查更快可达的一方；它给出比当前更新的版本就直接采用，否则回落另一源取更高版本；
    下载失败时（内置源模式）自动切换另一镜像的同版本包，SHA-256 / 大小 / MZ 头校验不变；
  - 可用 set_source(...) 或环境变量 QUICKFINGER_UPDATE_SOURCE=auto|gitcode|github 指定更新源
    （环境变量优先），QUICKFINGER_UPDATE_API_URL 可覆盖为自定义 GitHub 风格 releases/latest 地址。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import webbrowser
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from urllib.parse import quote

from version import APP_VERSION

GITHUB_OWNER = "linlinlin-star"
GITHUB_REPO = "QuickFinger"
GITHUB_API_URL = (
    f"https://api.github.com/repos/{GITHUB_OWNER}/{GITHUB_REPO}/releases/latest"
)
GITHUB_RELEASES_URL = f"https://github.com/{GITHUB_OWNER}/{GITHUB_REPO}/releases"
GITHUB_ATOM_URL = f"https://github.com/{GITHUB_OWNER}/{GITHUB_REPO}/releases.atom"
# GitCode 镜像仓库（OpenAPI v5，Gitee 风格，匿名可读；没有 /releases/latest 之外的 atom 兜底）
GITCODE_OWNER = "2401_87326531"
GITCODE_REPO = "QuickFinger"
GITCODE_API_URL = (
    f"https://api.gitcode.com/api/v5/repos/{GITCODE_OWNER}/{GITCODE_REPO}/releases?per_page=100"
)
GITCODE_RELEASES_URL = f"https://gitcode.com/{GITCODE_OWNER}/{GITCODE_REPO}/releases"
WINDOWS_ASSET_NAME = "quickefiger-windows.exe"
UPDATE_API_ENV = "QUICKFINGER_UPDATE_API_URL"
UPDATE_SOURCE_ENV = "QUICKFINGER_UPDATE_SOURCE"   # auto / gitcode / github
DOWNLOAD_CHUNK = 64 * 1024
CHECK_TIMEOUT = 12.0
DOWNLOAD_TIMEOUT = 30.0          # 单次 socket 连接/读超时（秒）
DOWNLOAD_TOTAL_TIMEOUT = 900.0   # 单次下载尝试的总时长上限（秒），防止慢速连接无限挂起
AUTO_UPDATE_INTERVAL_S = 6 * 3600.0  # 常驻托盘时的自动复检间隔（秒，6 小时）
PROBE_TIMEOUT = 2.5          # auto 选源时并发探测单个更新源（GitCode / GitHub）的超时（秒）
PROBE_CACHE_TTL = 1800.0     # 实测选源结果的缓存时长（秒，30 分钟）
PROBE_TIE_MARGIN = 0.05      # GitHub 需领先 GitCode 超过该秒数才算更快（差距在噪声内优先 GitCode）


class UpdateError(Exception):
    """更新检查/下载过程中对用户可见的错误。"""

    def __init__(self, message: str, kind: str = "error"):
        super().__init__(message)
        self.kind = kind


@dataclass
class ReleaseInfo:
    tag: str
    version: str
    name: str = ""
    notes: str = ""
    published_at: str = ""
    html_url: str = GITHUB_RELEASES_URL
    asset_name: str | None = None
    asset_url: str | None = None
    asset_size: int = 0
    asset_digest: str | None = None
    # 同版本在另一镜像源的下载候选：[{"url", "size", "digest", "source"}]，供下载失败自动切换
    alt_assets: list = field(default_factory=list)


# ---------------------------------------------------------------------------
# 版本号与 Release 解析
# ---------------------------------------------------------------------------

def parse_version(value) -> tuple[int, ...] | None:
    """把 v1.2.3 / 1.2.3-beta 解析为数字元组；无法解析返回 None。"""
    if value is None:
        return None
    text = str(value).strip()
    if text[:1] in ("v", "V"):
        text = text[1:]
    m = re.match(r"^(\d+(?:\.\d+)*)", text)
    if not m:
        return None
    return tuple(int(part) for part in m.group(1).split("."))


def clean_version(value) -> str:
    parts = parse_version(value)
    if parts is None:
        return ""
    return ".".join(str(p) for p in parts)


def display_version(value) -> str:
    cleaned = clean_version(value)
    if not cleaned:
        cleaned = str(value or "").strip() or "?"
    return cleaned if cleaned[:1].lower() == "v" else f"v{cleaned}"


def is_newer_version(latest, current) -> bool:
    a = parse_version(latest)
    b = parse_version(current)
    if a is None or b is None:
        return False
    n = max(len(a), len(b))
    a = a + (0,) * (n - len(a))
    b = b + (0,) * (n - len(b))
    return a > b


def get_current_version() -> str:
    """当前运行版本：打包版优先读取随包附带的 app_version.txt。"""
    candidates = []
    if getattr(sys, "frozen", False):
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            candidates.append(os.path.join(meipass, "app_version.txt"))
    for path in candidates:
        try:
            with open(path, "r", encoding="utf-8") as f:
                text = f.read().strip()
            cleaned = clean_version(text)
            if cleaned:
                return cleaned
        except Exception:
            pass
    return clean_version(APP_VERSION) or str(APP_VERSION)


def normalize_update_source(value) -> str:
    """把更新源设置归一成 auto / gitcode / github（无法识别时回退 auto）。"""
    v = str(value or "").strip().lower()
    if v in ("gitcode", "atomgit", "gc", "cn", "china", "domestic", "国内"):
        return "gitcode"
    if v in ("github", "gh", "global", "intl", "international", "foreign", "国外"):
        return "github"
    return "auto"


def _is_allowed_download_url(url) -> bool:
    """仅允许 https://（及本机回环 http:// 供本地测试/自建镜像），禁止 file:// 等本地协议。"""
    if not url or not isinstance(url, str):
        return False
    low = url.strip().lower()
    if low.startswith("https://"):
        return True
    return bool(re.match(r"^http://(127\.0\.0\.1|localhost|\[::1\])(:\d+)?(/|$)", low))


def is_prerelease_tag(tag) -> bool:
    """tag 数字主体后带 -alpha/-beta/-rc 等后缀视为预发布版本。"""
    s = str(tag or "").strip()
    if s[:1] in ("v", "V"):
        s = s[1:]
    m = re.match(r"^\d+(?:\.\d+)*(.*)$", s)
    rest = m.group(1).strip() if m else ""
    return bool(rest)


def select_windows_asset(assets) -> dict | None:
    """自更新只认精确的便携包 quickefiger-windows.exe，绝不回退到安装包或其他 exe。

    若把 QuickFinger-Setup-*.exe 当更新包下载并覆盖 QuickFinger.exe，重启后弹出的会是安装向导。
    """
    if not isinstance(assets, list):
        return None
    target = WINDOWS_ASSET_NAME.lower()
    for item in assets:
        if not isinstance(item, dict):
            continue
        if str(item.get("name") or "").strip().lower() != target:
            continue
        if str(item.get("type") or "").strip().lower() == "source":
            continue
        url = str(item.get("browser_download_url") or "").strip()
        if _is_allowed_download_url(url):
            return item
    return None


def _asset_fields(asset) -> tuple[str | None, str | None, int, str | None]:
    """从单个 asset 字典提取 (name, browser_download_url, size, digest)；缺失字段取空。"""
    if not isinstance(asset, dict):
        return None, None, 0, None
    asset_name = str(asset.get("name") or "").strip() or None
    asset_url = str(asset.get("browser_download_url") or "").strip() or None
    try:
        asset_size = int(asset.get("size") or asset.get("file_size") or 0)
    except (TypeError, ValueError):
        asset_size = 0
    digest = asset.get("digest") or asset.get("sha256")
    asset_digest = digest.strip() if isinstance(digest, str) and digest.strip() else None
    return asset_name, asset_url, asset_size, asset_digest


def parse_release(data) -> ReleaseInfo:
    if not isinstance(data, dict):
        raise UpdateError("GitHub Release 数据格式异常", "parse")
    tag = str(data.get("tag_name") or "").strip()
    if not tag:
        raise UpdateError("Release 缺少版本标签", "parse")
    version = clean_version(tag)
    if not version:
        raise UpdateError(f"无法解析 Release 版本号：{tag}", "parse")
    asset = select_windows_asset(data.get("assets"))
    asset_name, asset_url, asset_size, asset_digest = _asset_fields(asset)
    return ReleaseInfo(
        tag=tag,
        version=version,
        name=str(data.get("name") or tag),
        notes=str(data.get("body") or ""),
        published_at=str(data.get("published_at") or ""),
        html_url=str(data.get("html_url") or GITHUB_RELEASES_URL),
        asset_name=asset_name,
        asset_url=asset_url,
        asset_size=asset_size,
        asset_digest=asset_digest,
    )


def parse_gitcode_releases(data) -> ReleaseInfo:
    """从 GitCode OpenAPI v5 的 releases 列表里挑出版本号最高的正式版。

    GitCode 的 release 对象与 GitHub 形状相近：tag_name / name / body / prerelease / created_at /
    assets[{name, browser_download_url, type, size, digest}]（部分接口/旧版本不返回 size、digest 时取空），
    没有 html_url、published_at，所以发布页地址按 releases/tag/<tag> 拼，时间取 created_at；
    预发布（prerelease、release_status=="pre" 或 tag 带预发布后缀）跳过，版本号按语义元组比较。
    """
    if not isinstance(data, list):
        raise UpdateError("GitCode Release 数据格式异常", "parse")
    best = None
    best_key = None
    for item in data:
        if not isinstance(item, dict):
            continue
        if item.get("prerelease") is True:
            continue
        if str(item.get("release_status") or "").strip().lower() == "pre":
            continue
        tag = str(item.get("tag_name") or "").strip()
        if is_prerelease_tag(tag):
            continue
        ver = parse_version(tag)
        if not tag or ver is None:
            continue
        key = ver + (0,) * max(0, 16 - len(ver))
        if best_key is None or key > best_key:
            best, best_key = item, key
    if best is None:
        raise UpdateError("GitCode 上暂无已发布的版本", "no_release")
    tag = str(best.get("tag_name") or "").strip()
    asset = select_windows_asset(best.get("assets"))
    asset_name, asset_url, asset_size, asset_digest = _asset_fields(asset)
    return ReleaseInfo(
        tag=tag,
        version=clean_version(tag),
        name=str(best.get("name") or tag),
        notes=str(best.get("body") or ""),
        published_at=str(best.get("created_at") or ""),
        html_url=f"{GITCODE_RELEASES_URL}/tag/{quote(tag)}",
        asset_name=asset_name,
        asset_url=asset_url,
        asset_size=asset_size,
        asset_digest=asset_digest,
    )


def _default_proxies() -> dict:
    """读取 Windows 系统代理（含静态代理与 PAC 脚本）及常见 http(s) 环境变量。

    每次联网前重新读取，不在进程内永久固化：用户中途开启/关闭代理软件后立即生效。
    """
    proxies = {}
    if os.name == "nt":
        try:
            reg = urllib.request.getproxies_registry()
            for scheme in ("http", "https"):
                if reg.get(scheme):
                    proxies[scheme] = reg[scheme]
        except Exception:
            pass
    try:
        env = urllib.request.getproxies_environment()
        for scheme in ("http", "https"):
            if env.get(scheme):
                proxies[scheme] = env[scheme]
        if not proxies and env.get("all"):
            proxies["http"] = proxies["https"] = env["all"]
    except Exception:
        pass
    if not proxies and os.name == "nt":
        pac = _pac_proxies()
        for scheme in ("http", "https"):
            if pac.get(scheme):
                proxies[scheme] = pac[scheme]
    return proxies


_PAC_CACHE: dict = {"time": 0.0, "proxies": {}}


def _pac_proxies() -> dict:
    """系统未设静态代理时，用 WinHTTP 解析 Windows 自动代理（PAC / 自动检测）并缓存 5 分钟。"""
    now = time.monotonic()
    if now - float(_PAC_CACHE.get("time") or 0.0) < 300.0:
        return dict(_PAC_CACHE.get("proxies") or {})
    result = {}
    try:
        import ctypes
        import winreg
        auto_url = ""
        auto_detect = False
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Internet Settings") as key:
            try:
                auto_url = str(winreg.QueryValueEx(key, "AutoConfigURL")[0] or "")
            except OSError:
                auto_url = ""
            try:
                auto_detect = bool(winreg.QueryValueEx(key, "AutoDetect")[0])
            except OSError:
                auto_detect = False
        if auto_url or auto_detect:
            result = _winhttp_pac_for_url("https://github.com/", auto_url, auto_detect) or {}
    except Exception:
        result = {}
    _PAC_CACHE["time"] = now
    _PAC_CACHE["proxies"] = dict(result)
    return result


def _winhttp_pac_for_url(target_url: str, auto_url: str, auto_detect: bool) -> dict | None:
    """调用 WinHttpGetProxyForUrl 解析 PAC，返回 urllib ProxyHandler 可用的代理字典。"""
    import ctypes
    from ctypes import wintypes

    class _AutoProxyOpts(ctypes.Structure):
        _fields_ = [
            ("dwFlags", wintypes.DWORD),
            ("dwAutoDetectFlags", wintypes.DWORD),
            ("lpszAutoConfigUrl", wintypes.LPCWSTR),
            ("lpvReserved", ctypes.c_void_p),
            ("dwReserved", wintypes.DWORD),
            ("fAutoLogonIfChallenged", wintypes.BOOL),
        ]

    class _ProxyInfo(ctypes.Structure):
        _fields_ = [
            ("dwAccessType", wintypes.DWORD),
            ("lpszProxy", wintypes.LPWSTR),
            ("lpszProxyBypass", wintypes.LPWSTR),
        ]

    winhttp = ctypes.windll.winhttp
    kernel32 = ctypes.windll.kernel32
    winhttp.WinHttpOpen.restype = wintypes.HANDLE
    winhttp.WinHttpOpen.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.LPCWSTR,
                                  wintypes.LPCWSTR, wintypes.DWORD]
    winhttp.WinHttpGetProxyForUrl.argtypes = [
        wintypes.HANDLE, wintypes.LPCWSTR, ctypes.POINTER(_AutoProxyOpts),
        ctypes.POINTER(_ProxyInfo)]
    winhttp.WinHttpGetProxyForUrl.restype = wintypes.BOOL
    winhttp.WinHttpCloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.GlobalFree.argtypes = [ctypes.c_void_p]
    kernel32.GlobalFree.restype = ctypes.c_void_p

    h_session = winhttp.WinHttpOpen("QuickFinger", 1, None, None, 0)
    if not h_session:
        return None
    try:
        opts = _AutoProxyOpts()
        opts.fAutoLogonIfChallenged = False
        flags = 0
        if auto_url:
            flags |= 0x00000004  # WINHTTP_AUTOPROXY_CONFIG_URL
            opts.lpszAutoConfigUrl = auto_url
        if auto_detect or not auto_url:
            flags |= 0x00000002  # WINHTTP_AUTOPROXY_AUTO_DETECT
            opts.dwAutoDetectFlags = 0x1 | 0x2  # DHCP | DNS_A
        opts.dwFlags = flags
        info = _ProxyInfo()
        if not winhttp.WinHttpGetProxyForUrl(h_session, target_url,
                                            ctypes.byref(opts), ctypes.byref(info)):
            return {}
        try:
            raw = info.lpszProxy or ""
        finally:
            for ptr in (info.lpszProxy, info.lpszProxyBypass):
                if ptr:
                    try:
                        kernel32.GlobalFree(ctypes.cast(ptr, ctypes.c_void_p))
                    except Exception:
                        pass
        out = {}
        for part in str(raw).split(";"):
            part = part.strip()
            if not part or part.lower() == "<local>":
                continue
            if "=" in part:
                scheme, hostport = part.split("=", 1)
                scheme = scheme.strip().lower()
                hostport = hostport.strip()
                if scheme in ("http", "https") and hostport:
                    out[scheme] = hostport if "://" in hostport else "http://" + hostport
            else:
                hp = part if "://" in part else "http://" + part
                out.setdefault("http", hp)
                out.setdefault("https", hp)
        return out
    finally:
        winhttp.WinHttpCloseHandle(h_session)


# opener 按当前代理字典缓存：代理变化（用户开关 VPN/代理）时自动重建，未变化时复用连接池
_OPENERS: dict = {}
_OPENERS_LOCK = threading.Lock()


def _get_default_opener():
    proxies = _default_proxies()
    key = tuple(sorted((str(k), str(v)) for k, v in proxies.items()))
    with _OPENERS_LOCK:
        opener = _OPENERS.get(key)
        if opener is None:
            opener = urllib.request.build_opener(
                urllib.request.ProxyHandler(dict(proxies)))
            _OPENERS.clear()
            _OPENERS[key] = opener
        return opener


def _open_request(req: urllib.request.Request, opener, timeout: float):
    if opener is not None:
        return opener.open(req, timeout=timeout)
    return _get_default_opener().open(req, timeout=timeout)


def _read_url(url: str, headers: dict, timeout: float, opener) -> bytes:
    req = urllib.request.Request(url, headers=headers)
    resp = _open_request(req, opener, timeout)
    try:
        return resp.read()
    finally:
        try:
            resp.close()
        except Exception:
            pass


# ---------------------------------------------------------------------------
# 自动选源：并发实测 GitCode / GitHub Releases 接口的响应耗时
# ---------------------------------------------------------------------------

_PROBE_CACHE: dict = {}
_PROBE_CACHE_LOCK = threading.Lock()


def reset_source_probe_cache():
    """清空自动选源的探测缓存（切换设置 / 测试用）。"""
    with _PROBE_CACHE_LOCK:
        _PROBE_CACHE.clear()


def _probe_source_latency(url: str, timeout: float, opener) -> float | None:
    """请求一次接口并只等响应头到达，返回耗时（秒）；不可达返回 None。

    任何 HTTP 响应（含 4xx/5xx）都说明网络可达，按耗时参与比较。
    """
    headers = {
        "User-Agent": f"QuickFinger/{get_current_version()}",
        "Accept": "application/json",
    }
    req = urllib.request.Request(url, headers=headers)
    t0 = time.monotonic()
    try:
        resp = _open_request(req, opener, timeout)
    except urllib.error.HTTPError as exc:
        code = int(getattr(exc, "code", 0) or 0)
        remaining = ""
        try:
            remaining = str(exc.headers.get("X-RateLimit-Remaining") or "")
        except Exception:
            remaining = ""
        try:
            exc.close()
        except Exception:
            pass
        # GitHub API 匿名限流（403 且额度耗尽）不应被当作“又快又可用”而抢占首选源
        if code == 403 and remaining.strip() == "0":
            return None
        return time.monotonic() - t0
    except Exception:
        return None
    try:
        resp.close()
    except Exception:
        pass
    return time.monotonic() - t0


def probe_preferred_source(timeout: float | None = None, opener=None,
                           use_cache: bool = True) -> str | None:
    """并发探测 GitCode 与 GitHub 的 Releases 接口，返回更快可达的来源。

    返回 "gitcode" / "github"；两边都不可达返回 None。
    结果按当前 (GITCODE_API_URL, GITHUB_API_URL) 缓存 PROBE_CACHE_TTL 秒，避免每次检查都重复测速。
    两边都可达时，只有 GitHub 领先超过 PROBE_TIE_MARGIN 秒才优先 GitHub，否则优先 GitCode。
    """
    if timeout is None:
        timeout = PROBE_TIMEOUT
    key = (GITCODE_API_URL, GITHUB_API_URL)
    if use_cache:
        with _PROBE_CACHE_LOCK:
            hit = _PROBE_CACHE.get(key)
            if hit is not None and hit[1] > time.monotonic():
                return hit[0]

    latencies: dict[str, float | None] = {}

    def worker(name: str, url: str):
        latencies[name] = _probe_source_latency(url, timeout, opener)

    threads = [
        threading.Thread(target=worker, args=("gitcode", GITCODE_API_URL), daemon=True),
        threading.Thread(target=worker, args=("github", GITHUB_API_URL), daemon=True),
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout + 1.0)
    gc = latencies.get("gitcode")
    gh = latencies.get("github")
    if gc is None and gh is None:
        chosen = None
    elif gh is None:
        chosen = "gitcode"
    elif gc is None:
        chosen = "github"
    else:
        # GitHub 必须明显更快（超过 PROBE_TIE_MARGIN）才选它；差距在噪声内时优先 GitCode
        chosen = "github" if gh + PROBE_TIE_MARGIN < gc else "gitcode"
    if chosen is not None:
        with _PROBE_CACHE_LOCK:
            _PROBE_CACHE[key] = (chosen, time.monotonic() + PROBE_CACHE_TTL)
    return chosen


def parse_atom_release(xml_bytes: bytes) -> ReleaseInfo:
    """GitHub API 限流时的兜底：解析 releases.atom 的最新条目，构造发布 exe 地址。"""
    ns = "{http://www.w3.org/2005/Atom}"
    try:
        root = ET.fromstring(xml_bytes)
    except Exception as exc:
        raise UpdateError("GitHub Release 数据解析失败", "parse") from exc
    entries = root.findall(f"{ns}entry")
    chosen = None
    for entry in entries:
        title = (entry.findtext(f"{ns}title") or "").strip()
        link_el = entry.find(f"{ns}link")
        html_url = str(link_el.get("href") or "").strip() if link_el is not None else ""
        tag_seg = html_url.rstrip("/").split("/")[-1] if html_url else ""
        tag = tag_seg if parse_version(tag_seg) is not None else title
        if not tag or parse_version(tag) is None or is_prerelease_tag(tag):
            continue
        version = clean_version(tag)
        if not html_url:
            html_url = f"{GITHUB_RELEASES_URL}/tag/{tag}"
        chosen = (entry, tag, version, title, html_url)
        break
    if chosen is None:
        if entries:
            raise UpdateError("GitHub 上暂无已发布的正式版本", "no_release")
        raise UpdateError("GitHub 上暂无已发布的版本", "no_release")
    entry, tag, version, title, html_url = chosen
    updated = (entry.findtext(f"{ns}updated") or "").strip()
    asset_url = (f"https://github.com/{GITHUB_OWNER}/{GITHUB_REPO}/releases/download/"
                 f"{tag}/{WINDOWS_ASSET_NAME}")
    return ReleaseInfo(
        tag=tag,
        version=version,
        name=title or tag,
        notes="",
        published_at=updated,
        html_url=html_url,
        asset_name=WINDOWS_ASSET_NAME,
        asset_url=asset_url,
        asset_size=0,
        asset_digest=None,
    )


def _fetch_github_api(url: str, timeout: float, opener) -> ReleaseInfo:
    """请求 GitHub 风格的 releases/latest JSON（也是 QUICKFINGER_UPDATE_API_URL 自定义源入口）。"""
    headers = {
        "User-Agent": f"QuickFinger/{get_current_version()}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    try:
        raw = _read_url(url, headers, timeout, opener)
    except urllib.error.HTTPError as exc:
        code = int(getattr(exc, "code", 0) or 0)
        if code == 404:
            raise UpdateError("GitHub 上暂无已发布的版本", "no_release") from exc
        if code == 403:
            remaining = None
            try:
                remaining = exc.headers.get("X-RateLimit-Remaining")
            except Exception:
                remaining = None
            if str(remaining) == "0":
                # GitHub API 匿名限流时改用 releases.atom 兜底（仅默认 GitHub 源）
                if url == GITHUB_API_URL and os.environ.get(UPDATE_API_ENV) is None:
                    try:
                        atom_raw = _read_url(
                            GITHUB_ATOM_URL,
                            {"User-Agent": headers["User-Agent"], "Accept": "application/atom+xml"},
                            timeout, opener)
                        return parse_atom_release(atom_raw)
                    except UpdateError as fb_exc:
                        if fb_exc.kind == "no_release":
                            raise
                    except Exception:
                        pass
                raise UpdateError("GitHub API 请求次数受限，请稍后重试", "rate_limit") from exc
            raise UpdateError("无法访问 GitHub Releases（HTTP 403）", "http") from exc
        raise UpdateError(f"无法访问 GitHub Releases（HTTP {code}）", "http") from exc
    except urllib.error.URLError as exc:
        raise UpdateError("无法连接 GitHub，请检查网络或代理", "network") from exc
    except (TimeoutError, OSError) as exc:
        raise UpdateError("检查更新超时，请稍后重试", "network") from exc
    try:
        data = json.loads(raw.decode("utf-8"))
    except Exception as exc:
        raise UpdateError("GitHub Release 数据解析失败", "parse") from exc
    return parse_release(data)


def fetch_latest_gitcode_release(timeout: float = CHECK_TIMEOUT, opener=None) -> ReleaseInfo:
    """从 GitCode OpenAPI v5 拉取 releases 列表并选出版本号最高的正式版（匿名可读）。"""
    headers = {
        "User-Agent": f"QuickFinger/{get_current_version()}",
        "Accept": "application/json",
    }
    try:
        raw = _read_url(GITCODE_API_URL, headers, timeout, opener)
    except urllib.error.HTTPError as exc:
        code = int(getattr(exc, "code", 0) or 0)
        if code == 404:
            raise UpdateError("GitCode 仓库或 Release 不存在（HTTP 404）", "no_release") from exc
        if code == 429:
            raise UpdateError("GitCode 请求过于频繁，请稍后重试", "rate_limit") from exc
        raise UpdateError(f"无法访问 GitCode Releases（HTTP {code}）", "http") from exc
    except urllib.error.URLError as exc:
        raise UpdateError("无法连接 GitCode，请检查网络或代理", "network") from exc
    except (TimeoutError, OSError) as exc:
        raise UpdateError("检查更新超时，请稍后重试", "network") from exc
    try:
        data = json.loads(raw.decode("utf-8"))
    except Exception as exc:
        raise UpdateError("GitCode Release 数据解析失败", "parse") from exc
    return parse_gitcode_releases(data)


def _fetch_from_source(name: str, timeout: float, opener) -> ReleaseInfo:
    if name == "gitcode":
        return fetch_latest_gitcode_release(timeout, opener)
    return _fetch_github_api(GITHUB_API_URL, timeout, opener)


def _merge_source_errors(first_err: UpdateError | None, second_err: UpdateError) -> UpdateError:
    """两个来源都失败时的合并错误：网络都不通 / 都没有 Release 给出合并提示，否则优先报具体错误。"""
    if first_err is None:
        return second_err
    if first_err.kind == "network" and second_err.kind == "network":
        return UpdateError("无法连接更新源（GitHub / GitCode），请检查网络或代理", "network")
    if first_err.kind == "no_release" and second_err.kind == "no_release":
        return UpdateError("GitCode 与 GitHub 均暂无已发布的版本", "no_release")
    if second_err.kind == "no_release":
        return first_err
    return second_err


def _fetch_auto(cur: str, timeout: float, opener) -> ReleaseInfo:
    """auto：按实测延迟选首选源；首选源有更新直接返回，否则回落另一源并比较版本号取更高者。"""
    pref = probe_preferred_source(timeout=min(PROBE_TIMEOUT, timeout), opener=opener)
    if pref == "github":
        first, second = "github", "gitcode"
    else:
        first, second = "gitcode", "github"

    first_rel = None
    first_err = None
    try:
        first_rel = _fetch_from_source(first, timeout, opener)
    except UpdateError as exc:
        first_err = exc
    if first_rel is not None and is_newer_version(first_rel.version, cur):
        return first_rel

    try:
        second_rel = _fetch_from_source(second, timeout, opener)
    except UpdateError as second_err:
        if first_rel is not None:
            return first_rel
        raise _merge_source_errors(first_err, second_err) from second_err
    if first_rel is not None and is_newer_version(first_rel.version, second_rel.version):
        return first_rel
    return second_rel


def fetch_latest_release(api_url: str | None = None, timeout: float = CHECK_TIMEOUT,
                         opener=None, source: str | None = None,
                         current_version: str | None = None) -> ReleaseInfo:
    """获取最新版本：显式 api_url（参数或环境变量）> source（auto/gitcode/github）。

    auto：并发实测 GitCode 与 GitHub 的响应耗时（缓存 PROBE_CACHE_TTL 秒），先查更快可达的一方；
    它给出了比当前版本更新的正式版就直接采用，否则回落另一方（单选源时不回落），
    两个来源都有结果时取版本号更高的那个；任一来源失败由另一个兜底。
    """
    if api_url is None:
        api_url = os.environ.get(UPDATE_API_ENV)
    if api_url:
        return _fetch_github_api(api_url, timeout, opener)

    src = normalize_update_source(source or os.environ.get(UPDATE_SOURCE_ENV) or "auto")
    if src == "github":
        return _fetch_github_api(GITHUB_API_URL, timeout, opener)
    if src == "gitcode":
        return fetch_latest_gitcode_release(timeout, opener)
    return _fetch_auto(current_version or get_current_version(), timeout, opener)


# ---------------------------------------------------------------------------
# 更新管理器（后台线程 + 状态快照）
# ---------------------------------------------------------------------------

def _clean_child_environment(env: dict) -> dict:
    """移除从当前 PyInstaller 进程继承的运行时变量，避免新 exe 复用已删除的 _MEI 目录。"""
    cleaned = {}
    for key, value in env.items():
        upper = str(key).upper()
        if upper.startswith("_PYI_") or upper in ("_MEIPASS", "_MEIPASS2"):
            continue
        cleaned[key] = value
    return cleaned


def sync_installer_metadata():
    """自更新覆盖 exe 后，同步 Inno Setup 在 Windows「应用和功能」里登记的 DisplayVersion。

    自更新只替换目标 exe、不运行安装向导，注册表卸载项的版本号会一直停留在首次安装版本（如 0.0.3），
    导致 Windows 设置→应用里显示的版本与实际运行版本不一致。仅打包版且有权限时写入，异常静默忽略。
    """
    if sys.platform != "win32" or not bool(getattr(sys, "frozen", False)):
        return False
    try:
        import winreg
    except Exception:
        return False
    cur_version = get_current_version()
    changed = False
    base_path = r"Software\Microsoft\Windows\CurrentVersion\Uninstall"
    for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            with winreg.OpenKey(root, base_path, 0, winreg.KEY_READ) as base:
                subkeys = []
                idx = 0
                while True:
                    try:
                        subkeys.append(winreg.EnumKey(base, idx))
                        idx += 1
                    except OSError:
                        break
        except OSError:
            continue
        for sub in subkeys:
            sub_path = base_path + "\\" + sub
            try:
                with winreg.OpenKey(root, sub_path, 0, winreg.KEY_READ) as k:
                    name, _ = winreg.QueryValueEx(k, "DisplayName")
                    unins = ""
                    try:
                        unins, _ = winreg.QueryValueEx(k, "UninstallString")
                    except OSError:
                        pass
                    try:
                        cur_ver, _ = winreg.QueryValueEx(k, "DisplayVersion")
                    except OSError:
                        cur_ver = None
                if "quickfinger" not in str(name).lower() and "quickfinger" not in str(unins).lower():
                    continue
                if cur_ver == cur_version:
                    continue
                with winreg.OpenKey(root, sub_path, 0, winreg.KEY_SET_VALUE) as kw:
                    winreg.SetValueEx(kw, "DisplayVersion", 0, winreg.REG_SZ, cur_version)
                changed = True
            except OSError:
                continue
    return changed


def cleanup_stale_update_files(update_dir: str, backup_dir: str | None = None,
                               update_min_age_s: float = 3600.0,
                               backup_min_age_s: float = 600.0,
                               now: float | None = None) -> dict:
    """清理更新临时目录残留（旧版本下载子目录、历史 backup 大 exe、残留 .part 文件）。

    安全边界：
      - 只清理 update_dir 下的版本子目录（目录内最新文件超过 update_min_age_s 才删），
        不碰 update_dir 顶层文件（如 install_result.json、正在执行的安装脚本）；
      - backup_dir 下的 QuickFinger-v*.exe 超过 backup_min_age_s 才删（默认 10 分钟）；
      - 全程吞掉 OSError（占用/权限失败静默跳过，下次启动再清）。
    """
    now = float(now) if now is not None else time.time()
    freed = 0
    removed_dirs = 0
    removed_files = 0

    def _dir_size_and_mtime(path: str) -> tuple[int, float]:
        total, latest = 0, 0.0
        try:
            latest = max(latest, os.path.getmtime(path))
        except OSError:
            pass
        for r, _ds, fs in os.walk(path):
            for fn in fs:
                fp = os.path.join(r, fn)
                try:
                    st = os.stat(fp)
                    total += int(st.st_size)
                    if st.st_mtime > latest:
                        latest = st.st_mtime
                except OSError:
                    continue
        return total, latest

    try:
        if update_dir and os.path.isdir(update_dir):
            for name in os.listdir(update_dir):
                full = os.path.join(update_dir, name)
                if not os.path.isdir(full):
                    continue
                size_b, mtime = _dir_size_and_mtime(full)
                if now - mtime < float(update_min_age_s):
                    continue
                try:
                    shutil.rmtree(full, ignore_errors=True)
                    if not os.path.exists(full):
                        removed_dirs += 1
                        freed += size_b
                except OSError:
                    pass
    except OSError:
        pass

    try:
        if backup_dir and os.path.isdir(backup_dir):
            for name in os.listdir(backup_dir):
                if not (name.startswith("QuickFinger-v") and name.lower().endswith(".exe")):
                    continue
                full = os.path.join(backup_dir, name)
                if not os.path.isfile(full):
                    continue
                try:
                    st = os.stat(full)
                    if now - st.st_mtime < float(backup_min_age_s):
                        continue
                    size_b = int(st.st_size)
                    os.remove(full)
                    removed_files += 1
                    freed += size_b
                except OSError:
                    continue
    except OSError:
        pass

    return {"removed_dirs": removed_dirs, "removed_files": removed_files, "freed_bytes": freed}


class UpdateManager:
    """检查/下载/安装更新的状态机；所有对外状态均通过 snapshot() 读取。"""

    def __init__(self, api_url: str | None = None, timeout: float = CHECK_TIMEOUT,
                 current_version: str | None = None, frozen: bool | None = None,
                 temp_dir: str | None = None, opener=None, open_url=None,
                 target_exe: str | None = None, target_pid: int | None = None,
                 restart_args=None, source: str | None = None):
        self.api_url = api_url or os.environ.get(UPDATE_API_ENV)
        self.source = normalize_update_source(source)
        self.timeout = float(timeout)
        self._current_version = (clean_version(current_version)
                                 if current_version else get_current_version())
        self._frozen = bool(getattr(sys, "frozen", False)) if frozen is None else bool(frozen)
        self._can_self_update = bool(self._frozen and os.name == "nt")
        self._temp_base = temp_dir or os.path.join(tempfile.gettempdir(), "QuickFinger", "update")
        self._opener = opener
        self._open_url = open_url
        self._target_exe = target_exe or sys.executable
        self._target_pid = int(target_pid if target_pid is not None else os.getpid())
        self._restart_args = list(sys.argv[1:]) if restart_args is None else list(restart_args)
        self._install_result_path = os.path.join(self._temp_base, "install_result.json")
        self._lock = threading.Lock()
        self._release: ReleaseInfo | None = None
        self._retry_download = False
        self._retry_install = False
        self._open_page_on_error = False
        self._restart_requested = False
        self._cancel_event = threading.Event()
        self._active_resp = None
        self._failed_download_urls: list[str] = []
        self._state = {
            "enabled": True,
            "state": "idle",
            "current_version": self._current_version,
            "latest_version": None,
            "tag": None,
            "release_name": None,
            "notes": "",
            "published_at": None,
            "html_url": GITHUB_RELEASES_URL,
            "asset_name": None,
            "asset_url": None,
            "asset_size": 0,
            "asset_digest": None,
            "progress": 0.0,
            "progress_pct": 0,
            "downloaded": 0,
            "asset_path": None,
            "can_self_update": self._can_self_update,
            "message": f"当前版本 {display_version(self._current_version)}",
            "error": None,
            "primary_label": "检查更新",
            "primary_action": "check",
            "menu_label": "检查更新",
            "busy": False,
        }
        with self._lock:
            self._refresh_labels_locked()
        self._consume_install_result()
        try:
            threading.Thread(target=self._cleanup_temp_files, name="QuickFingerTempClean",
                             daemon=True).start()
        except Exception:
            pass

    def _cleanup_temp_files(self):
        try:
            backup_dir = os.path.join(os.path.dirname(os.path.normpath(self._temp_base)), "backup")
            cleanup_stale_update_files(self._temp_base, backup_dir)
        except Exception:
            pass

    # ---- 上次安装结果回读（重启后告知用户失败/回滚原因，而不是静默当无事发生） ----
    def _consume_install_result(self):
        if not self._can_self_update:
            return
        path = self._install_result_path
        if not os.path.isfile(path):
            return
        try:
            with open(path, "r", encoding="utf-8-sig") as f:
                obj = json.load(f)
            if not isinstance(obj, dict):
                return
            t_path = os.path.normcase(os.path.abspath(str(obj.get("target") or "")))
            m_path = os.path.normcase(os.path.abspath(self._target_exe))
            if not obj.get("target") or t_path != m_path:
                return
            os.remove(path)
            if obj.get("ok") is True:
                return
            stage = str(obj.get("stage") or "")
            if stage == "rolled_back":
                msg = "上次更新后新版本未能正常启动，已自动恢复原版本，请打开发布页手动安装"
                short_err = "上次更新新版本启动失败，已恢复原版本"
            elif stage == "start_failed":
                msg = "上次更新后无法启动新版本，已恢复原版本，请打开发布页手动安装"
                short_err = "上次更新无法启动新版本，已恢复原版本"
            elif stage in ("replace_failed", "stage_failed"):
                msg = "上次更新替换文件失败，原版本未受影响，请打开发布页手动安装"
                short_err = "上次更新替换文件失败，原版本未受影响"
            else:
                msg = "上次自动更新未正常完成，如当前版本异常请打开发布页手动安装"
                short_err = "上次自动更新未正常完成"
            with self._lock:
                self._open_page_on_error = True
                self._retry_install = False
                self._retry_download = False
                self._state.update({
                    "state": "error", "message": msg, "error": short_err,
                    "progress": 0.0, "progress_pct": 0,
                })
                self._refresh_labels_locked()
        except Exception:
            try:
                if os.path.isfile(path):
                    os.remove(path)
            except OSError:
                pass

    # ---- 状态访问 ----
    @property
    def current_version(self) -> str:
        return self._current_version

    @property
    def can_self_update(self) -> bool:
        return self._can_self_update

    def set_source(self, source):
        """切换更新源（auto / gitcode / github），下次检查生效；环境变量仍可强制覆盖。"""
        self.source = normalize_update_source(source)

    def effective_source(self) -> str:
        """实际生效的更新源：环境变量 QUICKFINGER_UPDATE_SOURCE 优先于设置项。"""
        return normalize_update_source(os.environ.get(UPDATE_SOURCE_ENV) or self.source)

    def snapshot(self) -> dict:
        with self._lock:
            return dict(self._state)

    def _refresh_labels_locked(self):
        s = self._state
        st = s.get("state", "idle")
        ver = display_version(s.get("latest_version") or s.get("current_version") or "")
        pct = int(s.get("progress_pct", 0) or 0)
        if st == "checking":
            primary_label, menu_label, action, busy = "正在检查…", "正在检查更新…", "check", True
        elif st == "downloading":
            primary_label = "取消下载"
            menu_label = f"正在下载 {pct}%（点击取消）"
            action, busy = "cancel_download", True
        elif st == "installing":
            primary_label, menu_label, action, busy = "正在安装…", f"正在安装更新 {ver}…", "install", True
        elif st == "available":
            has_asset = bool(s.get("asset_url"))
            if has_asset:
                primary_label, menu_label, action = "下载更新", f"发现新版本 {ver} · 下载并安装", "download"
            else:
                primary_label, menu_label, action = "打开发布页", f"发现新版本 {ver} · 打开发布页", "open_page"
            busy = False
        elif st == "ready":
            if s.get("can_self_update"):
                primary_label, menu_label, action = "安装并重启", f"安装并重启 {ver}", "install"
            else:
                primary_label, menu_label, action = "打开下载目录", f"更新包 {ver} 已下载 · 打开目录", "open_folder"
            busy = False
        elif st == "up_to_date":
            primary_label, menu_label, action, busy = "检查更新", f"已是最新版本 {ver}", "check", False
        elif st == "error" and self._retry_install:
            primary_label, menu_label, action, busy = "重试安装", "重试安装更新", "install", False
        elif st == "error" and self._retry_download:
            primary_label, menu_label, action, busy = "重试下载", "重试下载更新", "download", False
        elif st == "error" and self._open_page_on_error:
            primary_label, menu_label, action, busy = "打开发布页", "更新未完成 · 打开发布页", "open_page", False
        elif st == "error":
            primary_label, menu_label, action, busy = "检查更新", "检查更新", "check", False
        else:
            primary_label, menu_label, action, busy = "检查更新", "检查更新", "check", False
        s["primary_label"] = primary_label
        s["primary_action"] = action
        s["menu_label"] = menu_label
        s["busy"] = busy

    def _update_state(self, **fields) -> dict:
        with self._lock:
            self._state.update(fields)
            self._refresh_labels_locked()
            return dict(self._state)

    # ---- 检查更新 ----
    def _begin_check(self) -> bool:
        with self._lock:
            if self._state.get("state") in ("checking", "downloading", "installing"):
                return False
            self._release = None
            self._retry_download = False
            self._retry_install = False
            self._open_page_on_error = False
            self._failed_download_urls = []
            self._state.update({
                "state": "checking",
                "latest_version": None,
                "tag": None,
                "release_name": None,
                "notes": "",
                "published_at": None,
                "html_url": GITHUB_RELEASES_URL,
                "asset_name": None,
                "asset_url": None,
                "asset_size": 0,
                "asset_digest": None,
                "progress": 0.0,
                "progress_pct": 0,
                "downloaded": 0,
                "asset_path": None,
                "message": "正在检查更新…",
                "error": None,
            })
            self._refresh_labels_locked()
            return True

    def check(self) -> dict:
        """同步检查更新（供测试或脚本直接调用）。"""
        if not self._begin_check():
            return self.snapshot()
        return self._run_check_flow()

    def start_check(self) -> bool:
        if not self._begin_check():
            return False
        threading.Thread(target=self._run_check_flow, daemon=True,
                         name="QuickFingerUpdateCheck").start()
        return True

    def _run_check_flow(self) -> dict:
        try:
            release = fetch_latest_release(self.api_url, timeout=self.timeout,
                                           opener=self._opener, source=self.effective_source(),
                                           current_version=self._current_version)
        except UpdateError as exc:
            with self._lock:
                self._release = None
                self._retry_download = False
                self._retry_install = False
                self._open_page_on_error = False
                self._state.update({
                    "state": "error",
                    "message": f"检查更新失败：{exc}",
                    "error": str(exc),
                })
                self._refresh_labels_locked()
                return dict(self._state)
        except Exception as exc:
            with self._lock:
                self._release = None
                self._retry_download = False
                self._retry_install = False
                self._open_page_on_error = False
                self._state.update({
                    "state": "error",
                    "message": f"检查更新失败：{exc}",
                    "error": str(exc),
                })
                self._refresh_labels_locked()
                return dict(self._state)

        with self._lock:
            self._release = release
            self._retry_download = False
            self._retry_install = False
            self._open_page_on_error = False
            newer = is_newer_version(release.version, self._current_version)
            self._state.update({
                "latest_version": release.version,
                "tag": release.tag,
                "release_name": release.name,
                "notes": release.notes,
                "published_at": release.published_at,
                "html_url": release.html_url or GITHUB_RELEASES_URL,
                "asset_name": release.asset_name,
                "asset_url": release.asset_url,
                "asset_size": int(release.asset_size or 0),
                "asset_digest": release.asset_digest,
                "progress": 0.0,
                "progress_pct": 0,
                "downloaded": 0,
                "asset_path": None,
                "error": None,
            })
            if newer:
                cached = self._find_cached_asset(release) if release.asset_url else None
                if cached is not None:
                    # 之前已下载并校验通过的新版安装包直接复用，不重复下载 180MB
                    if self._can_self_update:
                        message = f"更新包 {display_version(release.version)} 已下载，可安装并重启"
                    else:
                        message = f"更新包 {display_version(release.version)} 已下载（源码模式请使用发布版手动替换）"
                    self._state.update({
                        "state": "ready",
                        "progress": 1.0,
                        "progress_pct": 100,
                        "downloaded": os.path.getsize(cached),
                        "asset_path": cached,
                        "message": message,
                    })
                    self._refresh_labels_locked()
                    return dict(self._state)
                if release.asset_url:
                    message = f"发现新版本 {display_version(release.version)}"
                else:
                    message = f"发现新版本 {display_version(release.version)}（该版本暂无 Windows 发布包）"
                self._state.update({"state": "available", "message": message})
            else:
                self._state.update({
                    "state": "up_to_date",
                    "message": f"已是最新版本 {display_version(self._current_version)}",
                })
            self._refresh_labels_locked()
            return dict(self._state)

    # ---- 下载更新 ----
    def _asset_path(self, release: ReleaseInfo) -> str:
        safe_name = re.sub(r"[^A-Za-z0-9._-]+",
                           "_", os.path.basename(release.asset_name or WINDOWS_ASSET_NAME))
        if not safe_name:
            safe_name = WINDOWS_ASSET_NAME
        safe_ver = re.sub(r"[^A-Za-z0-9._-]+", "_", release.version or "latest")
        return os.path.join(self._temp_base, safe_ver, safe_name)

    def _find_cached_asset(self, release: ReleaseInfo) -> str | None:
        """仅复用带 SHA-256 可完整核验、大小一致且为 MZ 可执行文件的缓存安装包。"""
        if not release.asset_digest:
            return None
        path = self._asset_path(release)
        try:
            if not os.path.isfile(path):
                return None
            size = os.path.getsize(path)
            if int(release.asset_size or 0) > 0 and size != int(release.asset_size):
                return None
            with open(path, "rb") as f:
                if f.read(2) != b"MZ":
                    return None
                sha = hashlib.sha256()
                sha.update(b"MZ")
                while True:
                    chunk = f.read(DOWNLOAD_CHUNK)
                    if not chunk:
                        break
                    sha.update(chunk)
            if not self._digest_matches(release.asset_digest, sha.hexdigest()):
                return None
            return path
        except Exception:
            return None

    def _begin_download(self) -> bool:
        with self._lock:
            if self._state.get("state") in ("checking", "downloading", "installing"):
                return False
            release = self._release
            if release is None or not release.asset_url or not release.asset_name:
                return False
            if release.asset_name.lower() != WINDOWS_ASSET_NAME.lower():
                return False
            if not _is_allowed_download_url(release.asset_url):
                return False
            if not is_newer_version(release.version, self._current_version):
                return False
            self._retry_download = False
            self._retry_install = False
            self._open_page_on_error = False
            self._cancel_event.clear()
            self._state.update({
                "state": "downloading",
                "progress": 0.0,
                "progress_pct": 0,
                "downloaded": 0,
                "asset_path": None,
                "message": f"正在下载更新 {display_version(release.version)}…",
                "error": None,
            })
            self._refresh_labels_locked()
            return True

    def start_download(self) -> bool:
        if not self._begin_download():
            return False
        with self._lock:
            release = self._release
        threading.Thread(target=self._run_download_flow, args=(release,), daemon=True,
                         name="QuickFingerUpdateDownload").start()
        return True

    def cancel_download(self) -> bool:
        """取消正在进行的下载（关闭当前连接立即中断读阻塞，清理由下载线程负责）。"""
        with self._lock:
            if self._state.get("state") != "downloading":
                return False
            self._cancel_event.set()
            resp = self._active_resp
        if resp is not None:
            try:
                resp.close()
            except Exception:
                pass
        return True

    def _publish_progress(self, release: ReleaseInfo, downloaded: int, total: int):
        with self._lock:
            self._state["downloaded"] = int(downloaded)
            if total > 0:
                frac = max(0.0, min(downloaded / float(total), 1.0))
                pct = 100 if downloaded >= total else min(99, int(frac * 100))
                self._state["progress"] = round(frac, 4)
                self._state["progress_pct"] = pct
            else:
                self._state["progress_pct"] = 0
            self._state["message"] = f"正在下载更新 {display_version(release.version)}…"
            self._refresh_labels_locked()

    def _download_failed(self, message: str, part_path: str | None = None,
                         retry: bool = True):
        if part_path:
            try:
                os.remove(part_path)
            except OSError:
                pass
        with self._lock:
            self._retry_download = bool(retry)
            self._retry_install = False
            self._open_page_on_error = False
            self._state.update({
                "state": "error",
                "message": f"下载更新失败：{message}",
                "error": message,
                "progress": 0.0,
                "progress_pct": 0,
                "downloaded": 0,
                "asset_path": None,
            })
            self._refresh_labels_locked()

    @staticmethod
    def _norm_digest(digest: str | None) -> str:
        d = str(digest or "").strip().lower()
        if d.startswith("sha256:"):
            d = d[len("sha256:"):]
        return d

    @classmethod
    def _digest_matches(cls, digest: str | None, sha_hex: str) -> bool:
        if digest is None or str(digest).strip() == "":
            return True   # 未提供摘要（如 Atom 兜底）时只靠 size + MZ 头
        d = cls._norm_digest(digest)
        if len(d) != 64 or any(c not in "0123456789abcdef" for c in d):
            return False  # 声明了非 SHA-256 的非法摘要：拒绝静默放行
        return d == str(sha_hex).lower()

    def _can_fallback_sources(self) -> bool:
        """仅在内置 GitHub/GitCode 源模式下跨镜像回落；自定义 api_url（测试/镜像）不擅自外连。"""
        return not self.api_url and not os.environ.get(UPDATE_API_ENV)

    def _lookup_alt_asset(self, release: ReleaseInfo, exclude_urls: set) -> dict | None:
        """从另一镜像源查询同版本的便携包地址（用于主源下载失败后的自动切换）。"""
        try:
            html = (release.html_url or "") + " " + (release.asset_url or "")
            if "gitcode" in html.lower():
                other_src = "github"
            else:
                other_src = "gitcode"
            alt_rel = _fetch_from_source(other_src, min(self.timeout, CHECK_TIMEOUT), self._opener)
            if not alt_rel or not alt_rel.asset_url or alt_rel.version != release.version:
                return None
            if alt_rel.asset_url in exclude_urls or not _is_allowed_download_url(alt_rel.asset_url):
                return None
            if not alt_rel.asset_name or alt_rel.asset_name.lower() != WINDOWS_ASSET_NAME.lower():
                return None
            # 若两边都有官方 SHA-256，按归一化十六进制比较必须一致才可信（同一构建产物）
            if (release.asset_digest and alt_rel.asset_digest
                    and self._norm_digest(release.asset_digest) != self._norm_digest(alt_rel.asset_digest)):
                return None
            return {
                "url": alt_rel.asset_url,
                "size": int(alt_rel.asset_size or 0) or int(release.asset_size or 0),
                "digest": release.asset_digest or alt_rel.asset_digest,
                "source": other_src,
            }
        except Exception:
            return None

    def _run_download_flow(self, release: ReleaseInfo):
        asset_path = self._asset_path(release)
        try:
            os.makedirs(os.path.dirname(asset_path), exist_ok=True)
        except OSError as exc:
            self._download_failed(f"无法创建临时目录：{exc}")
            return

        # 构造候选列表：首选 URL + 检查时已知的同版本备用镜像；失败 URL 排到后面
        raw_cands = [(release.asset_url, release.asset_size, release.asset_digest, "primary")]
        for item in (release.alt_assets or []):
            if isinstance(item, dict):
                raw_cands.append((item.get("url"), item.get("size") or release.asset_size,
                                  item.get("digest") or release.asset_digest,
                                  item.get("source") or "alt"))
        candidates = []
        seen_urls = set()
        for url, size, digest, src_name in raw_cands:
            if not url or url in seen_urls or not _is_allowed_download_url(url):
                continue
            seen_urls.add(url)
            candidates.append({"url": url, "size": int(size or 0), "digest": digest, "source": src_name})
        # 上次失败过的 URL 排到最后，重试时优先尝试别的镜像
        failed_prev = set(self._failed_download_urls)
        candidates.sort(key=lambda c: 1 if c["url"] in failed_prev else 0)

        idx = 0
        looked_alt = False
        last_msg = "无法连接下载服务器，请检查网络或代理"
        last_kind = "network"
        while idx < len(candidates):
            if self._cancel_event.is_set():
                self._finish_download_canceled()
                return
            cand = candidates[idx]
            idx += 1
            url = cand["url"]
            part_path = asset_path + ".part"
            try:
                os.remove(part_path)
            except OSError:
                pass
            ok, err_msg, kind = self._download_one_candidate(
                release, cand, asset_path, part_path)
            if ok:
                with self._lock:
                    self._failed_download_urls = []
                    self._retry_download = False
                    self._retry_install = False
                    self._open_page_on_error = False
                    if self._can_self_update:
                        message = f"更新包 {display_version(release.version)} 已下载，可安装并重启"
                    else:
                        message = f"更新包 {display_version(release.version)} 已下载（源码模式请使用发布版手动替换）"
                    self._state.update({
                        "state": "ready",
                        "progress": 1.0,
                        "progress_pct": 100,
                        "downloaded": os.path.getsize(asset_path),
                        "asset_path": asset_path,
                        "message": message,
                        "error": None,
                    })
                    self._refresh_labels_locked()
                return
            if kind == "cancel":
                self._finish_download_canceled(part_path)
                return
            if url not in self._failed_download_urls:
                self._failed_download_urls.append(url)
            last_msg, last_kind = (err_msg or "下载失败"), (kind or "error")

            # 默认源模式下，下载失败自动补充另一镜像源的同版本包继续尝试
            if (not looked_alt and self._can_fallback_sources()
                    and idx >= len(candidates)):
                looked_alt = True
                alt = self._lookup_alt_asset(release, {c["url"] for c in candidates})
                if alt is not None and alt["url"] not in seen_urls:
                    seen_urls.add(alt["url"])
                    candidates.append(alt)

        self._download_failed(last_msg, None, retry=(last_kind != "verify"))

    def _finish_download_canceled(self, part_path: str | None = None):
        for p in ([part_path] if part_path else []) + [self._state.get("asset_path") + ".part"
                                                      if self._state.get("asset_path") else None]:
            if p:
                try:
                    os.remove(p)
                except OSError:
                    pass
        with self._lock:
            self._cancel_event.clear()
            self._active_resp = None
            self._retry_download = False
            self._retry_install = False
            ver = self._state.get("latest_version") or self._current_version
            msg = f"已取消下载 {display_version(ver)}"
            self._state.update({
                "state": "available",
                "message": msg,
                "error": None,
                "progress": 0.0,
                "progress_pct": 0,
                "downloaded": 0,
                "asset_path": None,
            })
            self._refresh_labels_locked()

    def _download_one_candidate(self, release: ReleaseInfo, cand: dict,
                                asset_path: str, part_path: str) -> tuple[bool, str | None, str]:
        url = cand["url"]
        req = urllib.request.Request(url, headers={
            "User-Agent": f"QuickFinger/{self._current_version}",
            "Accept": "application/octet-stream",
        })
        resp = None
        moved_ok = False
        try:
            resp = _open_request(req, self._opener, DOWNLOAD_TIMEOUT)
            with self._lock:
                self._active_resp = resp
            content_length = None
            try:
                content_length = resp.headers.get("Content-Length")
            except Exception:
                content_length = None
            total = 0
            if content_length is not None:
                try:
                    total = int(content_length)
                except (TypeError, ValueError):
                    total = 0
            expected = int(release.asset_size or 0) or int(cand.get("size") or 0)
            if total <= 0:
                total = expected
            sha = hashlib.sha256()
            downloaded = 0
            head = b""
            last_publish = 0.0
            t0 = time.monotonic()
            with open(part_path, "wb") as f:
                while True:
                    if self._cancel_event.is_set():
                        return False, "已取消下载", "cancel"
                    if time.monotonic() - t0 > DOWNLOAD_TOTAL_TIMEOUT:
                        return False, "下载超时，请检查网络后重试", "timeout"
                    try:
                        chunk = resp.read(DOWNLOAD_CHUNK)
                    except Exception:
                        if self._cancel_event.is_set():
                            return False, "已取消下载", "cancel"
                        raise
                    if not chunk:
                        break
                    if not head:
                        head = chunk[:2]
                    f.write(chunk)
                    sha.update(chunk)
                    downloaded += len(chunk)
                    now = time.monotonic()
                    if now - last_publish >= 0.08:
                        self._publish_progress(release, downloaded, total)
                        last_publish = now
            if self._cancel_event.is_set():
                return False, "已取消下载", "cancel"
            if head != b"MZ":
                return False, "下载内容不是有效的 Windows 程序（可能下载到了错误页面）", "verify"
            if expected > 0 and downloaded != expected:
                return False, f"更新包大小不一致（{downloaded}/{expected} 字节）", "verify"
            if total > 0 and downloaded != total:
                return False, f"更新包大小不一致（{downloaded}/{total} 字节）", "verify"
            if downloaded <= 0:
                return False, "下载到的更新包为空", "verify"
            digest = release.asset_digest or cand.get("digest")
            if digest and not self._digest_matches(digest, sha.hexdigest()):
                return False, "更新包 SHA-256 校验失败", "verify"
            os.replace(part_path, asset_path)
            moved_ok = True
            return True, None, "ok"
        except urllib.error.HTTPError as exc:
            return False, f"HTTP {int(getattr(exc, 'code', 0) or 0)}", "http"
        except urllib.error.URLError as exc:
            reason = getattr(exc, "reason", None)
            if isinstance(reason, (TimeoutError,)) or isinstance(exc, TimeoutError):
                return False, "下载超时，请检查网络后重试", "timeout"
            return False, "无法连接下载服务器，请检查网络或代理", "network"
        except TimeoutError:
            return False, "下载超时，请检查网络后重试", "timeout"
        except OSError as exc:
            if self._cancel_event.is_set():
                return False, "已取消下载", "cancel"
            return False, f"网络或写入错误：{exc}", "io"
        except Exception as exc:
            if self._cancel_event.is_set():
                return False, "已取消下载", "cancel"
            return False, str(exc), "error"
        finally:
            with self._lock:
                if self._active_resp is resp:
                    self._active_resp = None
            if resp is not None:
                try:
                    resp.close()
                except Exception:
                    pass
            if not moved_ok:
                # 任何失败/超时/取消路径都不残留 .part 半成品（避免大文件占满临时盘）
                try:
                    if os.path.isfile(part_path):
                        os.remove(part_path)
                except OSError:
                    pass

    # ---- 安装/打开 ----
    def primary_action(self) -> bool:
        snap = self.snapshot()
        if snap.get("state") == "downloading":
            return self.cancel_download()
        if snap.get("busy"):
            return False
        action = snap.get("primary_action")
        if action == "download":
            return self.start_download()
        if action == "install":
            return self.install_and_restart()
        if action == "cancel_download":
            return self.cancel_download()
        if action == "open_folder":
            return self.open_download_folder()
        if action == "open_page":
            return self.open_release_page()
        return self.start_check()

    def open_release_page(self) -> bool:
        snap = self.snapshot()
        url = snap.get("html_url") or GITHUB_RELEASES_URL
        try:
            if self._open_url is not None:
                self._open_url(url)
            else:
                webbrowser.open(url)
            return True
        except Exception:
            return False

    def open_download_folder(self) -> bool:
        snap = self.snapshot()
        asset_path = snap.get("asset_path")
        folder = os.path.dirname(asset_path) if asset_path else self._temp_base
        try:
            os.makedirs(folder, exist_ok=True)
            if os.name == "nt":
                os.startfile(folder)   # type: ignore[attr-defined]
            else:
                webbrowser.open("file://" + folder)
            return True
        except Exception:
            return False

    def install_and_restart(self) -> bool:
        if not self._can_self_update:
            return False
        with self._lock:
            st = self._state.get("state")
            retry_ok = (st == "error" and self._retry_install)
            if st not in ("ready", "error"):
                return False
            if st == "error" and not retry_ok:
                return False
            if self._state.get("state") in ("checking", "downloading", "installing"):
                return False
            snap = dict(self._state)
        asset_path = snap.get("asset_path")
        latest = snap.get("latest_version") or ""
        if (not asset_path or not os.path.isfile(asset_path)
                or os.path.getsize(asset_path) <= 0):
            self._retry_install = False
            self._open_page_on_error = True
            self._update_state(state="error", message="更新包不存在，请重新下载",
                               error="更新包不存在")
            return False
        try:
            with open(asset_path, "rb") as f:
                is_mz = f.read(2) == b"MZ"
        except Exception:
            is_mz = False
        if not is_mz:
            self._retry_install = False
            self._retry_download = True if snap.get("latest_version") else False
            self._update_state(state="error", message="下载更新失败：更新包文件已损坏，请重新下载",
                               error="更新包文件已损坏")
            return False
        target = os.path.abspath(self._target_exe)
        target_dir = os.path.dirname(target)
        if not os.path.isdir(target_dir):
            self._retry_install = False
            self._open_page_on_error = True
            self._update_state(state="error", message="找不到当前程序所在目录",
                               error="找不到程序目录")
            return False
        # 检查目录是否可写（Program Files 等只读目录不自动更新，直接引导打开发布页手动安装）
        probe_path = None
        try:
            fd, probe_path = tempfile.mkstemp(prefix=".quickfinger_update_probe_",
                                              dir=target_dir)
            os.close(fd)
            os.remove(probe_path)
        except Exception:
            if probe_path:
                try:
                    os.remove(probe_path)
                except OSError:
                    pass
            self._retry_install = False
            self._open_page_on_error = True
            self._retry_download = False
            self._update_state(state="error",
                               message="程序目录不可写，无法自动更新，请打开发布页手动下载",
                               error="程序目录不可写")
            return False
        update_dir = os.path.dirname(asset_path) or self._temp_base
        script_path = os.path.join(update_dir, "install_update.ps1")
        log_path = os.path.join(update_dir, "install.log")
        try:
            os.makedirs(update_dir, exist_ok=True)
            with open(script_path, "w", encoding="ascii", newline="\r\n") as f:
                f.write(build_install_script())
            try:
                if os.path.isfile(self._install_result_path):
                    os.remove(self._install_result_path)
            except OSError:
                pass
            env = _clean_child_environment(os.environ)
            env.update({
                "QF_UPDATE_TARGET": target,
                "QF_UPDATE_SOURCE": os.path.abspath(asset_path),
                "QF_UPDATE_PID": str(self._target_pid),
                "QF_UPDATE_WORKDIR": target_dir,
                "QF_UPDATE_LOG": log_path,
                "QF_UPDATE_ARGS": subprocess.list2cmdline(self._restart_args),
                "QF_UPDATE_RESULT": self._install_result_path,
            })
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            subprocess.Popen(
                [
                    "powershell.exe", "-NoProfile", "-NonInteractive",
                    "-ExecutionPolicy", "Bypass", "-WindowStyle", "Hidden",
                    "-File", script_path,
                ],
                env=env,
                cwd=update_dir,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=flags,
                close_fds=True,
            )
        except Exception as exc:
            self._retry_install = bool(asset_path and os.path.isfile(asset_path))
            self._open_page_on_error = not self._retry_install
            self._update_state(state="error", message=f"启动更新程序失败：{exc}",
                               error=str(exc))
            return False
        with self._lock:
            self._restart_requested = True
            self._retry_install = False
            self._state.update({
                "state": "installing",
                "message": f"正在安装更新 {display_version(latest)}，程序即将重启…",
                "error": None,
            })
            self._refresh_labels_locked()
        return True

    def restart_requested(self) -> bool:
        with self._lock:
            return bool(self._restart_requested)

    def consume_restart_request(self) -> bool:
        with self._lock:
            flag = bool(self._restart_requested)
            self._restart_requested = False
            return flag

    def wait(self, timeout: float = 10.0) -> dict:
        """等待当前检查/下载线程结束（测试与脚本使用）。"""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            with self._lock:
                st = self._state.get("state")
                if st not in ("checking", "downloading"):
                    return dict(self._state)
            time.sleep(0.02)
        return self.snapshot()


def notify_update_boot_ok(env=None) -> bool:
    """自更新后新版本进入主循环时回写一次性启动确认令牌，供安装脚本确认“真启动”而非弹框挂起。

    令牌与文件路径通过环境变量 QF_UPDATE_BOOT_TOKEN / QF_UPDATE_BOOT_FILE 传入；
    调用后立即从环境移除，避免子进程继承后误写。任何异常静默忽略，绝不影响主程序启动。
    """
    e = os.environ if env is None else env
    path = (e.get("QF_UPDATE_BOOT_FILE") or "").strip()
    token = (e.get("QF_UPDATE_BOOT_TOKEN") or "").strip()
    e.pop("QF_UPDATE_BOOT_FILE", None)
    e.pop("QF_UPDATE_BOOT_TOKEN", None)
    if not path or not token:
        return False
    try:
        tmp_p = f"{path}.{os.getpid()}.tmp"
        with open(tmp_p, "w", encoding="utf-8") as f:
            json.dump({"token": token, "pid": os.getpid(), "version": APP_VERSION}, f)
        os.replace(tmp_p, path)
        return True
    except Exception:
        return False


def build_install_script() -> str:
    """生成等待当前进程退出后替换 exe、正向启动确认并支持异常回滚的 PowerShell 脚本（纯 ASCII）。"""
    return r"""$ErrorActionPreference = 'SilentlyContinue'
$target = $env:QF_UPDATE_TARGET
$source = $env:QF_UPDATE_SOURCE
$parentPid = [int]$env:QF_UPDATE_PID
$workDir = $env:QF_UPDATE_WORKDIR
$argLine = $env:QF_UPDATE_ARGS
$log = $env:QF_UPDATE_LOG
$resultPath = $env:QF_UPDATE_RESULT
$staged = $target + '.new'
$backup = $target + '.bak'
$bootToken = [guid]::NewGuid().ToString('N')
$bootFile = Join-Path ([IO.Path]::GetTempPath()) ('qf_boot_' + $bootToken + '.json')

try {
    Get-ChildItem -LiteralPath ([IO.Path]::GetTempPath()) -Filter 'qf_boot_*.json' -ErrorAction SilentlyContinue |
        Where-Object { $_.LastWriteTime -lt (Get-Date).AddHours(-1) } |
        ForEach-Object { Remove-Item -LiteralPath $_.FullName -Force -ErrorAction SilentlyContinue }
} catch {}

function Write-Log([string]$msg) {
    if ($log) {
        try {
            Add-Content -LiteralPath $log -Value ((Get-Date -Format 'yyyy-MM-dd HH:mm:ss') + ' ' + $msg) -Encoding UTF8
        } catch {}
    }
}

function Write-Result([bool]$ok, [string]$stage, [string]$msg) {
    if ($resultPath) {
        try {
            $dir = Split-Path -Parent $resultPath
            if ($dir -and -not (Test-Path -LiteralPath $dir)) {
                New-Item -ItemType Directory -Path $dir -Force -ErrorAction SilentlyContinue | Out-Null
            }
            $obj = [ordered]@{ ok = $ok; stage = $stage; message = $msg; target = $target; time = (Get-Date -Format 'o') }
            ($obj | ConvertTo-Json -Compress) | Set-Content -LiteralPath $resultPath -Encoding UTF8 -ErrorAction SilentlyContinue
        } catch {}
    }
}

function Clear-PyiEnv {
    # Clear inherited PyInstaller runtime variables so the new exe does not reuse an old deleted _MEI dir
    $pyiNames = @()
    foreach ($item in (Get-ChildItem Env:)) {
        $n = [string]$item.Name
        if ($n -like '_PYI_*' -or $n -eq '_MEIPASS' -or $n -eq '_MEIPASS2') { $pyiNames += $n }
    }
    foreach ($n in $pyiNames) {
        Remove-Item -LiteralPath ('Env:' + $n) -ErrorAction SilentlyContinue
    }
}

function Start-Target([int]$attempts = 3, [bool]$setBoot = $true) {
    for ($a = 1; $a -le $attempts; $a++) {
        Clear-PyiEnv
        if ($setBoot) {
            Remove-Item -LiteralPath $bootFile -Force -ErrorAction SilentlyContinue
            $env:QF_UPDATE_BOOT_TOKEN = $bootToken
            $env:QF_UPDATE_BOOT_FILE = $bootFile
        } else {
            Remove-Item -LiteralPath Env:QF_UPDATE_BOOT_TOKEN -Force -ErrorAction SilentlyContinue
            Remove-Item -LiteralPath Env:QF_UPDATE_BOOT_FILE -Force -ErrorAction SilentlyContinue
        }
        $psi = New-Object System.Diagnostics.ProcessStartInfo
        $psi.FileName = $target
        $psi.WorkingDirectory = $workDir
        $psi.UseShellExecute = $false
        if ($argLine) { $psi.Arguments = $argLine }
        try {
            $proc = [System.Diagnostics.Process]::Start($psi)
            if ($null -ne $proc) { return $proc }
        } catch {
            Write-Log ('start failed (attempt ' + $a + '): ' + $_.Exception.Message)
        }
        if ($a -lt $attempts) { Start-Sleep -Milliseconds 1000 }
    }
    return $null
}

function Restore-Backup {
    if (-not (Test-Path -LiteralPath $backup)) { return $false }
    try {
        $rst = $target + '.restore'
        Remove-Item -LiteralPath $rst -Force -ErrorAction SilentlyContinue
        [System.IO.File]::Copy($backup, $rst, $true)
        if ([System.IO.File]::Exists($target)) {
            [System.IO.File]::Replace($rst, $target, [NullString]::Value)
        } else {
            [System.IO.File]::Move($rst, $target)
        }
        Write-Log 'restore ok'
        return $true
    } catch {
        Write-Log ('restore failed: ' + $_.Exception.Message)
        return $false
    }
}

function Stop-RunningTargetInstances {
    try {
        $flt = "ExecutablePath='" + $target.Replace("'", "''") + "'"
        $left = @(Get-CimInstance Win32_Process -Filter $flt -ErrorAction SilentlyContinue)
        foreach ($lp in $left) { Stop-Process -Id $lp.ProcessId -Force -ErrorAction SilentlyContinue }
        if ($left.Count -gt 0) { Start-Sleep -Milliseconds 600 }
    } catch {}
}

if (-not $target -or -not $source) { exit 2 }
Write-Result $false 'running' 'install started'
if (-not (Test-Path -LiteralPath $source)) {
    Write-Log 'source missing'
    if (Test-Path -LiteralPath $target) { $null = Start-Target -attempts 3 -setBoot $false }
    Write-Result $false 'source_missing' 'source missing'
    exit 5
}
Write-Log ('wait parent pid=' + $parentPid)
$deadline = (Get-Date).AddSeconds(45)
while ((Get-Process -Id $parentPid -ErrorAction SilentlyContinue) -and ((Get-Date) -lt $deadline)) {
    Start-Sleep -Milliseconds 150
}
if (Get-Process -Id $parentPid -ErrorAction SilentlyContinue) {
    Write-Log 'parent still alive after 45s, force stopping'
    Stop-Process -Id $parentPid -Force -ErrorAction SilentlyContinue
    $killDeadline = (Get-Date).AddSeconds(10)
    while ((Get-Process -Id $parentPid -ErrorAction SilentlyContinue) -and ((Get-Date) -lt $killDeadline)) {
        Start-Sleep -Milliseconds 150
    }
}
if (Get-Process -Id $parentPid -ErrorAction SilentlyContinue) {
    Write-Log 'parent still alive, abort'
    Write-Result $false 'parent_alive' 'parent still alive'
    exit 3
}

# Also wait for outer PyInstaller bootloader process (same exe image) to finish closing handles and _MEI cleanup
$targetFilter = "ExecutablePath='" + $target.Replace("'", "''") + "'"
$exeDeadline = (Get-Date).AddSeconds(15)
while ((Get-Date) -lt $exeDeadline) {
    $sameExe = @(Get-CimInstance Win32_Process -Filter $targetFilter -ErrorAction SilentlyContinue)
    if ($sameExe.Count -eq 0) { break }
    Start-Sleep -Milliseconds 300
}
Start-Sleep -Milliseconds 200

Remove-Item -LiteralPath $staged -Force -ErrorAction SilentlyContinue
$stagedOk = $false
for ($i = 0; $i -lt 10; $i++) {
    try {
        [System.IO.File]::Copy($source, $staged, $true)
        $stagedOk = $true
        break
    } catch {
        Write-Log ('stage copy retry: ' + $_.Exception.Message)
        Start-Sleep -Milliseconds 300
    }
}
if (-not $stagedOk) {
    Write-Log 'stage copy failed'
    if (Test-Path -LiteralPath $target) { $null = Start-Target -attempts 3 -setBoot $false }
    Write-Result $false 'stage_failed' 'stage copy failed'
    exit 4
}
$hasBackup = $false
if ([System.IO.File]::Exists($target)) {
    try {
        [System.IO.File]::Copy($target, $backup, $true)
        $hasBackup = $true
    } catch {
        Write-Log ('backup failed: ' + $_.Exception.Message)
    }
}
# Fast metadata replace only (180MB copy is already done once outside the loop)
$replaced = $false
$lastErr = ''
for ($i = 0; $i -lt 120; $i++) {
    try {
        if ([System.IO.File]::Exists($target)) {
            # PowerShell turns $null into an empty string for File.Replace; pass [NullString]::Value instead
            [System.IO.File]::Replace($staged, $target, [NullString]::Value)
        } else {
            [System.IO.File]::Move($staged, $target)
        }
        $replaced = $true
        break
    } catch {
        $lastErr = $_.Exception.Message
        Start-Sleep -Milliseconds 250
    }
}
if (-not $replaced) {
    Write-Log ('replace failed: ' + $lastErr)
    Remove-Item -LiteralPath $staged -Force -ErrorAction SilentlyContinue
    if (Test-Path -LiteralPath $target) { $null = Start-Target -attempts 3 -setBoot $false }
    Write-Result $false 'replace_failed' $lastErr
    exit 4
}
Write-Log 'replace ok'
Remove-Item -LiteralPath $source -Force -ErrorAction SilentlyContinue
Start-Sleep -Milliseconds 300
$proc = Start-Target -attempts 3 -setBoot $true
if ($null -eq $proc) {
    Write-Log 'start failed after replace, rolling back'
    $okRestore = Restore-Backup
    Remove-Item -LiteralPath $bootFile -Force -ErrorAction SilentlyContinue
    if (Test-Path -LiteralPath $target) { $null = Start-Target -attempts 3 -setBoot $false }
    Remove-Item -LiteralPath $backup -Force -ErrorAction SilentlyContinue
    Remove-Item -LiteralPath $bootFile -Force -ErrorAction SilentlyContinue
    Write-Result $false 'start_failed' 'start failed after replace'
    exit 6
}

# Positive startup confirmation: non-zero exit fails fast; clean 0 exit accepted;
# a still-running process must write matching boot token within 25s, else it is hung (e.g. modal error dialog) and rolled back
$healthy = $true
$confirmed = $false
$cleanExit = $false
$bootDeadline = (Get-Date).AddSeconds(25)
while ((Get-Date) -lt $bootDeadline) {
    try {
        $proc.Refresh()
        if ($proc.HasExited) {
            if ($proc.ExitCode -eq 0) {
                Write-Log 'process exited cleanly (code=0)'
                $cleanExit = $true
            } else {
                $healthy = $false
                Write-Log ('new exe exited early with code=' + $proc.ExitCode)
            }
            break
        }
    } catch {
        $healthy = $false
        break
    }
    if (Test-Path -LiteralPath $bootFile) {
        try {
            $bj = Get-Content -LiteralPath $bootFile -Raw -ErrorAction SilentlyContinue | ConvertFrom-Json
            if ($null -ne $bj -and $bj.token -eq $bootToken) {
                $confirmed = $true
                Write-Log 'boot confirmed'
                break
            }
        } catch {}
    }
    Start-Sleep -Milliseconds 300
}
if ($healthy -and -not $confirmed -and -not $cleanExit) {
    $healthy = $false
    Write-Log 'new exe did not confirm startup within timeout (possible modal dialog hang), rolling back'
}
if (-not $healthy) {
    try {
        $proc.Refresh()
        if (-not $proc.HasExited) {
            & "$env:SystemRoot\System32\taskkill.exe" /PID ([int]$proc.Id) /T /F | Out-Null
            Start-Sleep -Milliseconds 500
        }
    } catch {}
    Stop-RunningTargetInstances
    Write-Log 'new exe failed health check, rolling back'
    $okRestore = Restore-Backup
    Remove-Item -LiteralPath $bootFile -Force -ErrorAction SilentlyContinue
    if (Test-Path -LiteralPath $target) { $null = Start-Target -attempts 3 -setBoot $false }
    Remove-Item -LiteralPath $backup -Force -ErrorAction SilentlyContinue
    Remove-Item -LiteralPath $bootFile -Force -ErrorAction SilentlyContinue
    if ($okRestore) {
        Write-Result $false 'rolled_back' 'new exe failed startup check; rolled back'
    } else {
        Write-Result $false 'rolled_back' 'new exe failed startup check; restore failed'
    }
    exit 7
}
Write-Log 'start ok'
Remove-Item -LiteralPath $bootFile -Force -ErrorAction SilentlyContinue
Remove-Item -LiteralPath $backup -Force -ErrorAction SilentlyContinue
Write-Result $true 'ok' 'ok'
exit 0
"""
