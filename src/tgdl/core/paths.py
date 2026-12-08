"""数据目录定位。

- 便携版（exe 旁有 portable.dat）：exe 所在目录
- 其他情况（安装版、源码运行）：%LOCALAPPDATA%\\TGVideoDownloader

与 1.x 安装版共用同一个根目录，但 v2 的文件都放在独立名字下（config_v2.json、
accounts/、tasks_v2.json），不会和旧版互相覆盖。
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

from tgdl import APP_DIR_NAME


def _writable(path: Path) -> bool:
    try:
        path.mkdir(parents=True, exist_ok=True)
        probe = path / ".write_test"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink(missing_ok=True)
        return True
    except OSError:
        return False


def resource_dir() -> Path:
    """随程序发布的只读资源（图标等）。"""
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
    return Path(__file__).resolve().parents[3]


def app_root() -> Path:
    override = os.environ.get("TGDL_HOME")
    if override:
        p = Path(override)
        p.mkdir(parents=True, exist_ok=True)
        return p
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        if (exe_dir / "portable.dat").is_file():
            return exe_dir
    local = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local")) / APP_DIR_NAME
    if _writable(local):
        return local
    return Path.home() / f".{APP_DIR_NAME}"


class Paths:
    """所有数据文件路径集中在这里，测试时可以整体指向临时目录。"""

    def __init__(self, root: Path | None = None) -> None:
        self.root = Path(root) if root else app_root()
        self.data = self.root / "data"
        self.config = self.data / "config_v2.json"
        self.accounts = self.data / "accounts"
        self.tasks = self.data / "tasks_v2.json"
        self.index = self.data / "downloads_index.json"
        self.thumbs = self.data / "thumbs"
        self.avatars = self.data / "avatars"
        self.logs = self.data / "logs"
        # 1.x 遗留文件
        self.legacy_config = self.data / "config.json"
        self.legacy_session = self.data / "tg_session.session"
        self.legacy_session_bak = self.data / "tg_session.session.bak"

    def ensure(self) -> "Paths":
        for p in (self.data, self.accounts, self.thumbs, self.avatars, self.logs):
            p.mkdir(parents=True, exist_ok=True)
        return self


def default_download_dir() -> Path:
    home = Path(os.environ.get("USERPROFILE") or Path.home())
    downloads = home / "Downloads"
    if downloads.exists():
        return downloads / "TG视频下载"
    return app_root() / "downloads"
