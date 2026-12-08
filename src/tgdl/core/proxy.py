"""代理配置、本机代理探测与连通性测试。"""

from __future__ import annotations

import socket
import sys
import time
from typing import Optional
from urllib.parse import quote

from .errors import UserFacingError

TG_TARGETS = [("149.154.167.51", 443), ("149.154.175.53", 443), ("149.154.167.91", 443)]

COMMON_PORTS: list[tuple[str, int, str]] = [
    ("socks5", 7891, "Clash Socks"),
    ("socks5", 7890, "Clash 混合端口"),
    ("socks5", 7897, "Clash Verge 混合端口"),
    ("socks5", 10808, "v2rayN Socks"),
    ("http", 10809, "v2rayN HTTP"),
    ("socks5", 1080, "常见 Socks"),
]


def telethon_proxy(cfg: dict) -> Optional[dict]:
    kind = str(cfg.get("proxy_type") or "none").lower()
    if kind in ("", "none", "off", "direct"):
        return None
    if kind not in ("socks5", "http"):
        raise UserFacingError("代理类型只支持 SOCKS5 或 HTTP。")
    try:
        port = int(cfg.get("proxy_port") or 0)
    except (TypeError, ValueError):
        port = 0
    if not 1 <= port <= 65535:
        raise UserFacingError("代理端口无效（1–65535）。")
    p = {"proxy_type": kind, "addr": str(cfg.get("proxy_host") or "127.0.0.1"), "port": port, "rdns": True}
    if cfg.get("proxy_user"):
        p["username"] = str(cfg["proxy_user"])
        p["password"] = str(cfg.get("proxy_pass") or "")
    return p


def proxy_label(cfg: dict) -> str:
    kind = str(cfg.get("proxy_type") or "none").lower()
    if kind in ("", "none"):
        return "直连"
    return f"{kind.upper()} {cfg.get('proxy_host')}:{cfg.get('proxy_port')}"


def _port_open(port: int, host: str = "127.0.0.1") -> bool:
    try:
        with socket.create_connection((host, port), timeout=0.25):
            return True
    except OSError:
        return False


def read_system_proxy() -> Optional[dict]:
    if sys.platform != "win32":
        return None
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Internet Settings") as k:
            enable = winreg.QueryValueEx(k, "ProxyEnable")[0]
            server = str(winreg.QueryValueEx(k, "ProxyServer")[0] or "")
    except OSError:
        return None
    if not enable or not server:
        return None
    kind, hostport = "http", server
    if "=" in server:
        parts = dict(p.split("=", 1) for p in server.split(";") if "=" in p)
        if "socks" in parts:
            kind, hostport = "socks5", parts["socks"]
        else:
            hostport = parts.get("https") or parts.get("http") or ""
    hostport = hostport.split("://")[-1]
    host, _, port = hostport.rpartition(":")
    if not port.isdigit():
        return None
    return {"type": kind, "host": host or "127.0.0.1", "port": int(port), "label": "Windows 系统代理"}


def detect_local_proxies() -> list[dict]:
    found: list[dict] = []
    seen: set[tuple] = set()
    sp = read_system_proxy()
    if sp:
        found.append(sp)
        seen.add((sp["host"], sp["port"]))
    for kind, port, label in COMMON_PORTS:
        if ("127.0.0.1", port) not in seen and _port_open(port):
            seen.add(("127.0.0.1", port))
            found.append({"type": kind, "host": "127.0.0.1", "port": port, "label": label})
    # 优先 socks5 + 本机
    found.sort(key=lambda p: (p["type"] != "socks5", p["host"] not in ("127.0.0.1", "localhost")))
    return found


def test_connection(kind: str, host: str, port: int, user: str = "", password: str = "", timeout: float = 6) -> int:
    """连通返回延迟毫秒，失败抛 UserFacingError。阻塞调用，请放在线程里。"""
    kind = (kind or "none").lower()
    last: Optional[BaseException] = None
    for th, tp in TG_TARGETS:
        t0 = time.perf_counter()
        try:
            if kind in ("", "none"):
                socket.create_connection((th, tp), timeout=timeout).close()
            else:
                from python_socks.sync import Proxy

                auth = f"{quote(user)}:{quote(password)}@" if user else ""
                scheme = "socks5" if kind == "socks5" else "http"
                sock = Proxy.from_url(f"{scheme}://{auth}{host}:{int(port)}").connect(th, tp, timeout=timeout)
                sock.close()
            return max(1, int((time.perf_counter() - t0) * 1000))
        except Exception as exc:  # noqa: BLE001
            last = exc
    where = "直连" if kind in ("", "none") else f"{kind.upper()} {host}:{port}"
    raise UserFacingError(f"无法通过{where}连接 Telegram（{type(last).__name__ if last else '未知错误'}）。")
