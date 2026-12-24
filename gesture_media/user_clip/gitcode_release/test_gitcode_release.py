# -*- coding: utf-8 -*-
"""GitCode Release 发布脚本测试：publish_gitcode_release.py + 与客户端更新器 updater.py 的联通。

G1 首次发布：自动建 tag → 建 Release（latest）→ 上传附件 → 匿名下载校验哈希
G2 重复发布：已存在 Release 时 PATCH 更新说明，删除旧附件并重传新文件
G3 --keep-existing：同名附件已存在时保留不重传，校验一致仍通过
G4 已有附件但接口未返回附件 id：跳过重传，内容一致时校验通过
G5 已有附件但内容与本地不一致且无法删除：报错并提示手动删除
G6 匿名下载内容被破坏（哈希不一致）→ 发布校验失败
G7 GitCode 上 tag 已存在时不再重复创建 tag
G8 显式 ref 建 tag 失败不回退 main（防标签指错提交）/ ref=None 才用 main / 已有 tag 指向不符报错 / --sync-tag
G9 缺少令牌 / 缺文件 / 空文件 / 缺少 quickefiger-windows.exe → 明确报错
G10 与客户端更新器联通：updater.parse_gitcode_releases 解析发布结果并下载到同一份 exe
G11 --verify-only：匿名校验通过；缺 Release / 预发布 / 非 exe 内容 / 哈希不一致 → 报错
G12 CLI：--body-file、成功/失败退出码；仓库级 URL 对 owner 中的 / 做 %2F 编码

全部使用本机回环地址上的假 GitCode OpenAPI v5 服务（ThreadingHTTPServer），不访问外网，纯标准库。
"""

import hashlib
import io
import json
import os
import shutil
import sys
import tempfile
import threading
import urllib.error
import urllib.parse
import urllib.request
from contextlib import redirect_stderr, redirect_stdout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))
ROOT = os.path.join(REPO, "mediapipe_demo")
sys.path.insert(0, ROOT)
os.chdir(ROOT)

import publish_gitcode_release as pub  # noqa: E402
import updater  # noqa: E402

FAILS = []
OWNER = "2401_87326531"
REPO_NAME = "QuickFinger"
TOKEN = "test-token"
GOOD_SHA = "a" * 40


def check(tid, name, ok, detail=""):
    print(f"  {'PASS' if ok else 'FAIL'} {tid} {name}" + (f" | {detail}" if detail else ""))
    if not ok:
        FAILS.append(f"{tid} {name}")


def _json_bytes(obj):
    return json.dumps(obj, ensure_ascii=False).encode("utf-8")


class FakeState:
    """假 GitCode 服务端状态：只实现 publish_gitcode_release.py 用到的接口。"""

    def __init__(self):
        self.lock = threading.Lock()
        self.expect_token = TOKEN
        self.valid_refs = {"main", GOOD_SHA, "b" * 40}
        self.tags = {}            # name -> {"name", "message", "commit": {"sha": refs}}
        self.releases = {}        # tag -> release dict
        self.blobs = {}           # (tag, name) -> bytes
        self.pending = {}         # upload_id -> (tag, name)
        self.next_upload = 1
        self.next_asset_id = 1
        self.tag_failing_refs = set()
        self.last_tag_refs = None
        self.strip_asset_ids = False
        self.corrupt_names = set()
        self.counts = {"create_tag": 0, "create_release": 0, "patch": 0, "delete": 0, "upload": 0}


class FakeHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    state = None

    def log_message(self, fmt, *args):
        pass

    # ---------- 基础响应 ----------
    def _send(self, code, data=b"", ctype="application/json; charset=utf-8"):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Connection", "close")
        self.end_headers()
        if data:
            self.wfile.write(data)

    def _json(self, code, obj):
        self._send(code, _json_bytes(obj))

    def _err(self, code, message):
        self._json(code, {"error_code": code, "error_message": message})

    def _origin(self):
        return f"http://127.0.0.1:{self.server.server_address[1]}"

    def _body(self):
        length = int(self.headers.get("Content-Length") or 0)
        return self.rfile.read(length) if length > 0 else b""

    def _public_release(self, rel):
        out = dict(rel)
        assets = []
        for asset in rel.get("assets") or []:
            item = {"name": asset["name"], "type": asset.get("type", "application/octet-stream"),
                    "browser_download_url": asset["browser_download_url"]}
            if not self.state.strip_asset_ids:
                item["id"] = asset["id"]
            assets.append(item)
        out["assets"] = assets
        return out

    # ---------- 路由 ----------
    def do_GET(self):
        self._route("GET")

    def do_POST(self):
        self._route("POST")

    def do_PATCH(self):
        self._route("PATCH")

    def do_PUT(self):
        self._route("PUT")

    def do_DELETE(self):
        self._route("DELETE")

    def _route(self, method):
        st = self.state
        parsed = urllib.parse.urlsplit(self.path)
        path = parsed.path
        qs = urllib.parse.parse_qs(parsed.query)
        prefix = f"/api/v5/repos/{OWNER}/{REPO_NAME}"
        with st.lock:
            if path.startswith("/obs/") and method == "PUT":
                self._upload(path[len("/obs/"):])
                return
            if path.startswith("/download/") and method == "GET":
                self._download(path[len("/download/"):])
                return
            if not path.startswith(prefix):
                self._err(404, "route not found")
                return
            rest = path[len(prefix):]
            needs_auth = (
                (rest == "/tags" and method == "POST")
                or (rest == "/releases" and method == "POST")
                or (rest.startswith("/releases/")
                    and (method in ("PATCH", "DELETE") or rest.endswith("/upload_url")))
            )
            if needs_auth and not self._need_token(qs):
                return
            if rest == "/tags":
                if method == "GET":
                    self._json(201, list(st.tags.values()))
                elif method == "POST":
                    self._create_tag()
                else:
                    self._err(405, "method not allowed")
                return
            if rest == "/releases":
                if method == "POST":
                    self._create_release()
                elif method == "GET":
                    self._json(200, [self._public_release(r) for r in st.releases.values()])
                else:
                    self._err(405, "method not allowed")
                return
            if rest.startswith("/releases/"):
                tail = rest[len("/releases/"):]
                parts = [urllib.parse.unquote(p) for p in tail.split("/") if p != ""]
                tag = parts[0] if parts else ""
                if len(parts) == 1 and method == "GET":
                    rel = st.releases.get(tag)
                    if rel is None:
                        self._err(404, "404 Release Not Found")
                    else:
                        self._json(200, self._public_release(rel))
                    return
                if len(parts) == 1 and method == "PATCH":
                    self._patch_release(tag)
                    return
                if len(parts) == 2 and parts[1] == "upload_url" and method == "GET":
                    self._upload_url(tag, qs)
                    return
                if len(parts) == 3 and parts[1] == "attach_files" and method == "DELETE":
                    self._delete_asset(tag, parts[2])
                    return
            self._err(404, "route not found")

    # ---------- 各接口 ----------
    def _need_token(self, qs):
        token = (qs.get("access_token") or [None])[0] or self.headers.get("PRIVATE-TOKEN")
        if token != self.state.expect_token:
            self._err(401, "unauthorized")
            return False
        return True

    def _create_tag(self):
        body = json.loads(self._body().decode("utf-8"))
        st = self.state
        st.counts["create_tag"] += 1
        refs = str(body.get("refs") or "")
        st.last_tag_refs = refs
        tag = str(body.get("tag_name") or "")
        if not tag or not refs:
            self._err(400, "参数 tag_name / refs 不能为空")
            return
        if refs in st.tag_failing_refs or refs not in st.valid_refs:
            self._err(400, f"refs {refs} not found")
            return
        if tag in st.tags:
            self._err(409, "标签已存在")
            return
        st.tags[tag] = {
            "name": tag,
            "message": str(body.get("tag_message") or ""),
            "commit": {"sha": refs if refs != "main" else GOOD_SHA},
            "tagger": None,
        }
        self._json(201, st.tags[tag])

    def _create_release(self):
        body = json.loads(self._body().decode("utf-8"))
        st = self.state
        st.counts["create_release"] += 1
        tag = str(body.get("tag_name") or "")
        if tag not in st.tags:
            self._err(400, f"tag {tag} not found")
            return
        if tag in st.releases:
            self._err(409, "Release 已存在")
            return
        st.releases[tag] = {
            "tag_name": tag,
            "target_commitish": "main",
            "prerelease": str(body.get("release_status") or "") == "pre",
            "name": str(body.get("name") or tag),
            "body": str(body.get("body") or ""),
            "author": {"id": "1", "login": "tester", "name": "tester"},
            "created_at": "2026-12-24T10:00:00+08:00",
            "assets": [],
            "release_status": str(body.get("release_status") or "latest"),
        }
        self._json(201, self._public_release(st.releases[tag]))

    def _patch_release(self, tag):
        body = json.loads(self._body().decode("utf-8"))
        st = self.state
        st.counts["patch"] += 1
        rel = st.releases.get(tag)
        if rel is None:
            self._err(404, "Release 不存在")
            return
        rel["name"] = str(body.get("name") or rel["name"])
        rel["body"] = str(body.get("body") or "")
        rel["release_status"] = str(body.get("release_status") or rel["release_status"])
        rel["prerelease"] = rel["release_status"] == "pre"
        self._json(200, self._public_release(rel))

    def _upload_url(self, tag, qs):
        st = self.state
        if tag not in st.releases:
            self._err(404, "Release 不存在")
            return
        file_name = (qs.get("file_name") or [""])[0]
        if not file_name:
            self._err(400, "file_name 不能为空")
            return
        uid = str(st.next_upload)
        st.next_upload += 1
        st.pending[uid] = (tag, file_name)
        self._json(200, {
            "url": f"{self._origin()}/obs/{uid}",
            "headers": {
                "Content-Type": "application/octet-stream",
                "x-obs-meta-project-id": "proj-1",
                "X-Upload-Auth": "up-ok",
            },
        })

    def _upload(self, uid):
        st = self.state
        if self.headers.get("X-Upload-Auth") != "up-ok" or self.headers.get("x-obs-meta-project-id") != "proj-1":
            self._send(403, b"missing upload headers")
            return
        if uid not in st.pending:
            self._send(404, b"upload id not found")
            return
        tag, name = st.pending.pop(uid)
        data = self._body()
        if name in st.corrupt_names:
            data = b"MZ" + b"corrupted-" + b"X" * 40
        st.counts["upload"] += 1
        st.blobs[(tag, name)] = data
        rel = st.releases[tag]
        rel["assets"] = [a for a in rel["assets"] if a["name"] != name]
        rel["assets"].append({
            "name": name,
            "type": "application/octet-stream",
            "id": st.next_asset_id,
            "browser_download_url": f"{self._origin()}/download/{urllib.parse.quote(tag)}/{urllib.parse.quote(name)}",
        })
        st.next_asset_id += 1
        self._send(200, b"")

    def _delete_asset(self, tag, attach_id):
        st = self.state
        st.counts["delete"] += 1
        rel = st.releases.get(tag)
        if rel is None:
            self._err(404, "Release 不存在")
            return
        remain = [a for a in rel["assets"] if str(a["id"]) != str(attach_id)]
        if len(remain) == len(rel["assets"]):
            self._err(404, "附件不存在")
            return
        for a in rel["assets"]:
            if str(a["id"]) == str(attach_id):
                st.blobs.pop((tag, a["name"]), None)
        rel["assets"] = remain
        self._send(204, b"")

    def _download(self, tail):
        st = self.state
        parts = [urllib.parse.unquote(p) for p in tail.split("/") if p != ""]
        if len(parts) != 2:
            self._send(404, b"not found", "text/plain")
            return
        tag, name = parts
        data = st.blobs.get((tag, name))
        if data is None:
            self._send(404, b"not found", "text/plain")
            return
        self._send(200, data, "application/octet-stream")


class FakeServer:
    def __init__(self):
        self.state = FakeState()
        handler = type("BoundFakeHandler", (FakeHandler,), {"state": self.state})
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.httpd.daemon_threads = True
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    @property
    def api_base(self):
        return f"http://127.0.0.1:{self.httpd.server_address[1]}/api/v5"

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=5)


def write_file(path, data):
    with open(path, "wb") as fh:
        fh.write(data)


def make_files(tmp, exe_tag="1", setup_tag="1"):
    exe = os.path.join(tmp, "quickefiger-windows.exe")
    setup = os.path.join(tmp, "QuickFinger-Setup-v0.0.4.exe")
    write_file(exe, b"MZ" + f"exe-bytes-{exe_tag}-".encode() * 30)
    write_file(setup, b"MZ" + f"setup-bytes-{setup_tag}-".encode() * 20)
    return exe, setup


def sha_of(path):
    with open(path, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()


def quiet(*_a, **_k):
    pass


def call_publish(srv, tmp, **overrides):
    kwargs = dict(
        tag="v0.0.4", title="v0.0.4", body="release notes",
        files=[os.path.join(tmp, "*.exe")],
        owner=OWNER, repo=REPO_NAME, api_base=srv.api_base, token=TOKEN,
        ref=GOOD_SHA, log=quiet,
    )
    kwargs.update(overrides)
    return pub.publish_release(**kwargs)


def expect_error(fn, *needles):
    """调用 fn() 必须抛出 PublishError，且消息包含 needles 中任一关键词。"""
    try:
        fn()
    except pub.PublishError as exc:
        msg = str(exc)
        return all(n in msg for n in needles), msg
    return False, "没有抛出 PublishError"


def main():
    tmp_root = tempfile.mkdtemp(prefix="qf_gitcode_release_")
    try:
        # ---------- G1 首次发布 ----------
        print("== G1 首次发布：建 tag → 建 Release → 上传 → 匿名哈希校验 ==")
        with FakeServer() as srv, tempfile.TemporaryDirectory(dir=tmp_root) as tmp:
            exe, setup = make_files(tmp)
            res = call_publish(srv, tmp)
            st = srv.state
            rel = st.releases.get("v0.0.4") or {}
            check("G1a", "首次发布自动建 tag 并标记 tag_created/created",
                  res["tag_created"] is True and res["release_action"] == "created"
                  and st.tags["v0.0.4"]["commit"]["sha"] == GOOD_SHA
                  and st.counts["create_tag"] == 1, f"{res['tag_created']} {res['release_action']}")
            check("G1b", "Release 为正式版（release_status=latest、prerelease=False）且带标题说明",
                  rel.get("release_status") == "latest" and rel.get("prerelease") is False
                  and rel.get("name") == "v0.0.4" and rel.get("body") == "release notes")
            check("G1c", "两个 exe 都上传成功且服务端字节与本地一致",
                  st.counts["upload"] == 2
                  and st.blobs.get(("v0.0.4", os.path.basename(exe))) == open(exe, "rb").read()
                  and st.blobs.get(("v0.0.4", os.path.basename(setup))) == open(setup, "rb").read())
            by_name = {a["name"]: a for a in res["assets"]}
            check("G1d", "发布校验返回的 sha256/大小与本地一致，release_url 正确",
                  set(by_name) == {os.path.basename(exe), os.path.basename(setup)}
                  and by_name[os.path.basename(exe)]["sha256"] == sha_of(exe)
                  and by_name[os.path.basename(setup)]["sha256"] == sha_of(setup)
                  and res["release_url"] == f"https://gitcode.com/{OWNER}/{REPO_NAME}/releases/tag/v0.0.4",
                  res["release_url"])

        # ---------- G2 重复发布 ----------
        print("== G2 重复发布：PATCH 更新说明 + 删除旧附件重传新文件 ==")
        with FakeServer() as srv, tempfile.TemporaryDirectory(dir=tmp_root) as tmp:
            exe, setup = make_files(tmp, "1", "1")
            call_publish(srv, tmp)
            make_files(tmp, "2", "2")
            res = call_publish(srv, tmp, body="notes v2")
            st = srv.state
            rel = st.releases["v0.0.4"]
            check("G2a", "第二次发布走更新流程（updated + PATCH 更新说明）",
                  res["tag_created"] is False and res["release_action"] == "updated"
                  and st.counts["patch"] == 1 and st.counts["create_release"] == 1
                  and rel["body"] == "notes v2")
            check("G2b", "旧附件被删除并重传为新内容（删除 2 次、上传共 4 次）",
                  st.counts["delete"] == 2 and st.counts["upload"] == 4
                  and st.blobs[("v0.0.4", os.path.basename(exe))] == open(exe, "rb").read()
                  and st.blobs[("v0.0.4", os.path.basename(setup))] == open(setup, "rb").read())
            by_name = {a["name"]: a for a in res["assets"]}
            check("G2c", "重传后校验返回新文件哈希",
                  by_name[os.path.basename(exe)]["sha256"] == sha_of(exe)
                  and by_name[os.path.basename(setup)]["sha256"] == sha_of(setup))

        # ---------- G3 keep_existing ----------
        print("== G3 --keep-existing：保留已有附件不重传 ==")
        with FakeServer() as srv, tempfile.TemporaryDirectory(dir=tmp_root) as tmp:
            make_files(tmp)
            call_publish(srv, tmp)
            res = call_publish(srv, tmp, keep_existing=True)
            st = srv.state
            check("G3a", "keep_existing 不删不传，哈希校验仍通过",
                  st.counts["upload"] == 2 and st.counts["delete"] == 0
                  and res["release_action"] == "updated" and len(res["assets"]) == 2)

        # ---------- G4 附件无 id ----------
        print("== G4 接口未返回附件 id：跳过重传，内容一致时校验通过 ==")
        with FakeServer() as srv, tempfile.TemporaryDirectory(dir=tmp_root) as tmp:
            srv.state.strip_asset_ids = True
            make_files(tmp)
            call_publish(srv, tmp)
            res = call_publish(srv, tmp)
            st = srv.state
            check("G4a", "无附件 id 时不删除不重传，继续用下载哈希校验通过",
                  st.counts["upload"] == 2 and st.counts["delete"] == 0 and len(res["assets"]) == 2)

        # ---------- G5 无 id 且不一致 ----------
        print("== G5 已有附件无 id 且内容不一致：报错并提示手动删除 ==")
        with FakeServer() as srv, tempfile.TemporaryDirectory(dir=tmp_root) as tmp:
            srv.state.strip_asset_ids = True
            make_files(tmp)
            call_publish(srv, tmp)
            make_files(tmp, "9", "9")
            ok, msg = expect_error(lambda: call_publish(srv, tmp), "不一致", "手动删除")
            check("G5a", "哈希不一致时报错并给出人工处理提示，未再上传",
                  ok and srv.state.counts["upload"] == 2, msg[:90])

        # ---------- G6 下载内容被破坏 ----------
        print("== G6 匿名下载内容被破坏：发布校验失败 ==")
        with FakeServer() as srv, tempfile.TemporaryDirectory(dir=tmp_root) as tmp:
            srv.state.corrupt_names.add("QuickFinger-Setup-v0.0.4.exe")
            make_files(tmp)
            ok, msg = expect_error(lambda: call_publish(srv, tmp), "不一致")
            check("G6a", "下载校验发现附件内容与本地不一致 → PublishError", ok, msg[:90])

        # ---------- G7 tag 已存在 ----------
        print("== G7 GitCode 上 tag 已存在：不重复建 tag ==")
        with FakeServer() as srv, tempfile.TemporaryDirectory(dir=tmp_root) as tmp:
            srv.state.tags["v0.0.4"] = {"name": "v0.0.4", "message": "old",
                                        "commit": {"sha": GOOD_SHA}, "tagger": None}
            make_files(tmp)
            res = call_publish(srv, tmp)
            check("G7a", "tag 已存在时跳过 POST /tags 且发布成功",
                  res["tag_created"] is False and srv.state.counts["create_tag"] == 0
                  and "v0.0.4" in srv.state.releases)

        # ---------- G8 建 tag 失败 / 防 tag 指向错误源码 / --sync-tag ----------
        print("== G8 建 tag 失败防回退 main / 已有 tag 指向校验 / --sync-tag ==")
        with FakeServer() as srv, tempfile.TemporaryDirectory(dir=tmp_root) as tmp:
            # 只让显式传入的 GOOD_SHA 建 tag 失败，main 是可用的：新逻辑绝不能悄悄回退 main
            srv.state.tag_failing_refs = {GOOD_SHA}
            make_files(tmp)
            ok, msg = expect_error(lambda: call_publish(srv, tmp), "创建标签", "镜像")
            check("G8a", "显式 ref 建 tag 失败时不回退 main，报错且不创建 Release",
                  ok and "v0.0.4" not in srv.state.releases and "v0.0.4" not in srv.state.tags
                  and srv.state.counts["create_tag"] == 1, msg[:90])

            # 未显式指定 ref 时才允许使用默认分支 main 建 tag
            srv.state.tag_failing_refs = set()
            res = call_publish(srv, tmp, ref=None)
            check("G8b", "未指定 ref 时默认在 main 上创建 tag",
                  res["tag_created"] is True and srv.state.last_tag_refs == "main")

        with FakeServer() as srv, tempfile.TemporaryDirectory(dir=tmp_root) as tmp:
            make_files(tmp)
            # 已有同名 tag 指向另一个提交：拒绝把新二进制挂到旧源码标签下
            srv.state.tags["v0.0.4"] = {"name": "v0.0.4", "message": "wrong",
                                        "commit": {"sha": "c" * 40}, "tagger": None}
            ok, msg = expect_error(lambda: call_publish(srv, tmp), "不一致")
            check("G8c", "同名 tag 已存在但 commit 与 ref 不一致时报错，不创建 Release",
                  ok and "v0.0.4" not in srv.state.releases, msg[:90])

        with FakeServer() as srv, tempfile.TemporaryDirectory(dir=tmp_root) as tmp:
            make_files(tmp)
            push_calls = []
            orig_push = pub.sync_tag_ref

            def fake_push(owner, repo, tag, token, ref=None, git_username="oauth2", cwd=None):
                push_calls.append((tag, ref))
                srv.state.tags[tag] = {"name": tag, "message": tag,
                                       "commit": {"sha": ref}, "tagger": None}
                return True, "ok"

            pub.sync_tag_ref = fake_push
            try:
                res = call_publish(srv, tmp, sync_tag=True)
            finally:
                pub.sync_tag_ref = orig_push
            check("G8d", "--sync-tag 在 GitCode 缺 tag 时先推送真实 tag 引用再建 Release",
                  res["tag_created"] is False and push_calls == [("v0.0.4", GOOD_SHA)]
                  and srv.state.tags["v0.0.4"]["commit"]["sha"] == GOOD_SHA
                  and "v0.0.4" in srv.state.releases, f"push_calls={push_calls}")

        # ---------- G9 入参/令牌校验 ----------
        print("== G9 缺少令牌 / 缺文件 / 空文件 / 缺少必需附件 ==")
        with FakeServer() as srv, tempfile.TemporaryDirectory(dir=tmp_root) as tmp:
            exe, setup = make_files(tmp)
            old_env = os.environ.pop("GITCODE_TOKEN", None)
            try:
                ok, msg = expect_error(lambda: call_publish(srv, tmp, token=None), "GITCODE_TOKEN")
                check("G9a", "没有令牌时报错提示设置 GITCODE_TOKEN", ok, msg[:70])
            finally:
                if old_env is not None:
                    os.environ["GITCODE_TOKEN"] = old_env
            ok, msg = expect_error(lambda: call_publish(srv, tmp, files=[os.path.join(tmp, "nope-*.exe")]), "未找到")
            check("G9b", "文件通配符没有匹配时报错", ok, msg[:70])
            empty = os.path.join(tmp, "empty.exe")
            write_file(empty, b"")
            ok, msg = expect_error(lambda: call_publish(srv, tmp, files=[empty]), "空")
            check("G9c", "0 字节文件被拒绝", ok, msg[:70])
            ok, msg = expect_error(lambda: call_publish(srv, tmp, files=[setup]), "quickefiger-windows.exe")
            check("G9d", "缺少 quickefiger-windows.exe 时报错（更新器依赖它）", ok, msg[:80])
            ok, msg = expect_error(lambda: call_publish(srv, tmp, files=[exe, setup], token="wrong-token"), "401", "unauthorized")
            check("G9e", "令牌错误时透出 GitCode 401 错误信息", ok, msg[:70])
            check("G9f", "以上失败都没有在服务端留下 Release", srv.state.releases == {})

        # ---------- G10 与更新器联通 ----------
        print("== G10 与客户端更新器 updater.py 联通 ==")
        with FakeServer() as srv, tempfile.TemporaryDirectory(dir=tmp_root) as tmp:
            exe, setup = make_files(tmp)
            call_publish(srv, tmp)
            list_url = f"{srv.api_base}/repos/{OWNER}/{REPO_NAME}/releases?per_page=100"
            req = urllib.request.Request(list_url, headers={"User-Agent": "QuickFinger-test"})
            with urllib.request.urlopen(req, timeout=10) as resp:
                releases_json = json.loads(resp.read().decode("utf-8"))
            info = updater.parse_gitcode_releases(releases_json)
            with urllib.request.urlopen(info.asset_url, timeout=10) as resp:
                downloaded = resp.read()
            check("G10a", "updater.parse_gitcode_releases 能解析发布结果并选中 quickefiger-windows.exe",
                  info.version == "0.0.4" and info.tag == "v0.0.4"
                  and info.asset_name == "quickefiger-windows.exe"
                  and info.html_url == f"https://gitcode.com/{OWNER}/{REPO_NAME}/releases/tag/v0.0.4",
                  f"version={info.version} asset={info.asset_name}")
            check("G10b", "按更新器给出的 asset_url 匿名下载得到同一份 exe，且判定比 0.0.3 新",
                  downloaded == open(exe, "rb").read()
                  and updater.is_newer_version(info.version, "0.0.3")
                  and len(info.notes) == len("release notes"))

        # ---------- G11 verify-only ----------
        print("== G11 --verify-only 匿名只读校验 ==")
        with FakeServer() as srv, tempfile.TemporaryDirectory(dir=tmp_root) as tmp:
            ok, msg = expect_error(lambda: pub.verify_release(tag="v0.0.4", owner=OWNER, repo=REPO_NAME,
                                                              api_base=srv.api_base, log=quiet), "还没有 Release")
            check("G11a", "尚未发布时校验失败并说明还没有 Release", ok, msg[:60])
            exe, setup = make_files(tmp)
            call_publish(srv, tmp, tag="v0.0.5", prerelease=True)
            ok, msg = expect_error(lambda: pub.verify_release(tag="v0.0.5", owner=OWNER, repo=REPO_NAME,
                                                              api_base=srv.api_base, log=quiet), "预发布")
            check("G11b", "预发布 Release 校验不通过（客户端会跳过 pre）", ok, msg[:70])
            call_publish(srv, tmp, tag="v0.0.4")
            res = pub.verify_release(tag="v0.0.4", owner=OWNER, repo=REPO_NAME, api_base=srv.api_base,
                                     expected_files=[exe, setup], log=quiet)
            check("G11c", "可匿名校验通过与本地文件逐字节一致",
                  len(res["assets"]) == 2 and res["release_status"] == "latest"
                  and {a["name"]: a["sha256"] for a in res["assets"]}[os.path.basename(exe)] == sha_of(exe))
            # 匿名校验不需要任何令牌
            old_env = os.environ.pop("GITCODE_TOKEN", None)
            try:
                res2 = pub.verify_release(tag="v0.0.4", owner=OWNER, repo=REPO_NAME, api_base=srv.api_base, log=quiet)
                check("G11d", "没有 GITCODE_TOKEN 也能匿名校验（只认必需附件 quickefiger-windows.exe）",
                      len(res2["assets"]) == 1 and res2["assets"][0]["name"] == "quickefiger-windows.exe")
            finally:
                if old_env is not None:
                    os.environ["GITCODE_TOKEN"] = old_env
            srv.state.blobs[("v0.0.4", "quickefiger-windows.exe")] = b"<html>please login</html>"
            ok, msg = expect_error(lambda: pub.verify_release(tag="v0.0.4", owner=OWNER, repo=REPO_NAME,
                                                              api_base=srv.api_base, log=quiet), "MZ")
            check("G11e", "附件不是 MZ 开头的 exe（如被换成登录页 HTML）→ 校验失败", ok, msg[:70])
            make_files(tmp, "1", "1")
            srv.state.blobs[("v0.0.4", "quickefiger-windows.exe")] = open(exe, "rb").read()
            make_files(tmp, "7", "7")
            ok, msg = expect_error(lambda: pub.verify_release(
                tag="v0.0.4", owner=OWNER, repo=REPO_NAME, api_base=srv.api_base,
                expected_files=[exe], log=quiet), "不一致")
            check("G11f", "本地文件与线上附件哈希不一致 → 校验失败", ok, msg[:70])

        # ---------- G12 CLI 与 URL 编码 ----------
        print("== G12 CLI 参数、退出码与 URL 编码 ==")
        with FakeServer() as srv, tempfile.TemporaryDirectory(dir=tmp_root) as tmp:
            exe, setup = make_files(tmp)
            notes = os.path.join(tmp, "notes.md")
            with open(notes, "w", encoding="utf-8") as fh:
                fh.write("  QuickFinger v0.0.4\n\n- 自测用发布说明\n")
            out, err = io.StringIO(), io.StringIO()
            with redirect_stdout(out), redirect_stderr(err):
                code = pub.main([
                    "--tag", "v0.0.4", "--body-file", notes,
                    "--files", os.path.join(tmp, "*.exe"),
                    "--ref", "b" * 40, "--owner", OWNER, "--repo", REPO_NAME,
                    "--api-base", srv.api_base, "--token", TOKEN,
                ])
            check("G12a", "CLI 成功返回 0，--body-file 去首尾空白后写入 Release 说明",
                  code == 0 and srv.state.releases["v0.0.4"]["body"] == "QuickFinger v0.0.4\n\n- 自测用发布说明"
                  and "校验通过" in out.getvalue(), out.getvalue().splitlines()[-1] if out.getvalue() else "")
            err = io.StringIO()
            out = io.StringIO()
            with redirect_stdout(out), redirect_stderr(err):
                code_fail = pub.main(["--tag", "v0.0.9", "--files", os.path.join(tmp, "*.exe"),
                                      "--api-base", srv.api_base, "--token", "bad"])
                code_verify_fail = pub.main(["--verify-only", "--tag", "v9.9.9",
                                             "--api-base", srv.api_base])
            check("G12b", "CLI 失败（令牌错误 / 校验不存在 tag）返回非 0 且 stderr 带 ERROR",
                  code_fail == 1 and code_verify_fail == 1
                  and err.getvalue().count("ERROR:") == 2 and "v0.0.9" not in srv.state.releases)
            check("G12c", "owner 含斜杠时按文档编码成 %2F",
                  pub.repo_url("https://api.example.com/api/v5/", "gh_mirrors/co", "repo", "/tags")
                  == "https://api.example.com/api/v5/repos/gh_mirrors%2Fco/repo/tags")
    finally:
        shutil.rmtree(tmp_root, ignore_errors=True)

    print("\n===== 汇总 =====")
    if FAILS:
        print("FAILS:", FAILS)
    else:
        print("FAILS: 无（全部通过）")
    with open(os.path.join(HERE, "test_gitcode_release_result.json"), "w", encoding="utf-8") as fh:
        json.dump({"fails": FAILS}, fh, ensure_ascii=False)
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())