"""云更新提示与下载安装弹窗。"""

from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QUrl, Qt, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QHBoxLayout, QLabel, QWidget
from qfluentwidgets import (
    BodyLabel,
    CaptionLabel,
    FluentIcon as FIF,
    HyperlinkButton,
    MessageBoxBase,
    ProgressBar,
    SubtitleLabel,
    TextEdit,
    TransparentPushButton,
)

from tgdl import APP_VERSION
from tgdl.context import AppContext
from tgdl.core import media as M
from tgdl.core.updater import ReleaseInfo, apply_local_update, detect_install_mode, download_release_asset
from tgdl.ui.common import toast_err, toast_ok


class UpdateDialog(MessageBoxBase):
    """显示新版本发行说明，支持本地拉取并原地更新。"""

    quitRequested = Signal()
    progressSignal = Signal(int, int)

    def __init__(
        self,
        ctx: AppContext,
        info: ReleaseInfo,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self.info = info
        self._cancel_event = threading.Event()
        self._downloading = False
        self._dl_start_t = 0.0

        mode = detect_install_mode()
        mode_text = {
            "installed": "安装版 · 静默覆盖安装",
            "portable": "便携版 · 原地覆盖并自动重启",
            "source": "源码运行 · 下载安装包执行更新",
        }.get(mode, mode)

        title_txt = (
            f"发现安全强制更新 v{info.version}（必须更新后继续使用）"
            if info.force_update
            else f"发现新版本 v{info.version}"
        )
        self.viewLayout.addWidget(SubtitleLabel(title_txt))

        ver_row = QHBoxLayout()
        ver_row.setSpacing(8)
        badge = QLabel(f"v{APP_VERSION}  →  v{info.version}")
        badge.setStyleSheet(
            "background:rgba(14,122,230,0.14);color:#0E7AE6;border-radius:6px;"
            "padding:3px 10px;font-size:12px;font-weight:700;"
        )
        ver_row.addWidget(badge)
        if info.asset_name:
            size_txt = M.fmt_bytes(info.asset_size) if info.asset_size else "未知大小"
            meta = CaptionLabel(f"{info.asset_name} · {size_txt} · {mode_text}")
        else:
            meta = CaptionLabel("当前 Release 未附带二进制包，将打开 GitHub 发布页")
        meta.setTextColor("#64748B", "#94A3B8")
        ver_row.addWidget(meta, 1)
        self.viewLayout.addLayout(ver_row)

        if info.name and info.name != info.tag:
            title_lbl = BodyLabel(info.name)
            self.viewLayout.addWidget(title_lbl)

        notes = TextEdit()
        notes.setReadOnly(True)
        notes.setMarkdown(info.notes or "作者暂未填写更新日志。")
        notes.setMinimumHeight(180)
        notes.setMaximumHeight(260)
        self.viewLayout.addWidget(notes)

        self.progress_bar = ProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.hide()
        self.viewLayout.addWidget(self.progress_bar)

        self.progress_lbl = CaptionLabel("")
        self.progress_lbl.setTextColor("#64748B", "#94A3B8")
        self.progress_lbl.hide()
        self.viewLayout.addWidget(self.progress_lbl)

        extra_row = QHBoxLayout()
        self.btn_skip = TransparentPushButton("跳过此版本")
        self.btn_skip.clicked.connect(self._skip_version)
        self.btn_skip.setVisible(not info.force_update)
        extra_row.addWidget(self.btn_skip)
        extra_row.addStretch(1)
        if info.html_url:
            link_btn = HyperlinkButton(info.html_url, "查看 GitHub 发布页")
            link_btn.setIcon(FIF.GLOBE)
            extra_row.addWidget(link_btn)
        self.viewLayout.addLayout(extra_row)

        self.yesButton.setText("立即下载并更新" if info.asset_url else "前往 GitHub 下载")
        self.cancelButton.setText("退出软件" if info.force_update else "稍后提醒")
        self.widget.setMinimumWidth(560)

        self.progressSignal.connect(self._on_progress)
        self._disconnect_default_accept()
        self.yesButton.clicked.connect(self._on_primary_clicked)
        self.cancelButton.clicked.connect(self._on_cancel_clicked)

    def _disconnect_default_accept(self) -> None:
        try:
            self.yesButton.clicked.disconnect()
        except (TypeError, RuntimeError):
            pass
        try:
            self.cancelButton.clicked.disconnect()
        except (TypeError, RuntimeError):
            pass

    def _skip_version(self) -> None:
        self._cancel_event.set()
        self.ctx.cfg.set(skipped_version=self.info.version)
        self.reject()

    def _on_cancel_clicked(self) -> None:
        self._cancel_event.set()
        self.reject()
        if self.info.force_update and not self._downloading:
            self.quitRequested.emit()

    def reject(self) -> None:  # noqa: N802
        self._cancel_event.set()
        super().reject()
        if self.info.force_update and not self._downloading:
            self.quitRequested.emit()

    def _on_primary_clicked(self) -> None:
        if not self.info.asset_url:
            QDesktopServices.openUrl(QUrl(self.info.html_url))
            self.accept()
            return
        if self._downloading:
            return
        self._start_download()

    def _start_download(self) -> None:
        self._downloading = True
        self._dl_start_t = time.monotonic()
        self._cancel_event.clear()
        self.yesButton.setEnabled(False)
        self.yesButton.setText("正在下载更新…")
        self.cancelButton.setText("取消下载")
        self.progress_bar.setValue(0)
        self.progress_bar.show()
        self.progress_lbl.setText("正在连接 GitHub Releases 下载更新包…")
        self.progress_lbl.show()

        dest_dir = self.ctx.paths.data / "updates"
        cfg = self.ctx.cfg.snapshot()

        def worker() -> Path:
            return download_release_asset(
                self.info,
                dest_dir,
                cfg,
                on_progress=lambda d, t: self.progressSignal.emit(d, t),
                cancel_event=self._cancel_event,
            )

        def on_ok(pkg_path: Path) -> None:
            self._downloading = False
            try:
                should_quit, msg = apply_local_update(pkg_path, self.info.asset_kind)
            except Exception as exc:  # noqa: BLE001
                self.yesButton.setEnabled(True)
                self.yesButton.setText("重试下载并更新")
                self.cancelButton.setText("关闭")
                self.progress_lbl.setText(f"启动更新失败：{exc}")
                toast_err(self.window(), "更新启动失败", str(exc))
                return

            self.progress_lbl.setText(msg)
            toast_ok(self.window(), "更新就绪", msg, duration=3000)
            self.accept()
            if should_quit:
                self.quitRequested.emit()

        def on_err(msg: str, _exc: BaseException) -> None:
            self._downloading = False
            if self._cancel_event.is_set():
                return
            self.yesButton.setEnabled(True)
            self.yesButton.setText("重试下载并更新")
            self.cancelButton.setText("关闭")
            self.progress_lbl.setText(f"下载失败：{msg}")
            toast_err(self.window(), "云更新下载失败", msg)

        self.ctx.bridge.run_blocking(worker, ok=on_ok, err=on_err)

    def _on_progress(self, done: int, total: int) -> None:
        elapsed = max(0.2, time.monotonic() - self._dl_start_t) if self._dl_start_t else 0.0
        speed_txt = f" · {M.fmt_bytes(done / elapsed)}/s" if elapsed > 0 and done > 0 else ""
        if total > 0:
            pct = max(0, min(100, int(done * 100 / total)))
            self.progress_bar.setRange(0, 100)
            self.progress_bar.setValue(pct)
            self.progress_lbl.setText(f"已下载 {M.fmt_bytes(done)} / {M.fmt_bytes(total)}（{pct}%）{speed_txt}")
        else:
            self.progress_bar.setRange(0, 0)
            self.progress_lbl.setText(f"已下载 {M.fmt_bytes(done)}{speed_txt}…")
