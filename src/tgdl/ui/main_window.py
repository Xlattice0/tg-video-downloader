"""旗舰主窗口：定制遥测标题栏（实时网速胶囊 + 连接呼吸胶囊 + 一键深浅色切换）、全局快捷键、系统托盘与剪贴板智能嗅探。"""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import QPoint, QSize, QTimer, Qt
from PySide6.QtGui import QCursor, QFont, QFontMetrics, QIcon, QKeySequence, QShortcut
from PySide6.QtWidgets import QApplication, QHBoxLayout, QLabel, QSystemTrayIcon, QWidget
from qfluentwidgets import (
    Action,
    FluentIcon as FIF,
    FluentTitleBar,
    FluentWindow,
    InfoBadge,
    InfoBadgePosition,
    InfoBar,
    InfoBarIcon,
    InfoBarPosition,
    NavigationAvatarWidget,
    NavigationItemPosition,
    PrimaryPushButton,
    RoundMenu,
    SystemTrayMenu,
    TransparentToolButton,
    isDarkTheme,
    qconfig,
    setThemeColor,
)

from tgdl import APP_NAME, APP_VERSION
from tgdl.context import AppContext
from tgdl.core import media as M
from tgdl.core.links import find_links, looks_like_post_link
from tgdl.core.proxy import proxy_label
from tgdl.core.storage import STATUS_QUEUED, STATUS_RUNNING
from tgdl.core.tg_client import TelegramService
from tgdl.core.updater import DEFAULT_UPDATE_REPO, ReleaseInfo, fetch_latest_release
from tgdl.ui.common import (
    circle_pixmap,
    install_smooth_nav_indicator,
    open_folder,
    pixmap_from_bytes,
    toast_err,
    toast_ok,
    toast_warn,
)
from tgdl.ui.icons import brand_icon
from tgdl.ui.login_dialog import LoginDialog
from tgdl.ui.pages.chats_page import ChatsPage
from tgdl.ui.pages.downloads_page import DownloadsPage
from tgdl.ui.pages.links_page import LinksPage
from tgdl.ui.pages.settings_page import SettingsPage, apply_app_theme
from tgdl.ui.widgets import StatusPillButton


def app_icon() -> QIcon:
    return brand_icon()


class ProTitleBar(FluentTitleBar):
    """定制遥测标题栏：左侧品牌标识 + 版本徽章，右侧实时网速胶囊、连接/代理状态胶囊、一键主题切换。"""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.iconLabel.setFixedSize(20, 20)
        f = self.titleLabel.font()
        f.setWeight(f.Weight.DemiBold)
        self.titleLabel.setFont(f)

        self.ver_badge = QLabel(f"v{APP_VERSION}", self)
        vf = QFont()
        vf.setFamilies(["Segoe UI Variable Text", "Segoe UI", "Microsoft YaHei UI"])
        vf.setPixelSize(12)
        vf.setWeight(QFont.Weight.DemiBold)
        vf.setHintingPreference(QFont.PreferNoHinting)
        vf.setStyleStrategy(QFont.StyleStrategy.PreferAntialias | QFont.StyleStrategy.PreferQuality)
        self.ver_badge.setFont(vf)
        self.refresh_ver_badge_style()
        self.hBoxLayout.insertWidget(2, self.ver_badge, 0, Qt.AlignLeft | Qt.AlignVCenter)

        self.ctrl_wrap = QWidget(self)
        row = QHBoxLayout(self.ctrl_wrap)
        row.setContentsMargins(0, 0, 10, 0)
        row.setSpacing(8)

        self.speed_pill = StatusPillButton("↓ 0 B/s", state="speed", parent=self.ctrl_wrap)
        self.speed_pill.setToolTip("查看实时传输仪表盘 (Ctrl+3)")
        self.speed_pill.hide()

        self.conn_pill = StatusPillButton("未登录 · 直连", state="offline", parent=self.ctrl_wrap)
        self.conn_pill.setToolTip("点击切换账号或配置代理")

        self.theme_btn = TransparentToolButton(FIF.CONSTRACT, self.ctrl_wrap)
        self.theme_btn.setFixedSize(30, 28)
        self.theme_btn.setIconSize(QSize(14, 14))
        self.theme_btn.setToolTip("一键切换浅色 / 深色主题")

        row.addWidget(self.speed_pill)
        row.addWidget(self.conn_pill)
        row.addWidget(self.theme_btn)

        idx = max(0, self.hBoxLayout.count() - 1)
        self.hBoxLayout.insertWidget(idx, self.ctrl_wrap, 0, Qt.AlignRight | Qt.AlignVCenter)

    def canDrag(self, pos: QPoint) -> bool:  # noqa: N802
        for w in (self.speed_pill, self.conn_pill, self.theme_btn):
            if w.isVisible():
                top_left = w.mapTo(self, QPoint(0, 0))
                if (w.rect().translated(top_left)).contains(pos):
                    return False
        return super().canDrag(pos)

    def refresh_ver_badge_style(self) -> None:
        if isDarkTheme():
            self.ver_badge.setStyleSheet(
                "background:rgba(56,189,248,0.18);color:#38BDF8;border-radius:5px;"
                "padding:2px 8px;font-size:12px;font-weight:600;margin-left:6px;"
                "font-family:'Segoe UI Variable Text','Segoe UI','Microsoft YaHei UI';"
            )
        else:
            self.ver_badge.setStyleSheet(
                "background:rgba(14,122,230,0.12);color:#0267C1;border-radius:5px;"
                "padding:2px 8px;font-size:12px;font-weight:600;margin-left:6px;"
                "font-family:'Segoe UI Variable Text','Segoe UI','Microsoft YaHei UI';"
            )


class MainWindow(FluentWindow):
    def __init__(self, ctx: AppContext) -> None:
        super().__init__()
        self.ctx = ctx
        self._really_quit = False
        self._tray_hint_shown = False
        self._connecting = False
        self._last_clip = (QApplication.clipboard().text() or "").strip()

        apply_app_theme(ctx.cfg.get("theme"))
        setThemeColor("#0E7AE6")

        self.pro_title = ProTitleBar(self)
        self.setTitleBar(self.pro_title)
        self.setWindowTitle(APP_NAME)
        self.setWindowIcon(app_icon())
        self.resize(1200, 790)
        self.setMinimumSize(960, 620)
        self.setCustomBackgroundColor("#F3F6FB", "#181B22")
        self.setMicaEffectEnabled(True)
        if hasattr(self.stackedWidget, "view"):
            self.stackedWidget.view.setAnimationEnabled(False)
        self._win_icon_applied = False

        self.links_page = LinksPage(ctx, self)
        self.chats_page = ChatsPage(ctx, self)
        self.downloads_page = DownloadsPage(ctx, self)
        self.settings_page = SettingsPage(ctx, self)

        self.addSubInterface(self.links_page, FIF.LINK, "链接下载")
        self.addSubInterface(self.chats_page, FIF.CHAT, "对话浏览")
        self.dl_nav_item = self.addSubInterface(self.downloads_page, FIF.DOWNLOAD, "下载任务")

        self.avatar_nav = NavigationAvatarWidget("未登录", circle_pixmap(None, 32, "TG", 1), self)
        self.navigationInterface.addWidget(
            "account_nav",
            self.avatar_nav,
            onClick=self._on_account_nav_clicked,
            position=NavigationItemPosition.BOTTOM,
            tooltip="多账号管理与快捷切换",
        )
        self.addSubInterface(self.settings_page, FIF.SETTING, "设置", NavigationItemPosition.BOTTOM)
        self.navigationInterface.setExpandWidth(188)
        install_smooth_nav_indicator(self.navigationInterface.panel)

        self.dl_badge: Optional[InfoBadge] = None

        self.pro_title.speed_pill.clicked.connect(lambda: self.switchTo(self.downloads_page))
        self.pro_title.conn_pill.clicked.connect(self._on_account_nav_clicked)
        self.pro_title.theme_btn.clicked.connect(self._toggle_theme)

        self.downloads_page.countsChanged.connect(self._update_dl_badge)
        init_acc = ctx.service.account_id if ctx.service is not None else str(ctx.cfg.get("active_account") or "")
        init_active = sum(
            1
            for t in self.downloads_page.model.tasks.values()
            if t.status in (STATUS_RUNNING, STATUS_QUEUED)
            and (not t.account_id or not init_acc or t.account_id == init_acc)
        )
        self._update_dl_badge(init_active)
        self.downloads_page.telemetryChanged.connect(self._update_speed_pill)
        self.downloads_page.batchCompleted.connect(self._on_batch_completed)
        self.links_page.requestLogin.connect(self.open_login_for_current_or_new)
        self.chats_page.requestLogin.connect(self.open_login_for_current_or_new)
        self.links_page.goToDownloads.connect(lambda: self.switchTo(self.downloads_page))
        self.chats_page.goToDownloads.connect(lambda: self.switchTo(self.downloads_page))
        self.downloads_page.goToLinks.connect(lambda: self.switchTo(self.links_page))
        self.downloads_page.goToChats.connect(lambda: self.switchTo(self.chats_page))
        self.settings_page.addAccountRequested.connect(self.add_new_account)
        self.settings_page.switchAccountRequested.connect(self.switch_account)
        self.settings_page.reconnectRequested.connect(self.reconnect_current)
        self.settings_page.downloadSettingsChanged.connect(self.links_page.refresh_folder_label)
        self.settings_page.quitRequested.connect(self.quit_app)
        ctx.session_changed.connect(self._refresh_account_badge)

        self._bind_shortcuts()
        self._init_tray()
        QApplication.clipboard().dataChanged.connect(self._on_clipboard_changed)
        self._refresh_conn_pill()
        self._restore_window_geometry()
        QTimer.singleShot(150, self._startup)

    def _bind_shortcuts(self) -> None:
        QShortcut(QKeySequence("Ctrl+1"), self, activated=lambda: self.switchTo(self.links_page))
        QShortcut(QKeySequence("Ctrl+2"), self, activated=lambda: self.switchTo(self.chats_page))
        QShortcut(QKeySequence("Ctrl+3"), self, activated=lambda: self.switchTo(self.downloads_page))
        QShortcut(QKeySequence("Ctrl+4"), self, activated=lambda: self.switchTo(self.settings_page))
        QShortcut(
            QKeySequence("Ctrl+L"),
            self,
            activated=lambda: (self.switchTo(self.links_page), self.links_page.editor.setFocus()),
        )

    def _toggle_theme(self) -> None:
        target = "light" if isDarkTheme() else "dark"
        self.ctx.cfg.set(theme=target)
        apply_app_theme(target)
        self.pro_title.refresh_ver_badge_style()
        self.settings_page.sync_theme_combo(target)

    def _restore_window_geometry(self) -> None:
        geo_cfg = self.ctx.cfg.get("window_geometry")
        if isinstance(geo_cfg, dict) and all(k in geo_cfg for k in ("x", "y", "w", "h")):
            try:
                x, y, w, h = int(geo_cfg["x"]), int(geo_cfg["y"]), int(geo_cfg["w"]), int(geo_cfg["h"])
                if w >= self.minimumWidth() and h >= self.minimumHeight():
                    from PySide6.QtCore import QRect
                    rect = QRect(x, y, w, h)
                    if any(scr.availableGeometry().intersects(rect) for scr in QApplication.screens()):
                        self.setGeometry(rect)
                        if geo_cfg.get("maximized"):
                            self.showMaximized()
                        return
            except (TypeError, ValueError):
                pass
        self._center_on_screen()

    def _save_window_state(self) -> None:
        try:
            g = self.normalGeometry() if self.isMaximized() else self.geometry()
            self.ctx.cfg.set(
                window_geometry={
                    "x": g.x(),
                    "y": g.y(),
                    "w": g.width(),
                    "h": g.height(),
                    "maximized": bool(self.isMaximized()),
                },
                chats_splitter_sizes=self.chats_page.splitter.sizes(),
            )
        except Exception:  # noqa: BLE001
            pass

    def _on_batch_completed(self, count: int) -> None:
        if not self.ctx.cfg.get("notify_on_complete"):
            return
        msg = f"全部下载任务已完成，共保存 {count} 个视频！"
        if self.isVisible() and self.isActiveWindow():
            toast_ok(self, "全部下载已完成", msg, duration=4000)
        elif self.tray is not None:
            self.tray.showMessage(APP_NAME, msg, QSystemTrayIcon.Information, 4000)

    def _center_on_screen(self) -> None:
        scr = QApplication.primaryScreen()
        if scr:
            geo = scr.availableGeometry()
            self.move(geo.center().x() - self.width() // 2, geo.center().y() - self.height() // 2)

    def _init_tray(self) -> None:
        if not QSystemTrayIcon.isSystemTrayAvailable():
            self.tray = None
            return
        self.tray = QSystemTrayIcon(app_icon(), self)
        self.tray.setToolTip(f"{APP_NAME} v{APP_VERSION}")
        menu = SystemTrayMenu(parent=self)
        menu.addAction(Action(FIF.HOME, "打开主窗口", triggered=self.bring_to_front))
        menu.addAction(Action(FIF.PLAY, "全部开始下载", triggered=lambda: self.ctx.bridge.call(self.ctx.manager.resume_all)))
        menu.addAction(Action(FIF.PAUSE, "全部暂停下载", triggered=lambda: self.ctx.bridge.call(self.ctx.manager.pause_all)))
        menu.addAction(Action(FIF.FOLDER, "打开下载目录", triggered=lambda: open_folder(self.ctx.cfg.download_dir)))
        menu.addSeparator()
        menu.addAction(Action(FIF.POWER_BUTTON, "退出程序", triggered=self.quit_app))
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(self._on_tray_activated)
        self.tray.show()

    def _on_tray_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick):
            self.bring_to_front()

    def bring_to_front(self) -> None:
        if self.isMinimized():
            self.showNormal()
        else:
            self.show()
        self.raise_()
        self.activateWindow()

    def quit_app(self) -> None:
        self._save_window_state()
        self._really_quit = True
        if self.tray:
            self.tray.hide()
        self.close()
        QApplication.quit()

    def showEvent(self, e) -> None:  # noqa: N802
        super().showEvent(e)
        if not self._win_icon_applied:
            self._win_icon_applied = True
            import sys
            if sys.platform == "win32":
                try:
                    import ctypes
                    from tgdl.core.paths import resource_dir
                    rdir = resource_dir()
                    ico = rdir / "app-icon-v2.ico"
                    if not ico.is_file():
                        ico = rdir / "app-icon.ico"
                    if ico.is_file():
                        user32 = ctypes.windll.user32
                        hwnd = int(self.winId())
                        h_big = user32.LoadImageW(None, str(ico), 1, 48, 48, 0x0010)
                        h_small = user32.LoadImageW(None, str(ico), 1, 16, 16, 0x0010)
                        if h_big:
                            user32.SendMessageW(hwnd, 0x0080, 1, h_big)
                        if h_small:
                            user32.SendMessageW(hwnd, 0x0080, 0, h_small)
                        self._win_hicons = (h_big, h_small)
                except Exception:  # noqa: BLE001
                    pass

    def closeEvent(self, e) -> None:  # noqa: N802
        self._save_window_state()
        if not self._really_quit and self.tray and bool(self.ctx.cfg.get("close_to_tray")):
            e.ignore()
            self.hide()
            if not self._tray_hint_shown:
                self._tray_hint_shown = True
                self.tray.showMessage(
                    APP_NAME,
                    "已最小化到系统托盘，后台分片下载继续运行。右键托盘图标可彻底退出。",
                    QSystemTrayIcon.Information,
                    2500,
                )
            return
        if self.tray:
            self.tray.hide()
        if hasattr(self, "_win_hicons"):
            import sys
            if sys.platform == "win32":
                try:
                    import ctypes
                    for h in self._win_hicons:
                        if h:
                            ctypes.windll.user32.DestroyIcon(h)
                except Exception:  # noqa: BLE001
                    pass
                self._win_hicons = ()
        super().closeEvent(e)

    def _update_dl_badge(self, active_count: int) -> None:
        if active_count <= 0:
            if self.dl_badge is not None:
                mgr = getattr(self.dl_badge, "manager", None)
                if mgr is not None:
                    self.dl_nav_item.removeEventFilter(mgr)
                self.dl_badge.hide()
                self.dl_badge.deleteLater()
                self.dl_badge = None
            return

        if self.dl_badge is None:
            self.dl_badge = InfoBadge.attension(
                active_count,
                parent=self.navigationInterface,
                target=self.dl_nav_item,
                position=InfoBadgePosition.NAVIGATION_ITEM,
            )
        else:
            self.dl_badge.setText(str(active_count))
            self.dl_badge.adjustSize()
            mgr = getattr(self.dl_badge, "manager", None)
            if mgr is not None:
                self.dl_badge.move(mgr.position())
        self.dl_badge.show()

    def _update_speed_pill(self, bps: float, running_count: int) -> None:
        if running_count > 0:
            self.pro_title.speed_pill.set_status(f"↓ {M.fmt_bytes(bps)}/s · {running_count}", "speed")
            self.pro_title.speed_pill.show()
        else:
            self.pro_title.speed_pill.hide()

    def _refresh_conn_pill(self) -> None:
        net = proxy_label(self.ctx.cfg.snapshot())
        if self._connecting:
            self.pro_title.conn_pill.set_status(f"连接中 · {net}", "connecting")
        elif self.ctx.logged_in:
            self.pro_title.conn_pill.set_status(f"{self._current_label()} · {net}", "online")
        else:
            self.pro_title.conn_pill.set_status(f"未登录 · {net}", "offline")

    def _startup(self) -> None:
        if self.ctx.migrated:
            toast_ok(self, "已平滑导入旧版配置", "自动迁移：" + "、".join(self.ctx.migrated), duration=4500)
        active = self.ctx.accounts.active
        if self.ctx.cfg.has_api and active:
            self.switch_account(active, silent=True)
        else:
            self._show_welcome_bar()
        if bool(self.ctx.cfg.get("auto_check_update")):
            QTimer.singleShot(2500, self._check_update_silent)

    def _check_update_silent(self) -> None:
        repo = str(self.ctx.cfg.get("update_repo") or DEFAULT_UPDATE_REPO)
        cfg = self.ctx.cfg.snapshot()

        def on_ok(info: ReleaseInfo) -> None:
            if self._really_quit or not info.has_update:
                return
            if info.force_update:
                self._open_update_dialog(info)
                return
            if info.version == str(self.ctx.cfg.get("skipped_version") or ""):
                return
            self._show_action_infobar(
                f"发现新版本 v{info.version}",
                info.name or "支持一键本地下载并原地更新，无需手动去 GitHub 下载。",
                "查看并更新",
                FIF.UPDATE,
                lambda: self._open_update_dialog(info),
                duration=12000,
            )

        self.ctx.bridge.run_blocking(fetch_latest_release, repo, cfg, ok=on_ok, err=lambda _m, _e: None)

    def _open_update_dialog(self, info: ReleaseInfo) -> None:
        from tgdl.ui.update_dialog import UpdateDialog

        dlg = UpdateDialog(self.ctx, info, self)
        dlg.quitRequested.connect(self.quit_app)
        dlg.exec()

    def _show_action_infobar(
        self,
        title: str,
        content: str,
        btn_text: str,
        btn_icon,
        on_click,
        duration: int = 7500,
    ) -> InfoBar:
        max_text_w = min(380, max(240, self.width() - 180))
        bar = InfoBar(
            InfoBarIcon.INFORMATION,
            title,
            content,
            orient=Qt.Vertical,
            isClosable=True,
            duration=duration,
            position=InfoBarPosition.BOTTOM_RIGHT,
            parent=self,
        )
        bar.title = QFontMetrics(bar.titleLabel.font()).elidedText(title, Qt.ElideRight, max_text_w)
        bar.content = QFontMetrics(bar.contentLabel.font()).elidedText(content, Qt.ElideMiddle, max_text_w)
        bar.titleLabel.setText(bar.title)
        bar.contentLabel.setText(bar.content)
        btn = PrimaryPushButton(btn_icon, btn_text) if btn_icon is not None else PrimaryPushButton(btn_text)
        btn.clicked.connect(lambda: (bar.close(), on_click()))
        bar.addWidget(btn)
        bar.adjustSize()
        bar.show()
        return bar

    def _show_welcome_bar(self) -> None:
        self._show_action_infobar(
            f"欢迎使用 {APP_NAME} v{APP_VERSION}",
            "国内网络可先在「设置」探测代理端口，随后扫码登录。",
            "扫码登录",
            FIF.QRCODE,
            self.open_login_for_current_or_new,
            duration=8000,
        )

    def _exec_login_dialog(self, acc_id: str) -> bool:
        dlg = LoginDialog(self.ctx, acc_id, self)
        jumped_to_proxy = [False]
        dlg.openProxyRequested.connect(lambda: jumped_to_proxy.__setitem__(0, True))
        ok = bool(dlg.exec())
        if jumped_to_proxy[0]:
            self.switchTo(self.settings_page)
            self.settings_page.focus_proxy_section()
        return ok

    def open_login_for_current_or_new(self) -> None:
        acc_id = self.ctx.accounts.active or self.ctx.accounts.new_id()
        if self._exec_login_dialog(acc_id):
            self.ctx.session_changed.emit()
            toast_ok(self, "登录成功", f"已连接账号：{self._current_label()}")

    def add_new_account(self) -> None:
        acc_id = self.ctx.accounts.new_id()
        if self._exec_login_dialog(acc_id):
            self.ctx.session_changed.emit()
            toast_ok(self, "新账号已就绪", self._current_label())
        else:
            prev = self.ctx.accounts.active
            if prev and (self.ctx.service is None or self.ctx.service.me is None):
                self.switch_account(prev, silent=True)

    def switch_account(self, account_id: str, silent: bool = False) -> None:
        if not self.ctx.cfg.has_api:
            self.open_login_for_current_or_new()
            return
        self.ctx.accounts.set_active(account_id)
        self._connecting = True
        self.avatar_nav.setName("正在连接…")
        self._refresh_conn_pill()

        def on_ok(svc: TelegramService) -> None:
            self._connecting = False
            if svc.me is not None:
                self.ctx.session_changed.emit()
                if not silent:
                    toast_ok(self, "已切换账号", f"当前在线：{self._current_label()}")
            else:
                self._refresh_account_badge()
                toast_warn(self, "登录会话需要重新验证", "请使用手机扫码或验证码重新登录。")
                if self._exec_login_dialog(account_id):
                    self.ctx.session_changed.emit()

        def on_err(msg: str, _e: BaseException) -> None:
            self._connecting = False
            self._refresh_account_badge()
            toast_err(self, "连接 Telegram 失败", msg)

        self.ctx.bridge.run(self.ctx.open_account(account_id), ok=on_ok, err=on_err)

    def reconnect_current(self) -> None:
        self._refresh_conn_pill()
        acc_id = self.ctx.accounts.active
        if acc_id and self.ctx.cfg.has_api:
            self.switch_account(acc_id)

    def _current_label(self) -> str:
        for a in self.ctx.accounts.all():
            if a["id"] == self.ctx.accounts.active:
                return a.get("label") or "已登录"
        return "已登录" if self.ctx.logged_in else "未登录"

    def _refresh_account_badge(self) -> None:
        self._refresh_conn_pill()
        if not self.ctx.logged_in or self.ctx.service is None:
            self.avatar_nav.setName("未登录（点击连接）")
            self.avatar_nav.setAvatar(circle_pixmap(None, 32, "TG", 1))
            return
        label = self._current_label()
        self.avatar_nav.setName(label)
        seed = int(getattr(self.ctx.service.me, "id", 1) or 1)
        self.avatar_nav.setAvatar(circle_pixmap(None, 32, label.lstrip("@"), seed))
        svc = self.ctx.service

        def apply_av(raw: Optional[bytes]) -> None:
            pm = pixmap_from_bytes(raw)
            if pm is not None:
                self.avatar_nav.setAvatar(circle_pixmap(pm, 32, label, seed))

        self.ctx.bridge.run(svc.my_avatar(), ok=apply_av)

    def _on_account_nav_clicked(self) -> None:
        accs = self.ctx.accounts.all()
        if not accs or not self.ctx.logged_in:
            self.open_login_for_current_or_new()
            return
        menu = RoundMenu(parent=self)
        active = self.ctx.accounts.active
        for a in accs:
            mark = "● " if a["id"] == active else "    "
            phone = f" ({a['phone']})" if a.get("phone") else ""
            menu.addAction(Action(
                FIF.PEOPLE,
                f"{mark}{a.get('label') or a['id']}{phone}",
                triggered=lambda _=False, aid=a["id"]: self.switch_account(aid) if aid != active else None,
            ))
        menu.addSeparator()
        menu.addAction(Action(FIF.ADD, "扫码添加新账号", triggered=self.add_new_account))
        menu.addAction(Action(FIF.GLOBE, "网络代理与测速", triggered=lambda: (
            self.switchTo(self.settings_page), self.settings_page.focus_proxy_section()
        )))
        menu.addAction(Action(FIF.SETTING, "更多设置", triggered=lambda: self.switchTo(self.settings_page)))
        menu.exec(QCursor.pos())

    def ignore_next_clipboard(self, text: str) -> None:
        """程序内部主动写入剪贴板前调用，防止自我触发剪贴板嗅探提示。"""
        self._last_clip = (text or "").strip()

    def _on_clipboard_changed(self) -> None:
        mode = str(self.ctx.cfg.get("clipboard_mode") or "prompt")
        if mode == "off":
            return
        text = (QApplication.clipboard().text() or "").strip()
        if not text or text == self._last_clip:
            return
        self._last_clip = text
        if self.links_page.editor.hasFocus():
            return
        links = [u for u in find_links(text) if looks_like_post_link(u)]
        if not links:
            return

        if mode == "auto" and self.ctx.logged_in:
            self.links_page.append_and_submit(links, auto_start=True)
            return

        content = links[0] if len(links) == 1 else f"{links[0]} 等 {len(links)} 条"
        self._show_action_infobar(
            f"嗅探到 {len(links)} 条 Telegram 视频链接",
            content,
            "立即下载",
            FIF.DOWNLOAD,
            lambda: (
                self.bring_to_front(),
                self.switchTo(self.links_page),
                self.links_page.append_and_submit(links, auto_start=self.ctx.logged_in),
            ),
            duration=7500,
        )
