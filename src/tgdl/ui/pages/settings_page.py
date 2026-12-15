"""专业控制中心（设置页）：账号身份英雄卡、交互式命名模板变量胶囊、分片引擎调优、代理自动嗅探测速、主题与诊断。"""

from __future__ import annotations

from datetime import datetime
from typing import Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QFileDialog, QHBoxLayout, QLabel, QVBoxLayout, QWidget
from qfluentwidgets import (
    Action,
    BodyLabel,
    CaptionLabel,
    CardWidget,
    ComboBox,
    CompactSpinBox,
    ExpandLayout,
    FlowLayout,
    FluentIcon as FIF,
    HyperlinkCard,
    LineEdit,
    MessageBox,
    MessageBoxBase,
    PasswordLineEdit,
    PlainTextEdit,
    PrimaryPushButton,
    PushButton,
    PushSettingCard,
    RoundMenu,
    ScrollArea,
    SettingCard,
    SettingCardGroup,
    StrongBodyLabel,
    SubtitleLabel,
    SwitchButton,
    Theme,
    TitleLabel,
    TransparentPushButton,
    setTheme,
)

from tgdl import APP_NAME, APP_VERSION
from tgdl.context import AppContext
from tgdl.core import media as M
from tgdl.core.config import API_PRESETS, DEFAULT_TEMPLATE
from tgdl.core.proxy import detect_local_proxies, proxy_label, test_connection
from tgdl.core.storage import cache_usage_bytes, clear_cache_dirs
from tgdl.core.updater import DEFAULT_UPDATE_REPO, ReleaseInfo, fetch_latest_release
from tgdl.ui.common import (
    circle_pixmap,
    open_folder,
    pixmap_from_bytes,
    toast_err,
    toast_info,
    toast_ok,
    toast_warn,
    tune_smooth_scroll,
)
from tgdl.ui.pages.links_page import populate_quality_combo

TEMPLATE_PRESETS: list[tuple[str, str]] = [
    (DEFAULT_TEMPLATE, "日期时间_对话_消息ID_原名（推荐）"),
    ("{chat}_{msg_id}_{name}", "对话_消息ID_原名"),
    ("{date}_{name}_{msg_id}", "日期_原名_消息ID"),
    ("{msg_id}_{caption}", "消息ID_文案摘要"),
    ("custom", "自定义组合…"),
]

TEMPLATE_TOKENS: list[tuple[str, str]] = [
    ("{date}", "日期"),
    ("{time}", "时间"),
    ("{chat}", "对话名"),
    ("{msg_id}", "消息ID"),
    ("{name}", "原文件名"),
    ("{caption}", "文案摘要"),
    ("{quality}", "清晰度"),
]


def apply_app_theme(mode: str) -> None:
    m = (mode or "auto").lower()
    setTheme({"light": Theme.LIGHT, "dark": Theme.DARK}.get(m, Theme.AUTO))


def _card_with_widgets(icon: FIF, title: str, content: str, *widgets: QWidget, parent=None) -> SettingCard:
    card = SettingCard(icon, title, content, parent)
    for i, w in enumerate(widgets):
        card.hBoxLayout.addWidget(w, 0, Qt.AlignRight)
        if i < len(widgets) - 1:
            card.hBoxLayout.addSpacing(8)
    card.hBoxLayout.addSpacing(16)
    return card


class ApiDialog(MessageBoxBase):
    def __init__(self, ctx: AppContext, parent=None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self.viewLayout.addWidget(SubtitleLabel("选择 Telegram 登录凭据"))
        tip = BodyLabel("默认内置官方开源客户端公开凭据，免申请即可扫码登录；也可切换其他预设或改为自己的 api_id / api_hash。")
        tip.setWordWrap(True)
        self.viewLayout.addWidget(tip)

        self.mode_combo = ComboBox()
        for key, preset in API_PRESETS.items():
            self.mode_combo.addItem(preset["name"], userData=key)
        self.mode_combo.addItem("自定义个人 API 凭据（my.telegram.org）", userData="custom")
        cur_mode = ctx.cfg.api_mode
        idx = next((i for i in range(self.mode_combo.count()) if self.mode_combo.itemData(i) == cur_mode), 0)
        self.mode_combo.setCurrentIndex(idx)
        self.mode_combo.currentIndexChanged.connect(self._on_mode_changed)
        self.viewLayout.addWidget(self.mode_combo)

        self.mode_desc = CaptionLabel("")
        self.mode_desc.setWordWrap(True)
        self.mode_desc.setTextColor("#64748B", "#94A3B8")
        self.viewLayout.addWidget(self.mode_desc)

        self.custom_box = QWidget()
        c_lay = QVBoxLayout(self.custom_box)
        c_lay.setContentsMargins(0, 4, 0, 0)
        c_lay.setSpacing(8)
        self.api_id = LineEdit()
        self.api_id.setPlaceholderText("api_id（纯数字）")
        self.api_id.setText(str(ctx.cfg.get("api_id") or ""))
        self.api_hash = LineEdit()
        self.api_hash.setPlaceholderText("api_hash（32 位字符串）")
        self.api_hash.setText(str(ctx.cfg.get("api_hash") or ""))
        c_lay.addWidget(self.api_id)
        c_lay.addWidget(self.api_hash)
        self.viewLayout.addWidget(self.custom_box)

        self.err = CaptionLabel("")
        self.err.setTextColor("#DC2626", "#FCA5A5")
        self.viewLayout.addWidget(self.err)
        self.yesButton.setText("保存")
        self.cancelButton.setText("取消")
        self.widget.setMinimumWidth(460)
        self._on_mode_changed()

    def _on_mode_changed(self) -> None:
        mode = str(self.mode_combo.currentData() or "tdesktop")
        is_custom = mode == "custom"
        self.custom_box.setVisible(is_custom)
        if is_custom:
            self.mode_desc.setText("访问 https://my.telegram.org → API development tools 申请专属 api_id 与 api_hash。")
        else:
            preset = API_PRESETS.get(mode) or next(iter(API_PRESETS.values()))
            self.mode_desc.setText(f"{preset['desc']}（API ID: {preset['api_id']}）")
        self.err.setText("")

    def validate(self) -> bool:
        mode = str(self.mode_combo.currentData() or "tdesktop")
        if mode == "custom":
            aid = self.api_id.text().strip()
            ahash = self.api_hash.text().strip()
            if not aid.isdigit() or len(ahash) < 16:
                self.err.setText("请填写有效的数字 api_id 和完整的 api_hash。")
                return False
            self.ctx.cfg.set(api_mode="custom", api_id=aid, api_hash=ahash)
        else:
            self.ctx.cfg.set(api_mode=mode)
        return True


class LogDialog(MessageBoxBase):
    def __init__(self, ctx: AppContext, parent=None) -> None:
        super().__init__(parent)
        self.viewLayout.addWidget(SubtitleLabel("运行诊断日志"))
        edit = PlainTextEdit()
        edit.setReadOnly(True)
        edit.setMinimumSize(640, 360)
        log_file = ctx.paths.logs / "app.log"
        text = "暂无日志文件。"
        if log_file.is_file():
            try:
                lines = log_file.read_text(encoding="utf-8", errors="replace").splitlines()
                text = "\n".join(lines[-300:]) or "日志为空。"
            except OSError as exc:
                text = f"读取日志失败：{exc}"
        edit.setPlainText(text)
        self.viewLayout.addWidget(edit)
        self.yesButton.setText("打开日志文件夹")
        self.yesButton.clicked.connect(lambda: open_folder(ctx.paths.logs))
        self.cancelButton.setText("关闭")
        self.widget.setMinimumWidth(700)


class SettingsPage(ScrollArea):
    addAccountRequested = Signal()
    switchAccountRequested = Signal(str)
    reconnectRequested = Signal()
    downloadSettingsChanged = Signal()
    quitRequested = Signal()

    def __init__(self, ctx: AppContext, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setObjectName("settingsPage")
        self.ctx = ctx
        self._updating_accounts = False

        self.container = QWidget()
        self.setWidget(self.container)
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setStyleSheet("QScrollArea { border: none; background: transparent; }")
        self.container.setStyleSheet("background: transparent;")
        tune_smooth_scroll(self, pixels_per_notch=72, duration=140, fps=120, single_step=16)

        outer = QVBoxLayout(self.container)
        outer.setContentsMargins(36, 24, 36, 36)
        outer.setSpacing(18)
        outer.addWidget(TitleLabel("设置与控制中心"))

        self._build_profile_hero(outer)

        self.expand = ExpandLayout()
        self.expand.setContentsMargins(0, 0, 0, 0)
        self.expand.setSpacing(24)
        body = QWidget()
        body.setLayout(self.expand)
        outer.addWidget(body)
        outer.addStretch(1)

        self._build_download_group(body)
        self._build_engine_group(body)
        self._build_proxy_group(body)
        self._build_appearance_group(body)
        self._build_about_group(body)

        ctx.session_changed.connect(self.refresh_accounts)
        self.refresh_accounts()

    # ---------- 1. 顶部账号身份英雄卡 ----------
    def _build_profile_hero(self, outer: QVBoxLayout) -> None:
        self.profile_card = CardWidget(self.container)
        v_lay = QVBoxLayout(self.profile_card)
        v_lay.setContentsMargins(22, 16, 22, 16)
        v_lay.setSpacing(12)

        top_row = QHBoxLayout()
        top_row.setSpacing(16)
        self.profile_avatar = QLabel(self.profile_card)
        self.profile_avatar.setFixedSize(52, 52)
        self.profile_avatar.setAlignment(Qt.AlignCenter)
        top_row.addWidget(self.profile_avatar)

        info = QVBoxLayout()
        info.setSpacing(3)
        name_row = QHBoxLayout()
        name_row.setSpacing(8)
        self.profile_name = SubtitleLabel("未连接 Telegram 账号")
        self.profile_badge = QLabel("离线")
        name_row.addWidget(self.profile_name)
        name_row.addWidget(self.profile_badge)
        name_row.addStretch(1)
        info.addLayout(name_row)

        self.profile_sub = CaptionLabel("")
        self.profile_sub.setWordWrap(True)
        self.profile_sub.setTextColor("#64748B", "#94A3B8")
        info.addWidget(self.profile_sub)
        top_row.addLayout(info, 1)
        v_lay.addLayout(top_row)

        ctrl = QHBoxLayout()
        ctrl.setSpacing(8)
        ctrl.addWidget(CaptionLabel("切换账号："))
        self.acc_combo = ComboBox()
        self.acc_combo.setMinimumWidth(200)
        self.acc_combo.currentIndexChanged.connect(self._on_account_picked)
        ctrl.addWidget(self.acc_combo)

        btn_add = PrimaryPushButton(FIF.QRCODE, "扫码添加账号")
        btn_add.clicked.connect(self.addAccountRequested.emit)
        ctrl.addWidget(btn_add)

        btn_api = PushButton(FIF.CERTIFICATE, "切换登录凭据")
        btn_api.clicked.connect(self._edit_api)
        ctrl.addWidget(btn_api)

        self.btn_logout = TransparentPushButton("退出当前账号")
        self.btn_logout.clicked.connect(self._confirm_logout)
        ctrl.addWidget(self.btn_logout)
        ctrl.addStretch(1)
        v_lay.addLayout(ctrl)

        outer.addWidget(self.profile_card)

    def _api_summary(self) -> str:
        if not self.ctx.cfg.has_api:
            return "尚未配置自定义 api_id / api_hash"
        api = self.ctx.cfg.effective_api()
        if api["mode"] in API_PRESETS:
            return f"内置凭据：{api['short']} (API {api['api_id']} · 免申请)"
        aid = str(api["api_id"])
        ahash = str(api["api_hash"])
        masked = f"{ahash[:4]}…{ahash[-4:]}" if len(ahash) >= 10 else "***"
        return f"自定义凭据：API ID {aid} ({masked})"

    def _edit_api(self) -> None:
        dlg = ApiDialog(self.ctx, self.window())
        if dlg.exec():
            self.refresh_accounts()
            toast_ok(self.window(), "登录凭据已更新", self._api_summary())
            if self.ctx.accounts.active:
                self.reconnectRequested.emit()

    def refresh_accounts(self) -> None:
        self._updating_accounts = True
        self.acc_combo.clear()
        accs = self.ctx.accounts.all()
        active = self.ctx.accounts.active
        dpr = self.devicePixelRatioF() or 1.0
        sel_idx = 0
        active_rec: Optional[dict] = None

        if not accs:
            self.acc_combo.addItem("暂无已保存账号", userData="")
            self.acc_combo.setEnabled(False)
            self.btn_logout.setEnabled(False)
        else:
            self.acc_combo.setEnabled(True)
            self.btn_logout.setEnabled(self.ctx.logged_in)
            for i, a in enumerate(accs):
                phone = f" ({a['phone']})" if a.get("phone") else ""
                self.acc_combo.addItem(f"{a.get('label') or a['id']}{phone}", userData=a["id"])
                if a["id"] == active:
                    sel_idx = i
                    active_rec = a
            self.acc_combo.setCurrentIndex(sel_idx)

        net = proxy_label(self.ctx.cfg.snapshot())
        if self.ctx.logged_in and self.ctx.service is not None:
            disp = (active_rec or {}).get("name") or (active_rec or {}).get("label") or "已登录"
            lbl = (active_rec or {}).get("label") or disp
            self.profile_name.setText(f"{disp}  ({lbl})" if disp != lbl else lbl)
            self.profile_badge.setText("● 在线")
            self.profile_badge.setStyleSheet(
                "color:#10B981;background:rgba(16,185,129,0.15);border-radius:5px;padding:2px 8px;font-size:12px;font-weight:700;"
            )
            self.profile_sub.setText(f"{self._api_summary()} · 传输通道：{net} · 已保存 {len(accs)} 个本地独立会话")
            seed = int(getattr(self.ctx.service.me, "id", 1) or 1)
            self.profile_avatar.setPixmap(circle_pixmap(None, 52, lbl.lstrip("@"), seed, dpr))
            svc = self.ctx.service
            self.ctx.bridge.run(
                svc.my_avatar(),
                ok=lambda raw: self.profile_avatar.setPixmap(circle_pixmap(pixmap_from_bytes(raw), 52, lbl, seed, dpr))
                if pixmap_from_bytes(raw) else None,
            )
        else:
            self.profile_name.setText("尚未登录 Telegram")
            self.profile_badge.setText("○ 未连接")
            self.profile_badge.setStyleSheet(
                "color:#64748B;background:rgba(100,116,139,0.15);border-radius:5px;padding:2px 8px;font-size:12px;font-weight:600;"
            )
            self.profile_sub.setText(f"{self._api_summary()} · 当前通道：{net} · 点击右侧「扫码添加账号」即可秒速连接")
            self.profile_avatar.setPixmap(circle_pixmap(None, 52, "TG", 1, dpr))

        self._updating_accounts = False

    def _on_account_picked(self) -> None:
        if self._updating_accounts:
            return
        acc_id = self.acc_combo.currentData()
        if acc_id and acc_id != (self.ctx.service.account_id if self.ctx.service else ""):
            self.switchAccountRequested.emit(acc_id)

    def _confirm_logout(self) -> None:
        if not self.ctx.logged_in:
            return
        box = MessageBox("退出当前账号", "确定注销并移除当前选中的 Telegram 账号会话吗？其他已保存账号不受影响。", self.window())
        box.yesButton.setText("退出账号")
        box.cancelButton.setText("取消")
        if not box.exec():
            return

        def on_done(_: object) -> None:
            toast_info(self.window(), "已退出该账号")
            nxt = self.ctx.accounts.active
            if nxt:
                self.switchAccountRequested.emit(nxt)
            else:
                self.ctx.session_changed.emit()

        self.ctx.bridge.run(self.ctx.logout_current(), ok=on_done, err=lambda m, _e: toast_err(self.window(), "退出失败", m))

    # ---------- 2. 保存目录与交互式命名模板 ----------
    def _build_download_group(self, parent: QWidget) -> None:
        g = SettingCardGroup("保存目录与智能归档", parent)

        self.dir_card = PushSettingCard(
            "更改目录", FIF.FOLDER, "默认视频保存目录", str(self.ctx.cfg.download_dir), parent=g
        )
        self.dir_card.clicked.connect(self._pick_dir)
        g.addSettingCard(self.dir_card)

        sw_sub = SwitchButton()
        sw_sub.setChecked(bool(self.ctx.cfg.get("subfolder_per_chat")))
        sw_sub.checkedChanged.connect(lambda v: (self.ctx.cfg.set(subfolder_per_chat=bool(v)), self.downloadSettingsChanged.emit()))
        g.addSettingCard(_card_with_widgets(
            FIF.FOLDER_ADD, "按频道 / 对话自动创建归档子目录", "开启后不同频道的视频井井有条，互不混杂", sw_sub, parent=g
        ))

        # 交互式命名模板构建卡片（带一键插入变量胶囊，自适应换行且固定高度兼容 SettingCardGroup）
        tpl_card = CardWidget(g)
        tpl_card.setFixedHeight(132)
        t_lay = QVBoxLayout(tpl_card)
        t_lay.setContentsMargins(20, 14, 20, 12)
        t_lay.setSpacing(8)

        t_top = QHBoxLayout()
        t_top.addWidget(StrongBodyLabel("文件命名模板"))
        t_top.addStretch(1)
        self.tpl_preset = ComboBox()
        cur_tpl = str(self.ctx.cfg.get("name_template") or DEFAULT_TEMPLATE)
        preset_idx = len(TEMPLATE_PRESETS) - 1
        for i, (val, label) in enumerate(TEMPLATE_PRESETS):
            self.tpl_preset.addItem(label, userData=val)
            if val == cur_tpl:
                preset_idx = i
        self.tpl_preset.setCurrentIndex(preset_idx)
        t_top.addWidget(self.tpl_preset)

        self.tpl_edit = LineEdit()
        self.tpl_edit.setMinimumWidth(220)
        self.tpl_edit.setText(cur_tpl)
        t_top.addWidget(self.tpl_edit)
        t_lay.addLayout(t_top)

        tok_wrap = QWidget(tpl_card)
        tok_flow = FlowLayout(tok_wrap, needAni=False)
        tok_flow.setContentsMargins(0, 0, 0, 0)
        tok_flow.setHorizontalSpacing(4)
        tok_flow.setVerticalSpacing(4)
        for token, desc in TEMPLATE_TOKENS:
            b = TransparentPushButton(f"+{desc}")
            b.setToolTip(f"插入变量 {token}")
            b.clicked.connect(lambda _=False, tk=token: self._insert_tpl_token(tk))
            tok_flow.addWidget(b)
        t_lay.addWidget(tok_wrap)

        self.tpl_preview_lbl = CaptionLabel(self._tpl_preview(cur_tpl))
        self.tpl_preview_lbl.setTextColor("#0E7AE6", "#38BDF8")
        t_lay.addWidget(self.tpl_preview_lbl)

        self.tpl_preset.currentIndexChanged.connect(self._on_tpl_preset)
        self.tpl_edit.textChanged.connect(self._on_tpl_edited)
        g.addSettingCard(tpl_card)

        self.q_combo = ComboBox()
        populate_quality_combo(self.q_combo, self.ctx.cfg.get("video_quality"))
        self.q_combo.currentIndexChanged.connect(self._on_quality)
        g.addSettingCard(_card_with_widgets(
            FIF.VIDEO, "默认偏好视频清晰度", "优先挑选与偏好匹配的原始画质流，绝不在本地二次转码", self.q_combo, parent=g
        ))

        sw_dedup = SwitchButton()
        sw_dedup.setChecked(bool(self.ctx.cfg.get("skip_downloaded")))
        sw_dedup.checkedChanged.connect(lambda v: (self.ctx.cfg.set(skip_downloaded=bool(v)), self.downloadSettingsChanged.emit()))
        g.addSettingCard(_card_with_widgets(
            FIF.ACCEPT, "基于 Telegram 文件 ID 跨目录智能去重", "同一视频即使已归档在不同文件夹，也能精准识别并免流量跳过",
            sw_dedup, parent=g,
        ))
        self.expand.addWidget(g)

    def _insert_tpl_token(self, token: str) -> None:
        self.tpl_preset.blockSignals(True)
        self.tpl_preset.setCurrentIndex(len(TEMPLATE_PRESETS) - 1)
        self.tpl_preset.blockSignals(False)
        cur = self.tpl_edit.text()
        sep = "_" if (cur and not cur.endswith(("_", "-", " "))) else ""
        self.tpl_edit.setText(f"{cur}{sep}{token}")
        self.tpl_edit.setFocus()

    def _pick_dir(self) -> None:
        chosen = QFileDialog.getExistingDirectory(self, "选择默认保存目录", str(self.ctx.cfg.download_dir))
        if chosen:
            self.ctx.cfg.set(download_dir=chosen)
            self.dir_card.setContent(chosen)
            self.downloadSettingsChanged.emit()
            toast_ok(self.window(), "默认保存目录已更新", chosen)

    @staticmethod
    def _tpl_preview(tpl: str) -> str:
        sample = M.render_name(
            tpl, chat="国家地理频道", message_id=2048, date=datetime(2026, 5, 20, 18, 30),
            filename="ocean_4k.mp4", caption="深海奇观纪录片", quality="2160p", doc_id=98765, ext=".mp4",
        )
        return f"实时输出文件名预览：{sample}"

    def _on_tpl_preset(self) -> None:
        val = self.tpl_preset.currentData()
        if val == "custom":
            self.tpl_edit.setFocus()
        else:
            self.tpl_edit.setText(val)

    def _on_tpl_edited(self, text: str) -> None:
        tpl = text.strip() or DEFAULT_TEMPLATE
        self.ctx.cfg.set(name_template=tpl)
        self.tpl_preview_lbl.setText(self._tpl_preview(tpl))

    def _on_quality(self) -> None:
        val = self.q_combo.currentData()
        if val:
            self.ctx.cfg.set(video_quality=val)
            self.downloadSettingsChanged.emit()

    # ---------- 3. 高性能下载引擎 ----------
    def _build_engine_group(self, parent: QWidget) -> None:
        g = SettingCardGroup("多连接分片传输引擎", parent)

        sp_conc = CompactSpinBox()
        sp_conc.setRange(1, 6)
        sp_conc.setValue(int(self.ctx.cfg.get("max_concurrent") or 2))
        sp_conc.valueChanged.connect(self._on_concurrent)
        g.addSettingCard(_card_with_widgets(
            FIF.DOWNLOAD, "同时下载视频任务数", "推荐 2~3 个并行，兼顾峰值吞吐与账号抗限流安全", sp_conc, parent=g
        ))

        sp_parts = CompactSpinBox()
        sp_parts.setRange(1, 16)
        sp_parts.setValue(int(self.ctx.cfg.get("parts_per_file") or 4))
        sp_parts.valueChanged.connect(lambda v: (self.ctx.cfg.set(parts_per_file=int(v)), self.downloadSettingsChanged.emit()))
        g.addSettingCard(_card_with_widgets(
            FIF.SPEED_HIGH, "单文件 512KB 分片并发通道数", "多线程管线化拉取大视频并实时写入 .part.json 块级断点（推荐 4~8）",
            sp_parts, parent=g,
        ))

        sp_retry = CompactSpinBox()
        sp_retry.setRange(1, 15)
        sp_retry.setValue(int(self.ctx.cfg.get("max_retries") or 5))
        sp_retry.valueChanged.connect(lambda v: self.ctx.cfg.set(max_retries=int(v)))
        g.addSettingCard(_card_with_widgets(
            FIF.SYNC, "分片断网自动重试上限", "遇到瞬时网络抖动或引用过期时自动指数退避恢复", sp_retry, parent=g
        ))

        self.limit_cb = ComboBox()
        cur_limit = int(self.ctx.cfg.get("speed_limit_mbps") or 0)
        for i, (val, label) in enumerate((
            (0, "不限速（跑满带宽）"),
            (2, "2 MB/s"),
            (5, "5 MB/s"),
            (10, "10 MB/s"),
            (20, "20 MB/s"),
            (50, "50 MB/s"),
        )):
            self.limit_cb.addItem(label, userData=val)
            if val == cur_limit:
                self.limit_cb.setCurrentIndex(i)
        self.limit_cb.currentIndexChanged.connect(lambda _: self.ctx.cfg.set(speed_limit_mbps=int(self.limit_cb.currentData() or 0)))
        g.addSettingCard(_card_with_widgets(
            FIF.IOT, "全局下载限速", "避免全速分片下载抢占看视频或游戏时的网络带宽", self.limit_cb, parent=g
        ))
        self.expand.addWidget(g)

    def _on_concurrent(self, val: int) -> None:
        self.ctx.cfg.set(max_concurrent=int(val))
        self.ctx.bridge.call(self.ctx.manager._kick)

    # ---------- 4. 网络代理 ----------
    def _build_proxy_group(self, parent: QWidget) -> None:
        self.proxy_group = g = SettingCardGroup("网络代理与连通测速", parent)

        card = CardWidget(g)
        card.setFixedHeight(140)
        lay = QVBoxLayout(card)
        lay.setContentsMargins(20, 16, 20, 16)
        lay.setSpacing(12)

        row1 = QHBoxLayout()
        row1.addWidget(StrongBodyLabel("连接模式"))
        self.proxy_type = ComboBox()
        for val, label in (("none", "直连（或 TUN 全局虚拟网卡）"), ("socks5", "SOCKS5 代理（推荐）"), ("http", "HTTP 代理")):
            self.proxy_type.addItem(label, userData=val)
        cur_type = str(self.ctx.cfg.get("proxy_type") or "none").lower()
        self.proxy_type.setCurrentIndex({"none": 0, "socks5": 1, "http": 2}.get(cur_type, 0))
        row1.addWidget(self.proxy_type)

        row1.addSpacing(12)
        row1.addWidget(BodyLabel("主机"))
        self.proxy_host = LineEdit()
        self.proxy_host.setText(str(self.ctx.cfg.get("proxy_host") or "127.0.0.1"))
        self.proxy_host.setFixedWidth(145)
        row1.addWidget(self.proxy_host)

        row1.addWidget(BodyLabel("端口"))
        self.proxy_port = CompactSpinBox()
        self.proxy_port.setRange(1, 65535)
        self.proxy_port.setValue(int(self.ctx.cfg.get("proxy_port") or 7891))
        row1.addWidget(self.proxy_port)
        row1.addStretch(1)
        lay.addLayout(row1)

        row2 = QHBoxLayout()
        row2.addWidget(BodyLabel("认证账号"))
        self.proxy_user = LineEdit()
        self.proxy_user.setPlaceholderText("可选")
        self.proxy_user.setText(str(self.ctx.cfg.get("proxy_user") or ""))
        self.proxy_user.setFixedWidth(135)
        row2.addWidget(self.proxy_user)

        row2.addWidget(BodyLabel("密码"))
        self.proxy_pass = PasswordLineEdit()
        self.proxy_pass.setPlaceholderText("可选")
        self.proxy_pass.setText(str(self.ctx.cfg.get("proxy_pass") or ""))
        self.proxy_pass.setFixedWidth(145)
        row2.addWidget(self.proxy_pass)
        row2.addStretch(1)

        self.btn_detect = PushButton(FIF.SEARCH, "一键探测本机代理")
        self.btn_detect.clicked.connect(self._detect_proxy)
        self.btn_test = PushButton(FIF.WIFI, "测速连通性")
        self.btn_test.clicked.connect(self._test_proxy)
        self.btn_save_proxy = PrimaryPushButton(FIF.SAVE, "保存并重连")
        self.btn_save_proxy.clicked.connect(self._save_proxy)
        row2.addWidget(self.btn_detect)
        row2.addWidget(self.btn_test)
        row2.addWidget(self.btn_save_proxy)
        lay.addLayout(row2)

        self.proxy_status = CaptionLabel("自动扫描 Windows 系统代理及 Clash (7890/7891/7897)、v2rayN (10808/10809) 常见本地端口。")
        self.proxy_status.setTextColor("#64748B", "#94A3B8")
        lay.addWidget(self.proxy_status)

        g.addSettingCard(card)
        self.expand.addWidget(g)

    def focus_proxy_section(self) -> None:
        self.ensureWidgetVisible(self.proxy_group)
        self.proxy_host.setFocus()

    def _apply_proxy_candidate(self, p: dict) -> None:
        self.proxy_type.setCurrentIndex({"socks5": 1, "http": 2}.get(p["type"], 1))
        self.proxy_host.setText(p["host"])
        self.proxy_port.setValue(int(p["port"]))
        self.proxy_status.setText(f"已自动填入：{p['label']} ({p['type'].upper()} {p['host']}:{p['port']})，请点「测速连通性」或「保存并重连」。")

    def _detect_proxy(self) -> None:
        self.btn_detect.setEnabled(False)

        def on_ok(found: list[dict]) -> None:
            self.btn_detect.setEnabled(True)
            if not found:
                toast_warn(self.window(), "未探测到活动的本地代理", "请确认 Clash / v2rayN 已启动，或手动输入代理端口。")
                return
            if len(found) == 1:
                self._apply_proxy_candidate(found[0])
                toast_ok(self.window(), "已探测到本机代理", f"{found[0]['label']} ({found[0]['port']})")
                return
            menu = RoundMenu(parent=self)
            for p in found:
                text = f"{p['type'].upper()} {p['host']}:{p['port']} — {p['label']}"
                menu.addAction(Action(FIF.GLOBE, text, triggered=lambda _=False, cand=p: self._apply_proxy_candidate(cand)))
            menu.exec(self.btn_detect.mapToGlobal(self.btn_detect.rect().bottomLeft()))

        self.ctx.bridge.run_blocking(
            detect_local_proxies,
            ok=on_ok,
            err=lambda m, _e: (self.btn_detect.setEnabled(True), toast_err(self.window(), "探测失败", m)),
        )

    def _test_proxy(self) -> None:
        kind = self.proxy_type.currentData() or "none"
        host = self.proxy_host.text().strip() or "127.0.0.1"
        port = int(self.proxy_port.value())
        user = self.proxy_user.text().strip()
        pw = self.proxy_pass.text()
        self.btn_test.setEnabled(False)
        self.proxy_status.setText("正在向 Telegram 核心数据中心发起 TCP 握手测速…")

        def on_ok(ms: int) -> None:
            self.btn_test.setEnabled(True)
            msg = f"✓ 已连通 Telegram 数据中心 · 往返延迟 {ms} ms"
            self.proxy_status.setText(msg)
            toast_ok(self.window(), "代理连通测试通过", msg)

        def on_err(msg: str, _e: BaseException) -> None:
            self.btn_test.setEnabled(True)
            self.proxy_status.setText(msg)
            toast_err(self.window(), "连接测试未通过", msg)

        self.ctx.bridge.run_blocking(test_connection, kind, host, port, user, pw, ok=on_ok, err=on_err)

    def _save_proxy(self) -> None:
        self.ctx.cfg.set(
            proxy_type=self.proxy_type.currentData() or "none",
            proxy_host=self.proxy_host.text().strip() or "127.0.0.1",
            proxy_port=int(self.proxy_port.value()),
            proxy_user=self.proxy_user.text().strip(),
            proxy_pass=self.proxy_pass.text(),
        )
        self.refresh_accounts()
        toast_ok(self.window(), "代理配置已生效", "正在使用新网络通道重连 Telegram…")
        self.reconnectRequested.emit()

    # ---------- 5. 外观与行为 ----------
    def _build_appearance_group(self, parent: QWidget) -> None:
        g = SettingCardGroup("外观质感与桌面集成", parent)

        self.theme_cb = ComboBox()
        cur_theme = str(self.ctx.cfg.get("theme") or "auto")
        for i, (val, label) in enumerate((("auto", "跟随系统"), ("light", "浅色云母"), ("dark", "深色暗夜"))):
            self.theme_cb.addItem(label, userData=val)
            if val == cur_theme:
                self.theme_cb.setCurrentIndex(i)
        self.theme_cb.currentIndexChanged.connect(
            lambda _: (self.ctx.cfg.set(theme=self.theme_cb.currentData()), apply_app_theme(self.theme_cb.currentData()))
        )
        g.addSettingCard(_card_with_widgets(
            FIF.CONSTRACT, "界面主题（亦可在窗口右上角一键切换）", "支持浅色 / 深色无闪烁热切换与 Windows 11 原生云母透光材质",
            self.theme_cb, parent=g,
        ))

        clip_cb = ComboBox()
        cur_clip = str(self.ctx.cfg.get("clipboard_mode") or "prompt")
        for i, (val, label) in enumerate((("off", "关闭监听"), ("prompt", "复制链接后悬浮条提示（推荐）"), ("auto", "复制链接后自动静默入队"))):
            clip_cb.addItem(label, userData=val)
            if val == cur_clip:
                clip_cb.setCurrentIndex(i)
        clip_cb.currentIndexChanged.connect(lambda _: self.ctx.cfg.set(clipboard_mode=clip_cb.currentData()))
        g.addSettingCard(_card_with_widgets(
            FIF.PASTE, "全局剪贴板链接智能嗅探", "在 Telegram 或浏览器复制 t.me 视频链接时的联动行为", clip_cb, parent=g
        ))

        sw_tray = SwitchButton()
        sw_tray.setChecked(bool(self.ctx.cfg.get("close_to_tray")))
        sw_tray.checkedChanged.connect(lambda v: self.ctx.cfg.set(close_to_tray=bool(v)))
        g.addSettingCard(_card_with_widgets(
            FIF.MINIMIZE, "关闭窗口时驻留系统托盘", "保持后台分片下载持续运行，双击右下角托盘图标瞬间唤醒", sw_tray, parent=g
        ))

        sw_notify = SwitchButton()
        sw_notify.setChecked(bool(self.ctx.cfg.get("notify_on_complete")))
        sw_notify.checkedChanged.connect(lambda v: self.ctx.cfg.set(notify_on_complete=bool(v)))
        g.addSettingCard(_card_with_widgets(
            FIF.MEGAPHONE, "全部下载完成时发送桌面通知", "后台批量下载完成后在右下角弹出提示", sw_notify, parent=g
        ))
        self.expand.addWidget(g)

    def sync_theme_combo(self, mode: str) -> None:
        self.theme_cb.blockSignals(True)
        for i in range(self.theme_cb.count()):
            if self.theme_cb.itemData(i) == mode:
                self.theme_cb.setCurrentIndex(i)
                break
        self.theme_cb.blockSignals(False)

    # ---------- 6. 诊断与关于 ----------
    def _build_about_group(self, parent: QWidget) -> None:
        g = SettingCardGroup("诊断与关于", parent)

        self.c_cache = PushSettingCard("清理缓存", FIF.BROOM, "封面、头像与更新包缓存", "正在计算缓存占用…", parent=g)
        self.c_cache.clicked.connect(self._clear_cache)
        g.addSettingCard(self.c_cache)
        self._refresh_cache_size()

        self.c_update = PushSettingCard(
            "检查更新",
            FIF.UPDATE,
            f"云更新 · 当前版本 v{APP_VERSION}",
            "自动从 GitHub Releases 检查并本地更新，无需手动下载",
            parent=g,
        )
        self.c_update.clicked.connect(self._check_update)
        g.addSettingCard(self.c_update)

        sw_auto_update = SwitchButton()
        sw_auto_update.setChecked(bool(self.ctx.cfg.get("auto_check_update")))
        sw_auto_update.checkedChanged.connect(lambda v: self.ctx.cfg.set(auto_check_update=bool(v)))
        g.addSettingCard(_card_with_widgets(
            FIF.SYNC, "启动时自动检查新版本", "每次启动后静默检测 GitHub Releases 新版本并弹出原地更新提示",
            sw_auto_update, parent=g,
        ))

        c_log = PushSettingCard("查看日志", FIF.DOCUMENT, "运行诊断日志", "查看近期连接握手、分片重试与异常排错记录", parent=g)
        c_log.clicked.connect(lambda: LogDialog(self.ctx, self.window()).exec())
        g.addSettingCard(c_log)

        c_data = PushSettingCard(
            "打开目录",
            FIF.FOLDER,
            "本地数据与多账号会话目录",
            f"{self.ctx.paths.data}（含账号会话与配置，切勿分享给他人）",
            parent=g,
        )
        c_data.clicked.connect(lambda: open_folder(self.ctx.paths.data))
        g.addSettingCard(c_data)

        c_about = HyperlinkCard(
            "https://github.com/Xlattice0/tg-video-downloader",
            "访问 GitHub",
            FIF.INFO,
            f"{APP_NAME} v{APP_VERSION}",
            "旗舰级 PySide6 Fluent 界面 · 512KB 多连接分片断点续传引擎 · 仅通过 Telegram 官方用户 API 访问本人可见内容。",
            parent=g,
        )
        g.addSettingCard(c_about)
        self.expand.addWidget(g)

    def _cache_dirs(self) -> tuple:
        return (self.ctx.paths.thumbs, self.ctx.paths.avatars, self.ctx.paths.data / "updates")

    def _refresh_cache_size(self) -> None:
        self.ctx.bridge.run_blocking(
            cache_usage_bytes,
            self._cache_dirs(),
            ok=lambda sz: self.c_cache.setContent(
                f"当前占用 {M.fmt_bytes(sz)}（含历史更新安装包；封面超出 {self.ctx.cfg.get('thumb_cache_max_mb') or 200} MB 自动清理）"
            ),
        )

    def _clear_cache(self) -> None:
        self.ctx.bridge.run_blocking(
            clear_cache_dirs,
            self._cache_dirs(),
            ok=lambda freed: (
                self._refresh_cache_size(),
                toast_ok(self.window(), "缓存已清理", f"已释放 {M.fmt_bytes(freed)} 空间"),
            ),
        )

    def _check_update(self) -> None:
        self.c_update.button.setEnabled(False)
        self.c_update.setContent("正在连接 GitHub Releases 检查最新版本…")
        repo = str(self.ctx.cfg.get("update_repo") or DEFAULT_UPDATE_REPO)
        cfg = self.ctx.cfg.snapshot()

        def on_ok(info: ReleaseInfo) -> None:
            self.c_update.button.setEnabled(True)
            if info.has_update:
                self.c_update.setContent(f"发现新版本 v{info.version}（点击右侧即可一键本地更新）")
                from tgdl.ui.update_dialog import UpdateDialog

                dlg = UpdateDialog(self.ctx, info, self.window())
                dlg.quitRequested.connect(self.quitRequested.emit)
                dlg.exec()
            else:
                self.c_update.setContent(f"已是最新版本 v{APP_VERSION}（远程最新 {info.tag}）")
                toast_ok(self.window(), "已是最新版本", f"当前已是最新版 v{APP_VERSION}")

        def on_err(msg: str, _exc: BaseException) -> None:
            self.c_update.button.setEnabled(True)
            self.c_update.setContent(f"检查更新失败：{msg}")
            toast_err(self.window(), "检查更新失败", msg)

        self.ctx.bridge.run_blocking(fetch_latest_release, repo, cfg, ok=on_ok, err=on_err)
