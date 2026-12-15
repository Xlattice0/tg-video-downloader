"""旗舰级分步登录向导：品牌顶栏 + 步骤指示器 + 高清扫码登录（首选）/ 手机号验证码 / 2FA 云密码。"""

from __future__ import annotations

import asyncio
import io
from typing import Optional

from PySide6.QtCore import QRectF, QTimer, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QHBoxLayout, QLabel, QStackedWidget, QVBoxLayout, QWidget
from qfluentwidgets import (
    BodyLabel,
    CaptionLabel,
    ComboBox,
    FluentIcon as FIF,
    HyperlinkButton,
    IndeterminateProgressRing,
    LineEdit,
    MessageBoxBase,
    PasswordLineEdit,
    PrimaryPushButton,
    PushButton,
    StrongBodyLabel,
    SubtitleLabel,
    TransparentPushButton,
    isDarkTheme,
    themeColor,
)

from tgdl.context import AppContext
from tgdl.core.config import API_PRESETS
from tgdl.core.errors import NeedPasswordError
from tgdl.core.proxy import proxy_label
from tgdl.core.tg_client import TelegramService
from tgdl.ui.common import text_color
from tgdl.ui.icons import brand_pixmap


def qr_pixmap(url: str, size: int = 216) -> QPixmap:
    import segno

    buf = io.BytesIO()
    segno.make(url, error="m").save(buf, kind="png", scale=8, border=2)
    pm = QPixmap()
    pm.loadFromData(buf.getvalue(), "PNG")
    return pm.scaled(size, size, Qt.KeepAspectRatio, Qt.SmoothTransformation)


class _StepIndicator(QWidget):
    """两步进度胶囊条：① 扫码 / 验证 → ② 两步密码（内置免填 API，随时可切换）。"""

    STEPS = ("1. 扫码 / 验证", "2. 两步密码")

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.step = 0
        self.setFixedHeight(28)

    def set_step(self, idx: int) -> None:
        self.step = idx
        self.update()

    def paintEvent(self, _e) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing)
        accent = QColor(themeColor())
        dark = isDarkTheme()
        w = self.width()
        n = max(1, len(self.STEPS))
        seg_w = (w - (n - 1) * 8) / float(n)
        f = QFont(self.font())
        f.setPixelSize(12)
        f.setWeight(QFont.DemiBold)
        p.setFont(f)

        for i, label in enumerate(self.STEPS):
            r = QRectF(i * (seg_w + 8), 2, seg_w, 24)
            path = QPainterPath()
            path.addRoundedRect(r, 6, 6)
            if i == self.step:
                bg = QColor(accent)
                bg.setAlpha(42 if dark else 26)
                p.fillPath(path, bg)
                p.setPen(QPen(accent, 1.1))
                p.drawPath(path)
                p.setPen(accent)
            elif i < self.step:
                bg = QColor("#10B981")
                bg.setAlpha(30 if dark else 20)
                p.fillPath(path, bg)
                p.setPen(QColor("#10B981"))
            else:
                p.fillPath(path, QColor(255, 255, 255, 10) if dark else QColor(15, 23, 42, 8))
                p.setPen(text_color(True))
            p.drawText(r, Qt.AlignCenter, label)
        p.end()


class _Page(QWidget):
    def __init__(self, title: str, desc: str = "") -> None:
        super().__init__()
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(0, 4, 0, 0)
        self.lay.setSpacing(10)
        self.title = SubtitleLabel(title)
        self.lay.addWidget(self.title)
        if desc:
            d = BodyLabel(desc)
            d.setWordWrap(True)
            d.setTextColor("#64748B", "#94A3B8")
            self.lay.addWidget(d)
        self.error = CaptionLabel("")
        self.error.setTextColor("#DC2626", "#FCA5A5")
        self.error.setWordWrap(True)
        self.error.hide()

    def finish(self) -> None:
        self.lay.addWidget(self.error)
        self.lay.addStretch(1)

    def show_error(self, text: str) -> None:
        self.error.setText(text)
        self.error.setVisible(bool(text))


class LoginDialog(MessageBoxBase):
    """exec() 返回 True 表示登录成功；openProxyRequested 表示用户希望先去设置代理。"""

    qrUpdated = Signal(str)
    openProxyRequested = Signal()

    def __init__(self, ctx: AppContext, account_id: str, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self.account_id = account_id
        self.svc: Optional[TelegramService] = None
        self.phone = ""
        self._closed = False
        self._conn_future = None
        self._qr_future = None
        self._qr_secs = 30
        self._qr_tick = QTimer(self)
        self._qr_tick.setInterval(1000)
        self._qr_tick.timeout.connect(self._on_qr_tick)

        brand_row = QHBoxLayout()
        brand_row.setSpacing(12)
        logo = QLabel(self)
        dpr = self.devicePixelRatioF() or 1.0
        logo.setPixmap(brand_pixmap(40, dpr))
        logo.setFixedSize(40, 40)
        brand_row.addWidget(logo)

        btxt = QVBoxLayout()
        btxt.setSpacing(1)
        btxt.addWidget(StrongBodyLabel("扫码连接你的 Telegram 账号"))
        self.net_lbl = CaptionLabel("")
        self.net_lbl.setTextColor("#64748B", "#94A3B8")
        btxt.addWidget(self.net_lbl)
        brand_row.addLayout(btxt, 1)
        self.viewLayout.addLayout(brand_row)

        self.steps = _StepIndicator(self)
        self.viewLayout.addWidget(self.steps)

        self.stack = QStackedWidget(self)
        self.stack.setMinimumWidth(440)
        self.viewLayout.addWidget(self.stack)
        self.yesButton.hide()
        self.cancelButton.setText("关闭")
        self.widget.setMinimumWidth(500)

        self._build_api()
        self._build_connecting()
        self._build_qr()
        self._build_phone()
        self._build_code()
        self._build_password()
        self._refresh_api_labels()
        self.qrUpdated.connect(self._set_qr)

        if ctx.cfg.has_api:
            self._switch(self.p_conn, 0)
            QTimer.singleShot(0, self._start_initial_connect)
        else:
            self._switch(self.p_api, 0)

    def _start_initial_connect(self) -> None:
        if not self._closed and self.ctx.cfg.has_api:
            self._connect()

    def _refresh_api_labels(self) -> None:
        api = self.ctx.cfg.effective_api() if self.ctx.cfg.has_api else {"short": "未配置自定义 API"}
        self.net_lbl.setText(
            f"当前通道：{proxy_label(self.ctx.cfg.snapshot())} · 凭据：{api['short']}"
        )
        if hasattr(self, "qr_api_btn"):
            self.qr_api_btn.setText(f"切换登录凭据（当前：{api['short']}）")

    def _switch(self, page: QWidget, step: int) -> None:
        self.steps.set_step(step)
        self.stack.setCurrentWidget(page)

    def _build_api(self) -> None:
        p = self.p_api = _Page(
            "选择 Telegram 登录凭据（可选）",
            "默认内置官方开源客户端公开凭据，免申请即可直接扫码；也可以随时切换备选预设或填入个人 api_id / api_hash。",
        )
        self.api_mode_combo = ComboBox()
        for key, preset in API_PRESETS.items():
            self.api_mode_combo.addItem(preset["name"], userData=key)
        self.api_mode_combo.addItem("自定义个人 API 凭据（my.telegram.org）", userData="custom")
        cur_mode = self.ctx.cfg.api_mode
        idx = next(
            (i for i in range(self.api_mode_combo.count()) if self.api_mode_combo.itemData(i) == cur_mode),
            0,
        )
        self.api_mode_combo.setCurrentIndex(idx)
        self.api_mode_combo.currentIndexChanged.connect(self._on_api_mode_changed)

        self.api_mode_desc = CaptionLabel("")
        self.api_mode_desc.setWordWrap(True)
        self.api_mode_desc.setTextColor("#64748B", "#94A3B8")

        self.custom_api_box = QWidget()
        c_lay = QVBoxLayout(self.custom_api_box)
        c_lay.setContentsMargins(0, 4, 0, 0)
        c_lay.setSpacing(8)
        link = HyperlinkButton("https://my.telegram.org/apps", "在浏览器打开 my.telegram.org/apps", self)
        self.api_id = LineEdit()
        self.api_id.setPlaceholderText("api_id（纯数字，例如 12345678）")
        self.api_id.setText(str(self.ctx.cfg.get("api_id") or ""))
        self.api_hash = LineEdit()
        self.api_hash.setPlaceholderText("api_hash（32 位字母与数字组合）")
        self.api_hash.setText(str(self.ctx.cfg.get("api_hash") or ""))
        for w in (link, self.api_id, self.api_hash):
            c_lay.addWidget(w)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)
        btn = PrimaryPushButton(FIF.ACCEPT, "保存并立即扫码连接")
        btn.clicked.connect(self._save_api)
        back = TransparentPushButton(FIF.QRCODE, "返回")
        back.clicked.connect(self._back_from_api)
        btn_row.addWidget(btn, 1)
        btn_row.addWidget(back)

        p.lay.addWidget(self.api_mode_combo)
        p.lay.addWidget(self.api_mode_desc)
        p.lay.addWidget(self.custom_api_box)
        p.lay.addLayout(btn_row)
        p.finish()
        self.stack.addWidget(p)
        self._on_api_mode_changed()

    def _on_api_mode_changed(self) -> None:
        mode = str(self.api_mode_combo.currentData() or "tdesktop")
        is_custom = mode == "custom"
        self.custom_api_box.setVisible(is_custom)
        if is_custom:
            self.api_mode_desc.setText("使用你在 my.telegram.org 申请的专属凭据，仅保存在本机，稳定性与隔离度最高。")
        else:
            preset = API_PRESETS.get(mode) or next(iter(API_PRESETS.values()))
            self.api_mode_desc.setText(f"{preset['desc']}（API ID: {preset['api_id']}）")
        self.p_api.show_error("")

    def _back_from_api(self) -> None:
        if self.svc is not None:
            self._go_qr()
        elif self.ctx.cfg.has_api:
            self._connect()

    def _open_api_picker(self) -> None:
        self._cancel_pending()
        cur_mode = self.ctx.cfg.api_mode
        idx = next(
            (i for i in range(self.api_mode_combo.count()) if self.api_mode_combo.itemData(i) == cur_mode),
            0,
        )
        self.api_mode_combo.setCurrentIndex(idx)
        self.api_id.setText(str(self.ctx.cfg.get("api_id") or ""))
        self.api_hash.setText(str(self.ctx.cfg.get("api_hash") or ""))
        self._on_api_mode_changed()
        self._switch(self.p_api, 0)

    def _build_connecting(self) -> None:
        p = self.p_conn = _Page("正在握手 Telegram 数据中心…", "国内网络若未开启 TUN，建议先在「设置 → 网络代理」配置本地 Clash / v2rayN 端口。")
        ring = IndeterminateProgressRing()
        ring.setFixedSize(44, 44)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(ring)
        row.addStretch(1)
        p.lay.addSpacing(12)
        p.lay.addLayout(row)
        p.lay.addSpacing(8)

        act_row = QHBoxLayout()
        self.conn_retry = PrimaryPushButton(FIF.SYNC, "重新连接")
        self.conn_retry.clicked.connect(self._connect)
        self.conn_retry.hide()
        self.conn_proxy = PushButton(FIF.GLOBE, "去设置网络代理")
        self.conn_proxy.clicked.connect(self._go_proxy)
        self.conn_proxy.hide()
        act_row.addWidget(self.conn_retry)
        act_row.addWidget(self.conn_proxy)
        p.lay.addLayout(act_row)

        self.conn_api = TransparentPushButton(FIF.CERTIFICATE, "切换登录凭据（内置预设 / 自定义 API）")
        self.conn_api.clicked.connect(self._open_api_picker)
        p.lay.addWidget(self.conn_api)
        p.finish()
        self.stack.addWidget(p)

    def _build_qr(self) -> None:
        p = self.p_qr = _Page("手机 Telegram 扫码登录（免填 API）", "打开手机 Telegram → 设置 → 设备 → 连接桌面设备，对准下方二维码即可秒登。")
        self.qr_label = QLabel()
        self.qr_label.setFixedSize(236, 236)
        self.qr_label.setAlignment(Qt.AlignCenter)
        self.qr_label.setStyleSheet(
            "background:white;border-radius:16px;border:2px solid rgba(2,132,199,0.28);color:#334155;"
        )
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(self.qr_label)
        row.addStretch(1)
        p.lay.addLayout(row)
        self.qr_countdown = CaptionLabel("二维码有效倒计时：30 秒 · 无需等待短信验证码")
        self.qr_countdown.setAlignment(Qt.AlignCenter)
        self.qr_countdown.setTextColor("#64748B", "#94A3B8")
        p.lay.addWidget(self.qr_countdown)

        qr_actions = QHBoxLayout()
        qr_actions.setSpacing(8)
        self.qr_refresh_btn = TransparentPushButton(FIF.SYNC, "立即刷新二维码")
        self.qr_refresh_btn.clicked.connect(self._go_qr)
        sw = PushButton(FIF.PHONE, "改用手机号登录")
        sw.clicked.connect(self._go_phone)
        qr_actions.addWidget(self.qr_refresh_btn)
        qr_actions.addWidget(sw)
        p.lay.addLayout(qr_actions)

        self.qr_api_btn = TransparentPushButton(FIF.CERTIFICATE, "切换登录凭据")
        self.qr_api_btn.clicked.connect(self._open_api_picker)
        p.lay.addWidget(self.qr_api_btn)
        p.finish()
        self.stack.addWidget(p)

    def _build_phone(self) -> None:
        p = self.p_phone = _Page("手机号验证码登录", "中国大陆可直接填 11 位手机号（自动补 +86），其他国家/地区请带国际区号。")
        self.phone_edit = LineEdit()
        self.phone_edit.setPlaceholderText("+86 138 0000 0000")
        self.phone_edit.returnPressed.connect(self._send_code)
        self.phone_btn = PrimaryPushButton(FIF.SEND, "发送登录验证码")
        self.phone_btn.clicked.connect(self._send_code)
        back = TransparentPushButton(FIF.QRCODE, "返回手机扫码登录")
        back.clicked.connect(self._go_qr)
        for w in (self.phone_edit, self.phone_btn, back):
            p.lay.addWidget(w)
        p.finish()
        self.stack.addWidget(p)

    def _build_code(self) -> None:
        p = self.p_code = _Page("输入 Telegram 验证码", "请优先打开你已登录的 Telegram 客户端查看官方「Telegram」会话发来的 5 位数字码。")
        self.code_edit = LineEdit()
        self.code_edit.setPlaceholderText("5 位验证码")
        self.code_edit.returnPressed.connect(self._submit_code)
        self.code_btn = PrimaryPushButton(FIF.ACCEPT, "验证并登录")
        self.code_btn.clicked.connect(self._submit_code)
        back = TransparentPushButton("返回修改手机号")
        back.clicked.connect(lambda: self._switch(self.p_phone, 0))
        for w in (self.code_edit, self.code_btn, back):
            p.lay.addWidget(w)
        p.finish()
        self.stack.addWidget(p)

    def _build_password(self) -> None:
        p = self.p_pw = _Page("两步验证（2FA 云密码）", "此账号启用了两步验证保护，请输入你设置的 Telegram 云密码。")
        self.pw_edit = PasswordLineEdit()
        self.pw_edit.setPlaceholderText("输入 Telegram 云密码")
        self.pw_edit.returnPressed.connect(self._submit_pw)
        self.pw_btn = PrimaryPushButton(FIF.ACCEPT, "解锁并完成登录")
        self.pw_btn.clicked.connect(self._submit_pw)
        p.lay.addWidget(self.pw_edit)
        p.lay.addWidget(self.pw_btn)
        p.finish()
        self.stack.addWidget(p)

    def _go_proxy(self) -> None:
        self.openProxyRequested.emit()
        self.reject()

    def _save_api(self) -> None:
        mode = str(self.api_mode_combo.currentData() or "tdesktop")
        if mode == "custom":
            api_id = self.api_id.text().strip()
            api_hash = self.api_hash.text().strip()
            if not api_id.isdigit():
                self.p_api.show_error("api_id 必须是纯数字。")
                return
            if len(api_hash) < 16:
                self.p_api.show_error("api_hash 长度不正确，请完整复制 32 位哈希字符串。")
                return
            self.p_api.show_error("")
            self.ctx.cfg.set(api_mode="custom", api_id=api_id, api_hash=api_hash)
        else:
            self.p_api.show_error("")
            self.ctx.cfg.set(api_mode=mode)
        self._refresh_api_labels()
        self._connect()

    def _connect(self) -> None:
        self._cancel_pending()
        self._switch(self.p_conn, 0)
        self.p_conn.show_error("")
        self.conn_retry.hide()
        self.conn_proxy.hide()
        self._conn_future = self.ctx.bridge.run(
            self.ctx.open_account(self.account_id),
            ok=self._on_connected,
            err=self._on_connect_err,
        )

    def _on_connect_err(self, msg: str, _exc: BaseException) -> None:
        if self._closed:
            return
        self.p_conn.show_error(msg)
        self.conn_retry.show()
        self.conn_proxy.show()

    def _on_connected(self, svc: TelegramService) -> None:
        if self._closed:
            return
        self.svc = svc
        if svc.me is not None:
            self.accept()
            return
        self._go_qr()

    def _go_qr(self) -> None:
        if self._closed or self.svc is None:
            return
        self._switch(self.p_qr, 0)
        self.p_qr.show_error("")
        self.qr_label.setPixmap(QPixmap())
        self.qr_label.setText("正在向 Telegram 请求安全登录令牌…")
        svc, ctx = self.svc, self.ctx

        async def job():
            url = await svc.qr_start()
            self.qrUpdated.emit(url)
            while not self._closed:
                try:
                    me = await svc.qr_wait()
                    ctx.on_login_success(svc)
                    return me
                except asyncio.TimeoutError:
                    if self._closed:
                        return None
                    self.qrUpdated.emit(await svc.qr_recreate())
            return None

        self._cancel_qr()
        self._qr_future = self.ctx.bridge.run(
            job(),
            ok=lambda _: self.accept() if not self._closed else None,
            err=self._on_qr_err,
        )

    def _on_qr_err(self, msg: str, exc: BaseException) -> None:
        if self._closed:
            return
        if isinstance(exc, NeedPasswordError):
            self._switch(self.p_pw, 1)
            self.pw_edit.setFocus()
            return
        if isinstance(exc, asyncio.CancelledError):
            return
        self.p_qr.show_error(msg)

    def _set_qr(self, url: str) -> None:
        if self._closed:
            return
        self.qr_label.setText("")
        self.qr_label.setPixmap(qr_pixmap(url))
        self._qr_secs = 30
        self.qr_countdown.setText("二维码有效倒计时：30 秒 · 无需等待短信验证码")
        self._qr_tick.start()

    def _on_qr_tick(self) -> None:
        if self.stack.currentWidget() is not self.p_qr:
            self._qr_tick.stop()
            return
        self._qr_secs = max(0, self._qr_secs - 1)
        if self._qr_secs > 0:
            self.qr_countdown.setText(f"二维码有效倒计时：{self._qr_secs} 秒 · 无需等待短信验证码")
        else:
            self.qr_countdown.setText("正在自动刷新安全二维码…")

    def _cancel_qr(self) -> None:
        self._qr_tick.stop()
        if self._qr_future is not None:
            self._qr_future.cancel()
            self._qr_future = None

    def _cancel_pending(self) -> None:
        self._cancel_qr()
        if self._conn_future is not None:
            self._conn_future.cancel()
            self._conn_future = None

    def _go_phone(self) -> None:
        self._cancel_qr()
        self._switch(self.p_phone, 0)
        self.phone_edit.setFocus()

    @staticmethod
    def _busy_btn(btn, busy: bool, text: str) -> None:
        btn.setEnabled(not busy)
        btn.setText(text)

    def _send_code(self) -> None:
        if self._closed or self.svc is None:
            return
        self.phone = self.phone_edit.text()
        self._busy_btn(self.phone_btn, True, "正在请求验证码…")
        self.ctx.bridge.run(
            self.svc.send_code(self.phone),
            ok=lambda _: None if self._closed else (
                self._busy_btn(self.phone_btn, False, "发送登录验证码"),
                self._switch(self.p_code, 0),
                self.code_edit.setFocus(),
            ),
            err=lambda m, _e: None if self._closed else (
                self._busy_btn(self.phone_btn, False, "发送登录验证码"),
                self.p_phone.show_error(m),
            ),
        )

    def _submit_code(self) -> None:
        if self._closed or self.svc is None:
            return
        svc, ctx, phone = self.svc, self.ctx, self.phone
        code = self.code_edit.text()

        async def job():
            me = await svc.sign_in_code(code)
            ctx.on_login_success(svc, phone)
            return me

        self._busy_btn(self.code_btn, True, "正在核验…")
        self.ctx.bridge.run(job(), ok=lambda _: self.accept() if not self._closed else None, err=self._on_code_err)

    def _on_code_err(self, msg: str, exc: BaseException) -> None:
        if self._closed:
            return
        self._busy_btn(self.code_btn, False, "验证并登录")
        if isinstance(exc, NeedPasswordError):
            self._switch(self.p_pw, 1)
            self.pw_edit.setFocus()
        else:
            self.p_code.show_error(msg)

    def _submit_pw(self) -> None:
        if self._closed or self.svc is None:
            return
        svc, ctx, phone = self.svc, self.ctx, self.phone
        pw = self.pw_edit.text()

        async def job():
            me = await svc.sign_in_password(pw)
            ctx.on_login_success(svc, phone)
            return me

        self._busy_btn(self.pw_btn, True, "正在解锁…")
        self.ctx.bridge.run(
            job(),
            ok=lambda _: self.accept() if not self._closed else None,
            err=lambda m, _e: None if self._closed else (
                self._busy_btn(self.pw_btn, False, "解锁并完成登录"),
                self.p_pw.show_error(m),
            ),
        )

    def done(self, r: int) -> None:  # noqa: N802
        self._closed = True
        self._cancel_pending()
        super().done(r)

    def reject(self) -> None:
        self._closed = True
        self._cancel_pending()
        super().reject()

    def accept(self) -> None:
        self._closed = True
        self._cancel_pending()
        super().accept()

    def closeEvent(self, e) -> None:  # noqa: N802
        self._closed = True
        self._cancel_pending()
        super().closeEvent(e)
