"""云更新检查、代理感知下载与本地原地升级模块。"""

from __future__ import annotations

import http.client
import json
import logging
import os
import re
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional
from urllib.parse import urljoin, urlparse

from python_socks import ProxyType
from python_socks.sync import Proxy

from tgdl import APP_VERSION

log = logging.getLogger(__name__)

DEFAULT_UPDATE_REPO = "Xlattice0/tg-video-downloader"
ProgressCallback = Callable[[int, int], None]


@dataclass(slots=True)
class ReleaseInfo:
    version: str
    tag: str
    name: str
    notes: str
    html_url: str
    asset_name: str
    asset_url: str
    asset_size: int
    asset_kind: str  # "installer" / "portable" / "none"
    has_update: bool


def parse_version(raw: str) -> tuple[int, int, int, int, int]:
    """将语义化版本号解析为可比较的五元组 (major, minor, patch, is_stable, pre_num)。"""
    text = (raw or "").strip()
    if text[:1] in ("v", "V"):
        text = text[1:].strip()
    if not text:
        return (0, 0, 0, 0, 0)

    core, sep, pre = text.partition("-")
    core = core.split("+", 1)[0]
    nums: list[int] = []
    for part in core.split("."):
        m = re.match(r"^(\d+)", part.strip())
        if not m:
            break
        nums.append(int(m.group(1)))
    if not nums:
        return (0, 0, 0, 0, 0)
    while len(nums) < 3:
        nums.append(0)

    if not sep or not pre.strip():
        return (nums[0], nums[1], nums[2], 1, 0)
    m_pre = re.search(r"(\d+)", pre)
    pre_num = int(m_pre.group(1)) if m_pre else 0
    return (nums[0], nums[1], nums[2], 0, pre_num)


def is_newer(remote: str, current: str = APP_VERSION) -> bool:
    return parse_version(remote) > parse_version(current)


def detect_install_mode() -> str:
    """识别当前运行模式：portable / installed / source。"""
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        if (exe_dir / "portable.dat").is_file():
            return "portable"
        return "installed"
    return "source"


def select_release_asset(assets: list[dict], mode: str) -> tuple[str, str, int, str]:
    """根据当前运行模式筛选最合适的发布资产：(name, url, size, kind)。"""
    valid: list[tuple[str, str, int]] = []
    for item in assets or ():
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        url = str(item.get("browser_download_url") or "").strip()
        size = int(item.get("size") or 0)
        if name and url:
            valid.append((name, url, size))

    if not valid:
        return ("", "", 0, "none")

    def find_first(pred: Callable[[str], bool], kind: str) -> Optional[tuple[str, str, int, str]]:
        for name, url, size in valid:
            if pred(name.lower()):
                return (name, url, size, kind)
        return None

    is_setup_exe = lambda n: n.endswith(".exe") and "setup" in n  # noqa: E731
    is_any_exe = lambda n: n.endswith(".exe")  # noqa: E731
    is_portable_zip = lambda n: n.endswith(".zip") and "portable" in n  # noqa: E731
    is_any_zip = lambda n: n.endswith(".zip")  # noqa: E731

    if mode == "portable":
        order = (
            (is_portable_zip, "portable"),
            (is_any_zip, "portable"),
            (is_setup_exe, "installer"),
            (is_any_exe, "installer"),
        )
    else:
        order = (
            (is_setup_exe, "installer"),
            (is_any_exe, "installer"),
            (is_portable_zip, "portable"),
            (is_any_zip, "portable"),
        )

    for pred, kind in order:
        hit = find_first(pred, kind)
        if hit is not None:
            return hit
    return ("", "", 0, "none")


class _ProxiedHTTPSConnection(http.client.HTTPSConnection):
    """通过 python-socks 代理隧道建立 HTTPS 连接的标准库适配器。"""

    def __init__(
        self,
        host: str,
        port: int,
        *,
        proxy_cfg: dict,
        timeout: float,
        context: ssl.SSLContext,
    ) -> None:
        super().__init__(host, port, timeout=timeout, context=context)
        self._proxy_cfg = proxy_cfg
        self._ssl_ctx = context

    def connect(self) -> None:
        kind = str(self._proxy_cfg.get("proxy_type") or "none").lower()
        p_host = str(self._proxy_cfg.get("proxy_host") or "").strip()
        p_port = int(self._proxy_cfg.get("proxy_port") or 0)
        p_user = str(self._proxy_cfg.get("proxy_user") or "").strip() or None
        p_pass = str(self._proxy_cfg.get("proxy_pass") or "") or None

        if kind in ("socks5", "http") and p_host and p_port > 0:
            ptype = ProxyType.SOCKS5 if kind == "socks5" else ProxyType.HTTP
            proxy = Proxy.create(
                proxy_type=ptype,
                host=p_host,
                port=p_port,
                username=p_user,
                password=p_pass,
                rdns=True,
            )
            raw_sock = proxy.connect(dest_host=self.host, dest_port=self.port, timeout=self.timeout)
            self.sock = self._ssl_ctx.wrap_socket(raw_sock, server_hostname=self.host)
        else:
            super().connect()


class _ProxiedHTTPConnection(http.client.HTTPConnection):
    """通过 python-socks 代理隧道建立 HTTP 连接的标准库适配器。"""

    def __init__(self, host: str, port: int, *, proxy_cfg: dict, timeout: float) -> None:
        super().__init__(host, port, timeout=timeout)
        self._proxy_cfg = proxy_cfg

    def connect(self) -> None:
        kind = str(self._proxy_cfg.get("proxy_type") or "none").lower()
        p_host = str(self._proxy_cfg.get("proxy_host") or "").strip()
        p_port = int(self._proxy_cfg.get("proxy_port") or 0)
        p_user = str(self._proxy_cfg.get("proxy_user") or "").strip() or None
        p_pass = str(self._proxy_cfg.get("proxy_pass") or "") or None

        if kind in ("socks5", "http") and p_host and p_port > 0:
            ptype = ProxyType.SOCKS5 if kind == "socks5" else ProxyType.HTTP
            proxy = Proxy.create(
                proxy_type=ptype,
                host=p_host,
                port=p_port,
                username=p_user,
                password=p_pass,
                rdns=True,
            )
            self.sock = proxy.connect(dest_host=self.host, dest_port=self.port, timeout=self.timeout)
        else:
            super().connect()


def _open_https_response(
    url: str,
    cfg: dict,
    headers: dict[str, str],
    timeout: float = 15.0,
    max_redirects: int = 6,
) -> tuple[http.client.HTTPConnection, http.client.HTTPResponse]:
    """打开 HTTP/HTTPS 响应并自动处理重定向，支持 SOCKS5/HTTP 代理。调用方需关闭 conn。"""
    cur_url = url
    ssl_ctx = ssl.create_default_context()

    for _ in range(max_redirects + 1):
        parsed = urlparse(cur_url)
        scheme = parsed.scheme.lower()
        host = parsed.hostname or ""
        if not host or scheme not in ("https", "http"):
            raise RuntimeError(f"不支持的下载地址：{cur_url}")
        port = parsed.port or (443 if scheme == "https" else 80)
        path = parsed.path or "/"
        if parsed.query:
            path = f"{path}?{parsed.query}"

        if scheme == "https":
            conn: http.client.HTTPConnection = _ProxiedHTTPSConnection(
                host, port, proxy_cfg=cfg, timeout=timeout, context=ssl_ctx
            )
        else:
            conn = _ProxiedHTTPConnection(host, port, proxy_cfg=cfg, timeout=timeout)

        try:
            conn.request("GET", path, headers=headers)
            resp = conn.getresponse()
        except Exception:
            conn.close()
            raise

        if resp.status in (301, 302, 303, 307, 308):
            loc = resp.getheader("Location")
            resp.read()
            conn.close()
            if not loc:
                raise RuntimeError("云更新服务器返回了空的重定向地址")
            cur_url = urljoin(cur_url, loc)
            continue

        return conn, resp

    raise RuntimeError("云更新重定向次数过多，请稍后重试")


def _normalize_repo(repo: str) -> str:
    clean = (repo or DEFAULT_UPDATE_REPO).strip().strip("/")
    if clean.startswith("https://github.com/"):
        clean = clean[len("https://github.com/"):].strip("/")
    if "/" not in clean:
        return DEFAULT_UPDATE_REPO
    return clean


def fetch_latest_release(
    repo: str,
    cfg: dict,
    current_version: str = APP_VERSION,
    mode: Optional[str] = None,
) -> ReleaseInfo:
    """查询 GitHub Releases 最新版本。"""
    slug = _normalize_repo(repo)
    api_url = f"https://api.github.com/repos/{slug}/releases/latest"
    headers = {
        "User-Agent": f"TGVideoDownloader/{APP_VERSION}",
        "Accept": "application/vnd.github+json",
    }

    try:
        conn, resp = _open_https_response(api_url, cfg, headers, timeout=15.0)
    except (OSError, socket.error, ssl.SSLError, http.client.HTTPException) as exc:
        raise RuntimeError(f"连接 GitHub 检查更新失败（可检查代理设置）：{exc}") from exc

    try:
        raw = resp.read()
        status = resp.status
    finally:
        conn.close()

    if status == 404:
        raise RuntimeError("仓库暂未发布任何 Release 版本")
    if status in (403, 429):
        raise RuntimeError("GitHub API 请求频率受限，请稍后再试或切换代理节点")
    if status < 200 or status >= 300:
        raise RuntimeError(f"获取更新信息失败（HTTP {status}）")

    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise RuntimeError(f"解析 GitHub Release 元数据失败：{exc}") from exc

    tag = str(data.get("tag_name") or "").strip()
    version = tag.lstrip("vV").strip() or "0.0.0"
    name = str(data.get("name") or tag or f"v{version}").strip()
    notes = str(data.get("body") or "作者暂未填写更新日志。").strip()
    html_url = str(data.get("html_url") or f"https://github.com/{slug}/releases").strip()

    run_mode = mode or detect_install_mode()
    asset_name, asset_url, asset_size, asset_kind = select_release_asset(data.get("assets") or [], run_mode)
    return ReleaseInfo(
        version=version,
        tag=tag or f"v{version}",
        name=name,
        notes=notes,
        html_url=html_url,
        asset_name=asset_name,
        asset_url=asset_url,
        asset_size=asset_size,
        asset_kind=asset_kind,
        has_update=is_newer(version, current_version),
    )


def download_release_asset(
    info: ReleaseInfo,
    dest_dir: Path,
    cfg: dict,
    on_progress: Optional[ProgressCallback] = None,
    cancel_event: Optional[threading.Event] = None,
) -> Path:
    """流式下载更新包到 dest_dir，支持进度回调、取消清理与原子落盘。"""
    if not info.asset_url or not info.asset_name:
        raise RuntimeError("该 Release 未附带可本地安装的更新包，请前往 GitHub 发布页下载。")

    dest_dir.mkdir(parents=True, exist_ok=True)
    target = dest_dir / info.asset_name
    part = dest_dir / f"{info.asset_name}.part"
    part.unlink(missing_ok=True)

    headers = {
        "User-Agent": f"TGVideoDownloader/{APP_VERSION}",
        "Accept": "application/octet-stream",
    }

    try:
        conn, resp = _open_https_response(info.asset_url, cfg, headers, timeout=30.0)
    except (OSError, socket.error, ssl.SSLError, http.client.HTTPException) as exc:
        raise RuntimeError(f"下载更新包失败（可检查代理设置）：{exc}") from exc

    done = 0
    try:
        if resp.status < 200 or resp.status >= 300:
            raise RuntimeError(f"下载更新包失败（HTTP {resp.status}）")

        total = int(resp.getheader("Content-Length") or info.asset_size or 0)
        with part.open("wb") as fp:
            while True:
                if cancel_event is not None and cancel_event.is_set():
                    raise RuntimeError("已取消下载更新")
                chunk = resp.read(65536)
                if not chunk:
                    break
                fp.write(chunk)
                done += len(chunk)
                if on_progress is not None:
                    on_progress(done, total)
    except BaseException:
        part.unlink(missing_ok=True)
        raise
    finally:
        conn.close()

    if done <= 0 or (info.asset_size > 0 and done != info.asset_size):
        part.unlink(missing_ok=True)
        raise RuntimeError(f"更新包下载不完整（已接收 {done} / 预期 {info.asset_size} 字节）")

    os.replace(part, target)
    return target


def safe_extract_zip(zip_path: Path, dest_dir: Path) -> Path:
    """安全解压便携版 zip（防 Zip Slip），若仅包含单层根目录则自动剥离并返回内容目录。"""
    if dest_dir.exists():
        shutil.rmtree(dest_dir, ignore_errors=True)
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest_resolved = dest_dir.resolve()

    with zipfile.ZipFile(zip_path, "r") as zf:
        for member in zf.infolist():
            member_path = (dest_resolved / member.filename).resolve()
            if member_path != dest_resolved and dest_resolved not in member_path.parents:
                raise RuntimeError(f"更新包包含不安全路径：{member.filename}")
        zf.extractall(dest_resolved)

    entries = list(dest_resolved.iterdir())
    if len(entries) == 1 and entries[0].is_dir():
        return entries[0]
    return dest_resolved


def build_portable_updater_script(pid: int, staging_dir: Path, target_dir: Path, exe_name: str) -> str:
    """生成便携版原地覆盖并自动重启的批处理脚本（保留 data、downloads 与 portable.dat）。"""
    src = str(staging_dir)
    dst = str(target_dir)
    exe_path = str(target_dir / exe_name)
    staging_root = str(staging_dir.parent if staging_dir.parent.name.startswith("tgdl_update_") else staging_dir)
    return (
        "@echo off\r\n"
        "chcp 65001 >nul\r\n"
        "setlocal\r\n"
        f"set \"PID={int(pid)}\"\r\n"
        "set /a TRIES=0\r\n"
        ":wait_loop\r\n"
        "tasklist /FI \"PID eq %PID%\" 2>nul | find \"%PID%\" >nul\r\n"
        "if errorlevel 1 goto apply_update\r\n"
        "set /a TRIES+=1\r\n"
        "if %TRIES% GEQ 45 goto apply_update\r\n"
        "timeout /t 1 /nobreak >nul\r\n"
        "goto wait_loop\r\n"
        ":apply_update\r\n"
        f"robocopy \"{src}\" \"{dst}\" /E /R:5 /W:1 /XD \"data\" \"downloads\" /XF \"portable.dat\" >nul\r\n"
        f"start \"\" \"{exe_path}\"\r\n"
        f"if exist \"{staging_root}\" rmdir /s /q \"{staging_root}\" >nul 2>&1\r\n"
        "del \"%~f0\" >nul 2>&1\r\n"
    )


def _spawn_detached(cmd: list[str]) -> None:
    kwargs: dict = {
        "close_fds": True,
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
    }
    if sys.platform == "win32":
        kwargs["creationflags"] = 0x00000200 | 0x00000008  # CREATE_NEW_PROCESS_GROUP | DETACHED_PROCESS
    subprocess.Popen(cmd, **kwargs)


def apply_local_update(
    pkg_path: Path,
    asset_kind: str,
    mode: Optional[str] = None,
) -> tuple[bool, str]:
    """执行本地安装/覆盖更新。返回 (是否需要退出当前程序, 状态提示文本)。"""
    run_mode = mode or detect_install_mode()

    if asset_kind == "installer" and pkg_path.suffix.lower() == ".exe":
        try:
            _spawn_detached([str(pkg_path), "/SILENT", "/SP-", "/LAUNCHAPP=1"])
        except OSError as exc:
            if sys.platform == "win32" and getattr(exc, "winerror", 0) == 740:
                import ctypes

                rc = ctypes.windll.shell32.ShellExecuteW(
                    None, "runas", str(pkg_path), "/SILENT /SP- /LAUNCHAPP=1", None, 1
                )
                if rc <= 32:
                    raise RuntimeError(f"请求管理员权限启动安装程序失败（错误码 {rc}）") from exc
            else:
                raise RuntimeError(f"启动安装程序失败：{exc}") from exc
        return (True, "已启动安装程序，软件将自动退出并完成原地更新…")

    if asset_kind == "portable" and pkg_path.suffix.lower() == ".zip":
        if run_mode == "portable" and sys.platform == "win32":
            staging_root = Path(tempfile.gettempdir()) / f"tgdl_update_staging_{os.getpid()}"
            content_dir = safe_extract_zip(pkg_path, staging_root)
            exe_path = Path(sys.executable).resolve()
            bat_path = Path(tempfile.gettempdir()) / f"tgdl_apply_update_{os.getpid()}.bat"
            script = build_portable_updater_script(
                os.getpid(), content_dir, exe_path.parent, exe_path.name
            )
            bat_path.write_text(script, encoding="utf-8")
            _spawn_detached(["cmd.exe", "/c", str(bat_path)])
            return (True, "正在覆盖更新便携版文件，软件将自动重启…")

        if sys.platform == "win32":
            subprocess.Popen(["explorer", "/select,", str(pkg_path)])
        return (False, f"更新包已下载至 {pkg_path}，已为您打开所在目录。")

    raise RuntimeError(f"无法识别的更新包格式：{pkg_path.name}")
