#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把 QuickFinger 发布包发布/校验到 GitCode Releases（只依赖标准库）。

背景：客户端更新器 updater.py 已支持从 GitCode Releases 检查/下载更新，它要求同一个 tag 下
有一个正式版 Release（prerelease=false、release_status!=pre），并且带附件
quickefiger-windows.exe（browser_download_url 需能匿名直接下载到 exe 字节）。

GitCode OpenAPI v5（Gitee 风格）用到的接口：
  GET    /repos/{owner}/{repo}/tags
  POST   /repos/{owner}/{repo}/tags?access_token=...              {refs, tag_name, tag_message}
  GET    /repos/{owner}/{repo}/releases/{tag}
  POST   /repos/{owner}/{repo}/releases?access_token=...          {tag_name, name, body, release_status}
  PATCH  /repos/{owner}/{repo}/releases/{tag}?access_token=...    {name, body, release_status}
  GET    /repos/{owner}/{repo}/releases/{tag}/upload_url?access_token=...&file_name=...
  PUT    <upload_url 返回的 url>（带返回的 headers）
  DELETE /repos/{owner}/{repo}/releases/{tag}/attach_files/{attach_file_id}?access_token=...
  GET    /repos/{owner}/{repo}/releases/{tag}/attach_files/{file_name}/download

用法示例（GitHub Actions release 任务里）：
  python3 mediapipe_demo/publish_gitcode_release.py --tag v0.0.4 \
      --body-file release_notes.md --ref "$GITHUB_SHA" --files release/*.exe

只校验、不发布（GitCode 侧发布校验流水线用，匿名只读、无需令牌）：
  python3 mediapipe_demo/publish_gitcode_release.py --verify-only --tag v0.0.4
"""

from __future__ import annotations

import argparse
import glob as globlib
import hashlib
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request

DEFAULT_OWNER = "2401_87326531"
DEFAULT_REPO = "QuickFinger"
DEFAULT_API_BASE = "https://api.gitcode.com/api/v5"
WEB_BASE = "https://gitcode.com"
DEFAULT_TAG_REF = "main"
TOKEN_ENV = "GITCODE_TOKEN"
USER_AGENT = "QuickFinger-release-publisher"
REQUIRED_ASSETS = ("quickefiger-windows.exe",)
CHUNK = 64 * 1024
API_TIMEOUT = 60.0
UPLOAD_TIMEOUT = 900.0
DOWNLOAD_TIMEOUT = 600.0


class PublishError(RuntimeError):
    """发布/校验失败时抛出的可读错误。"""


def _short(text, limit=300):
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[:limit] + "…"


def _error_message(payload):
    """从 GitCode 错误响应里提取可读信息（兼容 error_message / message / error 字段）。"""
    if isinstance(payload, bytes):
        payload = payload.decode("utf-8", "replace")
    try:
        obj = json.loads(payload)
    except Exception:
        return _short(payload)
    if isinstance(obj, dict):
        for key in ("error_message", "message", "error", "error_code_name"):
            val = obj.get(key)
            if isinstance(val, str) and val.strip():
                code = obj.get("error_code")
                text = val.strip()
                if code is not None and str(code) not in text:
                    text = f"{text}（error_code={code}）"
                return _short(text)
    return _short(payload)


def repo_url(api_base, owner, repo, path=""):
    """拼出仓库级 API 地址；owner 含 /（三段命名空间）时按文档要求编码成 %2F。"""
    base = str(api_base).rstrip("/")
    return (
        f"{base}/repos/{urllib.parse.quote(str(owner), safe='')}"
        f"/{urllib.parse.quote(str(repo), safe='')}{path}"
    )


def web_release_url(owner, repo, tag):
    return f"{WEB_BASE}/{owner}/{repo}/releases/tag/{urllib.parse.quote(str(tag), safe='')}"


def http_request(method, url, *, body=None, headers=None, timeout=API_TIMEOUT):
    """发送 HTTP 请求，返回 (status, body_bytes, headers_lower_dict)；HTTP 错误不抛异常。

    错误信息里不带完整 URL，避免把 ?access_token=... 打进日志。
    """
    req_headers = {"User-Agent": USER_AGENT, "Accept": "application/json, */*"}
    if headers:
        req_headers.update(headers)
    req = urllib.request.Request(url, data=body, method=method.upper(), headers=req_headers)
    host = urllib.parse.urlsplit(url).netloc
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status = int(getattr(resp, "status", 200))
            data = resp.read()
            hdrs = {str(k).lower(): str(v) for k, v in resp.headers.items()}
            return status, data, hdrs
    except urllib.error.HTTPError as exc:
        try:
            data = exc.read()
        except Exception:
            data = b""
        hdrs = {str(k).lower(): str(v) for k, v in (exc.headers.items() if exc.headers else [])}
        return int(exc.code), data, hdrs
    except (urllib.error.URLError, OSError, TimeoutError) as exc:
        raise PublishError(f"网络请求失败（{method.upper()} {host}）：{exc}") from exc


def file_sha256(path):
    """返回本地文件的 (sha256_hex, size)。"""
    hasher = hashlib.sha256()
    size = 0
    with open(path, "rb") as fh:
        while True:
            block = fh.read(CHUNK)
            if not block:
                break
            hasher.update(block)
            size += len(block)
    return hasher.hexdigest(), size


def expand_files(patterns):
    """展开 --files 参数（支持通配符），校验存在、非空、文件名不重复；返回绝对路径列表。"""
    if isinstance(patterns, (str, os.PathLike)):
        patterns = [patterns]
    result, seen, names = [], set(), {}
    for pattern in patterns or []:
        pat = str(pattern)
        matches = sorted(globlib.glob(pat)) if globlib.has_magic(pat) else [pat]
        matches = [m for m in matches if os.path.exists(m)]
        if not matches:
            raise PublishError(f"未找到要发布的文件：{pat}")
        for match in matches:
            if not os.path.isfile(match):
                raise PublishError(f"要发布的路径不是文件：{match}")
            abspath = os.path.abspath(match)
            if abspath in seen:
                continue
            size = os.path.getsize(abspath)
            if size <= 0:
                raise PublishError(f"要发布的文件为空（0 字节）：{abspath}")
            fname = os.path.basename(abspath)
            if fname in names and names[fname] != abspath:
                raise PublishError(f"附件文件名重复：{fname}（{names[fname]} 与 {abspath}）")
            names[fname] = abspath
            seen.add(abspath)
            result.append(abspath)
    if not result:
        raise PublishError("没有可发布的文件")
    return result


def require_assets_check(available_names, required_assets):
    missing = [r for r in (required_assets or []) if r and r not in available_names]
    if missing:
        raise PublishError(
            "缺少客户端更新器需要的附件：" + "、".join(missing)
            + "（updater.py 只认 quickefiger-windows.exe 作为自动更新下载包）"
        )


def _check_exe_head(file_name, head):
    """Windows 可执行文件必须以 MZ 开头；避免把错误页面/占位文件当 exe 发布出去。"""
    if str(file_name).lower().endswith(".exe") and not head.startswith(b"MZ"):
        raise PublishError(
            f"附件 {file_name} 不是有效的 Windows 可执行文件（缺少 MZ 文件头），"
            "可能下载到了错误页面或上传内容损坏"
        )


def _load_body(body, body_file):
    if body_file:
        if not os.path.isfile(body_file):
            raise PublishError(f"发布说明文件不存在：{body_file}")
        with open(body_file, "r", encoding="utf-8") as fh:
            return fh.read().strip()
    return str(body or "").strip()


class GitCodeClient:
    """GitCode Releases OpenAPI v5 的最小客户端。"""

    def __init__(self, owner=DEFAULT_OWNER, repo=DEFAULT_REPO, api_base=DEFAULT_API_BASE,
                 token=None, api_timeout=API_TIMEOUT):
        self.owner = owner
        self.repo = repo
        self.api_base = str(api_base).rstrip("/")
        self.token = (token or "").strip() or None
        self.api_timeout = api_timeout
        self.upload_count = 0
        self.delete_count = 0

    # ---------- 底层 ----------
    def _api(self, method, path, *, params=None, json_body=None, auth=True, timeout=None):
        query = dict(params or {})
        if auth and self.token:
            query["access_token"] = self.token
        url = repo_url(self.api_base, self.owner, self.repo, path)
        if query:
            url += "?" + urllib.parse.urlencode(query)
        body = None
        headers = {}
        if json_body is not None:
            body = json.dumps(json_body, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"
        status, data, _ = http_request(
            method, url, body=body, headers=headers, timeout=timeout or self.api_timeout
        )
        return status, data

    @staticmethod
    def _json(data):
        try:
            return json.loads(data.decode("utf-8"))
        except Exception as exc:
            raise PublishError(f"GitCode 返回了无法解析的响应：{_short(data.decode('utf-8', 'replace'), 160)}") from exc

    # ---------- 标签 ----------
    def list_tags(self, max_pages=5):
        tags = []
        for page in range(1, max_pages + 1):
            status, data = self._api("GET", "/tags", params={"per_page": 100, "page": page}, auth=False)
            if status not in (200, 201):
                raise PublishError(f"查询 GitCode 标签失败（HTTP {status}）：{_error_message(data)}")
            items = self._json(data)
            if not isinstance(items, list):
                raise PublishError("GitCode 标签列表格式异常")
            for item in items:
                if isinstance(item, dict) and item.get("name"):
                    tags.append(str(item["name"]))
            if len(items) < 100:
                break
        return tags

    def get_tag_sha(self, tag, max_pages=5):
        """从 /tags 列表查询某个 tag 当前指向的 commit sha（不单独请求 /tags/{tag} 以免匿名 401）。"""
        target = str(tag)
        for page in range(1, max_pages + 1):
            status, data = self._api("GET", "/tags", params={"per_page": 100, "page": page}, auth=False)
            if status not in (200, 201):
                return None
            items = self._json(data)
            if not isinstance(items, list):
                return None
            for item in items:
                if isinstance(item, dict) and str(item.get("name") or "") == target:
                    commit = item.get("commit")
                    if isinstance(commit, dict):
                        return str(commit.get("sha") or "").strip() or None
                    return None
            if len(items) < 100:
                break
        return None

    def create_tag(self, tag, ref, message=""):
        status, data = self._api(
            "POST", "/tags",
            json_body={"refs": ref, "tag_name": tag, "tag_message": message or tag},
        )
        if 200 <= status < 300:
            return True, ""
        return False, f"HTTP {status} {_error_message(data)}"

    def ensure_tag(self, tag, ref=None, message=""):
        """确保 GitCode 仓库上存在 tag 且指向预期提交。返回 (是否新建, 使用的 ref)。

        显式传入 ref（例如 CI 的 GITHUB_SHA）时绝不回退 main：
        否则会出现二进制是新版、tag 却指向旧提交的历史错位。
        若同名 tag 已存在但指向另一个提交，直接报错而不是把新二进制挂到旧源码标签下。
        """
        existing_sha = self.get_tag_sha(tag)
        if tag in self.list_tags():
            ref_s = str(ref or "").strip()
            if (re.fullmatch(r"[0-9a-fA-F]{40}", ref_s) and existing_sha
                    and re.fullmatch(r"[0-9a-fA-F]{40}", existing_sha)
                    and existing_sha.lower() != ref_s.lower()):
                raise PublishError(
                    f"GitCode 标签 {tag} 已存在，但指向提交 {existing_sha[:12]}…，"
                    f"与本次发布提交 {ref_s[:12]}… 不一致。拒绝把新二进制挂到错误的源码标签下；"
                    "请确认标签指向正确提交后再发布。"
                )
            return False, ""
        candidates = [str(ref)] if ref else [DEFAULT_TAG_REF]
        errors = []
        for cand in candidates:
            ok, msg = self.create_tag(tag, cand, message)
            if ok:
                return True, cand
            low = msg.lower()
            if any(k in low for k in ("已存在", "already exists", "already_exists", "duplicate")):
                return False, ""
            errors.append(f"refs={cand} -> {msg}")
        raise PublishError(
            f"在 GitCode 创建标签 {tag} 失败：" + "；".join(errors)
            + "。GitCode 镜像仓库很可能尚未同步该提交（显式指定 ref 时不会回退到 main，避免 tag 指错源码）；"
              "请在 CI 使用 --sync-tag 先把标签引用推送到 GitCode，或确认提交已同步到 GitCode 后重跑。"
        )

    # ---------- Release ----------
    def get_release(self, tag):
        tag_q = urllib.parse.quote(str(tag), safe="")
        status, data = self._api("GET", f"/releases/{tag_q}", auth=False)
        if status == 404:
            return None
        if not (200 <= status < 300):
            raise PublishError(f"查询 GitCode Release {tag} 失败（HTTP {status}）：{_error_message(data)}")
        obj = self._json(data)
        if not isinstance(obj, dict):
            raise PublishError("GitCode Release 数据格式异常")
        return obj

    def create_release(self, tag, name, body, release_status="latest"):
        payload = {"tag_name": tag, "name": name, "body": body, "release_status": release_status}
        status, data = self._api("POST", "/releases", json_body=payload)
        if not (200 <= status < 300):
            raise PublishError(f"创建 GitCode Release {tag} 失败（HTTP {status}）：{_error_message(data)}")
        return self._json(data)

    def update_release(self, tag, name, body, release_status="latest"):
        payload = {"name": name, "body": body, "release_status": release_status}
        tag_q = urllib.parse.quote(str(tag), safe="")
        status, data = self._api("PATCH", f"/releases/{tag_q}", json_body=payload)
        if not (200 <= status < 300):
            raise PublishError(f"更新 GitCode Release {tag} 失败（HTTP {status}）：{_error_message(data)}")
        return self._json(data)

    def delete_asset(self, tag, attach_file_id):
        tag_q = urllib.parse.quote(str(tag), safe="")
        file_q = urllib.parse.quote(str(attach_file_id), safe="")
        status, data = self._api("DELETE", f"/releases/{tag_q}/attach_files/{file_q}")
        self.delete_count += 1
        if status in (200, 204):
            return True
        if status == 404:
            return False
        raise PublishError(f"删除 GitCode Release 旧附件失败（HTTP {status}）：{_error_message(data)}")

    # ---------- 附件 ----------
    def upload_file(self, tag, file_path, file_name):
        tag_q = urllib.parse.quote(str(tag), safe="")
        status, data = self._api("GET", f"/releases/{tag_q}/upload_url", params={"file_name": file_name})
        if not (200 <= status < 300):
            raise PublishError(
                f"获取 GitCode 附件上传地址失败（{file_name}，HTTP {status}）：{_error_message(data)}"
            )
        info = self._json(data)
        if not isinstance(info, dict) or not info.get("url"):
            raise PublishError(f"GitCode 未返回附件上传地址（{file_name}）")
        upload_url = str(info["url"])
        headers = {"Content-Type": "application/octet-stream"}
        raw_headers = info.get("headers")
        if isinstance(raw_headers, dict):
            headers.update({str(k): str(v) for k, v in raw_headers.items() if v is not None})
        headers["Content-Length"] = str(os.path.getsize(file_path))
        headers["User-Agent"] = USER_AGENT
        host = urllib.parse.urlsplit(upload_url).netloc
        try:
            with open(file_path, "rb") as fh:
                req = urllib.request.Request(upload_url, data=fh, method="PUT", headers=headers)
                with urllib.request.urlopen(req, timeout=UPLOAD_TIMEOUT) as resp:
                    status = int(getattr(resp, "status", 200))
                    resp.read()
        except urllib.error.HTTPError as exc:
            try:
                msg = _error_message(exc.read() or b"")
            except Exception:
                msg = ""
            raise PublishError(f"上传附件 {file_name} 到 GitCode 失败（HTTP {exc.code}）：{msg}") from exc
        except (urllib.error.URLError, OSError, TimeoutError) as exc:
            raise PublishError(f"上传附件 {file_name} 到 GitCode 失败（{host}）：{exc}") from exc
        if not (200 <= status < 300):
            raise PublishError(f"上传附件 {file_name} 到 GitCode 失败（HTTP {status}）")
        self.upload_count += 1

    def fetch_asset_digest(self, url):
        """匿名下载附件（不带令牌，模拟客户端真实下载），返回 (sha256_hex, size, head)。"""
        req = urllib.request.Request(
            str(url), method="GET", headers={"User-Agent": USER_AGENT, "Accept": "*/*"}
        )
        host = urllib.parse.urlsplit(str(url)).netloc
        hasher = hashlib.sha256()
        size = 0
        head = b""
        try:
            with urllib.request.urlopen(req, timeout=DOWNLOAD_TIMEOUT) as resp:
                ctype = str(resp.headers.get("Content-Type", "")).lower()
                while True:
                    block = resp.read(CHUNK)
                    if not block:
                        break
                    if not head:
                        head = block[:64]
                    hasher.update(block)
                    size += len(block)
        except urllib.error.HTTPError as exc:
            raise PublishError(f"匿名下载 GitCode 附件失败（HTTP {exc.code}）：{url}") from exc
        except (urllib.error.URLError, OSError, TimeoutError) as exc:
            raise PublishError(f"匿名下载 GitCode 附件失败（{host}）：{exc}") from exc
        if size == 0:
            raise PublishError(f"匿名下载 GitCode 附件得到空文件：{url}")
        if "text/html" in ctype:
            raise PublishError(f"匿名下载 GitCode 附件返回了 HTML 页面（可能被重定向到登录页/错误页）：{url}")
        return hasher.hexdigest(), size, head


def sync_tag_ref(owner, repo, tag, token, ref=None, git_username="oauth2", cwd=None):
    """用 git push 把本地 tag（或指定 commit）推送到 GitCode 仓库 refs/tags/<tag>。

    直接把 refs/tags/<tag> 推到远端即可让 GitCode 获得该 tag 指向的真实 commit 对象，
    无需强推 main 分支；日志中的令牌一律打码。返回 (是否成功, 输出摘要)。
    """
    owner_path = urllib.parse.quote(str(owner), safe="/")
    repo_name = urllib.parse.quote(str(repo), safe="")
    user_enc = urllib.parse.quote(str(git_username or "oauth2"), safe="")
    token_enc = urllib.parse.quote(str(token), safe="")
    url = f"https://{user_enc}:{token_enc}@gitcode.com/{owner_path}/{repo_name}.git"
    src_ref = f"refs/tags/{tag}" if not ref else str(ref)
    spec = f"{src_ref}:refs/tags/{tag}"
    work_dir = cwd or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    cmd = ["git", "-c", "credential.helper=", "push", url, spec]
    env = dict(os.environ)
    env["GIT_TERMINAL_PROMPT"] = "0"
    try:
        r = subprocess.run(cmd, cwd=work_dir, env=env, capture_output=True,
                           text=True, encoding="utf-8", errors="replace", timeout=300)
    except Exception as exc:
        return False, f"git push 执行异常：{str(exc).replace(str(token), '***')}"
    out = ((r.stdout or "") + "\n" + (r.stderr or "")).strip()
    out = out.replace(str(token), "***").replace(token_enc, "***")
    return (r.returncode == 0), _short(out, 400)


def publish_release(
    *,
    tag,
    title=None,
    body="",
    body_file=None,
    files,
    owner=DEFAULT_OWNER,
    repo=DEFAULT_REPO,
    api_base=DEFAULT_API_BASE,
    token=None,
    ref=None,
    prerelease=False,
    keep_existing=False,
    required_assets=REQUIRED_ASSETS,
    sync_tag=False,
    git_username="oauth2",
    log=print,
):
    """创建/更新 GitCode Release 并上传附件，最后匿名下载逐字节校验哈希。"""
    tag = str(tag or "").strip()
    if not tag:
        raise PublishError("缺少 Release 标签（--tag）")
    token = (token or os.environ.get(TOKEN_ENV) or "").strip()
    if not token:
        raise PublishError(
            f"缺少 GitCode 访问令牌：请设置环境变量 {TOKEN_ENV}"
            f"（账号 {owner} 的 GitCode 个人访问令牌，需要该仓库的写权限）"
        )
    name = str(title or tag).strip() or tag
    notes = _load_body(body, body_file)
    release_status = "pre" if prerelease else "latest"
    file_paths = expand_files(files)
    require_assets_check({os.path.basename(p) for p in file_paths}, required_assets)
    client = GitCodeClient(owner=owner, repo=repo, api_base=api_base, token=token)

    if sync_tag and tag not in client.list_tags():
        ok_push, out_push = sync_tag_ref(owner, repo, tag, token, ref=ref,
                                         git_username=git_username)
        if ok_push:
            log(f"[gitcode] 已通过 git push 同步标签 {tag} 到 GitCode")
        else:
            log(f"[gitcode] 同步标签 {tag} 的 git push 未成功（将重查远端）：{out_push}")

    tag_created, used_ref = client.ensure_tag(tag, ref=ref, message=f"QuickFinger {tag}")
    if tag_created:
        log(f"[gitcode] 标签 {tag} 已新建（refs={used_ref}）")
    else:
        log(f"[gitcode] 标签 {tag} 已存在")

    existing = client.get_release(tag)
    if existing is not None:
        client.update_release(tag, name, notes, release_status)
        action = "updated"
        log(f"[gitcode] Release {tag} 已存在 → 更新标题/说明（release_status={release_status}）")
    else:
        client.create_release(tag, name, notes, release_status)
        action = "created"
        log(f"[gitcode] Release {tag} 已创建（release_status={release_status}）")

    release = client.get_release(tag)
    if release is None:
        raise PublishError(f"创建/更新后仍未查到 GitCode Release {tag}")
    existing_assets = {
        str(a.get("name")): a
        for a in (release.get("assets") or [])
        if isinstance(a, dict) and a.get("name")
    }

    for path in file_paths:
        fname = os.path.basename(path)
        asset = existing_assets.get(fname)
        if asset is not None and keep_existing:
            log(f"[gitcode] 保留已有附件 {fname}（--keep-existing）")
            continue
        if asset is not None:
            attach_id = asset.get("id")
            if attach_id in (None, ""):
                log(f"[gitcode] 已有附件 {fname} 但接口未返回附件 id，跳过重传，稍后用下载哈希校验")
                continue
            client.delete_asset(tag, attach_id)
            log(f"[gitcode] 已删除旧附件 {fname}（id={attach_id}）")
        client.upload_file(tag, path, fname)
        log(f"[gitcode] 已上传 {fname}（{os.path.getsize(path)} 字节）")

    final = client.get_release(tag)
    if final is None:
        raise PublishError(f"发布校验失败：查询 GitCode Release {tag} 返回空")
    final_assets = {
        str(a.get("name")): a
        for a in (final.get("assets") or [])
        if isinstance(a, dict) and a.get("name")
    }
    verified = []
    for path in file_paths:
        fname = os.path.basename(path)
        asset = final_assets.get(fname)
        if asset is None:
            raise PublishError(
                f"发布校验失败：GitCode Release {tag} 缺少附件 {fname}（现有附件：{sorted(final_assets)}）"
            )
        url = str(asset.get("browser_download_url") or "").strip()
        if not url:
            raise PublishError(
                f"发布校验失败：附件 {fname} 没有 browser_download_url，客户端更新器无法下载"
            )
        local_sha, local_size = file_sha256(path)
        remote_sha, remote_size, head = client.fetch_asset_digest(url)
        _check_exe_head(fname, head)
        if remote_sha != local_sha or remote_size != local_size:
            raise PublishError(
                f"发布校验失败：{fname} 匿名下载内容与本地文件不一致（本地 {local_size} 字节 "
                f"sha256={local_sha[:12]}…，GitCode {remote_size} 字节 sha256={remote_sha[:12]}…）。"
                "可能是旧附件没有被替换（接口未返回附件 id 时无法自动删除），"
                "请到 GitCode Release 页面手动删除同名旧附件后重跑。"
            )
        log(f"[gitcode] 校验通过 {fname}：{remote_size} 字节 sha256={remote_sha[:16]}…")
        verified.append({
            "name": fname,
            "size": remote_size,
            "sha256": remote_sha,
            "browser_download_url": url,
        })

    release_url = web_release_url(owner, repo, tag)
    log(f"[gitcode] 发布完成：{release_url}")
    return {
        "tag": tag,
        "tag_created": tag_created,
        "release_action": action,
        "release_status": final.get("release_status", release_status),
        "release_url": release_url,
        "assets": verified,
    }


def verify_release(
    *,
    tag,
    owner=DEFAULT_OWNER,
    repo=DEFAULT_REPO,
    api_base=DEFAULT_API_BASE,
    required_assets=REQUIRED_ASSETS,
    expected_files=None,
    log=print,
):
    """匿名只读校验 GitCode Release 已正式发布且附件可被客户端直接下载。"""
    tag = str(tag or "").strip()
    if not tag:
        raise PublishError("缺少 Release 标签（--tag）")
    client = GitCodeClient(owner=owner, repo=repo, api_base=api_base, token=None)
    release = client.get_release(tag)
    if release is None:
        raise PublishError(f"GitCode 上还没有 Release {tag}")
    if release.get("prerelease") is True or str(release.get("release_status") or "").strip().lower() == "pre":
        raise PublishError(
            f"GitCode Release {tag} 仍是预发布状态（release_status={release.get('release_status')!r}），"
            "客户端更新器会跳过预发布版本"
        )
    assets = {
        str(a.get("name")): a
        for a in (release.get("assets") or [])
        if isinstance(a, dict) and a.get("name")
    }
    missing = [r for r in (required_assets or []) if r not in assets]
    if missing:
        raise PublishError(
            f"GitCode Release {tag} 缺少必需附件：{'、'.join(missing)}（现有附件：{sorted(assets)}）"
        )
    if expected_files:
        targets = [(os.path.basename(p), p) for p in expected_files]
    else:
        targets = [(r, None) for r in (required_assets or [])]
    verified, seen = [], set()
    for fname, local_path in targets:
        if fname in seen:
            continue
        seen.add(fname)
        asset = assets.get(fname)
        if asset is None:
            raise PublishError(f"GitCode Release {tag} 缺少附件 {fname}（现有附件：{sorted(assets)}）")
        url = str(asset.get("browser_download_url") or "").strip()
        if not url:
            raise PublishError(f"GitCode Release {tag} 的附件 {fname} 没有 browser_download_url")
        if local_path:
            local_sha, local_size = file_sha256(local_path)
        else:
            local_sha, local_size = None, None
        remote_sha, remote_size, head = client.fetch_asset_digest(url)
        _check_exe_head(fname, head)
        if local_path and (remote_sha != local_sha or remote_size != local_size):
            raise PublishError(
                f"GitCode Release {tag} 的附件 {fname} 与本地文件不一致（本地 {local_size} 字节 "
                f"sha256={local_sha[:12]}…，GitCode {remote_size} 字节 sha256={remote_sha[:12]}…）"
            )
        log(f"[gitcode] 校验通过 {fname}：{remote_size} 字节 sha256={remote_sha[:16]}…")
        verified.append({
            "name": fname,
            "size": remote_size,
            "sha256": remote_sha,
            "browser_download_url": url,
        })
    return {
        "tag": tag,
        "release_status": str(release.get("release_status") or ""),
        "release_url": web_release_url(owner, repo, tag),
        "assets": verified,
    }


def build_arg_parser():
    parser = argparse.ArgumentParser(
        description="把 QuickFinger 发布包发布/校验到 GitCode Releases（仅标准库）"
    )
    parser.add_argument("--tag", required=True, help="Release 标签，如 v0.0.4")
    parser.add_argument("--title", default=None, help="Release 标题，默认同 --tag")
    parser.add_argument("--body", default="", help="Release 说明文本")
    parser.add_argument("--body-file", default=None, help="Release 说明文件（UTF-8），优先于 --body")
    parser.add_argument("--files", nargs="+", default=None, metavar="PATH",
                        help="要上传的附件路径，支持通配符，如 --files release/*.exe")
    parser.add_argument("--ref", default=None,
                        help="GitCode 缺少该标签时用于创建标签的起点（提交 SHA 或分支名；显式指定后不会静默回退 main）")
    parser.add_argument("--sync-tag", action="store_true",
                        help="创建 tag 前先用 git push 把本地 refs/tags/<tag> 或 --ref 推送到 GitCode（确保指向真实发布提交）")
    parser.add_argument("--git-username", default="oauth2",
                        help="--sync-tag 执行 git push 时 HTTPS 用户名（默认 oauth2，密码使用 GITCODE_TOKEN）")
    parser.add_argument("--owner", default=DEFAULT_OWNER, help=f"GitCode 仓库 owner（默认 {DEFAULT_OWNER}）")
    parser.add_argument("--repo", default=DEFAULT_REPO, help=f"GitCode 仓库名（默认 {DEFAULT_REPO}）")
    parser.add_argument("--api-base", default=DEFAULT_API_BASE, help=f"API 根地址（默认 {DEFAULT_API_BASE}）")
    parser.add_argument("--token", default=None, help=f"GitCode 访问令牌（默认读取环境变量 {TOKEN_ENV}）")
    parser.add_argument("--prerelease", action="store_true",
                        help="发布为预发布（release_status=pre，客户端更新器会跳过）")
    parser.add_argument("--keep-existing", action="store_true",
                        help="同名附件已存在时保留不重传（只做下载哈希校验）")
    parser.add_argument("--verify-only", action="store_true",
                        help="只匿名校验已发布的 GitCode Release 与附件，不上传（无需令牌）")
    parser.add_argument("--require-asset", action="append", default=None,
                        help=f"必需附件名，可重复指定（默认 {REQUIRED_ASSETS[0]}）")
    return parser


def main(argv=None):
    args = build_arg_parser().parse_args(argv)
    required = args.require_asset or list(REQUIRED_ASSETS)
    try:
        if args.verify_only:
            expected = expand_files(args.files) if args.files else None
            result = verify_release(
                tag=args.tag, owner=args.owner, repo=args.repo, api_base=args.api_base,
                required_assets=required, expected_files=expected, log=print,
            )
            print(f"[gitcode] 校验通过：{result['release_url']}")
        else:
            if not args.files:
                raise PublishError("缺少要上传的附件：请用 --files 指定（例如 --files release/*.exe）")
            publish_release(
                tag=args.tag, title=args.title, body=args.body, body_file=args.body_file,
                files=args.files, owner=args.owner, repo=args.repo, api_base=args.api_base,
                token=args.token, ref=args.ref, prerelease=args.prerelease,
                keep_existing=args.keep_existing, required_assets=required,
                sync_tag=args.sync_tag, git_username=args.git_username, log=print,
            )
    except PublishError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())