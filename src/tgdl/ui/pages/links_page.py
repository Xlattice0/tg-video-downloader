"""智能链接直达工作室：拖拽/混排嗅探、交互式链接解析胶囊流、快捷键触发与实时迷你传输条。"""

from __future__ import annotations

from pathlib import Path
from typing import Optional

from PySide6.QtCore import QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QKeySequence, QPainter, QPainterPath, QPen, QShortcut
from PySide6.QtWidgets import QApplication, QFileDialog, QHBoxLayout, QLabel, QVBoxLayout, QWidget
from qfluentwidgets import (
    BodyLabel,
    CaptionLabel,
    CardWidget,
    ComboBox,
    FlowLayout,
    FluentIcon as FIF,
    PlainTextEdit,
    PrimaryPushButton,
    ProgressBar,
    PushButton,
    StrongBodyLabel,
    TitleLabel,
    TransparentPushButton,
    TransparentToolButton,
    isDarkTheme,
    themeColor,
)

from tgdl.context import AppContext
from tgdl.core import media as M
from tgdl.core.links import _LINK_RE, ParsedLink, find_links, looks_like_post_link, parse_link
from tgdl.core.storage import (
    STATUS_DONE,
    STATUS_FAILED,
    STATUS_RUNNING,
    STATUS_SKIPPED,
    STATUS_TEXT,
    Task,
)
from tgdl.ui.common import border_color, card_color, open_file, open_folder, reveal_in_folder, toast_err, toast_info, toast_ok, toast_warn
from tgdl.ui.widgets import ParsedLinkChip

QUALITY_CHOICES: list[tuple[str, str]] = [
    ("highest", "最高画质（原画）"),
    ("2160", "2160p (4K)"),
    ("1440", "1440p (2K)"),
    ("1080", "1080p (FHD)"),
    ("720", "720p (HD)"),
    ("480", "480p"),
    ("360", "360p"),
]


def populate_quality_combo(combo: ComboBox, current: str) -> None:
    combo.blockSignals(True)
    combo.clear()
    idx = 0
    for i, (val, label) in enumerate(QUALITY_CHOICES):
        combo.addItem(label, userData=val)
        if val == str(current or "highest"):
            idx = i
    combo.setCurrentIndex(idx)
    combo.blockSignals(False)


class _DropStudioCard(CardWidget):
    """支持拖拽 URL / 文本 / .txt 清单的高亮交互卡片。"""

    textDropped = Signal(str)

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setAcceptDrops(True)
        self._dragging = False

    def dragEnterEvent(self, e) -> None:  # noqa: N802
        md = e.mimeData()
        if md.hasUrls() or md.hasText():
            self._dragging = True
            self.update()
            e.acceptProposedAction()
        else:
            super().dragEnterEvent(e)

    def dragLeaveEvent(self, e) -> None:  # noqa: N802
        self._dragging = False
        self.update()
        super().dragLeaveEvent(e)

    def dropEvent(self, e) -> None:  # noqa: N802
        self._dragging = False
        self.update()
        md = e.mimeData()
        chunks: list[str] = []
        if md.hasUrls():
            for u in md.urls():
                if u.isLocalFile():
                    p = Path(u.toLocalFile())
                    if p.suffix.lower() in {".txt", ".md", ".csv"} and p.stat().st_size < 2_000_000:
                        try:
                            chunks.append(p.read_text(encoding="utf-8", errors="ignore"))
                        except OSError:
                            pass
                else:
                    chunks.append(u.toString())
        if md.hasText():
            chunks.append(md.text())
        joined = "\n".join(c for c in chunks if c.strip())
        if joined:
            self.textDropped.emit(joined)
        e.acceptProposedAction()

    def paintEvent(self, e) -> None:  # noqa: N802
        super().paintEvent(e)
        if self._dragging:
            p = QPainter(self)
            p.setRenderHint(QPainter.Antialiasing)
            r = QRectF(self.rect()).adjusted(2, 2, -2, -2)
            path = QPainterPath()
            path.addRoundedRect(r, 10, 10)
            c = QColor(themeColor())
            fill = QColor(c)
            fill.setAlpha(28 if isDarkTheme() else 18)
            p.fillPath(path, fill)
            pen = QPen(c, 2.0, Qt.DashLine)
            p.setPen(pen)
            p.drawPath(path)
            p.end()


class _MiniTaskRow(QWidget):
    """链接页底部的最近活动迷你进度条，即贴即看、即下即播。"""

    def __init__(self, task: Task, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.task = task
        self.setFixedHeight(42)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 4, 10, 4)
        lay.setSpacing(10)

        self.badge = QLabel(self)
        self.badge.setFixedWidth(58)
        self.badge.setAlignment(Qt.AlignCenter)
        lay.addWidget(self.badge)

        self.title_lbl = BodyLabel("", self)
        lay.addWidget(self.title_lbl, 1)

        self.bar = ProgressBar(self)
        self.bar.setFixedWidth(130)
        self.bar.setRange(0, 1000)
        lay.addWidget(self.bar)

        self.meta_lbl = CaptionLabel("", self)
        self.meta_lbl.setMinimumWidth(120)
        self.meta_lbl.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.meta_lbl.setTextColor("#64748B", "#94A3B8")
        lay.addWidget(self.meta_lbl)

        self.play_btn = TransparentToolButton(FIF.PLAY, self)
        self.play_btn.setFixedSize(28, 28)
        self.play_btn.setToolTip("播放视频")
        self.play_btn.clicked.connect(lambda: open_file(self.task.path))
        lay.addWidget(self.play_btn)

        self.dir_btn = TransparentToolButton(FIF.FOLDER, self)
        self.dir_btn.setFixedSize(28, 28)
        self.dir_btn.setToolTip("打开所在文件夹")
        self.dir_btn.clicked.connect(lambda: reveal_in_folder(self.task.path))
        lay.addWidget(self.dir_btn)

        self.refresh(task)

    def refresh(self, t: Task) -> None:
        self.task = t
        st_txt = STATUS_TEXT.get(t.status, t.status)
        palette = {
            STATUS_RUNNING: ("#0E7AE6", "rgba(14,122,230,0.16)"),
            STATUS_DONE: ("#10B981", "rgba(16,185,129,0.16)"),
            STATUS_SKIPPED: ("#0D9488", "rgba(13,148,136,0.16)"),
            STATUS_FAILED: ("#EF4444", "rgba(239,68,68,0.16)"),
        }.get(t.status, ("#64748B", "rgba(100,116,139,0.16)"))
        self.badge.setText(st_txt)
        self.badge.setStyleSheet(
            f"color:{palette[0]};background:{palette[1]};border-radius:5px;padding:2px 5px;font-size:12px;font-weight:600;"
        )
        prefix = f"[{t.chat_title}] " if t.chat_title else ""
        self.title_lbl.setText(f"{prefix}{t.title or ('#' + str(t.message_id))}")

        done = t.status in (STATUS_DONE, STATUS_SKIPPED)
        self.bar.setVisible(not done and t.status != STATUS_FAILED)
        self.bar.setValue(int(min(1.0, t.progress) * 1000))
        self.play_btn.setVisible(done and bool(t.path))
        self.dir_btn.setVisible(done and bool(t.path))

        if t.status == STATUS_RUNNING:
            spd = f"{M.fmt_bytes(t.speed)}/s" if t.speed > 0 else "握手中"
            self.meta_lbl.setText(f"{t.progress * 100:.0f}% · {spd}")
        elif done:
            self.meta_lbl.setText(M.fmt_bytes(t.total) if t.total else "已就绪")
        elif t.status == STATUS_FAILED:
            self.meta_lbl.setText((t.error or "失败")[:22])
        else:
            self.meta_lbl.setText(f"{M.fmt_bytes(t.done_bytes)} / {M.fmt_bytes(t.total)}" if t.total else st_txt)

    def paintEvent(self, _e) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = QPainterPath()
        path.addRoundedRect(r, 7, 7)
        p.fillPath(path, card_color(False))
        p.setPen(QPen(border_color(), 1.0))
        p.drawPath(path)
        p.end()


class LinksPage(QWidget):
    requestLogin = Signal()
    goToDownloads = Signal()

    def __init__(self, ctx: AppContext, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setObjectName("linksPage")
        self.ctx = ctx
        self._chips: list[ParsedLinkChip] = []
        self._extra_chip: Optional[QLabel] = None
        self._mini_rows: dict[str, _MiniTaskRow] = {}

        lay = QVBoxLayout(self)
        lay.setContentsMargins(36, 24, 36, 20)
        lay.setSpacing(14)

        # -------- 1. 页头与路径控制栏 --------
        head = QHBoxLayout()
        title_col = QVBoxLayout()
        title_col.setSpacing(2)
        title_col.addWidget(TitleLabel("链接直达下载"))
        sub = CaptionLabel("支持粘贴混排分享文本、拖拽浏览器链接或拖入 .txt 批量清单 · 自动提取去重")
        sub.setTextColor("#64748B", "#94A3B8")
        title_col.addWidget(sub)
        head.addLayout(title_col)
        head.addStretch(1)

        self.folder_btn = TransparentPushButton(FIF.FOLDER, "")
        self.folder_btn.clicked.connect(lambda: open_folder(self.ctx.cfg.download_dir))
        self.change_dir_btn = PushButton(FIF.FOLDER_ADD, "更改目录")
        self.change_dir_btn.clicked.connect(self._pick_dir)
        head.addWidget(self.folder_btn)
        head.addWidget(self.change_dir_btn)
        lay.addLayout(head)

        # -------- 2. 主交互嗅探卡片 --------
        self.studio_card = _DropStudioCard(self)
        self.studio_card.textDropped.connect(self._append_text)
        c_lay = QVBoxLayout(self.studio_card)
        c_lay.setContentsMargins(20, 16, 20, 16)
        c_lay.setSpacing(10)

        top = QHBoxLayout()
        top.addWidget(StrongBodyLabel("消息链接输入区"))
        self.policy_lbl = CaptionLabel("")
        self.policy_lbl.setTextColor("#64748B", "#94A3B8")
        top.addSpacing(8)
        top.addWidget(self.policy_lbl)
        top.addStretch(1)

        self.count_badge = QLabel("等待输入链接", self)
        top.addWidget(self.count_badge)
        c_lay.addLayout(top)

        self.editor = PlainTextEdit(self)
        self.editor.setPlaceholderText(
            "在此粘贴或拖入一条及多条 Telegram 链接（按 Ctrl + Enter 立即开始下载）：\n"
            "  • 公开频道 / 群帖：https://t.me/durov/256\n"
            "  • 私密频道 / 话题帖：https://t.me/c/2675509620/6815\n"
            "  • 讨论区指定评论：https://t.me/channel/123?comment=456\n"
            "  • 多视频相册组：默认自动整组下载（末尾带 ?single 则仅下载该单条）"
        )
        self.editor.setMinimumHeight(165)
        self.editor.textChanged.connect(self._update_count)
        c_lay.addWidget(self.editor, 1)

        # 实时解析出的交互式胶囊流
        self.chips_wrap = QWidget(self)
        self.chips_flow = FlowLayout(self.chips_wrap, needAni=False)
        self.chips_flow.setContentsMargins(0, 2, 0, 2)
        self.chips_flow.setHorizontalSpacing(6)
        self.chips_flow.setVerticalSpacing(6)
        self.chips_wrap.hide()
        c_lay.addWidget(self.chips_wrap)

        # 操作控制栏
        actions = QHBoxLayout()
        actions.setSpacing(8)
        btn_paste = PushButton(FIF.PASTE, "粘贴剪贴板")
        btn_paste.clicked.connect(self._paste)
        btn_file = TransparentPushButton(FIF.DOCUMENT, "导入 .txt")
        btn_file.clicked.connect(self._import_txt)
        btn_clear = TransparentPushButton(FIF.DELETE, "清空")
        btn_clear.clicked.connect(self.editor.clear)
        actions.addWidget(btn_paste)
        actions.addWidget(btn_file)
        actions.addWidget(btn_clear)
        actions.addStretch(1)

        actions.addWidget(BodyLabel("偏好画质"))
        self.quality_combo = ComboBox(self)
        self.quality_combo.setMinimumWidth(158)
        populate_quality_combo(self.quality_combo, self.ctx.cfg.get("video_quality"))
        self.quality_combo.currentIndexChanged.connect(self._on_quality_changed)
        actions.addWidget(self.quality_combo)

        self.submit_btn = PrimaryPushButton(FIF.DOWNLOAD, "解析并高速下载")
        self.submit_btn.setMinimumWidth(174)
        self.submit_btn.setToolTip("快捷键：Ctrl + Enter")
        self.submit_btn.clicked.connect(self._submit)
        actions.addWidget(self.submit_btn)
        c_lay.addLayout(actions)
        lay.addWidget(self.studio_card, 1)

        # -------- 3. 解析错误反馈卡（仅出错时展开） --------
        self.err_card = CardWidget(self)
        e_lay = QVBoxLayout(self.err_card)
        e_lay.setContentsMargins(18, 12, 18, 12)
        e_lay.setSpacing(4)
        eh = QHBoxLayout()
        eh.addWidget(StrongBodyLabel("以下链接未能入队（已保留在输入框便于核对）"))
        eh.addStretch(1)
        close_err = TransparentPushButton(FIF.CLOSE, "收起")
        close_err.clicked.connect(self.err_card.hide)
        eh.addWidget(close_err)
        e_lay.addLayout(eh)
        self.err_body = BodyLabel("")
        self.err_body.setWordWrap(True)
        self.err_body.setTextColor("#DC2626", "#FCA5A5")
        e_lay.addWidget(self.err_body)
        self.err_card.hide()
        lay.addWidget(self.err_card)

        # -------- 4. 最近传输实时速览栏 --------
        self.feed_card = CardWidget(self)
        f_lay = QVBoxLayout(self.feed_card)
        f_lay.setContentsMargins(18, 12, 18, 12)
        f_lay.setSpacing(6)
        fh = QHBoxLayout()
        fh.addWidget(StrongBodyLabel("最近传输动态"))
        self.feed_hint = CaptionLabel("即使频道开启「限制保存内容」，只要当前账号能观看即可拉取原文件")
        self.feed_hint.setTextColor("#64748B", "#94A3B8")
        fh.addSpacing(8)
        fh.addWidget(self.feed_hint)
        fh.addStretch(1)
        go_btn = TransparentPushButton(FIF.RIGHT_ARROW, "打开完整任务中心")
        go_btn.clicked.connect(self.goToDownloads.emit)
        fh.addWidget(go_btn)
        f_lay.addLayout(fh)

        self.feed_list_lay = QVBoxLayout()
        self.feed_list_lay.setContentsMargins(0, 0, 0, 0)
        self.feed_list_lay.setSpacing(5)
        f_lay.addLayout(self.feed_list_lay)
        lay.addWidget(self.feed_card)

        QShortcut(QKeySequence("Ctrl+Return"), self, activated=self._submit)
        QShortcut(QKeySequence("Ctrl+Enter"), self, activated=self._submit)

        ctx.task_changed.connect(self._on_task_changed)
        self._init_feed(ctx.tasks())
        self.refresh_folder_label()
        self._update_count()

    # For backward compatibility with existing tests checking count_label.text()
    @property
    def count_label(self) -> QLabel:
        return self.count_badge

    def refresh_folder_label(self) -> None:
        p = str(self.ctx.cfg.download_dir)
        short = p if len(p) <= 38 else ("…" + p[-36:])
        self.folder_btn.setText(f"保存至：{short}")
        self.folder_btn.setToolTip(p)
        populate_quality_combo(self.quality_combo, self.ctx.cfg.get("video_quality"))
        parts = int(self.ctx.cfg.get("parts_per_file") or 4)
        sub = "按对话归档" if self.ctx.cfg.get("subfolder_per_chat") else "单目录平铺"
        dedup = "智能去重" if self.ctx.cfg.get("skip_downloaded") else "不去重"
        self.policy_lbl.setText(f"· {parts}×512KB 并发分片 · {sub} · {dedup}")

    def _pick_dir(self) -> None:
        chosen = QFileDialog.getExistingDirectory(self, "选择视频保存目录", str(self.ctx.cfg.download_dir))
        if chosen:
            self.ctx.cfg.set(download_dir=chosen)
            self.refresh_folder_label()
            toast_ok(self.window(), "保存目录已更新", chosen)

    def _import_txt(self) -> None:
        file_path, _ = QFileDialog.getOpenFileName(self, "导入包含 Telegram 链接的文本文件", "", "文本文件 (*.txt *.md *.csv);;所有文件 (*.*)")
        if file_path:
            try:
                content = Path(file_path).read_text(encoding="utf-8", errors="ignore")
                self._append_text(content)
            except OSError as exc:
                toast_err(self.window(), "读取文件失败", str(exc))

    def _append_text(self, extra: str) -> None:
        cur = self.editor.toPlainText().strip()
        self.editor.setPlainText(f"{cur}\n{extra.strip()}".strip() if cur else extra.strip())

    def _on_quality_changed(self) -> None:
        val = self.quality_combo.currentData()
        if val:
            self.ctx.cfg.set(video_quality=val)

    def _paste(self) -> None:
        clip = (QApplication.clipboard().text() or "").strip()
        if not clip:
            toast_info(self.window(), "剪贴板为空")
            return
        self._append_text(clip)

    def extract_valid_links(self) -> tuple[list[str], list[str]]:
        raw = self.editor.toPlainText()
        candidates = find_links(raw)
        valid = [u for u in candidates if looks_like_post_link(u)]
        invalid = [u for u in candidates if not looks_like_post_link(u)]
        return valid, invalid

    def _remove_single_link(self, raw_link: str) -> None:
        txt = self.editor.toPlainText()
        out_parts: list[str] = []
        pos = 0
        for m in _LINK_RE.finditer(txt):
            matched = m.group(0).rstrip(".,;:!?")
            if matched == raw_link:
                out_parts.append(txt[pos : m.start()])
                pos = m.start() + len(matched)
        out_parts.append(txt[pos:])
        lines = [ln for ln in "".join(out_parts).splitlines() if ln.strip()]
        self.editor.setPlainText("\n".join(lines))

    def _rebuild_chips(self, valid: list[str]) -> None:
        for ch in self._chips:
            self.chips_flow.removeWidget(ch)
            ch.deleteLater()
        self._chips.clear()
        if self._extra_chip is not None:
            self.chips_flow.removeWidget(self._extra_chip)
            self._extra_chip.deleteLater()
            self._extra_chip = None

        if not valid:
            self.chips_wrap.hide()
            return

        shown = valid[:10]
        for u in shown:
            try:
                parsed: ParsedLink = parse_link(u)
            except Exception:  # noqa: BLE001
                continue
            chip = ParsedLinkChip(parsed, self.chips_wrap)
            chip.removed.connect(self._remove_single_link)
            self.chips_flow.addWidget(chip)
            self._chips.append(chip)

        rest = len(valid) - len(shown)
        if rest > 0:
            extra = QLabel(f"+{rest} 条更多", self.chips_wrap)
            extra.setStyleSheet(
                "color:#64748B;background:rgba(100,116,139,0.13);border-radius:10px;"
                "padding:4px 10px;font-size:12px;font-weight:600;"
            )
            self.chips_flow.addWidget(extra)
            self._extra_chip = extra

        self.chips_wrap.setVisible(bool(self._chips))

    def _update_count(self) -> None:
        valid, invalid = self.extract_valid_links()
        self._rebuild_chips(valid)
        if not valid and not invalid:
            self.count_badge.setText("未检测到链接")
            self.count_badge.setStyleSheet(
                "color:#64748B;background:rgba(100,116,139,0.13);border-radius:6px;padding:3px 10px;font-size:12px;"
            )
        elif valid and not invalid:
            self.count_badge.setText(f"✓ 已识别 {len(valid)} 条有效链接")
            self.count_badge.setStyleSheet(
                "color:#10B981;background:rgba(16,185,129,0.15);border-radius:6px;padding:3px 10px;font-size:12px;font-weight:600;"
            )
        else:
            self.count_badge.setText(f"已识别 {len(valid)} 条有效 · 忽略 {len(invalid)} 条非帖子链接")
            self.count_badge.setStyleSheet(
                "color:#D97706;background:rgba(217,119,6,0.15);border-radius:6px;padding:3px 10px;font-size:12px;font-weight:600;"
            )

    def append_and_submit(self, links: list[str], auto_start: bool = False) -> None:
        if not links:
            return
        self._append_text("\n".join(links))
        if auto_start and self.ctx.logged_in:
            self._submit()

    # ---------- 迷你传输流 ----------
    def _init_feed(self, tasks: list[Task]) -> None:
        ordered = sorted(tasks, key=lambda t: t.created, reverse=True)[:3]
        for t in reversed(ordered):
            self._on_task_changed(t.id, t)

    def _on_task_changed(self, tid: str, task: Optional[Task]) -> None:
        if task is None:
            row = self._mini_rows.pop(tid, None)
            if row:
                row.hide()
                self.feed_list_lay.removeWidget(row)
                row.setParent(None)
                row.deleteLater()
            return
        if tid in self._mini_rows:
            self._mini_rows[tid].refresh(task)
            return
        row = _MiniTaskRow(task)
        self._mini_rows[tid] = row
        self.feed_list_lay.insertWidget(0, row)
        while self.feed_list_lay.count() > 3:
            last_item = self.feed_list_lay.takeAt(self.feed_list_lay.count() - 1)
            w = last_item.widget() if last_item else None
            if w is not None:
                for k, v in list(self._mini_rows.items()):
                    if v is w:
                        self._mini_rows.pop(k, None)
                w.hide()
                w.setParent(None)
                w.deleteLater()

    # ---------- 提交解析 ----------
    def _submit(self) -> None:
        valid, _ = self.extract_valid_links()
        if not valid:
            toast_warn(self.window(), "尚未检测到有效帖子链接", "请粘贴类似 https://t.me/频道名/123 的具体视频消息链接。")
            return
        if not self.ctx.logged_in:
            toast_warn(self.window(), "请先连接 Telegram 账号", "完成扫码或验证登录后即可高速解析下载。")
            self.requestLogin.emit()
            return

        quality = self.quality_combo.currentData() or "highest"
        self.submit_btn.setEnabled(False)
        self.submit_btn.setText(f"正在解析 ({len(valid)})…")
        self.err_card.hide()

        def on_ok(result: tuple) -> None:
            self.submit_btn.setEnabled(True)
            self.submit_btn.setText("解析并高速下载")
            added, errors = result
            if added:
                toast_ok(self.window(), f"已入队 {len(added)} 个视频", "后台多连接分片引擎已启动传输。")
            elif not errors:
                toast_info(self.window(), "已在传输队列中", "相同视频已在任务列表中。")
            if errors:
                lines = [f"• {u}  →  {msg}" for u, msg in errors[:8]]
                if len(errors) > 8:
                    lines.append(f"…以及另外 {len(errors) - 8} 条")
                self.err_body.setText("\n".join(lines))
                self.err_card.show()
                self.editor.setPlainText("\n".join(u for u, _ in errors))
            else:
                self.editor.clear()

        def on_err(msg: str, _exc: BaseException) -> None:
            self.submit_btn.setEnabled(True)
            self.submit_btn.setText("解析并高速下载")
            toast_err(self.window(), "解析链接失败", msg)

        self.ctx.bridge.run(self.ctx.manager.add_links(valid, quality), ok=on_ok, err=on_err)
