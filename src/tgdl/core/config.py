"""配置读写与 1.x 数据迁移。"""

from __future__ import annotations

import json
import logging
import os
import shutil
import threading
from pathlib import Path
from typing import Any

from .paths import Paths, default_download_dir

log = logging.getLogger(__name__)

DEFAULT_TEMPLATE = "{date}_{time}_{chat}_{msg_id}_{name}"

DEFAULT_API_MODE = "tdesktop"

# 方案 B：开源官方客户端公开 API 凭据预设（供用户按需选择，免去自行申请 api_id/api_hash）
API_PRESETS: dict[str, dict[str, str]] = {
    "tdesktop": {
        "name": "Telegram Desktop 内置（默认 · 推荐）",
        "short": "Desktop 内置",
        "desc": "复用 Telegram Desktop 开源官方公开凭据，开箱即扫码登录，桌面端兼容性最好。",
        "api_id": "2040",
        "api_hash": "b18441a1ff607e10a989891a5462e627",
        "device_model": "Desktop",
        "system_version": "Windows 11",
        "app_version": "5.10.0 x64",
    },
    "tandroid": {
        "name": "Telegram Android 内置（备选）",
        "short": "Android 内置",
        "desc": "复用 Telegram Android 开源官方公开凭据，当默认预设连接异常时可切换尝试。",
        "api_id": "6",
        "api_hash": "eb06d4abfb49dc3eeb1aeb98ae0f581e",
        "device_model": "Samsung Galaxy S24",
        "system_version": "Android 14",
        "app_version": "11.4.2",
    },
    "tmacos": {
        "name": "Telegram macOS 内置（备选）",
        "short": "macOS 内置",
        "desc": "复用 Telegram macOS 开源官方公开凭据，提供多一套备选客户端标识。",
        "api_id": "2834",
        "api_hash": "68875f756c9b437a8b916ca3de215815",
        "device_model": "MacBook Pro",
        "system_version": "macOS 15.0",
        "app_version": "11.4",
    },
}

DEFAULTS: dict[str, Any] = {
    "api_mode": DEFAULT_API_MODE,  # tdesktop / tandroid / tmacos / custom
    "api_id": "",
    "api_hash": "",
    # 账号：[{"id": "acc_xxx", "label": "@name", "user_id": 123, "phone": "+86..."}]
    "accounts": [],
    "active_account": "",
    # 代理
    "proxy_type": "none",  # none / socks5 / http
    "proxy_host": "127.0.0.1",
    "proxy_port": 7891,
    "proxy_user": "",
    "proxy_pass": "",
    # 下载
    "download_dir": "",
    "subfolder_per_chat": True,
    "name_template": DEFAULT_TEMPLATE,
    "video_quality": "highest",
    "max_concurrent": 2,
    "parts_per_file": 4,
    "skip_downloaded": True,
    "max_retries": 5,
    "speed_limit_mbps": 0,
    # 界面与缓存
    "theme": "auto",  # auto / light / dark
    "clipboard_mode": "prompt",  # off / prompt / auto
    "close_to_tray": True,
    "notify_on_complete": True,
    "chat_view_mode": "grid",  # grid / list
    "window_geometry": {},
    "chats_splitter_sizes": [],
    "thumb_cache_max_mb": 200,
    "migrated_v1": False,
    # 云更新
    "auto_check_update": True,
    "update_repo": "Xlattice0/tg-video-downloader",
    "skipped_version": "",
}


def atomic_write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def read_json(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


class Config:
    """线程安全的键值配置。"""

    def __init__(self, paths: Paths) -> None:
        self.paths = paths
        self._lock = threading.RLock()
        raw = read_json(paths.config, {})
        self._data: dict[str, Any] = dict(DEFAULTS)
        if isinstance(raw, dict):
            self._data.update(raw)
            # 兼容旧版配置：若此前已填写个人 api_id/api_hash 且未指定 api_mode，自动保留为 custom
            if "api_mode" not in raw:
                old_id = str(raw.get("api_id") or "").strip()
                old_hash = str(raw.get("api_hash") or "").strip()
                if old_id.isdigit() and len(old_hash) >= 16:
                    self._data["api_mode"] = "custom"
        if not self._data.get("download_dir"):
            self._data["download_dir"] = str(default_download_dir())

    def get(self, key: str, default: Any = None) -> Any:
        with self._lock:
            if key in self._data:
                return self._data[key]
            return DEFAULTS.get(key, default)

    def __getitem__(self, key: str) -> Any:
        return self.get(key)

    def set(self, **kwargs: Any) -> None:
        with self._lock:
            self._data.update(kwargs)
            self.save()

    def save(self) -> None:
        with self._lock:
            atomic_write_json(self.paths.config, self._data)

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return json.loads(json.dumps(self._data))

    # --- 便捷属性 ---
    @property
    def api_mode(self) -> str:
        mode = str(self.get("api_mode") or DEFAULT_API_MODE).strip().lower()
        if mode == "custom" or mode in API_PRESETS:
            return mode
        return DEFAULT_API_MODE

    @property
    def has_custom_api(self) -> bool:
        api_id = str(self.get("api_id") or "").strip()
        api_hash = str(self.get("api_hash") or "").strip()
        return api_id.isdigit() and len(api_hash) >= 16

    @property
    def has_api(self) -> bool:
        if self.api_mode in API_PRESETS:
            return True
        return self.has_custom_api

    def effective_api(self) -> dict[str, Any]:
        """返回当前生效的 MTProto 连接凭据与客户端指纹。"""
        mode = self.api_mode
        if mode in API_PRESETS:
            p = API_PRESETS[mode]
            return {
                "mode": mode,
                "name": p["name"],
                "short": p["short"],
                "api_id": int(p["api_id"]),
                "api_hash": p["api_hash"],
                "device_model": p["device_model"],
                "system_version": p["system_version"],
                "app_version": p["app_version"],
            }
        raw_id = str(self.get("api_id") or "").strip()
        return {
            "mode": "custom",
            "name": "自定义个人 API",
            "short": "自定义 API",
            "api_id": int(raw_id) if raw_id.isdigit() else 0,
            "api_hash": str(self.get("api_hash") or "").strip(),
            "device_model": "",
            "system_version": "",
            "app_version": "",
        }

    @property
    def download_dir(self) -> Path:
        return Path(self.get("download_dir") or default_download_dir())


def migrate_v1(paths: Paths, cfg: Config) -> list[str]:
    """把 1.x 的 API 凭据、代理、保存目录、登录会话迁移到 v2。只复制，不删除旧文件。

    返回迁移了哪些内容（给日志/提示用）。
    """
    if cfg.get("migrated_v1"):
        return []
    done: list[str] = []
    old = read_json(paths.legacy_config, {})
    if isinstance(old, dict) and old:
        updates: dict[str, Any] = {}
        if not cfg.has_custom_api and str(old.get("api_id", "")).strip():
            updates["api_id"] = str(old.get("api_id")).strip()
            updates["api_hash"] = str(old.get("api_hash", "")).strip()
            updates["api_mode"] = "custom"
            done.append("API 凭据")
        if old.get("proxy_type") and old.get("proxy_type") != "none":
            updates["proxy_type"] = str(old.get("proxy_type")).lower()
            updates["proxy_host"] = str(old.get("proxy_host") or "127.0.0.1")
            try:
                updates["proxy_port"] = int(old.get("proxy_port") or 0) or 7891
            except (TypeError, ValueError):
                pass
            updates["proxy_user"] = str(old.get("proxy_user") or "")
            updates["proxy_pass"] = str(old.get("proxy_pass") or "")
            done.append("代理设置")
        if old.get("last_save_folder"):
            updates["download_dir"] = str(old["last_save_folder"])
            done.append("保存目录")
        if old.get("video_quality"):
            updates["video_quality"] = str(old["video_quality"])
        if updates:
            cfg.set(**updates)

    src = None
    for cand in (paths.legacy_session, paths.legacy_session_bak):
        try:
            if cand.is_file() and cand.stat().st_size > 0:
                src = cand
                break
        except OSError:
            continue
    if src is not None and not cfg.get("accounts"):
        paths.accounts.mkdir(parents=True, exist_ok=True)
        acc_id = "acc_v1"
        dst = paths.accounts / f"{acc_id}.session"
        try:
            shutil.copy2(src, dst)
            cfg.set(accounts=[{"id": acc_id, "label": "旧版账号", "user_id": 0, "phone": ""}], active_account=acc_id)
            done.append("登录会话")
        except OSError as exc:
            log.warning("迁移旧会话失败: %s", exc)
    cfg.set(migrated_v1=True)
    if done:
        log.info("已从 1.x 迁移：%s", "、".join(done))
    return done
