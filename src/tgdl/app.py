"""应用程序入口：高 DPI、任务栏 AppUserModelID、单实例唤醒、滚动日志、优雅退出。"""

from __future__ import annotations

import ctypes
import logging
import sys
from logging.handlers import RotatingFileHandler
from typing import Optional

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication

from tgdl import APP_NAME, APP_USER_MODEL_ID
from tgdl.context import AppContext
from tgdl.core.paths import Paths, resource_dir
from tgdl.ui.main_window import MainWindow, app_icon

SINGLE_INSTANCE_KEY = "Xlattice0_TGVideoDownloader_v2"


def _set_win_app_id() -> None:
    if sys.platform == "win32":
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_USER_MODEL_ID)
        except Exception:  # noqa: BLE001
            pass


def _setup_logging(paths: Paths) -> None:
    paths.ensure()
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s", "%Y-%m-%d %H:%M:%S")
    fh = RotatingFileHandler(paths.logs / "app.log", maxBytes=2 * 1024 * 1024, backupCount=2, encoding="utf-8")
    fh.setFormatter(fmt)
    root.addHandler(fh)
    logging.getLogger("telethon").setLevel(logging.WARNING)


def _try_wake_existing() -> bool:
    sock = QLocalSocket()
    sock.connectToServer(SINGLE_INSTANCE_KEY)
    if sock.waitForConnected(250):
        sock.write(b"SHOW")
        sock.waitForBytesWritten(250)
        sock.disconnectFromServer()
        return True
    return False


class SingleInstanceServer:
    def __init__(self, on_wake) -> None:
        self.server = QLocalServer()
        QLocalServer.removeServer(SINGLE_INSTANCE_KEY)
        self.server.listen(SINGLE_INSTANCE_KEY)
        self._on_wake = on_wake
        self.server.newConnection.connect(self._handle)

    def _handle(self) -> None:
        conn = self.server.nextPendingConnection()
        if conn is not None:
            conn.waitForReadyRead(200)
            conn.close()
            self._on_wake()


def main(argv: Optional[list[str]] = None) -> int:
    _set_win_app_id()
    QApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication(argv if argv is not None else sys.argv)
    app.setApplicationName(APP_NAME)
    app.setQuitOnLastWindowClosed(False)

    if _try_wake_existing():
        return 0

    if sys.platform == "win32":
        f = QFont()
        f.setFamilies(["Segoe UI Variable Text", "Segoe UI", "Microsoft YaHei UI"])
        f.setPointSize(10)
        f.setStyleStrategy(QFont.StyleStrategy.PreferAntialias | QFont.StyleStrategy.PreferQuality)
        app.setFont(f)
    app.setWindowIcon(app_icon())

    paths = Paths().ensure()
    _setup_logging(paths)

    ctx = AppContext(paths)
    win = MainWindow(ctx)
    guard = SingleInstanceServer(win.bring_to_front)  # noqa: F841
    app.aboutToQuit.connect(ctx.shutdown)
    win.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
