# -*- coding: utf-8 -*-
"""QuickFinger 更新模块：从 GitHub / GitCode Releases 检查最新版，下载 Windows 发布包并自更新。

设计要点：
  - 检查/下载都在后台线程执行，不阻塞手势主循环；
  - 打包版（PyInstaller onefile exe）下载完成后可一键替换当前 exe 并重启；
  - 源码运行时不替换源码，只下载更新包并提示手动使用发布版；
  - 更新源支持 auto / gitcode / github：auto 会并发实测 GitCode 与 GitHub 的 Releases 接口，
    优先向响应更快且可达的一方取更新（结果缓存 PROBE_CACHE_TTL 秒），首选源没有比当前更新的
    版本或请求失败时自动回落另一方并比较版本号取更高者；gitcode / github 则固定单源；
  - 可用环境变量 QUICKFINGER_UPDATE_SOURCE=auto|gitcode|github 覆盖（优先级高于设置项），
    QUICKFINGER_UPDATE_API_URL 仍可覆盖为任意 GitHub 风格 releases/latest 地址（测试/镜像）。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import webbrowser
import xml.etree.ElementTree as ET
from dataclasses import dataclass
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
DOWNLOAD_TIMEOUT = 60.0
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


def select_windows_asset(assets) -> dict | None:
    """从 GitHub Release assets 中选择 Windows exe（优先 quickefiger-windows.exe）。"""
    candidates = []
    if isinstance(assets, list):
        for item in assets:
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or "").strip()
            url = str(item.get("browser_download_url") or "").strip()
            if not name or not url:
                continue
            if name.lower().endswith(".exe"):
                candidates.append(item)
    if not candidates:
        return None
    for item in candidates:
        if str(item.get("name") or "").strip().lower() == WINDOWS_ASSET_NAME.lower():
            return item
    for item in candidates:
        name = str(item.get("name") or "").strip().lower()
        if "quickfinger" in name or "quickefiger" in name or "windows" in name:
            return item
    return candidates[0]


def _asset_fields(asset) -> tuple[str | None, str | None, int, str | None]:
    """从单个 asset 字典提取 (name, browser_download_url, size, digest)；缺失字段取空。"""
    if not isinstance(asset, dict):
        return None, None, 0, None
    asset_name = str(asset.get("name") or "").strip() or None
    asset_url = str(asset.get("browser_download_url") or "").strip() or None
    try:
        asset_size = int(asset.get("size") or 0)
    except (TypeError, ValueError):
        asset_size = 0
    digest = asset.get("digest")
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
    assets[{name, browser_download_url, type}]，但没有 html_url、published_at、size、digest，
    所以发布页地址按 releases/tag/<tag> 拼，时间取 created_at；预发布（prerelease 或
    release_status=="pre"）跳过，版本号按语义元组比较（不是按返回顺序）。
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
    """读取 Windows 系统代理与常见 http(s) 环境变量。

    注意：Python 3.13 的 urllib.request.getproxies() 只要环境里存在任意 *_proxy
    （例如其他软件注入的无关变量）就完全忽略 Windows 注册表代理；这里显式合并，
    避免用户已开系统代理时更新请求却直连超时。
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
    return proxies


_DEFAULT_OPENER = None


def _get_default_opener():
    global _DEFAULT_OPENER
    if _DEFAULT_OPENER is None:
        _DEFAULT_OPENER = urllib.request.build_opener(
            urllib.request.ProxyHandler(_default_proxies()))
    return _DEFAULT_OPENER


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
        try:
            exc.close()
        except Exception:
            pass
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
    if not entries:
        raise UpdateError("GitHub 上暂无已发布的版本", "no_release")
    entry = entries[0]
    title = (entry.findtext(f"{ns}title") or "").strip()
    updated = (entry.findtext(f"{ns}updated") or "").strip()
    link_el = entry.find(f"{ns}link")
    html_url = ""
    if link_el is not None:
        html_url = str(link_el.get("href") or "").strip()
    tag = title
    tag_seg = html_url.rstrip("/").split("/")[-1] if html_url else ""
    if parse_version(tag_seg) is not None:
        tag = tag_seg
    version = clean_version(tag)
    if not version:
        raise UpdateError(f"无法解析 Release 版本号：{tag or html_url}", "parse")
    if not html_url:
        html_url = f"{GITHUB_RELEASES_URL}/tag/{tag}"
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
        self._lock = threading.Lock()
        self._release: ReleaseInfo | None = None
        self._retry_download = False
        self._restart_requested = False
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
            primary_label = f"下载中 {pct}%"
            menu_label = f"正在下载更新 {pct}%"
            action, busy = "download", True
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
        elif st == "error" and self._retry_download:
            primary_label, menu_label, action, busy = "重试下载", "重试下载更新", "download", False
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

    def _begin_download(self) -> bool:
        with self._lock:
            if self._state.get("state") in ("checking", "downloading", "installing"):
                return False
            release = self._release
            if release is None or not release.asset_url:
                return False
            if not is_newer_version(release.version, self._current_version):
                return False
            self._retry_download = False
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
    def _digest_matches(digest: str | None, sha_hex: str) -> bool:
        if not digest:
            return True
        d = str(digest).strip().lower()
        if d.startswith("sha256:"):
            d = d[len("sha256:"):]
        if len(d) != 64:
            return True   # 未知算法/格式不阻断下载
        return d == sha_hex.lower()

    def _run_download_flow(self, release: ReleaseInfo):
        part_path = None
        try:
            asset_path = self._asset_path(release)
            os.makedirs(os.path.dirname(asset_path), exist_ok=True)
            part_path = asset_path + ".part"
            try:
                os.remove(part_path)
            except OSError:
                pass
            req = urllib.request.Request(release.asset_url, headers={
                "User-Agent": f"QuickFinger/{self._current_version}",
                "Accept": "application/octet-stream",
            })
            resp = _open_request(req, self._opener, DOWNLOAD_TIMEOUT)
            try:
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
                if total <= 0:
                    total = int(release.asset_size or 0)
                expected = int(release.asset_size or 0)
                sha = hashlib.sha256()
                downloaded = 0
                last_publish = 0.0
                with open(part_path, "wb") as f:
                    while True:
                        chunk = resp.read(DOWNLOAD_CHUNK)
                        if not chunk:
                            break
                        f.write(chunk)
                        sha.update(chunk)
                        downloaded += len(chunk)
                        now = time.monotonic()
                        if now - last_publish >= 0.08:
                            self._publish_progress(release, downloaded, total)
                            last_publish = now
            finally:
                try:
                    resp.close()
                except Exception:
                    pass
            if expected > 0 and downloaded != expected:
                raise UpdateError(f"更新包大小不一致（{downloaded}/{expected} 字节）", "verify")
            if total > 0 and downloaded != total:
                raise UpdateError(f"更新包大小不一致（{downloaded}/{total} 字节）", "verify")
            if downloaded <= 0:
                raise UpdateError("下载到的更新包为空", "verify")
            if not self._digest_matches(release.asset_digest, sha.hexdigest()):
                raise UpdateError("更新包 SHA-256 校验失败", "verify")
            os.replace(part_path, asset_path)
            part_path = None
        except urllib.error.HTTPError as exc:
            self._download_failed(f"HTTP {int(getattr(exc, 'code', 0) or 0)}", part_path)
            return
        except urllib.error.URLError:
            self._download_failed("无法连接下载服务器，请检查网络或代理", part_path)
            return
        except UpdateError as exc:
            self._download_failed(str(exc), part_path, retry=(exc.kind != "verify"))
            return
        except (TimeoutError, OSError) as exc:
            self._download_failed(f"网络或写入错误：{exc}", part_path)
            return
        except Exception as exc:
            self._download_failed(str(exc), part_path)
            return

        with self._lock:
            self._retry_download = False
            if self._can_self_update:
                message = f"更新包 {display_version(release.version)} 已下载，可安装并重启"
            else:
                message = f"更新包 {display_version(release.version)} 已下载（源码模式请使用发布版手动替换）"
            self._state.update({
                "state": "ready",
                "progress": 1.0,
                "progress_pct": 100,
                "downloaded": downloaded,
                "asset_path": asset_path,
                "message": message,
                "error": None,
            })
            self._refresh_labels_locked()

    # ---- 安装/打开 ----
    def primary_action(self) -> bool:
        snap = self.snapshot()
        if snap.get("busy"):
            return False
        action = snap.get("primary_action")
        if action == "download":
            return self.start_download()
        if action == "install":
            return self.install_and_restart()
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
            if self._state.get("state") in ("checking", "downloading", "installing"):
                return False
            snap = dict(self._state)
        if snap.get("state") != "ready":
            return False
        asset_path = snap.get("asset_path")
        latest = snap.get("latest_version") or ""
        if not asset_path or not os.path.isfile(asset_path):
            self._update_state(state="error", message="更新包不存在，请重新下载",
                               error="更新包不存在")
            return False
        target = os.path.abspath(self._target_exe)
        target_dir = os.path.dirname(target)
        if not os.path.isdir(target_dir):
            self._update_state(state="error", message="找不到当前程序所在目录",
                               error="target dir missing")
            return False
        # 检查目录是否可写（Program Files 等只读目录不自动更新，避免退出后覆盖失败）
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
            env = os.environ.copy()
            env.update({
                "QF_UPDATE_TARGET": target,
                "QF_UPDATE_SOURCE": os.path.abspath(asset_path),
                "QF_UPDATE_PID": str(self._target_pid),
                "QF_UPDATE_WORKDIR": target_dir,
                "QF_UPDATE_LOG": log_path,
                "QF_UPDATE_ARGS": subprocess.list2cmdline(self._restart_args),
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
            self._update_state(state="error", message=f"启动更新程序失败：{exc}",
                               error=str(exc))
            return False
        with self._lock:
            self._restart_requested = True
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


def build_install_script() -> str:
    """生成等待当前进程退出后替换 exe 并重启的 PowerShell 脚本（纯 ASCII）。"""
    return r"""$ErrorActionPreference = 'SilentlyContinue'
$target = $env:QF_UPDATE_TARGET
$source = $env:QF_UPDATE_SOURCE
$parentPid = [int]$env:QF_UPDATE_PID
$workDir = $env:QF_UPDATE_WORKDIR
$argLine = $env:QF_UPDATE_ARGS
$log = $env:QF_UPDATE_LOG

function Write-Log([string]$msg) {
    if ($log) {
        try {
            Add-Content -LiteralPath $log -Value ((Get-Date -Format 'yyyy-MM-dd HH:mm:ss') + ' ' + $msg) -Encoding UTF8
        } catch {}
    }
}

function Start-Target {
    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = $target
    $psi.WorkingDirectory = $workDir
    if ($argLine) { $psi.Arguments = $argLine }
    [System.Diagnostics.Process]::Start($psi) | Out-Null
}

if (-not $target -or -not $source) { exit 2 }
if (-not (Test-Path -LiteralPath $source)) {
    Write-Log 'source missing'
    if (Test-Path -LiteralPath $target) { Start-Target }
    exit 5
}
Write-Log ("wait parent pid=" + $parentPid)
$deadline = (Get-Date).AddSeconds(45)
while ((Get-Process -Id $parentPid -ErrorAction SilentlyContinue) -and ((Get-Date) -lt $deadline)) {
    Start-Sleep -Milliseconds 150
}
if (Get-Process -Id $parentPid -ErrorAction SilentlyContinue) {
    Write-Log 'parent still alive, abort'
    exit 3
}
$staged = $target + '.new'
$replaced = $false
$lastErr = ''
for ($i = 0; $i -lt 60; $i++) {
    try {
        [System.IO.File]::Copy($source, $staged, $true)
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
    if (Test-Path -LiteralPath $target) { Start-Target }
    exit 4
}
Write-Log 'replace ok'
Remove-Item -LiteralPath $source -Force -ErrorAction SilentlyContinue
Start-Target
exit 0
"""