#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""refresh_doubao_cookie.py —— 在你自己的 Windows 电脑上运行，从豆包桌面端登录态导出签到用的 GitHub Secret。

导出：
  DOUBAO_COOKIE   豆包 Web 会话 Cookie（sessionid / sid_tt / uid_tt 等），云端签到只靠它鉴权

用法：
    python refresh_doubao_cookie.py                        # 打印 Cookie + 手动配置指引
    python refresh_doubao_cookie.py --gh-repo OWNER/REPO   # 有 gh CLI 时直接写入 Secret
    python refresh_doubao_cookie.py --check                # 解出后先远程校验会话是否有效（只读详情接口）
    python refresh_doubao_cookie.py --debug                # 打印调试信息（值已脱敏）

原理（Cookie 解密链参考 auto-signin-kit（MIT）doubao 域取证）：
  1. 豆包桌面端是 Chromium 内核，登录态在
     %LOCALAPPDATA%\\Doubao\\User Data 下的 Default/Network/Cookies 与 Profile N/Network/Cookies
     （活动面板 webview 的 Profile N 持有最新会话），按库文件修改时间新者优先；
  2. "Local State" 里 os_crypt.encrypted_key 经 DPAPI（当前用户）解出对称密钥；
  3. cookie 值为 v10 前缀 + 12 字节 nonce + AES-256-GCM 密文，解密后剥离 32 字节应用层前缀；
  4. 客户端运行期间 Profile N 的库可能被独占锁定，关掉豆包客户端再跑一次即可。

替代方案（没装客户端 / 无法运行脚本时）：
  浏览器打开 https://www.doubao.com 并登录 → F12 → Network → 找任意 doubao.com 请求 →
  复制请求头里的完整 Cookie 值 → 手动填进 Secret DOUBAO_COOKIE。

安全约定：
  - Cookie 只在本进程内存里，不写文件；
  - 写 Secret 时明文只经 stdin 交给 gh，不出现在命令行与进程列表中；
  - 调试日志里的值只保留前 6 位。
"""

import base64
import glob
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

from refresh_qoder_token import DecryptError, decrypt_gcm, dpapi_unprotect, redact

DATA_DIR_NAMES = (Path("Doubao") / "User Data", Path("DoubaoWork") / "User Data")
COOKIE_DBS = [Path("Default") / "Network" / "Cookies", Path("Profile *") / "Network" / "Cookies"]
LOCAL_STATE = Path("Local State")

#: 鉴权必需的 cookie 名；缺任何一个都视为登录态不可用。
REQUIRED_COOKIES = ("sessionid", "sid_tt", "uid_tt")
#: 解密后明文的应用层前缀长度（豆包客户端自加，剥离后才是真实值）。
VALUE_PREFIX = 32

DEBUG = False


def dbg(msg):
    if DEBUG:
        print("  [debug] %s" % redact(msg), flush=True)


# ---------------------------------------------------------------- 数据目录与密钥

def find_data_dir():
    """豆包数据目录；DOUBAO_USER_DATA_DIR 覆盖。兼容豆包（Doubao）与豆包工作（DoubaoWork）客户端。"""
    override = os.environ.get("DOUBAO_USER_DATA_DIR")
    if override:
        return Path(override).expanduser()
    local = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
    candidates = [local / name for name in DATA_DIR_NAMES]
    for candidate in candidates:
        if candidate.is_dir():
            return candidate
    return candidates[0]


def load_key(root):
    """从 Local State 的 os_crypt.encrypted_key 解出 AES 密钥（DPAPI，当前用户）。"""
    state = json.loads((root / LOCAL_STATE).read_text(encoding="utf-8"))
    crypt = state.get("os_crypt") if isinstance(state, dict) else None
    if not isinstance(crypt, dict):
        raise DecryptError("%s 缺少 os_crypt 配置" % LOCAL_STATE)
    blob = crypt.get("encrypted_key") or ""
    raw = base64.b64decode(blob)
    if raw[:5] != b"DPAPI":
        raise DecryptError("%s 的 os_crypt 结构变了" % LOCAL_STATE)
    return dpapi_unprotect(raw[5:])


# ---------------------------------------------------------------- Cookie 库读取

def find_cookie_dbs(root):
    """候选 Cookie 库，按修改时间新者优先（客户端运行时旧库也可能被锁）。"""
    hits = []
    for pattern in COOKIE_DBS:
        hits.extend(Path(p) for p in glob.glob(str(root / pattern)))
    hits = [p for p in hits if p.is_file()]
    hits.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return hits


def read_rows(db_path, key):
    """复制一份库再读（避开共享锁/独占锁对直连的影响），解出 doubao.com 的 cookie。"""
    tmpdir = tempfile.mkdtemp(prefix="doubao_cookies_")
    try:
        copy = Path(tmpdir) / "Cookies"
        for suffix in ("", "-wal", "-shm"):
            src = Path(str(db_path) + suffix)
            if src.is_file():
                shutil.copy2(src, str(copy) + suffix)
        conn = sqlite3.connect(str(copy))
        try:
            rows = conn.execute(
                "SELECT host_key, name, value, encrypted_value FROM cookies "
                "WHERE host_key LIKE '%doubao.com%'"
            ).fetchall()
        finally:
            conn.close()
        return [{"host": host, "name": name, "value": _cookie_value(key, value, enc)}
                for host, name, value, enc in rows]
    except sqlite3.OperationalError as exc:
        raise DecryptError("Cookie 库读取失败（%s），豆包客户端可能正独占此库，"
                           "关掉客户端再试一次" % exc) from None
    except OSError as exc:
        raise DecryptError("Cookie 库被占用（%s），关掉豆包客户端再试一次" % exc) from None
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


def _cookie_value(key, value, encrypted):
    """明文列直接用；v10 密文解出后剥掉应用层前缀。解不开返回 None（跳过该条）。"""
    if value:
        return value
    if not encrypted or not isinstance(encrypted, bytes) or encrypted[:3] != b"v10":
        return None
    try:
        plain = decrypt_gcm(key, encrypted[3:15], encrypted[15:])
    except DecryptError:
        return None
    if len(plain) > VALUE_PREFIX:
        plain = plain[VALUE_PREFIX:]
    try:
        return plain.decode("utf-8")
    except UnicodeDecodeError:
        return None


def pick_cookies(dbs, key):
    """按库新→旧合并，同名取最新库的值；返回 {name: value} 与逐库诊断。"""
    merged, notes = {}, []
    for db_path in dbs:
        try:
            rows = read_rows(db_path, key)
        except DecryptError as exc:
            notes.append("%s: %s" % (db_path.parent.parent.name, exc))
            continue
        count = 0
        for row in rows:
            if row["value"] and row["name"] not in merged:
                merged[row["name"]] = row["value"]
                count += 1
        notes.append("%s: 解出 %d 个 cookie" % (db_path.parent.parent.name, count))
    return merged, notes


def cookie_header(cookies):
    """组装请求头 Cookie 串。"""
    return "; ".join("%s=%s" % (name, value) for name, value in cookies.items())


def mask_header(header):
    """打印用：每个值只留前 6 位。"""
    parts = []
    for pair in header.split("; "):
        name, _, value = pair.partition("=")
        parts.append("%s=%s***" % (name, value[:6]) if len(value) > 6 else pair)
    return "; ".join(parts)


# ---------------------------------------------------------------- 远程校验

def check_remote(header):
    """用活动详情接口（只读）验证会话；返回 (ok, 说明)。"""
    import urllib.error
    import urllib.request

    url = ("https://www.doubao.com/alice/ug/campaign/v3/detail/?"
           "version_code=20800&language=zh&device_platform=web"
           "&doubao_device_platform=web&aid=497858&real_aid=497858"
           "&pkg_type=release_version")
    body = json.dumps({"campaign_group_code": "pc_incentive_task_mvp_v3"}).encode("utf-8")
    req = urllib.request.Request(url, data=body, method="POST", headers={
        "Cookie": header,
        "Content-Type": "application/json",
        "Origin": "https://www.doubao.com",
        "Referer": "https://www.doubao.com/pc/agent-explore",
        "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                       "(KHTML, like Gecko) Chrome/147.0.0.0 Safari/537.36"),
    })
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            payload = json.loads(resp.read().decode("utf-8", "replace"))
    except (urllib.error.URLError, ValueError) as exc:
        return False, "校验请求失败：%s" % type(exc).__name__
    code = payload.get("code")
    if code == 0:
        return True, "会话有效，活动详情可读"
    if str(code or "").startswith("710012"):
        return False, "会话已失效（code=%s），请先打开豆包客户端/网页重新登录" % code
    return False, "接口返回 code=%s（%s）" % (code, payload.get("msg") or payload.get("message") or "")


# ---------------------------------------------------------------- Secret 写入

def set_gh_secret(repo, name, value):
    proc = subprocess.run(
        ["gh", "secret", "set", name, "--repo", repo, "--body", "-"],
        input=value.encode("utf-8"), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )
    if proc.returncode != 0:
        raise SystemExit("写入 GitHub Secret %s 失败：%s" % (name, proc.stderr.decode("utf-8", "replace")))
    print("已写入 GitHub Secret %s（仓库 %s）" % (name, repo))


def main():
    global DEBUG
    args = sys.argv[1:]
    if "--debug" in args:
        DEBUG = True
        args = [a for a in args if a != "--debug"]
    do_check = "--check" in args
    args = [a for a in args if a != "--check"]
    repo = None
    if "--gh-repo" in args:
        i = args.index("--gh-repo")
        if i + 1 >= len(args):
            raise SystemExit("--gh-repo 需要跟上 OWNER/REPO")
        repo = args[i + 1]
        args = args[:i] + args[i + 2:]
    if args:
        raise SystemExit("未知参数：%s（支持 --gh-repo OWNER/REPO / --check / --debug）" % " ".join(args))

    if sys.platform != "win32":
        raise SystemExit("本脚本依赖 Windows DPAPI，只能在装有豆包桌面端的 Windows 电脑上运行；"
                         "其它环境请用浏览器 DevTools 手动复制 Cookie")

    root = find_data_dir()
    if not root.is_dir():
        raise SystemExit("没找到 %s，请先安装并登录豆包桌面端；或用浏览器 DevTools 手动复制 Cookie" % root)
    dbs = find_cookie_dbs(root)
    if not dbs:
        raise SystemExit("%s 下没有 Cookie 库，请先打开豆包客户端登录一次" % root)

    key = load_key(root)
    cookies, notes = pick_cookies(dbs, key)
    for note in notes:
        dbg(note)
    dbg("共解出 %d 个 doubao.com cookie" % len(cookies))

    missing = [name for name in REQUIRED_COOKIES if not cookies.get(name)]
    if missing:
        raise SystemExit("缺少必需 cookie（%s）：请打开豆包客户端完成登录；"
                         "若客户端正在运行导致库被锁，关掉客户端再跑一次" % "、".join(missing))

    header = cookie_header(cookies)
    print("已解出 %d 个 cookie（必需项齐全）" % len(cookies))
    print("预览：%s" % mask_header(header))

    if do_check:
        ok, reason = check_remote(header)
        if not ok:
            raise SystemExit("远程校验失败：%s" % reason)
        print("远程校验通过：%s" % reason)

    if repo:
        if shutil.which("gh") is None:
            raise SystemExit("未找到 gh CLI，请安装后登录（gh auth login），或按下方指引手动配置 Secret")
        set_gh_secret(repo, "DOUBAO_COOKIE", header)
        print("完成：云端 wb_auto.py 会自动读取这个 Secret")
        return 0

    print("")
    print("手动配置（Repository → Settings → Secrets and variables → Actions → New repository secret）：")
    print("  Name   = DOUBAO_COOKIE")
    print("  Secret = %s" % header)
    print("提示：会话失效后（云端报登录已过期 710012*），重新登录豆包并重跑本脚本。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
