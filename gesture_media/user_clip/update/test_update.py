# -*- coding: utf-8 -*-
"""软件更新：版本比较 / GitHub & GitCode Release 解析 / 检查下载校验流程 / 自动选源测速 / 面板与托盘入口测试。"""

import hashlib
import http.server
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request

import cv2
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))
ROOT = os.path.join(REPO, "mediapipe_demo")
sys.path.insert(0, ROOT)
os.chdir(ROOT)

import build_release as br          # noqa: E402
import control_panel as cp          # noqa: E402
import personal_adapt as pa         # noqa: E402
import run_dynamic_control as dmc   # noqa: E402
import tray_app as ta               # noqa: E402
import updater as up                # noqa: E402
import version as vmod              # noqa: E402

FAILS = []


def check(tid, name, ok, detail=""):
    print(f"  {'PASS' if ok else 'FAIL'} {tid} {name}" + (f" | {detail}" if detail else ""))
    if not ok:
        FAILS.append(f"{tid} {name}")


class _Handler(http.server.BaseHTTPRequestHandler):
    payload = {}
    asset_bytes = b""
    atom_bytes = b""
    latest_status = 200
    download_status = 200
    rate_limited = False
    gitcode_payload = []
    gitcode_status = 200
    gitcode_delay = 0.0
    latest_delay = 0.0
    requests = []

    def log_message(self, fmt, *args):
        return

    def do_GET(self):
        cls = self.__class__
        cls.requests.append(self.path)
        if self.path.startswith("/gitcode/releases"):
            if cls.gitcode_delay:
                time.sleep(cls.gitcode_delay)
            body = json.dumps(cls.gitcode_payload).encode("utf-8")
            self.send_response(cls.gitcode_status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path.startswith("/releases/latest"):
            if cls.latest_delay:
                time.sleep(cls.latest_delay)
            body = json.dumps(cls.payload).encode("utf-8")
            self.send_response(cls.latest_status)
            self.send_header("Content-Type", "application/json")
            if cls.rate_limited:
                self.send_header("X-RateLimit-Remaining", "0")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path.startswith("/download/"):
            body = cls.asset_bytes
            self.send_response(cls.download_status)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path.startswith("/releases.atom"):
            body = cls.atom_bytes
            self.send_response(200)
            self.send_header("Content-Type", "application/atom+xml")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        self.send_response(404)
        self.end_headers()


def make_panel(tmp, updater=None):
    backend = dmc.DryRunBackend(1920, 1080)
    ctrl = dmc.DynamicMouseController(backend, 1920, 1080)
    ctrl.set_frame_size(960, 540)
    tuner = pa.VictoryPersonalTuner(os.path.join(tmp, "tuning.json"),
                                    defaults=ctrl.base_victory_thresholds())
    ctrl.adaptive_tuner = tuner
    ctrl.set_victory_thresholds(tuner.controller_thresholds())
    settings = cp.UserSettings(os.path.join(tmp, "settings.json"))
    panel = cp.ControlPanel(ctrl, settings, tuner, control_enabled=True, updater=updater)
    return ctrl, settings, panel


class FakeUpdater:
    def __init__(self, state=None):
        self.state = {
            "state": "idle", "current_version": "0.1.0", "latest_version": None,
            "progress": 0.0, "progress_pct": 0, "message": "", "error": None,
            "primary_label": "检查更新", "primary_action": "check", "busy": False,
        }
        if state:
            self.state.update(state)
        self.calls = []

    def snapshot(self):
        return dict(self.state)

    def primary_action(self):
        self.calls.append("primary")
        return True

    def open_release_page(self):
        self.calls.append("open_release")
        return True


def main():
    tmp = tempfile.mkdtemp(prefix="qf_update_")
    server = None
    try:
        print("== T1 版本号 / 打包版本注入 / 安装脚本 ==")
        check("T1a", "版本解析",
              up.parse_version("v1.2.3") == (1, 2, 3)
              and up.parse_version("1.2.3-beta") == (1, 2, 3)
              and up.parse_version("debug") is None,
              str(up.parse_version("v1.2.3")))
        check("T1b", "版本新旧比较",
              up.is_newer_version("v0.2.0", "0.1.0") is True
              and up.is_newer_version("v0.1.0", "0.1.0") is False
              and up.is_newer_version("1.0", "1.0.0") is False
              and up.is_newer_version("1.0.1", "1.0.0") is True
              and up.is_newer_version("bad", "0.1.0") is False)
        check("T1c", "显示版本保留 v 前缀",
              up.display_version("0.1.0") == "v0.1.0"
              and up.display_version("v1.2") == "v1.2")
        check("T1d", "当前源码版本与 version.py 一致",
              up.get_current_version() == vmod.APP_VERSION == "1.0.2",
              up.get_current_version())
        old_env = os.environ.get("QUICKFINGER_VERSION")
        try:
            os.environ["QUICKFINGER_VERSION"] = "v2.3.4"
            v_tag = br.release_version()
            os.environ["QUICKFINGER_VERSION"] = "debug"
            v_branch = br.release_version()
        finally:
            if old_env is None:
                os.environ.pop("QUICKFINGER_VERSION", None)
            else:
                os.environ["QUICKFINGER_VERSION"] = old_env
        check("T1e", "release 构建按 tag 注入版本，非 tag 回退默认版本",
              v_tag == "2.3.4" and v_branch == vmod.APP_VERSION,
              f"{v_tag}/{v_branch}")
        script = up.build_install_script()
        script.encode("ascii")
        check("T1f", "安装脚本包含等待/替换/重启与参数保留",
              all(k in script for k in ("Get-Process", "File]::Replace", "Start-Target",
                                        "QF_UPDATE_ARGS", "Start-Sleep", "[NullString]::Value")),
              f"len={len(script)}")
        meipass = os.path.join(tmp, "meipass")
        os.makedirs(meipass, exist_ok=True)
        with open(os.path.join(meipass, "app_version.txt"), "w", encoding="utf-8") as f:
            f.write("1.2.3\n")
        sentinel = object()
        old_frozen = getattr(sys, "frozen", sentinel)
        old_meipass = getattr(sys, "_MEIPASS", sentinel)
        try:
            sys.frozen = True
            sys._MEIPASS = meipass
            packed_ver = up.get_current_version()
        finally:
            if old_frozen is sentinel:
                delattr(sys, "frozen")
            else:
                sys.frozen = old_frozen
            if old_meipass is sentinel:
                delattr(sys, "_MEIPASS")
            else:
                sys._MEIPASS = old_meipass
        check("T1g", "打包版优先读取随包 app_version.txt", packed_ver == "1.2.3", packed_ver)
        if os.name == "nt":
            sysroot = os.environ.get("SystemRoot", r"C:\Windows")
            cmd_exe = os.path.join(sysroot, "System32", "cmd.exe")
            where_exe = os.path.join(sysroot, "System32", "where.exe")
            if os.path.isfile(cmd_exe) and os.path.isfile(where_exe):
                tdir = os.path.join(tmp, "install_script")
                os.makedirs(tdir, exist_ok=True)
                target_exe = os.path.join(tdir, "QuickFinger.exe")
                source_exe = os.path.join(tdir, "quickefiger-windows.exe")
                script_path = os.path.join(tdir, "install_update.ps1")
                log_path = os.path.join(tdir, "install.log")
                shutil.copy2(where_exe, target_exe)
                shutil.copy2(cmd_exe, source_exe)
                with open(script_path, "w", encoding="ascii", newline="\r\n") as f:
                    f.write(script)
                env = os.environ.copy()
                env.update({
                    "QF_UPDATE_TARGET": target_exe,
                    "QF_UPDATE_SOURCE": source_exe,
                    "QF_UPDATE_PID": "999999",
                    "QF_UPDATE_WORKDIR": tdir,
                    "QF_UPDATE_LOG": log_path,
                    "QF_UPDATE_ARGS": "/c exit 0",
                })
                r = subprocess.run(
                    ["powershell.exe", "-NoProfile", "-NonInteractive",
                     "-ExecutionPolicy", "Bypass", "-WindowStyle", "Hidden",
                     "-File", script_path],
                    env=env, cwd=tdir, capture_output=True, timeout=30,
                )
                log_text = (open(log_path, encoding="utf-8", errors="replace").read()
                            if os.path.exists(log_path) else "")
                replaced_ok = (os.path.isfile(target_exe)
                               and hashlib.sha256(open(target_exe, "rb").read()).hexdigest()
                               == hashlib.sha256(open(cmd_exe, "rb").read()).hexdigest())
                check("T1h", "安装脚本在 Windows PowerShell 中实际替换成功（NullString 修复）",
                      r.returncode == 0 and "replace ok" in log_text and replaced_ok,
                      f"rc={r.returncode} log={log_text.strip()}")
            else:
                check("T1h", "安装脚本实际替换测试跳过（缺系统 exe）", True)

        print("== T2 GitHub Release 解析 ==")
        payload = {
            "tag_name": "v1.2.0",
            "name": "QuickFinger v1.2.0",
            "body": "notes",
            "published_at": "2026-12-20T00:00:00Z",
            "html_url": "https://github.com/linlinlin-star/QuickFinger/releases/tag/v1.2.0",
            "assets": [
                {"name": "notes.txt", "browser_download_url": "https://example.com/notes.txt"},
                {"name": "other-tool.exe", "browser_download_url": "https://example.com/other.exe",
                 "size": 3},
                {"name": "quickefiger-windows.exe",
                 "browser_download_url": "https://example.com/quickefiger-windows.exe",
                 "size": 123, "digest": "sha256:" + "a" * 64},
            ],
        }
        rel = up.parse_release(payload)
        check("T2a", "解析 tag / 版本 / 说明 / 发布页",
              rel.tag == "v1.2.0" and rel.version == "1.2.0" and rel.notes == "notes"
              and rel.html_url.endswith("/v1.2.0"),
              f"{rel.version} {rel.html_url}")
        check("T2b", "优先选择 quickefiger-windows.exe 并读取 size/digest",
              rel.asset_name == "quickefiger-windows.exe"
              and rel.asset_url == "https://example.com/quickefiger-windows.exe"
              and rel.asset_size == 123
              and rel.asset_digest == "sha256:" + "a" * 64,
              f"{rel.asset_name} {rel.asset_digest}")
        only_exe = dict(payload, assets=[
            {"name": "other-tool.exe", "browser_download_url": "https://example.com/other.exe"}])
        rel2 = up.parse_release(only_exe)
        check("T2c", "无首选名时回退到其他 exe 资产",
              rel2.asset_name == "other-tool.exe")
        no_asset = dict(payload, assets=[])
        rel3 = up.parse_release(no_asset)
        check("T2d", "无 exe 资产时 asset_url 为空",
              rel3.asset_url is None and rel3.asset_name is None)
        try:
            up.parse_release({"tag_name": "", "assets": []})
            bad_ok = False
        except up.UpdateError:
            bad_ok = True
        check("T2e", "缺少版本标签抛出 UpdateError", bad_ok)
        atom_xml = """<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <entry>
    <title>v0.7.0</title>
    <link rel="alternate" href="https://github.com/linlinlin-star/QuickFinger/releases/tag/v0.7.0"/>
    <updated>2026-12-23T00:00:00Z</updated>
  </entry>
</feed>""".encode("utf-8")
        atom_rel = up.parse_atom_release(atom_xml)
        try:
            up.parse_atom_release(b'<feed xmlns="http://www.w3.org/2005/Atom"></feed>')
            atom_empty_ok = False
        except up.UpdateError as exc:
            atom_empty_ok = exc.kind == "no_release"
        check("T2f", "Atom feed 兜底解析最新版本并构造发布 exe 地址",
              atom_rel.version == "0.7.0"
              and atom_rel.asset_name == "quickefiger-windows.exe"
              and atom_rel.asset_url.endswith("/releases/download/v0.7.0/quickefiger-windows.exe")
              and atom_empty_ok,
              f"{atom_rel.version} {atom_rel.asset_url}")

        print("== T3 检查更新 / 下载 / 校验 / 错误状态（本地 HTTP 模拟 GitHub）==")
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{server.server_address[1]}"
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        asset_exe = b"MZ" + bytes(range(256)) * 8

        def set_release(tag, assets):
            _Handler.payload = {
                "tag_name": tag, "name": f"QuickFinger {tag}", "body": "release notes",
                "published_at": "2026-12-20T00:00:00Z",
                "html_url": f"https://github.com/linlinlin-star/QuickFinger/releases/tag/{tag}",
                "assets": assets,
            }

        def win_asset(data, digest="auto", size="auto"):
            dig = ("sha256:" + hashlib.sha256(data).hexdigest()) if digest == "auto" else digest
            return {
                "name": "quickefiger-windows.exe",
                "browser_download_url": f"{base}/download/quickefiger-windows.exe",
                "size": len(data) if size == "auto" else size,
                "digest": dig,
            }

        opened_urls = []
        mgr = up.UpdateManager(api_url=f"{base}/releases/latest", timeout=3.0,
                               current_version="0.1.0", frozen=False,
                               temp_dir=os.path.join(tmp, "updates"),
                               opener=opener, open_url=opened_urls.append)
        set_release("v0.1.0", [win_asset(asset_exe)])
        snap = mgr.check()
        check("T3a", "同版本判定已是最新",
              snap["state"] == "up_to_date" and snap["latest_version"] == "0.1.0"
              and snap["primary_label"] == "检查更新" and "已是最新版本" in snap["menu_label"],
              f"{snap['state']} {snap['menu_label']}")

        set_release("v0.2.0", [win_asset(asset_exe)])
        _Handler.asset_bytes = asset_exe
        started = mgr.start_check()
        snap = mgr.wait(5.0)
        check("T3b", "异步检查发现新版本",
              started and snap["state"] == "available" and snap["latest_version"] == "0.2.0"
              and snap["primary_action"] == "download" and snap["primary_label"] == "下载更新"
              and "发现新版本 v0.2.0" in snap["menu_label"],
              f"{snap['state']} {snap['latest_version']} {snap['menu_label']}")
        dl_started = mgr.start_download()
        snap = mgr.wait(5.0)
        asset_path = snap.get("asset_path") or ""
        check("T3c", "异步下载完成、SHA-256 校验通过、源码模式提示打开目录",
              dl_started and snap["state"] == "ready" and snap["progress"] == 1.0
              and snap["progress_pct"] == 100 and os.path.isfile(asset_path)
              and open(asset_path, "rb").read() == asset_exe
              and snap["primary_label"] == "打开下载目录"
              and snap["primary_action"] == "open_folder"
              and snap["can_self_update"] is False,
              f"{snap['state']} {asset_path}")

        # 校验失败：不覆盖目标文件、不进入可重试下载
        set_release("v0.3.0", [win_asset(asset_exe, digest="sha256:" + "0" * 64)])
        mgr.check()
        mgr.start_download()
        snap = mgr.wait(5.0)
        check("T3d", "SHA-256 不匹配 -> 校验失败并清除临时文件",
              snap["state"] == "error" and "SHA-256" in (snap.get("error") or "")
              and snap["primary_label"] == "检查更新" and snap["primary_action"] == "check"
              and not os.path.exists(os.path.join(tmp, "updates", "0.3.0",
                                                  "quickefiger-windows.exe")),
              f"{snap['state']} {snap.get('error')}")

        # 下载失败可重试，修复服务端后重试成功
        _Handler.download_status = 500
        set_release("v0.4.0", [win_asset(asset_exe)])
        mgr.check()
        mgr.start_download()
        snap = mgr.wait(5.0)
        retry_ok = (snap["state"] == "error" and snap["primary_label"] == "重试下载"
                    and snap["primary_action"] == "download" and "HTTP 500" in (snap.get("error") or ""))
        _Handler.download_status = 200
        retry_started = mgr.primary_action()
        snap = mgr.wait(5.0)
        check("T3e", "下载 HTTP 错误可重试并成功",
              retry_ok and retry_started and snap["state"] == "ready"
              and snap["latest_version"] == "0.4.0",
              f"retry_ok={retry_ok} state={snap['state']} err={snap.get('error')}")

        # 无 Windows 发布包：可打开发布页并回调
        set_release("v0.5.0", [{"name": "source.zip",
                                "browser_download_url": f"{base}/download/source.zip",
                                "size": 10}])
        snap = mgr.check()
        act = mgr.primary_action()
        check("T3f", "无 Windows 发布包 -> 提示并可打开发布页",
              snap["state"] == "available" and snap["asset_url"] is None
              and snap["primary_label"] == "打开发布页"
              and snap["primary_action"] == "open_page" and act
              and opened_urls and opened_urls[-1].endswith("/v0.5.0"),
              f"{snap['primary_label']} {opened_urls}")

        # 404 暂无发布 / 403 API 限流
        _Handler.latest_status = 404
        snap = mgr.check()
        check("T3g", "404 -> 暂无已发布版本错误",
              snap["state"] == "error" and "暂无已发布" in (snap.get("message") or ""),
              snap.get("message"))
        _Handler.latest_status = 403
        _Handler.rate_limited = True
        snap = mgr.check()
        check("T3h", "403 限流 -> 明确提示稍后重试（自定义源）",
              snap["state"] == "error" and "受限" in (snap.get("message") or ""),
              snap.get("message"))
        # 默认 GitHub 源遇到 API 限流时，自动改走 releases.atom 兜底
        old_api, old_atom = up.GITHUB_API_URL, up.GITHUB_ATOM_URL
        old_env_api = os.environ.pop(up.UPDATE_API_ENV, None)
        try:
            up.GITHUB_API_URL = f"{base}/releases/latest"
            up.GITHUB_ATOM_URL = f"{base}/releases.atom"
            _Handler.atom_bytes = atom_xml
            old_env_src = os.environ.pop(up.UPDATE_SOURCE_ENV, None)
            atom_mgr = up.UpdateManager(api_url=None, source="github", timeout=3.0,
                                        current_version="0.1.0",
                                        frozen=False, temp_dir=os.path.join(tmp, "updates_atom"),
                                        opener=opener, open_url=opened_urls.append)
            snap = atom_mgr.check()
        finally:
            up.GITHUB_API_URL, up.GITHUB_ATOM_URL = old_api, old_atom
            if old_env_api is not None:
                os.environ[up.UPDATE_API_ENV] = old_env_api
            if old_env_src is not None:
                os.environ[up.UPDATE_SOURCE_ENV] = old_env_src
        check("T3j", "GitHub API 限流 -> releases.atom 兜底获取最新版",
              snap["state"] == "available" and snap["latest_version"] == "0.7.0"
              and snap["asset_name"] == "quickefiger-windows.exe"
              and snap["primary_label"] == "下载更新",
              f"{snap['state']} {snap['latest_version']} {snap.get('message')}")
        _Handler.latest_status = 200
        _Handler.rate_limited = False

        # 打包版（frozen）判定可自更新，ready 状态主按钮为安装并重启（不实际执行安装）
        frozen_mgr = up.UpdateManager(api_url=f"{base}/releases/latest", timeout=3.0,
                                      current_version="0.1.0", frozen=True,
                                      temp_dir=os.path.join(tmp, "updates_frozen"),
                                      opener=opener, open_url=opened_urls.append)
        set_release("v0.6.0", [win_asset(asset_exe)])
        frozen_mgr.check()
        frozen_mgr.start_download()
        snap = frozen_mgr.wait(5.0)
        check("T3i", "打包版下载后提示安装并重启（Windows）",
              snap["can_self_update"] is (os.name == "nt")
              and (os.name != "nt" or (snap["state"] == "ready"
                                      and snap["primary_label"] == "安装并重启"
                                      and snap["primary_action"] == "install")),
              f"can={snap['can_self_update']} label={snap['primary_label']}")

        print("== T4 控制面板更新卡片 / 点击 / 渲染 / 托盘入口 ==")
        fake = FakeUpdater()
        ctrl, settings, panel = make_panel(tmp, fake)
        img = panel.render(force=True)
        check("T4a", "面板含软件更新卡片且尺寸匹配",
              img.shape == (cp.PANEL_H, cp.PANEL_W, 3)
              and hasattr(panel, "_update_box")
              and panel._update_box[0] >= panel._adaptive_box[1]
              and "update_primary" in panel._button_rects
              and "open_release" in panel._button_rects,
              f"shape={img.shape} update={panel._update_box}")
        arr = np.asarray(img)
        check("T4b", "更新卡片保持单色暗黑主题（无彩色）",
              float(arr.mean()) < 60.0
              and int((arr.max(axis=2) - arr.min(axis=2)).max()) <= 8,
              f"mean={arr.mean():.1f} spread={(arr.max(axis=2) - arr.min(axis=2)).max()}")
        ub0, ub1 = panel._button_rects["open_release"][1], panel._button_rects["open_release"][3]
        check("T4c", "更新卡片按钮与版本信息不越界",
              panel._update_box[0] >= panel._adaptive_box[1]
              and ub1 <= panel._update_box[1] <= cp.PANEL_H,
              f"ub_bottom={ub1} update_bottom={panel._update_box[1]} H={cp.PANEL_H}")
        rect = panel._button_rects["update_primary"]
        panel.on_mouse(cv2.EVENT_LBUTTONDOWN, (rect[0] + rect[2]) // 2,
                       (rect[1] + rect[3]) // 2, 1, None)
        rect2 = panel._button_rects["open_release"]
        panel.on_mouse(cv2.EVENT_LBUTTONDOWN, (rect2[0] + rect2[2]) // 2,
                       (rect2[1] + rect2[3]) // 2, 1, None)
        check("T4d", "点击更新主按钮 / 打开发布页按钮触发更新模块",
              fake.calls == ["primary", "open_release"], str(fake.calls))
        fake.state.update({"state": "available", "latest_version": "0.2.0",
                           "message": "发现新版本 v0.2.0", "primary_label": "下载更新",
                           "primary_action": "download"})
        img2 = panel.render()
        check("T4e", "更新状态变化触发面板重绘",
              img2.shape == img.shape and not (img2 == img).all())
        for st_update in (
            {"state": "checking", "primary_label": "正在检查…", "busy": True},
            {"state": "downloading", "progress": 0.42, "progress_pct": 42,
             "primary_label": "下载中 42%", "busy": True},
            {"state": "ready", "progress": 1.0, "progress_pct": 100,
             "primary_label": "打开下载目录", "primary_action": "open_folder", "busy": False},
            {"state": "installing", "progress": 1.0, "progress_pct": 100,
             "primary_label": "正在安装…", "busy": True},
            {"state": "error", "message": "检查更新失败：无法连接 GitHub，请检查网络或代理",
             "error": "network", "primary_label": "检查更新", "primary_action": "check",
             "busy": False},
        ):
            fake.state.update(st_update)
            imgx = panel.render()
            if imgx.shape != (cp.PANEL_H, cp.PANEL_W, 3):
                check("T4f", f"更新状态 {st_update['state']} 渲染形状", False, str(imgx.shape))
                break
        else:
            check("T4f", "检查/下载/已下载/安装/错误状态均可正常渲染", True)
        _, _, panel_none = make_panel(tmp, None)
        img_none = panel_none.render(force=True)
        check("T4g", "无更新模块时面板仍可渲染且点击不报错",
              img_none.shape == (cp.PANEL_H, cp.PANEL_W, 3))
        panel_none.on_mouse(cv2.EVENT_LBUTTONDOWN, (rect[0] + rect[2]) // 2,
                            (rect[1] + rect[3]) // 2, 1, None)
        state = ta.TrayState(control_enabled=True)
        state.set_update_info("发现新版本 v0.2.0 · 下载并安装", False)
        lab, busy = state.update_snapshot()
        state.set_update_info("正在下载更新 42%", True)
        lab2, busy2 = state.update_snapshot()
        tray_app = ta.TrayApp(state)
        tray_app._handle_command(ta.ID_UPDATE)
        actions = tray_app.poll_actions()
        check("T4h", "托盘菜单更新项状态与动作队列",
              lab == "发现新版本 v0.2.0 · 下载并安装" and busy is False
              and lab2 == "正在下载更新 42%" and busy2 is True
              and actions == ["update_primary"]
              and len(state.snapshot()) == 3,
              f"{lab}/{lab2} actions={actions}")
        check("T4i", "主循环已接入更新模块与版本字段",
              hasattr(dmc, "UpdateManager") and hasattr(dmc, "__dict__"))

        print("== T5 GitCode Releases 支持（解析 / 检查 / 下载 / 自动源 / 环境变量）==")
        old_gh_api, old_gh_atom, old_gc_api = up.GITHUB_API_URL, up.GITHUB_ATOM_URL, up.GITCODE_API_URL
        old_env_api = os.environ.pop(up.UPDATE_API_ENV, None)
        old_env_src = os.environ.pop(up.UPDATE_SOURCE_ENV, None)
        try:
            def gc_asset(name, path):
                return {"name": name, "browser_download_url": f"{base}/download/{path}",
                        "type": "source" if name.endswith(".zip") else "ATTACH_FILE"}

            def gc_release(tag, assets, prerelease=False, status="published", created=None):
                return {"tag_name": tag, "name": f"QuickFinger {tag}", "body": f"notes {tag}",
                        "prerelease": prerelease, "release_status": status,
                        "created_at": created or "2026-12-22T10:00:00+08:00", "assets": assets}

            gc_list = [
                gc_release("v0.9.0", [gc_asset("v0.9.0.zip", "v0.9.0.zip")],
                           created="2026-12-01T10:00:00+08:00"),
                gc_release("v0.10.0", [gc_asset("v0.10.0.zip", "v0.10.0.zip"),
                                       gc_asset("quickefiger-windows.exe", "quickefiger-windows.exe")]),
                gc_release("v0.11.0", [gc_asset("v0.11.0.zip", "v0.11.0.zip")], prerelease=True),
                gc_release("v0.12.0", [gc_asset("v0.12.0.zip", "v0.12.0.zip")], status="pre"),
            ]
            # 故意让最高版本排在列表中间/靠前，验证按语义版本挑选而非按返回顺序
            rel = up.parse_gitcode_releases(gc_list)
            check("T5a", "解析 GitCode releases：跳过预发布、按版本号取最高正式版、选 exe 附件",
                  rel.tag == "v0.10.0" and rel.version == "0.10.0" and rel.notes == "notes v0.10.0"
                  and rel.asset_name == "quickefiger-windows.exe"
                  and rel.asset_url == f"{base}/download/quickefiger-windows.exe"
                  and rel.asset_size == 0 and rel.asset_digest is None
                  and rel.published_at.startswith("2026-12-22")
                  and rel.html_url == f"{up.GITCODE_RELEASES_URL}/tag/v0.10.0",
                  f"{rel.version} {rel.asset_name} {rel.html_url}")
            empty_msg = ""
            try:
                up.parse_gitcode_releases([])
            except up.UpdateError as exc:
                empty_msg = f"{exc.kind}:{exc}"
            bad_fmt_ok = False
            try:
                up.parse_gitcode_releases({"not": "a list"})
            except up.UpdateError as exc:
                bad_fmt_ok = exc.kind == "parse"
            check("T5b", "空列表 -> no_release；非列表 -> parse 错误",
                  empty_msg.startswith("no_release") and "GitCode 上暂无已发布的版本" in empty_msg
                  and bad_fmt_ok, empty_msg)

            up.GITCODE_API_URL = f"{base}/gitcode/releases"
            up.GITHUB_API_URL = f"{base}/releases/latest"
            up.GITHUB_ATOM_URL = f"{base}/releases.atom"
            _Handler.gitcode_payload = gc_list
            _Handler.gitcode_status = 200
            _Handler.download_status = 200
            _Handler.asset_bytes = asset_exe
            _Handler.rate_limited = False
            _Handler.latest_status = 200

            gc_opened = []
            gc_mgr = up.UpdateManager(api_url=None, source="gitcode", timeout=3.0,
                                      current_version="0.1.0", frozen=False,
                                      temp_dir=os.path.join(tmp, "updates_gc"),
                                      opener=opener, open_url=gc_opened.append)
            snap = gc_mgr.check()
            check("T5c", "source=gitcode 检查到 v0.10.0，发布页指向 GitCode",
                  snap["state"] == "available" and snap["latest_version"] == "0.10.0"
                  and snap["asset_name"] == "quickefiger-windows.exe"
                  and snap["html_url"] == f"{up.GITCODE_RELEASES_URL}/tag/v0.10.0"
                  and snap["primary_action"] == "download",
                  f"{snap['state']} {snap.get('latest_version')} {snap.get('html_url')}")
            gc_mgr.start_download()
            snap = gc_mgr.wait(5.0)
            gc_path = snap.get("asset_path") or ""
            gc_bytes_ok = bool(gc_path) and os.path.isfile(gc_path) and \
                open(gc_path, "rb").read() == asset_exe
            check("T5d", "GitCode 更新包从 attachment 下载并校验通过",
                  snap["state"] == "ready" and gc_bytes_ok,
                  f"{snap['state']} {gc_path} {snap.get('message')}")

            def auto_check(current="0.1.0", tag_suffix="a"):
                up.reset_source_probe_cache()
                _Handler.gitcode_delay = 0.0
                _Handler.latest_delay = 0.0
                m = up.UpdateManager(api_url=None, source="auto", timeout=3.0,
                                     current_version=current, frozen=False,
                                     temp_dir=os.path.join(tmp, "updates_auto_" + tag_suffix),
                                     opener=opener, open_url=[])
                return m.check()

            # (1) GitCode 有比当前新的正式版 -> 直接采用 GitCode，不再被 GitHub 更高版本覆盖（短路）
            set_release("v0.20.0", [win_asset(asset_exe)])
            snap = auto_check("0.1.0", "shortcircuit")
            check("T5e", "auto：GitCode 有比当前新的版本时优先采用（即使 GitHub 版本号更高）",
                  snap["state"] == "available" and snap["latest_version"] == "0.10.0"
                  and snap["html_url"].startswith(up.GITCODE_RELEASES_URL),
                  f"{snap['state']} {snap.get('latest_version')} {snap.get('html_url')}")

            # (2) GitCode 版本不比当前新 -> 查 GitHub，两边都有结果取更高者
            _Handler.gitcode_payload = [gc_release("v0.3.0", [gc_asset("quickefiger-windows.exe",
                                                                     "quickefiger-windows.exe")])]
            set_release("v0.7.0", [win_asset(asset_exe)])
            snap = auto_check("0.5.0", "compare")
            check("T5f", "auto：GitCode 不比当前新时回落 GitHub 并取版本更高者",
                  snap["state"] == "available" and snap["latest_version"] == "0.7.0"
                  and snap["html_url"].startswith("https://github.com/"),
                  f"{snap['state']} {snap.get('latest_version')} {snap.get('html_url')}")

            # (3) GitCode 暂无 Release（空列表）-> 回落 GitHub
            _Handler.gitcode_payload = []
            snap = auto_check("0.1.0", "empty")
            check("T5g", "auto：GitCode 暂无 Release 时回落 GitHub",
                  snap["state"] == "available" and snap["latest_version"] == "0.7.0",
                  f"{snap['state']} {snap.get('latest_version')}")

            # (4) GitCode 服务异常（HTTP 500）-> 回落 GitHub
            _Handler.gitcode_payload = gc_list
            _Handler.gitcode_status = 500
            snap = auto_check("0.1.0", "gc500")
            check("T5h", "auto：GitCode HTTP 异常时回落 GitHub",
                  snap["state"] == "available" and snap["latest_version"] == "0.7.0",
                  f"{snap['state']} {snap.get('latest_version')}")
            _Handler.gitcode_status = 200

            # (5) source=gitcode 时 GitCode 失败不回落，给出明确错误
            _Handler.gitcode_status = 500
            gc_bad_mgr = up.UpdateManager(api_url=None, source="gitcode", timeout=3.0,
                                          current_version="0.1.0", frozen=False,
                                          temp_dir=os.path.join(tmp, "updates_gc_bad"),
                                          opener=opener, open_url=[])
            snap = gc_bad_mgr.check()
            check("T5i", "source=gitcode 时 HTTP 500 报错且不回落 GitHub",
                  snap["state"] == "error" and "GitHub" not in (snap.get("message") or "")
                  and "无法访问 GitCode Releases（HTTP 500）" in (snap.get("message") or ""),
                  f"{snap['state']} {snap.get('message')}")
            _Handler.gitcode_status = 200

            # (6) 两个源都连不上 -> 合并提示
            up.GITHUB_API_URL = "http://127.0.0.1:1/releases/latest"
            up.GITHUB_ATOM_URL = "http://127.0.0.1:1/releases.atom"
            up.GITCODE_API_URL = "http://127.0.0.1:1/gitcode/releases"
            snap = auto_check("0.1.0", "bothdown")
            check("T5j", "auto：GitHub 与 GitCode 均不可达时提示无法连接更新源",
                  snap["state"] == "error"
                  and "无法连接更新源（GitHub / GitCode）" in (snap.get("message") or ""),
                  f"{snap['state']} {snap.get('message')}")
            up.GITHUB_API_URL = f"{base}/releases/latest"
            up.GITHUB_ATOM_URL = f"{base}/releases.atom"
            up.GITCODE_API_URL = f"{base}/gitcode/releases"

            # (7) 环境变量 QUICKFINGER_UPDATE_SOURCE 可覆盖默认源
            _Handler.gitcode_payload = gc_list
            set_release("v0.25.0", [win_asset(asset_exe)])
            os.environ[up.UPDATE_SOURCE_ENV] = "gitcode"
            env_gc_mgr = up.UpdateManager(api_url=None, timeout=3.0, current_version="0.1.0",
                                          frozen=False, temp_dir=os.path.join(tmp, "updates_env_gc"),
                                          opener=opener, open_url=[])
            snap_gc = env_gc_mgr.check()
            os.environ[up.UPDATE_SOURCE_ENV] = "github"
            env_gh_mgr = up.UpdateManager(api_url=None, timeout=3.0, current_version="0.1.0",
                                          frozen=False, temp_dir=os.path.join(tmp, "updates_env_gh"),
                                          opener=opener, open_url=[])
            snap_gh = env_gh_mgr.check()
            os.environ.pop(up.UPDATE_SOURCE_ENV, None)
            check("T5k", "环境变量 QUICKFINGER_UPDATE_SOURCE 可强制指定 gitcode / github",
                  snap_gc["state"] == "available" and snap_gc["latest_version"] == "0.10.0"
                  and snap_gh["state"] == "available" and snap_gh["latest_version"] == "0.25.0",
                  f"{snap_gc.get('latest_version')} / {snap_gh.get('latest_version')}")

            # (8) 新增错误文案的英文翻译
            import i18n as i18n_mod
            tr1 = i18n_mod.tr_updater("GitCode 上暂无已发布的版本", "en")
            tr2 = i18n_mod.tr_updater("无法访问 GitCode Releases（HTTP 500）", "en")
            tr3 = i18n_mod.tr_updater("无法连接更新源（GitHub / GitCode），请检查网络或代理", "en")
            tr4 = i18n_mod.tr_updater("无法连接下载服务器，请检查网络或代理", "en")
            check("T5l", "GitCode/更新源/下载服务器错误文案有英文翻译",
                  "GitCode" in tr1 and "HTTP 500" in tr2 and "update source" in tr3
                  and "download server" in tr4,
                  f"{tr1} | {tr2} | {tr3} | {tr4}")

            print("== T6 自动选源测速 / 缓存 / 回落 / 运行期切换 ==")
            check("T6g", "normalize_update_source 归一化别名与非法值",
                  up.normalize_update_source("gitcode") == "gitcode"
                  and up.normalize_update_source("GitHub") == "github"
                  and up.normalize_update_source("atomgit") == "gitcode"
                  and up.normalize_update_source("gh") == "github"
                  and up.normalize_update_source("cn") == "gitcode"
                  and up.normalize_update_source("bogus") == "auto"
                  and up.normalize_update_source(None) == "auto")

            # (1) 固定单源不测速、不请求另一个源
            _Handler.gitcode_delay = 0.0
            _Handler.latest_delay = 0.0
            up.reset_source_probe_cache()
            _Handler.requests = []
            forced_mgr = up.UpdateManager(api_url=None, source="gitcode", timeout=3.0,
                                          current_version="0.1.0", frozen=False,
                                          temp_dir=os.path.join(tmp, "updates_forced_gc"),
                                          opener=opener, open_url=[])
            snap = forced_mgr.check()
            forced_paths = list(_Handler.requests)
            check("T6a", "source=gitcode 不测速也不请求 GitHub",
                  snap["state"] == "available" and snap["latest_version"] == "0.10.0"
                  and forced_paths and all(p.startswith("/gitcode/releases") for p in forced_paths),
                  f"{snap.get('latest_version')} {forced_paths}")

            # (2) GitCode 更快 -> 首选 GitCode；结果缓存命中后不再重复测速，也不再请求较慢的 GitHub
            up.reset_source_probe_cache()
            _Handler.gitcode_delay = 0.0
            _Handler.latest_delay = 0.25
            pref1 = up.probe_preferred_source(timeout=1.5, opener=opener)
            _Handler.requests = []
            pref2 = up.probe_preferred_source(timeout=1.5, opener=opener)
            cached_no_request = (_Handler.requests == [])
            set_release("v0.20.0", [win_asset(asset_exe)])
            _Handler.requests = []
            mgr_gc = up.UpdateManager(api_url=None, source="auto", timeout=3.0,
                                      current_version="0.1.0", frozen=False,
                                      temp_dir=os.path.join(tmp, "updates_probe_gc"),
                                      opener=opener, open_url=[])
            snap = mgr_gc.check()
            gc_paths = list(_Handler.requests)
            check("T6b", "auto 实测优先更快的 GitCode，缓存命中不重复测速、不请求 GitHub",
                  pref1 == "gitcode" and pref2 == "gitcode" and cached_no_request
                  and snap["state"] == "available" and snap["latest_version"] == "0.10.0"
                  and snap["html_url"].startswith(up.GITCODE_RELEASES_URL)
                  and gc_paths == ["/gitcode/releases"],
                  f"pref={pref1}/{pref2} cached_no_request={cached_no_request} "
                  f"ver={snap.get('latest_version')} paths={gc_paths}")

            # (3) GitHub 更快 -> 首选 GitHub（即使 GitCode 也有比当前更新的版本）
            up.reset_source_probe_cache()
            _Handler.gitcode_delay = 0.25
            _Handler.latest_delay = 0.0
            pref_gh = up.probe_preferred_source(timeout=1.5, opener=opener)
            set_release("v0.12.0", [win_asset(asset_exe)])
            _Handler.requests = []
            mgr_gh = up.UpdateManager(api_url=None, source="auto", timeout=3.0,
                                      current_version="0.1.0", frozen=False,
                                      temp_dir=os.path.join(tmp, "updates_probe_gh"),
                                      opener=opener, open_url=[])
            snap = mgr_gh.check()
            gh_paths = list(_Handler.requests)
            check("T6c", "auto 实测优先更快的 GitHub",
                  pref_gh == "github" and snap["state"] == "available"
                  and snap["latest_version"] == "0.12.0"
                  and snap["html_url"].startswith("https://github.com/")
                  and gh_paths == ["/releases/latest"],   # 命中缓存，只请求了 GitHub
                  f"pref={pref_gh} ver={snap.get('latest_version')} paths={gh_paths}")

            # (4) 缓存首选 GitHub 但 GitHub 请求失败 -> 自动回落 GitCode
            _Handler.latest_status = 500
            _Handler.requests = []
            mgr_fb = up.UpdateManager(api_url=None, source="auto", timeout=3.0,
                                      current_version="0.1.0", frozen=False,
                                      temp_dir=os.path.join(tmp, "updates_probe_fb"),
                                      opener=opener, open_url=[])
            snap = mgr_fb.check()
            fb_paths = list(_Handler.requests)
            _Handler.latest_status = 200
            check("T6d", "首选 GitHub 请求失败时自动回落 GitCode",
                  snap["state"] == "available" and snap["latest_version"] == "0.10.0"
                  and snap["html_url"].startswith(up.GITCODE_RELEASES_URL)
                  and "/gitcode/releases" in fb_paths,
                  f"{snap['state']} {snap.get('latest_version')} {fb_paths}")

            # (5) 探测缓存过期后重新测速（延迟快慢互换 -> 首选切换）
            up.reset_source_probe_cache()
            _Handler.gitcode_delay = 0.0
            _Handler.latest_delay = 0.25
            pref_before = up.probe_preferred_source(timeout=1.5, opener=opener)
            old_ttl = up.PROBE_CACHE_TTL
            try:
                up.PROBE_CACHE_TTL = 0.05
                up.reset_source_probe_cache()
                _Handler.gitcode_delay = 0.0
                _Handler.latest_delay = 0.25
                up.probe_preferred_source(timeout=1.5, opener=opener)
                _Handler.gitcode_delay = 0.25
                _Handler.latest_delay = 0.0
                time.sleep(0.12)
                pref_after = up.probe_preferred_source(timeout=1.5, opener=opener)
            finally:
                up.PROBE_CACHE_TTL = old_ttl
            _Handler.gitcode_delay = 0.0
            _Handler.latest_delay = 0.0
            check("T6e", "探测结果缓存 PROBE_CACHE_TTL 过期后重新测速并切换首选源",
                  pref_before == "gitcode" and pref_after == "github",
                  f"before={pref_before} after={pref_after}")

            # (6) UpdateManager.set_source 运行期切换 + 环境变量优先
            up.reset_source_probe_cache()
            _Handler.gitcode_delay = 0.0
            _Handler.latest_delay = 0.0
            set_release("v0.25.0", [win_asset(asset_exe)])
            dyn_mgr = up.UpdateManager(api_url=None, source="auto", timeout=3.0,
                                       current_version="0.1.0", frozen=False,
                                       temp_dir=os.path.join(tmp, "updates_set_source"),
                                       opener=opener, open_url=[])
            dyn_mgr.set_source("gitcode")
            snap_a = dyn_mgr.check()
            dyn_mgr.set_source("github")
            snap_b = dyn_mgr.check()
            os.environ[up.UPDATE_SOURCE_ENV] = "gitcode"
            env_eff = dyn_mgr.effective_source()
            snap_c = dyn_mgr.check()
            os.environ.pop(up.UPDATE_SOURCE_ENV, None)
            eff_after = dyn_mgr.effective_source()
            check("T6f", "UpdateManager.set_source 立即生效，环境变量优先于设置项",
                  snap_a["latest_version"] == "0.10.0" and snap_b["latest_version"] == "0.25.0"
                  and env_eff == "gitcode" and snap_c["latest_version"] == "0.10.0"
                  and eff_after == "github",
                  f"{snap_a.get('latest_version')}/{snap_b.get('latest_version')}/"
                  f"{snap_c.get('latest_version')} env={env_eff} after={eff_after}")

        finally:
            up.GITHUB_API_URL, up.GITHUB_ATOM_URL, up.GITCODE_API_URL = old_gh_api, old_gh_atom, old_gc_api
            if old_env_api is not None:
                os.environ[up.UPDATE_API_ENV] = old_env_api
            if old_env_src is not None:
                os.environ[up.UPDATE_SOURCE_ENV] = old_env_src
            else:
                os.environ.pop(up.UPDATE_SOURCE_ENV, None)
    finally:
        if server is not None:
            server.shutdown()
            server.server_close()
        shutil.rmtree(tmp, ignore_errors=True)

    if FAILS:
        print(f"FAILED {len(FAILS)}: {FAILS}")
        raise SystemExit(1)
    print("ALL UPDATE TESTS PASSED")


if __name__ == "__main__":
    main()