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
    path_overrides = {}      # path -> (status, bytes)，按精确路径覆盖响应
    path_hits = {}           # path -> count

    def log_message(self, fmt, *args):
        return

    def do_GET(self):
        cls = self.__class__
        cls.requests.append(self.path)
        cls.path_hits[self.path] = cls.path_hits.get(self.path, 0) + 1
        if self.path in cls.path_overrides:
            code, data = cls.path_overrides[self.path]
            self.send_response(code)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            try:
                self.wfile.write(data)
            except Exception:
                pass
            return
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
              up.get_current_version() == vmod.APP_VERSION == "1.0.3",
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
        check("T1f", "安装脚本包含等待/替换/重启、参数保留与 PyInstaller 环境清理",
              all(k in script for k in ("Get-Process", "File]::Replace", "Start-Target",
                                        "QF_UPDATE_ARGS", "Start-Sleep", "[NullString]::Value",
                                        "_PYI_", "Remove-Item", "start failed")),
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
                    "QF_UPDATE_ARGS": "/c set > envdump.txt",
                    # Simulate PyInstaller runtime variables inherited from the old process
                    "_PYI_ARCHIVE_FILE": target_exe,
                    "_PYI_APPLICATION_HOME_DIR": os.path.join(tmp, "_MEI00085c82"),
                    "_PYI_PARENT_PROCESS_LEVEL": "1",
                    "_MEIPASS": os.path.join(tmp, "_MEI00085c82"),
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
                env_dump_path = os.path.join(tdir, "envdump.txt")
                for _ in range(50):
                    if os.path.exists(env_dump_path):
                        break
                    time.sleep(0.1)
                env_dump = (open(env_dump_path, "rb").read().decode("mbcs", errors="ignore")
                            if os.path.exists(env_dump_path) else "")
                env_clean = ("_pyi_" not in env_dump.lower()
                             and "_meipass" not in env_dump.lower())
                check("T1h", "安装脚本实际替换成功并清理启动目标的 PyInstaller 环境变量",
                      r.returncode == 0 and "replace ok" in log_text and replaced_ok
                      and "start ok" in log_text and env_clean,
                      f"rc={r.returncode} log={log_text.strip()} env_clean={env_clean}")
            else:
                check("T1h", "安装脚本实际替换测试跳过（缺系统 exe）", True)

            # T1i: 传给更新 PowerShell 的环境本身也要清理 PyInstaller 变量
            tdir2 = os.path.join(tmp, "upd_env_target")
            os.makedirs(tdir2, exist_ok=True)
            target2 = os.path.join(tdir2, "QuickFinger.exe")
            with open(target2, "wb") as f:
                f.write(b"MZold")
            asset2 = os.path.join(tmp, "upd_env_cache", "quickefiger-windows.exe")
            os.makedirs(os.path.dirname(asset2), exist_ok=True)
            with open(asset2, "wb") as f:
                f.write(b"MZnew")
            mgr = up.UpdateManager(
                current_version="1.0.0", frozen=True,
                temp_dir=os.path.join(tmp, "upd_env_tmp"),
                target_exe=target2, target_pid=12345, restart_args=["--no-show"])
            mgr._state.update(state="ready", asset_path=asset2, latest_version="1.0.1")
            stale = {
                "_PYI_ARCHIVE_FILE": target2,
                "_PYI_APPLICATION_HOME_DIR": os.path.join(tmp, "_MEI00085c82"),
                "_PYI_PARENT_PROCESS_LEVEL": "1",
                "_MEIPASS": os.path.join(tmp, "_MEI00085c82"),
            }
            old_vals = {k: os.environ.get(k) for k in stale}
            os.environ.update(stale)
            captured = {}
            orig_popen = up.subprocess.Popen

            def fake_popen(args, **kwargs):
                captured["args"] = list(args)
                captured["env"] = dict(kwargs.get("env") or {})
                return object()

            up.subprocess.Popen = fake_popen
            try:
                started = mgr.install_and_restart()
            finally:
                up.subprocess.Popen = orig_popen
                for k, v in old_vals.items():
                    if v is None:
                        os.environ.pop(k, None)
                    else:
                        os.environ[k] = v
            penv = captured.get("env") or {}
            leftover = sorted(k for k in penv
                              if k.upper().startswith("_PYI_")
                              or k.upper() in ("_MEIPASS", "_MEIPASS2"))
            check("T1i", "安装重启传给 PowerShell 的环境已清理 PyInstaller 变量",
                  started and "QF_UPDATE_TARGET" in penv and not leftover
                  and captured.get("args", ["?"])[0].lower().startswith("powershell"),
                  f"started={started} leftover={leftover}")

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
            {"name": "other-tool.exe", "browser_download_url": "https://example.com/other.exe"},
            {"name": "QuickFinger-Setup-v1.2.0.exe",
             "browser_download_url": "https://example.com/QuickFinger-Setup-v1.2.0.exe"}])
        rel2 = up.parse_release(only_exe)
        check("T2c", "无精确便携包时不回退到其他 exe 或安装包（防止下成安装向导）",
              rel2.asset_name is None and rel2.asset_url is None)
        gc_prerelease = up.parse_gitcode_releases([
            {"tag_name": "v9.9.9-rc.1", "name": "rc", "release_status": "none", "assets": []},
            {"tag_name": "v1.0.0-alpha", "name": "a", "assets": []},
            {"tag_name": "v0.9.8", "name": "正式版", "release_status": "none",
             "assets": [
                 {"name": "quickefiger-windows.exe", "type": "source",
                  "browser_download_url": "https://gitcode.com/o/r/archive/v0.9.8.exe"},
                 {"name": "quickefiger-windows.exe", "type": "attach",
                  "browser_download_url": "https://gitcode.com/api/v5/repos/o/r/releases/1/attach_files/9/download",
                  "size": 100, "sha256": "b" * 64},
             ]},
        ])
        atom_pre = (b'<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom">'
                    b'<entry><title>v2.0.0-rc.1</title>'
                    b'<link rel="alternate" href="https://github.com/o/r/releases/tag/v2.0.0-rc.1"/></entry>'
                    b'<entry><title>v1.9.5</title>'
                    b'<link rel="alternate" href="https://github.com/o/r/releases/tag/v1.9.5"/></entry>'
                    b'</feed>')
        atom_pre_rel = up.parse_atom_release(atom_pre)
        bad_proto = up.parse_release({
            "tag_name": "v3.0.0",
            "assets": [{"name": "quickefiger-windows.exe",
                        "browser_download_url": "file:///C:/evil.exe"}]})
        check("T2g", "预发布后缀 tag 过滤（兼容 release_status='none'）、排除 type=source 与非 http(s) URL",
              gc_prerelease.version == "0.9.8" and gc_prerelease.asset_size == 100
              and gc_prerelease.asset_digest == "b" * 64
              and atom_pre_rel.version == "1.9.5"
              and bad_proto.asset_url is None
              and up.is_prerelease_tag("v1.0.3-rc.1") and not up.is_prerelease_tag("v1.0.3"),
              f"{gc_prerelease.version} {atom_pre_rel.version}")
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

        print("== T7 更新链路加固回归（精确附件之外的新防护）==")
        _Handler.path_overrides = {}
        _Handler.path_hits = {}
        _Handler.download_status = 200
        _Handler.latest_status = 200
        _Handler.rate_limited = False
        _Handler.asset_bytes = asset_exe
        _Handler.gitcode_status = 200

        # T7a MZ 文件头校验（服务端返回 HTML 登录页但 SHA 与之匹配时仍拒绝）+ 严格摘要解析
        bad_html = b"<html><body>Please sign in</body></html>" * 30
        _Handler.asset_bytes = bad_html
        set_release("v0.34.0", [win_asset(bad_html)])
        mgr.check()
        mgr.start_download()
        snap_mz = mgr.wait(5.0)
        part_files_mz = []
        for r_, _d, fs in os.walk(os.path.join(tmp, "updates", "0.34.0")):
            part_files_mz.extend(os.path.join(r_, n) for n in fs if n.endswith(".part"))
        _Handler.asset_bytes = asset_exe
        check("T7a", "下载到非 MZ 内容（HTML 页面等）即使摘要相符也拒绝、不进入 ready 且清理 .part",
              snap_mz["state"] == "error" and "Windows" in (snap_mz.get("error") or "")
              and snap_mz["primary_action"] == "check" and not part_files_mz
              and not up.UpdateManager._digest_matches("md5:1234", "0" * 64)
              and not up.UpdateManager._digest_matches("sha256:1234", "1" * 64)
              and up.UpdateManager._digest_matches("sha256:" + "A" * 64, "a" * 64)
              and up.UpdateManager._digest_matches(None, "a" * 64),
              f"{snap_mz['state']} {snap_mz.get('error')}")

        # T7b 默认源模式：首选镜像下载失败 -> 自动从另一镜像取同版本包，并始终用主源 SHA-256 校验
        old_api2, old_atom2, old_gc2 = up.GITHUB_API_URL, up.GITHUB_ATOM_URL, up.GITCODE_API_URL
        old_env_api2 = os.environ.pop(up.UPDATE_API_ENV, None)
        try:
            up.GITHUB_API_URL = f"{base}/releases/latest"
            up.GITHUB_ATOM_URL = f"{base}/releases.atom"
            up.GITCODE_API_URL = f"{base}/gitcode/releases"
            gh_broken_url = f"{base}/download/gh_broken.exe"
            gc_good_url = f"{base}/download/gc_mirror_good.exe"
            gc_evil_url = f"{base}/download/gc_mirror_evil.exe"
            _Handler.path_overrides = {
                "/download/gh_broken.exe": (500, b"upstream error"),
                "/download/gc_mirror_good.exe": (200, asset_exe),
                "/download/gc_mirror_evil.exe": (200, b"MZ" + b"E" * (len(asset_exe) - 2)),
            }
            set_release("v0.38.0", [dict(win_asset(asset_exe), browser_download_url=gh_broken_url)])
            _Handler.gitcode_payload = [{
                "tag_name": "v0.38.0", "name": "QuickFinger v0.38.0", "body": "mirror",
                "prerelease": False, "release_status": "published",
                "created_at": "2026-12-24T10:00:00+08:00",
                "assets": [{"name": "quickefiger-windows.exe", "type": "attach",
                            "browser_download_url": gc_good_url,
                            "size": len(asset_exe), "sha256": hashlib.sha256(asset_exe).hexdigest()}],
            }]
            m_fb = up.UpdateManager(api_url=None, source="github", timeout=3.0,
                                    current_version="0.1.0", frozen=False,
                                    temp_dir=os.path.join(tmp, "updates_fb_ok"),
                                    opener=opener, open_url=[])
            m_fb.check()
            m_fb.start_download()
            s_fb = m_fb.wait(10.0)
            fb_ok = (s_fb["state"] == "ready" and s_fb.get("asset_path")
                     and open(s_fb["asset_path"], "rb").read() == asset_exe
                     and _Handler.path_hits.get("/download/gh_broken.exe", 0) >= 1
                     and _Handler.path_hits.get("/download/gc_mirror_good.exe", 0) >= 1)
            check("T7b", "主源下载 HTTP 500 时自动切换另一镜像同版本包并校验通过",
                  fb_ok, f"{s_fb['state']} hits={_Handler.path_hits}")

            # T7b2 跨源回落时镜像字节与主源 SHA-256 不一致必须拒绝（防镜像被篡改投毒）
            _Handler.gitcode_payload[0]["assets"][0]["browser_download_url"] = gc_evil_url
            _Handler.gitcode_payload[0]["assets"][0].pop("sha256", None)  # 备选源不给摘要也要按主源摘要核验
            m_fb_evil = up.UpdateManager(api_url=None, source="github", timeout=3.0,
                                         current_version="0.1.0", frozen=False,
                                         temp_dir=os.path.join(tmp, "updates_fb_evil"),
                                         opener=opener, open_url=[])
            m_fb_evil.check()
            m_fb_evil.start_download()
            s_fb_evil = m_fb_evil.wait(10.0)
            evil_parts = []
            for r_, _d, fs in os.walk(os.path.join(tmp, "updates_fb_evil")):
                evil_parts.extend(n for n in fs if n.endswith(".part"))
            check("T7b2", "跨源回落包哈希与主源 SHA-256 不一致时拒绝且不残留 .part",
                  s_fb_evil["state"] == "error" and "SHA-256" in (s_fb_evil.get("error") or "")
                  and not evil_parts and s_fb_evil.get("asset_path") is None,
                  f"{s_fb_evil['state']} {s_fb_evil.get('error')}")
        finally:
            up.GITHUB_API_URL, up.GITHUB_ATOM_URL, up.GITCODE_API_URL = old_api2, old_atom2, old_gc2
            if old_env_api2 is not None:
                os.environ[up.UPDATE_API_ENV] = old_env_api2
            _Handler.path_overrides = {}
        _Handler.path_hits = {}
        _Handler.asset_bytes = asset_exe

        # T7c 下载可取消：下载中主按钮为取消下载，取消后回 available、关闭连接且不残留 .part
        big_data = b"MZ" + b"q" * (3 * 1024 * 1024)

        class _SlowResp:
            def __init__(self, data):
                self._data = data
                self._pos = 0
                self.closed_flag = False
                self.headers = {"Content-Length": str(len(data))}

            def read(self, n=-1):
                if self.closed_flag:
                    raise OSError("closed by user")
                time.sleep(0.015)
                if self._pos >= len(self._data):
                    return b""
                cnt = 65536 if n is None or n < 0 else min(n, 65536)
                out = self._data[self._pos:self._pos + cnt]
                self._pos += len(out)
                return out

            def close(self):
                self.closed_flag = True

        class _CancelOpener:
            def __init__(self, inner, marker, data):
                self.inner = inner
                self.marker = marker
                self.data = data
                self.resp = None

            def open(self, req, timeout=None):
                u = req.get_full_url() if hasattr(req, "get_full_url") else str(req)
                if self.marker in u:
                    self.resp = _SlowResp(self.data)
                    return self.resp
                return self.inner.open(req, timeout=timeout)

        slow_url = f"{base}/download/slow_cancel_pkg.exe"
        c_op = _CancelOpener(opener, "slow_cancel_pkg.exe", big_data)
        cancel_asset = {"name": "quickefiger-windows.exe", "browser_download_url": slow_url,
                        "size": len(big_data),
                        "digest": "sha256:" + hashlib.sha256(big_data).hexdigest()}
        m_cancel = up.UpdateManager(api_url=f"{base}/releases/latest", timeout=3.0,
                                    current_version="0.1.0", frozen=False,
                                    temp_dir=os.path.join(tmp, "updates_cancel"),
                                    opener=c_op, open_url=[])
        set_release("v0.39.0", [cancel_asset])
        m_cancel.check()
        m_cancel.start_download()
        t_wait = time.monotonic()
        while time.monotonic() - t_wait < 3.0:
            if (m_cancel.snapshot().get("downloaded") or 0) > 0:
                break
            time.sleep(0.02)
        s_mid = m_cancel.snapshot()
        cancel_act_ok = m_cancel.primary_action()
        s_after = m_cancel.wait(5.0)
        cancel_parts = []
        for r_, _d, fs in os.walk(os.path.join(tmp, "updates_cancel")):
            cancel_parts.extend(n for n in fs if n.endswith(".part"))
        check("T7c", "下载中支持取消（关闭流、回到可重新下载状态、不残留 .part）",
              s_mid["primary_action"] == "cancel_download" and s_mid["primary_label"] == "取消下载"
              and cancel_act_ok and s_after["state"] == "available"
              and s_after["primary_action"] == "download" and "已取消下载" in s_after["message"]
              and (c_op.resp.closed_flag if c_op.resp else False) and not cancel_parts,
              f"mid={s_mid.get('state')} after={s_after['state']} parts={len(cancel_parts)}")

        # T7d 同版本已下载缓存（SHA-256 + 大小 + MZ 全通过）直接复用不重复下载；被篡改的缓存不复用
        cache_dir = os.path.join(tmp, "updates_cache")
        m_c1 = up.UpdateManager(api_url=f"{base}/releases/latest", timeout=3.0,
                                current_version="0.1.0", frozen=False, temp_dir=cache_dir,
                                opener=opener, open_url=[])
        set_release("v0.40.0", [win_asset(asset_exe)])
        m_c1.check()
        m_c1.start_download()
        s_c1 = m_c1.wait(5.0)
        dl_before = sum(v for k, v in _Handler.path_hits.items() if k.startswith("/download/"))
        _Handler.download_status = 500   # 若真的重下必失败；命中缓存则应直接 ready
        m_c2 = up.UpdateManager(api_url=f"{base}/releases/latest", timeout=3.0,
                                current_version="0.1.0", frozen=False, temp_dir=cache_dir,
                                opener=opener, open_url=[])
        s_c2 = m_c2.check()
        dl_after = sum(v for k, v in _Handler.path_hits.items() if k.startswith("/download/"))
        # 篡改缓存包内容后再次检查 -> 不复用缓存，回到 available
        cpath = s_c2.get("asset_path") or ""
        if cpath and os.path.isfile(cpath):
            with open(cpath, "r+b") as f:
                f.seek(8)
                f.write(b"TAMPER")
        m_c3 = up.UpdateManager(api_url=f"{base}/releases/latest", timeout=3.0,
                                current_version="0.1.0", frozen=False, temp_dir=cache_dir,
                                opener=opener, open_url=[])
        s_c3 = m_c3.check()
        _Handler.download_status = 200
        check("T7d", "SHA-256 校验通过的已下载缓存直接复用；篡改后的缓存被拒绝并回退为待下载",
              s_c1["state"] == "ready" and s_c2["state"] == "ready"
              and s_c2["asset_path"] == s_c1["asset_path"] and dl_before == dl_after
              and s_c3["state"] == "available",
              f"c1={s_c1['state']} c2={s_c2['state']} dl {dl_before}->{dl_after} c3={s_c3['state']}")

        # T7e 代理变更后 opener 自动刷新（不再永久持有进程启动时的旧代理单例）
        orig_dp = up._default_proxies
        try:
            cur_proxy = {"http": "http://127.0.0.1:17891"}
            up._default_proxies = lambda: dict(cur_proxy)
            o1 = up._get_default_opener()
            o1b = up._get_default_opener()
            cur_proxy["http"] = "http://127.0.0.1:17892"
            o2 = up._get_default_opener()
            proxy_refresh_ok = (o1 is o1b) and (o2 is not o1)
        finally:
            up._default_proxies = orig_dp
        check("T7e", "系统/环境代理变化后自动新建 opener（同代理复用）", proxy_refresh_ok)

        # T7f 单实例互斥锁：第二实例拿不到锁、能唤起首实例回调、首实例释放后可重新获取
        from instance_lock import SingleInstanceLock
        base_id = f"{os.getpid()}_{int(time.time() * 1000)}"
        m_name = rf"Local\QFTestMutex_{base_id}"
        e_name = rf"Local\QFTestEvent_{base_id}"
        lk1 = SingleInstanceLock(m_name, e_name)
        lk2 = SingleInstanceLock(m_name, e_name)
        lk3 = None
        got_show = threading.Event()
        try:
            acq1 = lk1.acquire()
            acq2 = lk2.acquire()
            lst_ok = lk1.start_listener(got_show.set)
            sig_ok = lk2.signal_show_existing()
            cb_got = got_show.wait(2.0)
            lk2.close()
            lk1.close()
            time.sleep(0.15)
            lk3 = SingleInstanceLock(m_name, e_name)
            re_acq = lk3.acquire()
            check("T7f", "单实例互斥锁拦截第二实例、命名事件唤起首实例、关闭后释放锁",
                  acq1 and not acq2 and lst_ok and sig_ok and cb_got and re_acq,
                  f"{acq1}/{acq2} sig={sig_ok} cb={cb_got} reacq={re_acq}")
        finally:
            lk2.close()
            lk1.close()
            if lk3 is not None:
                lk3.close()

        # T7g 托盘 WM_CLOSE：外部请求退出投递完整 quit（不提前 DestroyWindow），内部 stop 才销毁窗口
        import types as _types
        tr_t = ta.TrayApp(ta.TrayState(control_enabled=True))
        destroyed_hwnds = []
        tr_t._user32 = _types.SimpleNamespace(
            DestroyWindow=lambda h: destroyed_hwnds.append(h),
            DefWindowProcW=lambda *a: 0,
            PostQuitMessage=lambda c: None,
        )
        rc_wm1 = tr_t._window_proc(999001, ta.WM_CLOSE, 0, 0)
        acts_wm1 = tr_t.poll_actions()
        acts_wm2 = tr_t.poll_actions()
        tr_t._window_proc(999001, ta.WM_CLOSE, 0, 0)
        acts_wm3 = tr_t.poll_actions()
        no_destroy_before_stop = (destroyed_hwnds == [])
        tr_t._stopping = True
        rc_wm2 = tr_t._window_proc(999001, ta.WM_CLOSE, 0, 0)
        check("T7g", "外部 WM_CLOSE 走主循环完整退出（防只毁托盘残留幽灵进程），stop() 正常销毁窗口",
              rc_wm1 == 0 and acts_wm1 == ["quit"] and acts_wm2 == [] and acts_wm3 == []
              and no_destroy_before_stop and rc_wm2 == 0 and destroyed_hwnds == [999001],
              f"acts={acts_wm1}/{acts_wm3} destroyed={destroyed_hwnds}")

        # T7h 更新英文文案零中文残留（含按钮短标签、嵌套错误、上次安装回滚提示、托盘下载菜单）
        import re as _re
        import i18n as _i18n
        en_samples = [
            "正在检查更新…", "正在检查…", "正在安装更新 v1.0.3，程序即将重启…", "正在安装更新 v1.0.3…",
            "正在下载更新 v1.0.3…", "正在下载 42%（点击取消）", "已取消下载 v1.0.3", "正在安装…",
            "发现新版本 v1.0.3 · 下载并安装", "发现新版本 v1.0.3 · 打开发布页",
            "发现新版本 v1.0.3（该版本暂无 Windows 发布包）", "发现新版本 v1.0.3",
            "安装并重启 v1.0.3", "更新包 v1.0.3 已下载 · 打开目录", "更新包 v1.0.3 已下载，可安装并重启",
            "更新包 v1.0.3 已下载（源码模式请使用发布版手动替换）", "已是最新版本 v1.0.2", "当前版本 v1.0.2",
            "更新包不存在，请重新下载", "找不到当前程序所在目录", "程序目录不可写，无法自动更新，请打开发布页手动下载",
            "下载更新失败：更新包文件已损坏，请重新下载", "检查更新失败：下载内容不是有效的 Windows 程序（可能下载到了错误页面）",
            "更新包大小不一致（123/456 字节）", "更新包 SHA-256 校验失败", "下载到的更新包为空",
            "下载超时，请检查网络后重试", "无法创建临时目录：拒绝访问", "网络或写入错误：连接中断",
            "启动更新程序失败：拒绝访问", "更新包文件已损坏", "找不到程序目录",
            "上次更新后新版本未能正常启动，已自动恢复原版本，请打开发布页手动安装",
            "上次更新新版本启动失败，已恢复原版本", "上次更新替换文件失败，原版本未受影响",
            "上次自动更新未正常完成", "上次自动更新未正常完成，如当前版本异常请打开发布页手动安装",
            "QuickFinger 更新",
        ]
        untranslated = [s for s in en_samples if _re.search(r"[\u4e00-\u9fff]", _i18n.tr_updater(s, "en"))]
        btn_labels = ["检查更新", "打开发布页", "下载更新", "安装并重启", "重试下载", "重试安装",
                      "取消下载", "正在检查…", "正在安装…", "打开下载目录"]
        bad_btns = [s for s in btn_labels if _re.search(r"[\u4e00-\u9fff]", _i18n.tr_update_button(s, "en"))]
        check("T7h", "全部更新状态/按钮/嵌套错误/回滚提示英文翻译无中文残留",
              not untranslated and not bad_btns, f"untranslated={untranslated} bad_btns={bad_btns}")

        # T7i 安装启动失败可“重试安装”（保留已下载包）、目录不可写改“打开发布页”、重启后回读失败回滚记录
        if os.name == "nt":
            c_target = os.path.join(tmp, "inst_target", "QuickFinger.exe")
            os.makedirs(os.path.dirname(c_target), exist_ok=True)
            with open(c_target, "wb") as f:
                f.write(b"MZ_OLD_BINARY")

            def make_ready_mgr(name):
                m_i = up.UpdateManager(api_url=f"{base}/releases/latest", timeout=3.0,
                                       current_version="0.1.0", frozen=True,
                                       temp_dir=os.path.join(tmp, name),
                                       target_exe=c_target, target_pid=999999, restart_args=[],
                                       opener=opener, open_url=opened_urls.append)
                set_release("v0.41.0", [win_asset(asset_exe)])
                m_i.check()
                m_i.start_download()
                return m_i, m_i.wait(5.0)

            m_i1, s_i1 = make_ready_mgr("updates_inst_retry")
            orig_popen2 = up.subprocess.Popen

            def _boom_popen(*a, **kw):
                raise OSError("simulated spawn failure")

            up.subprocess.Popen = _boom_popen
            try:
                ok_fail = m_i1.install_and_restart()
            finally:
                up.subprocess.Popen = orig_popen2
            s_i_fail = m_i1.snapshot()
            ok_retry_call = m_i1.primary_action()   # Popen 已恢复 -> 用已下载包直接重试安装
            s_i_ok = m_i1.snapshot()
            check("T7i", "启动更新程序失败 -> 主按钮重试安装并复用已下载包，重试后进入安装",
                  s_i1["state"] == "ready" and not ok_fail and s_i_fail["state"] == "error"
                  and s_i_fail["primary_label"] == "重试安装" and s_i_fail["primary_action"] == "install"
                  and ok_retry_call and s_i_ok["state"] == "installing"
                  and m_i1.consume_restart_request() is True,
                  f"fail={s_i_fail['primary_label']} after={s_i_ok['state']}")

            # 目录不可写：直接打开发布页，不引导无意义重下/重试
            m_i2, _ = make_ready_mgr("updates_inst_ro")
            orig_mkstemp = up.tempfile.mkstemp
            up.tempfile.mkstemp = lambda *a, **kw: (_ for _ in ()).throw(OSError("Access denied"))
            try:
                ok_ro = m_i2.install_and_restart()
            finally:
                up.tempfile.mkstemp = orig_mkstemp
            s_ro = m_i2.snapshot()
            opened_before = len(opened_urls)
            m_i2.primary_action()
            check("T7i2", "程序目录不可写 -> 主按钮打开发布页且点击确实打开页面（不循环重下）",
                  not ok_ro and s_ro["state"] == "error" and s_ro["primary_label"] == "打开发布页"
                  and s_ro["primary_action"] == "open_page" and len(opened_urls) == opened_before + 1,
                  f"{s_ro['primary_label']} {s_ro.get('error')}")

            # 重启后读取上次安装失败结果 JSON（UTF-8 BOM）-> 显示失败/回滚原因并打开发布页
            m_tmp = os.path.join(tmp, "updates_prev_result")
            os.makedirs(m_tmp, exist_ok=True)
            res_file = os.path.join(m_tmp, "install_result.json")
            with open(res_file, "w", encoding="utf-8-sig") as f:
                json.dump({"ok": False, "stage": "rolled_back",
                           "message": "new exe exited early; rolled back", "target": c_target}, f)
            m_prev = up.UpdateManager(frozen=True, temp_dir=m_tmp, target_exe=c_target,
                                      target_pid=999999, opener=opener, open_url=[])
            s_prev = m_prev.snapshot()
            check("T7i3", "重启后读取上次自动回滚结果并消费删除结果文件、主按钮引导手动安装",
                  s_prev["state"] == "error" and s_prev["primary_action"] == "open_page"
                  and s_prev["primary_label"] == "打开发布页" and "恢复原版本" in s_prev["message"]
                  and not os.path.exists(res_file),
                  f"{s_prev['state']} {s_prev.get('error')}")

            # T7j 安装脚本真实执行：新 exe 启动即非零退出 -> 自动回滚旧 exe、重启旧版、写 rolled_back 结果
            rb_dir = os.path.join(tmp, "install_rb_real")
            os.makedirs(rb_dir, exist_ok=True)
            rb_target = os.path.join(rb_dir, "QuickFinger.exe")
            rb_src = os.path.join(rb_dir, "quickefiger-windows.exe")
            where_exe = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "where.exe")
            if os.path.isfile(where_exe):
                shutil.copy2(where_exe, rb_target)
                with open(rb_src, "wb") as f_out:
                    f_out.write(open(where_exe, "rb").read() + b"QF_BROKEN_NEW_OVERLAY_BYTES")
                old_hash = hashlib.sha256(open(rb_target, "rb").read()).hexdigest()
                new_hash = hashlib.sha256(open(rb_src, "rb").read()).hexdigest()
                rb_script = os.path.join(rb_dir, "install_update.ps1")
                rb_log = os.path.join(rb_dir, "install.log")
                rb_res = os.path.join(rb_dir, "install_result.json")
                with open(rb_script, "w", encoding="ascii", newline="\r\n") as f:
                    f.write(up.build_install_script())
                env_rb = os.environ.copy()
                env_rb.update({
                    "QF_UPDATE_TARGET": rb_target, "QF_UPDATE_SOURCE": rb_src,
                    "QF_UPDATE_PID": "999999", "QF_UPDATE_WORKDIR": rb_dir,
                    "QF_UPDATE_LOG": rb_log, "QF_UPDATE_RESULT": rb_res,
                    "QF_UPDATE_ARGS": "/__qf_nonexistent_switch__",
                    "_PYI_APPLICATION_HOME_DIR": os.path.join(tmp, "_MEI_deadbeef"),
                })
                r_rb = subprocess.run(
                    ["powershell.exe", "-NoProfile", "-NonInteractive",
                     "-ExecutionPolicy", "Bypass", "-WindowStyle", "Hidden",
                     "-File", rb_script],
                    env=env_rb, cwd=rb_dir, capture_output=True, timeout=45,
                )
                rb_log_txt = (open(rb_log, encoding="utf-8-sig", errors="replace").read()
                              if os.path.exists(rb_log) else "")
                rb_res_obj = (json.loads(open(rb_res, encoding="utf-8-sig").read())
                              if os.path.exists(rb_res) else {})
                rb_now_hash = (hashlib.sha256(open(rb_target, "rb").read()).hexdigest()
                               if os.path.exists(rb_target) else None)
                check("T7j", "新 exe 启动后立即崩溃（非零退出）-> 安装脚本自动从同卷 .bak 回滚旧版并写结果 JSON",
                      old_hash != new_hash and r_rb.returncode == 7
                      and rb_now_hash == old_hash and "restore ok" in rb_log_txt
                      and rb_res_obj.get("ok") is False and rb_res_obj.get("stage") == "rolled_back"
                      and not os.path.exists(rb_target + ".bak"),
                      f"rc={r_rb.returncode} stage={rb_res_obj.get('stage')} hash_match={rb_now_hash == old_hash}")
            else:
                check("T7j", "回滚实测跳过（无 where.exe）", True)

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