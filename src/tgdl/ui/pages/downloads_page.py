"""传输控制与实时遥测中心：60 秒流光带宽曲线、KPI 指标卡、分类计数导航、环形进度徽章与快捷播放定位。"""

from __future__ import annotations

from pathlib import Path
from typing import Optional

from PySide6.QtCore import (
    QAbstractListModel,
    QEvent,
    QModelIndex,
    QPoint,
    QRect,
    QRectF,
    QSize,
    QSortFilterProxyModel,
    QTimer,
    Qt,
    Signal,
)
from PySide6.QtGui import QColor, QFont, QFontMetrics, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QStackedWidget,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QVBoxLayout,
    QWidget,
)
from qfluentwidgets import (
    Action,
    FluentIcon as FIF,
    ListView,
    MessageBox,
    PushButton,
    RoundMenu,
    SearchLineEdit,
    SegmentedWidget,
    TitleLabel,
    TransparentPushButton,
    isDarkTheme,
    themeColor,
)

from tgdl.context import AppContext
from tgdl.core import media as M
from tgdl.core.storage import (
    STATUS_DONE,
    STATUS_FAILED,
    STATUS_PAUSED,
    STATUS_QUEUED,
    STATUS_RUNNING,
    STATUS_SKIPPED,
    STATUS_TEXT,
    Task,
)
from tgdl.ui.common import (
    border_color,
    card_color,
    open_file,
    open_folder,
    reveal_in_folder,
    text_color,
    toast_warn,
    tune_smooth_scroll,
)
from tgdl.ui.widgets import EmptyStateWidget, SpeedGraphWidget, StatMetricCard

TaskRole = Qt.UserRole + 1
ROW_H = 82

FILTERS = {
    "all": None,
    "active": {STATUS_RUNNING, STATUS_QUEUED, STATUS_PAUSED},
    "done": {STATUS_DONE, STATUS_SKIPPED},
    "failed": {STATUS_FAILED},
}


class TaskModel(QAbstractListModel):
    def __init__(self) -> None:
        super().__init__()
        self.ids: list[str] = []
        self.tasks: dict[str, Task] = {}

    def rowCount(self, parent=QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(self.ids)

    def data(self, index: QModelIndex, role: int = Qt.DisplayRole):
        if not index.isValid():
            return None
        t = self.tasks.get(self.ids[index.row()])
        if role == TaskRole:
            return t
        if role == Qt.DisplayRole:
            return t.title if t else ""
        return None

    def upsert(self, tid: str, task: Optional[Task]) -> None:
        if task is None:
            if tid in self.tasks:
                row = self.ids.index(tid)
                self.beginRemoveRows(QModelIndex(), row, row)
                self.ids.pop(row)
                self.tasks.pop(tid)
                self.endRemoveRows()
            return
        if tid in self.tasks:
            self.tasks[tid] = task
            idx = self.index(self.ids.index(tid))
            self.dataChanged.emit(idx, idx)
        else:
            self.beginInsertRows(QModelIndex(), 0, 0)
            self.ids.insert(0, tid)
            self.tasks[tid] = task
            self.endInsertRows()

    def reset_all(self, tasks: list[Task]) -> None:
        self.beginResetModel()
        tasks = sorted(tasks, key=lambda t: t.created, reverse=True)
        self.ids = [t.id for t in tasks]
        self.tasks = {t.id: t for t in tasks}
        self.endResetModel()


class TaskFilter(QSortFilterProxyModel):
    def __init__(self) -> None:
        super().__init__()
        self.statuses: Optional[set[str]] = None
        self.keyword = ""

    def set_filter(self, key: str) -> None:
        self.statuses = FILTERS.get(key)
        self.invalidate()

    def set_keyword(self, kw: str) -> None:
        self.keyword = (kw or "").strip().lower()
        self.invalidate()

    def filterAcceptsRow(self, row: int, parent: QModelIndex) -> bool:  # noqa: N802
        t: Optional[Task] = self.sourceModel().index(row, 0, parent).data(TaskRole)
        if not t:
            return False
        if self.statuses is not None and t.status not in self.statuses:
            return False
        if self.keyword:
            hay = f"{t.title}\n{t.chat_title}\n{t.path}\n{t.message_id}".lower()
            if self.keyword not in hay:
                return False
        return True


def task_actions(t: Task) -> list[tuple[str, FIF, str]]:
    if t.status in (STATUS_DONE, STATUS_SKIPPED):
        return [("play", FIF.PLAY, "播放视频"), ("reveal", FIF.FOLDER, "定位文件"), ("remove", FIF.CLOSE, "从列表移除")]
    if t.status in (STATUS_RUNNING, STATUS_QUEUED):
        return [("pause", FIF.PAUSE, "暂停（保留分片断点）"), ("remove", FIF.CLOSE, "取消并清理")]
    if t.status == STATUS_PAUSED:
        return [("resume", FIF.PLAY, "断点续传"), ("remove", FIF.CLOSE, "取消并清理")]
    return [("retry", FIF.SYNC, "立即重试"), ("remove", FIF.CLOSE, "移除")]


class TaskDelegate(QStyledItemDelegate):
    actionTriggered = Signal(str, str)
    BTN = 34

    def __init__(self, view) -> None:
        super().__init__(view)
        self.view = view
        self.hover_row = -1
        self.hover_btn = ""

    def sizeHint(self, option, index) -> QSize:  # noqa: N802
        return QSize(option.rect.width(), ROW_H)

    def _btn_rects(self, rect: QRect, t: Task) -> list[tuple[str, FIF, str, QRect]]:
        acts = task_actions(t)
        out = []
        x = rect.right() - 14 - self.BTN
        for name, icon, tip in reversed(acts):
            out.insert(0, (name, icon, tip, QRect(x, rect.center().y() - self.BTN // 2, self.BTN, self.BTN)))
            x -= self.BTN + 5
        return out

    def paint(self, p: QPainter, option: QStyleOptionViewItem, index: QModelIndex) -> None:
        t: Task = index.data(TaskRole)
        if t is None:
            return
        p.save()
        p.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing | QPainter.SmoothPixmapTransform)
        dark = isDarkTheme()
        accent = QColor(themeColor())
        r = option.rect.adjusted(4, 4, -4, -4)
        hover = index.row() == self.hover_row

        card = QPainterPath()
        card.addRoundedRect(QRectF(r), 10, 10)
        p.fillPath(card, card_color(hover))
        p.setPen(QPen(accent if (hover and t.status == STATUS_RUNNING) else border_color(), 1.0))
        p.drawPath(card)

        # 左侧状态圆环与图标徽章
        icon_r = QRectF(r.left() + 14, r.center().y() - 21, 42, 42)
        status_col = {
            STATUS_DONE: QColor("#10B981"),
            STATUS_SKIPPED: QColor("#0D9488"),
            STATUS_FAILED: QColor("#EF4444"),
            STATUS_PAUSED: QColor("#64748B"),
            STATUS_QUEUED: QColor("#F59E0B"),
        }.get(t.status, accent)

        bg = QColor(status_col)
        bg.setAlpha(32 if dark else 22)
        ip = QPainterPath()
        ip.addRoundedRect(icon_r, 11, 11)
        p.fillPath(ip, bg)

        # 进行中/已暂停绘制环形进度弧
        if t.status in (STATUS_RUNNING, STATUS_PAUSED) and t.total > 0:
            arc_r = icon_r.adjusted(3.5, 3.5, -3.5, -3.5)
            track_pen = QPen(QColor(status_col.red(), status_col.green(), status_col.blue(), 45), 2.4)
            p.setPen(track_pen)
            p.drawEllipse(arc_r)
            arc_pen = QPen(status_col, 2.4, Qt.SolidLine, Qt.RoundCap)
            p.setPen(arc_pen)
            p.drawArc(arc_r, 90 * 16, -int(min(1.0, t.progress) * 360 * 16))

        icon = {
            STATUS_DONE: FIF.ACCEPT,
            STATUS_SKIPPED: FIF.ACCEPT,
            STATUS_FAILED: FIF.INFO,
            STATUS_PAUSED: FIF.PAUSE,
            STATUS_QUEUED: FIF.HISTORY,
        }.get(t.status, FIF.DOWNLOAD)
        icon.render(p, icon_r.adjusted(12, 12, -12, -12), fill=status_col.name())

        btns = self._btn_rects(r, t)
        text_left = int(icon_r.right()) + 14
        text_right = (btns[0][3].left() if btns else r.right()) - 14
        tw = max(40, text_right - text_left)

        # 第一行：频道胶囊标签 + 视频标题
        cur_x = text_left
        top_y = r.top() + 11
        if t.chat_title:
            f_tag = QFont(option.font)
            f_tag.setPixelSize(12)
            f_tag.setWeight(QFont.DemiBold)
            p.setFont(f_tag)
            chat_short = QFontMetrics(f_tag).elidedText(t.chat_title, Qt.ElideRight, 130)
            tag_w = QFontMetrics(f_tag).horizontalAdvance(chat_short) + 12
            tag_r = QRectF(cur_x, top_y, tag_w, 20)
            tp = QPainterPath()
            tp.addRoundedRect(tag_r, 5, 5)
            tbg = QColor(accent)
            tbg.setAlpha(30 if dark else 20)
            p.fillPath(tp, tbg)
            p.setPen(accent)
            p.drawText(tag_r, Qt.AlignCenter, chat_short)
            cur_x += tag_w + 8

        f_title = QFont(option.font)
        f_title.setPixelSize(14)
        f_title.setWeight(QFont.DemiBold)
        p.setFont(f_title)
        p.setPen(text_color())
        rem_w = max(20, text_right - cur_x)
        title = QFontMetrics(f_title).elidedText(t.title or f"消息 #{t.message_id}", Qt.ElideRight, rem_w)
        p.drawText(QRect(cur_x, top_y, rem_w, 20), Qt.AlignLeft | Qt.AlignVCenter, title)

        # 第二行：状态与传输遥测文本 + 右侧百分比
        f_meta = QFont(option.font)
        f_meta.setPixelSize(12)
        p.setFont(f_meta)
        meta = self._meta(t)
        p.setPen(QColor("#FCA5A5") if (t.status == STATUS_FAILED and dark) else (
            QColor("#DC2626") if t.status == STATUS_FAILED else text_color(True)
        ))
        pct_w = 48 if (t.status in (STATUS_RUNNING, STATUS_PAUSED, STATUS_QUEUED) and t.total) else 0
        meta_elided = QFontMetrics(f_meta).elidedText(meta, Qt.ElideRight, max(20, tw - pct_w))
        p.drawText(QRect(text_left, r.top() + 34, tw - pct_w, 18), Qt.AlignLeft | Qt.AlignVCenter, meta_elided)

        if pct_w:
            f_pct = QFont(option.font)
            f_pct.setPixelSize(12)
            f_pct.setWeight(QFont.Bold)
            p.setFont(f_pct)
            p.setPen(status_col)
            p.drawText(QRect(text_right - pct_w, r.top() + 34, pct_w, 18), Qt.AlignRight | Qt.AlignVCenter,
                       f"{min(100.0, t.progress * 100):.0f}%")

        # 第三行：渐变圆角进度轨
        if t.status in (STATUS_RUNNING, STATUS_PAUSED, STATUS_QUEUED) and t.total:
            bar = QRectF(text_left, r.bottom() - 13, tw, 5.5)
            track = QColor(255, 255, 255, 26) if dark else QColor(15, 23, 42, 18)
            bp = QPainterPath()
            bp.addRoundedRect(bar, 2.75, 2.75)
            p.fillPath(bp, track)

            fill_w = max(5.5, bar.width() * min(1.0, t.progress)) if t.done_bytes > 0 else 0
            if fill_w > 0:
                fill = QRectF(bar.left(), bar.top(), fill_w, bar.height())
                fp = QPainterPath()
                fp.addRoundedRect(fill, 2.75, 2.75)
                if t.status == STATUS_RUNNING:
                    grad = QLinearGradient(fill.topLeft(), fill.topRight())
                    grad.setColorAt(0.0, accent)
                    grad.setColorAt(1.0, QColor("#38BDF8"))
                    p.fillPath(fp, grad)
                else:
                    p.fillPath(fp, status_col)

        # 右侧悬浮操作按钮
        for name, act_icon, _tip, br in btns:
            is_btn_hover = hover and self.hover_btn == name
            bp = QPainterPath()
            bp.addRoundedRect(QRectF(br), 8, 8)
            if is_btn_hover:
                bg_h = QColor(accent.red(), accent.green(), accent.blue(), 38) if name == "play" else (
                    QColor(255, 255, 255, 26) if dark else QColor(15, 23, 42, 16)
                )
                p.fillPath(bp, bg_h)
            elif hover:
                p.fillPath(bp, QColor(255, 255, 255, 10) if dark else QColor(15, 23, 42, 6))
            act_icon.render(p, QRectF(br.adjusted(9, 9, -9, -9)))

        p.restore()

    @staticmethod
    def _meta(t: Task) -> str:
        parts = []
        if t.status == STATUS_FAILED:
            return t.error or "下载失败"
        if t.status == STATUS_RUNNING:
            if t.total:
                parts.append(f"{M.fmt_bytes(t.done_bytes)} / {M.fmt_bytes(t.total)}")
            if t.detail:
                parts.append(t.detail)
            elif t.speed > 0:
                parts.append(f"↓ {M.fmt_bytes(t.speed)}/s · 剩余 {M.fmt_eta(t.eta)}")
            else:
                parts.append("分配多连接分片中…")
            return "  ·  ".join(parts)
        if t.status in (STATUS_PAUSED, STATUS_QUEUED):
            parts.append(STATUS_TEXT[t.status])
            if t.total:
                parts.append(f"{M.fmt_bytes(t.done_bytes)} / {M.fmt_bytes(t.total)}")
            if t.detail:
                parts.append(t.detail)
            return "  ·  ".join(parts)
        parts.append(STATUS_TEXT.get(t.status, t.status))
        if t.total:
            parts.append(M.fmt_bytes(t.total))
        if t.path:
            parts.append(Path(t.path).name)
        return "  ·  ".join(parts)

    def _hit(self, pos: QPoint, index: QModelIndex) -> str:
        t: Task = index.data(TaskRole)
        if t is None:
            return ""
        r = self.view.visualRect(index).adjusted(4, 4, -4, -4)
        for name, _icon, _tip, br in self._btn_rects(r, t):
            if br.contains(pos):
                return name
        return ""

    def editorEvent(self, event, model, option, index) -> bool:  # noqa: N802
        if event.type() == QEvent.MouseButtonRelease and event.button() == Qt.LeftButton:
            name = self._hit(event.position().toPoint(), index)
            if name:
                self.actionTriggered.emit(name, index.data(TaskRole).id)
                return True
        if event.type() == QEvent.MouseButtonDblClick:
            t = index.data(TaskRole)
            if t and t.status in (STATUS_DONE, STATUS_SKIPPED):
                self.actionTriggered.emit("play", t.id)
                return True
        return super().editorEvent(event, model, option, index)

    def tooltip_for(self, pos: QPoint, index: QModelIndex) -> str:
        t: Task = index.data(TaskRole)
        if t is None:
            return ""
        r = self.view.visualRect(index).adjusted(4, 4, -4, -4)
        for _name, _icon, tip, br in self._btn_rects(r, t):
            if br.contains(pos):
                return tip
        return t.error or t.path or t.link


class TaskListView(ListView):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setMouseTracking(True)
        self.setSelectionMode(ListView.NoSelection)
        self.setVerticalScrollMode(ListView.ScrollPerPixel)
        self.setUniformItemSizes(True)
        self.setSpacing(0)
        tune_smooth_scroll(self, pixels_per_notch=76, duration=140, fps=120, single_step=16)

    def _update_rows(self, *rows: int) -> None:
        m = self.model()
        if m is None:
            return
        dirty = QRect()
        for r in rows:
            if 0 <= r < m.rowCount():
                dirty = dirty.united(self.visualRect(m.index(r, 0)))
        if not dirty.isEmpty():
            self.viewport().update(dirty)

    def mouseMoveEvent(self, e) -> None:  # noqa: N802
        d: TaskDelegate = self.itemDelegate()
        idx = self.indexAt(e.position().toPoint())
        row = idx.row() if idx.isValid() else -1
        btn = d._hit(e.position().toPoint(), idx) if idx.isValid() else ""
        if (row, btn) != (d.hover_row, d.hover_btn):
            old_row = d.hover_row
            d.hover_row, d.hover_btn = row, btn
            self._update_rows(old_row, row)
        self.viewport().setCursor(Qt.PointingHandCursor if btn else Qt.ArrowCursor)
        if idx.isValid():
            self.setToolTip(d.tooltip_for(e.position().toPoint(), idx))
        super().mouseMoveEvent(e)

    def leaveEvent(self, e) -> None:  # noqa: N802
        d: TaskDelegate = self.itemDelegate()
        old_row = d.hover_row
        d.hover_row, d.hover_btn = -1, ""
        self._update_rows(old_row)
        super().leaveEvent(e)


class DownloadsPage(QWidget):
    countsChanged = Signal(int)
    telemetryChanged = Signal(float, int)  # (total_bps, running_count)
    batchCompleted = Signal(int)
    goToLinks = Signal()
    goToChats = Signal()

    def __init__(self, ctx: AppContext, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("downloadsPage")
        self.ctx = ctx
        self._had_active = False
        self._batch_done_count = 0

        lay = QVBoxLayout(self)
        lay.setContentsMargins(36, 24, 36, 20)
        lay.setSpacing(14)

        # -------- 1. 顶栏 --------
        head = QHBoxLayout()
        head.addWidget(TitleLabel("传输与遥测中心"))
        head.addStretch(1)
        b_open = PushButton(FIF.FOLDER, "打开保存目录")
        b_open.clicked.connect(lambda: open_folder(ctx.cfg.download_dir))
        head.addWidget(b_open)
        lay.addLayout(head)

        # -------- 2. 实时遥测仪表盘（带宽面积曲线 + 双指标卡） --------
        dash = QHBoxLayout()
        dash.setSpacing(12)
        self.speed_graph = SpeedGraphWidget(samples=60, parent=self)
        self.stat_active = StatMetricCard(FIF.DOWNLOAD, "活动队列", "0", "暂无进行中任务", tint="#0E7AE6", parent=self)
        self.stat_done = StatMetricCard(FIF.ACCEPT, "累计已完成", "0", "共 0 B", tint="#10B981", parent=self)
        dash.addWidget(self.speed_graph, 2)
        dash.addWidget(self.stat_active, 1)
        dash.addWidget(self.stat_done, 1)
        lay.addLayout(dash)

        # -------- 3. 分类筛选、搜索与批量操作栏 --------
        bar = QHBoxLayout()
        bar.setSpacing(8)
        self.seg = SegmentedWidget()
        for key, text in (("all", "全部"), ("active", "进行中"), ("done", "已完成"), ("failed", "失败")):
            self.seg.addItem(key, text, onClick=lambda k=key: self._on_tab_changed(k))
        self.seg.setCurrentItem("all")
        bar.addWidget(self.seg)

        self.search_box = SearchLineEdit(self)
        self.search_box.setPlaceholderText("搜索任务标题或来源频道…")
        self.search_box.setMaximumWidth(230)
        bar.addWidget(self.search_box)
        bar.addStretch(1)

        b_start = TransparentPushButton(FIF.PLAY, "全部开始")
        b_start.clicked.connect(lambda: ctx.bridge.call(ctx.manager.resume_all))
        b_pause = TransparentPushButton(FIF.PAUSE, "全部暂停")
        b_pause.clicked.connect(lambda: ctx.bridge.call(ctx.manager.pause_all))
        b_clear = TransparentPushButton(FIF.BROOM, "清理已完成")
        b_clear.clicked.connect(lambda: ctx.bridge.call(ctx.manager.clear_finished))
        for b in (b_start, b_pause, b_clear):
            bar.addWidget(b)
        lay.addLayout(bar)

        # -------- 4. 任务列表 / 矢量空状态栈 --------
        self.model = TaskModel()
        self.proxy = TaskFilter()
        self.proxy.setSourceModel(self.model)
        self.search_box.textChanged.connect(self._on_search_changed)

        self.stack = QStackedWidget(self)
        self.view = TaskListView(self)
        self.view.setModel(self.proxy)
        self.delegate = TaskDelegate(self.view)
        self.view.setItemDelegate(self.delegate)
        self.delegate.actionTriggered.connect(self._on_action)
        self.view.setContextMenuPolicy(Qt.CustomContextMenu)
        self.view.customContextMenuRequested.connect(self._menu)

        self.empty = EmptyStateWidget(
            "downloads",
            "传输队列准备就绪",
            "粘贴 t.me 视频消息链接，或在「对话浏览」里批量勾选频道视频，即可开启多连接分片高速下载。",
            primary_text="粘贴链接下载",
            primary_icon=FIF.LINK,
            on_primary=self.goToLinks.emit,
            secondary_text="去浏览频道视频",
            on_secondary=self.goToChats.emit,
            parent=self,
        )
        self.stack.addWidget(self.view)
        self.stack.addWidget(self.empty)
        self.stack.setCurrentWidget(self.empty)
        lay.addWidget(self.stack, 1)

        # 1Hz 遥测采样定时器，保证波形图平滑推进
        self._pulse = QTimer(self)
        self._pulse.setInterval(1000)
        self._pulse.timeout.connect(self._sample_speed)
        self._pulse.start()

        ctx.task_changed.connect(self._on_task)
        ctx.session_changed.connect(self._refresh_summary)
        self._load(ctx.tasks())

    def _on_tab_changed(self, key: str) -> None:
        self.proxy.set_filter(key)
        self._sync_empty_view()

    def _on_search_changed(self, text: str) -> None:
        self.proxy.set_keyword(text)
        self._sync_empty_view()

    def _load(self, tasks: list[Task]) -> None:
        self.model.reset_all(tasks)
        self._refresh_summary()

    def _on_task(self, tid: str, task: Optional[Task]) -> None:
        prev = self.model.tasks.get(tid)
        if task is not None and task.status == STATUS_DONE and (prev is None or prev.status != STATUS_DONE):
            self._batch_done_count += 1
        self.model.upsert(tid, task)
        self._refresh_summary()

    def _sample_speed(self) -> None:
        tasks = list(self.model.tasks.values())
        running = [t for t in tasks if t.status == STATUS_RUNNING]
        bps = sum(t.speed for t in running)
        parts = int(self.ctx.cfg.get("parts_per_file") or 4)
        flood_rem = self.ctx.manager.flood.remaining
        note = f"Telegram 限流保护 · 等待 {flood_rem}s" if flood_rem else ""
        self.speed_graph.push_speed(bps, len(running), parts, note)
        self.telemetryChanged.emit(bps, len(running))

    def _sync_empty_view(self) -> None:
        has_rows = self.proxy.rowCount() > 0
        if not self.model.tasks:
            self.empty.set_text(
                "传输队列准备就绪",
                "粘贴 t.me 视频消息链接，或在「对话浏览」里批量勾选频道视频，即可开启多连接分片高速下载。",
            )
        elif not has_rows:
            self.empty.set_text("当前筛选条件下没有匹配的任务", "可切换顶部分类标签或清空搜索关键词查看其他任务。")
        self.stack.setCurrentWidget(self.view if has_rows else self.empty)

    def _refresh_summary(self) -> None:
        tasks = list(self.model.tasks.values())
        running = [t for t in tasks if t.status == STATUS_RUNNING]
        queued = [t for t in tasks if t.status == STATUS_QUEUED]
        paused = [t for t in tasks if t.status == STATUS_PAUSED]
        done = [t for t in tasks if t.status in (STATUS_DONE, STATUS_SKIPPED)]
        failed = [t for t in tasks if t.status == STATUS_FAILED]

        # 更新分段标签上的实时计数
        counts = {
            "all": ("全部", len(tasks)),
            "active": ("进行中", len(running) + len(queued) + len(paused)),
            "done": ("已完成", len(done)),
            "failed": ("失败", len(failed)),
        }
        for k, (base, n) in counts.items():
            if k in self.seg.items:
                self.seg.items[k].setText(f"{base} ({n})" if n else base)

        speed = sum(t.speed for t in running)
        rem_bytes = sum(max(0, t.total - t.done_bytes) for t in running + queued if t.total)
        eta_str = f"预计剩余 {M.fmt_eta(rem_bytes / speed)}" if (speed > 0 and rem_bytes > 0) else (
            f"{len(queued)} 排队 · {len(paused)} 暂停" if (queued or paused) else "全部队列空闲"
        )
        self.stat_active.set_metric(str(len(running) + len(queued)), eta_str)

        done_bytes = sum(t.total for t in done if t.total)
        fail_note = f" · {len(failed)} 失败可重试" if failed else ""
        self.stat_done.set_metric(str(len(done)), f"累计 {M.fmt_bytes(done_bytes)}{fail_note}")

        self._sync_empty_view()
        cur_acc = self.ctx.service.account_id if self.ctx.service is not None else str(
            self.ctx.cfg.get("active_account") or ""
        )
        active_cnt = sum(
            1
            for t in running + queued
            if not t.account_id or not cur_acc or t.account_id == cur_acc
        )
        if active_cnt > 0:
            self._had_active = True
        elif self._had_active:
            self._had_active = False
            if self._batch_done_count > 0:
                cnt = self._batch_done_count
                self._batch_done_count = 0
                self.batchCompleted.emit(cnt)
        self.countsChanged.emit(active_cnt)
        self.telemetryChanged.emit(speed, len(running))

    def _on_action(self, action: str, tid: str) -> None:
        t = self.model.tasks.get(tid)
        if t is None:
            return
        m = self.ctx.manager
        if action == "play":
            if not open_file(t.path):
                toast_warn(self.window(), "找不到本地文件", "该视频可能已被移动或重命名。")
        elif action == "reveal":
            reveal_in_folder(t.path)
        elif action == "pause":
            self.ctx.bridge.call(m.pause, tid)
        elif action in ("resume", "retry"):
            self.ctx.bridge.call(m.resume, tid)
        elif action == "remove":
            self.ctx.bridge.call(m.remove, tid)

    def _menu(self, pos: QPoint) -> None:
        idx = self.view.indexAt(pos)
        if not idx.isValid():
            return
        t: Task = idx.data(TaskRole)
        menu = RoundMenu(parent=self)
        for name, icon, tip in task_actions(t):
            menu.addAction(Action(icon, tip, triggered=lambda _=False, n=name: self._on_action(n, t.id)))
        if t.link:
            menu.addSeparator()
            menu.addAction(Action(FIF.COPY, "复制源消息链接", triggered=lambda _=False, lk=t.link: self._copy_text(lk)))
        if t.path and t.status in (STATUS_DONE, STATUS_SKIPPED):
            menu.addAction(Action(FIF.COPY, "复制本地文件路径", triggered=lambda: QApplication.clipboard().setText(t.path)))
            if Path(t.path).is_file():
                menu.addSeparator()
                menu.addAction(Action(FIF.DELETE, "删除任务及本地文件", triggered=lambda: self._delete_with_file(t)))
        menu.exec(self.view.viewport().mapToGlobal(pos))

    def _copy_text(self, text: str) -> None:
        win = self.window()
        if hasattr(win, "ignore_next_clipboard"):
            win.ignore_next_clipboard(text)
        QApplication.clipboard().setText(text)

    def _delete_with_file(self, t: Task) -> None:
        box = MessageBox(
            "删除本地视频文件",
            f"确定从任务列表移除「{t.title or Path(t.path).name}」，并永久删除磁盘上的文件吗？",
            self.window(),
        )
        box.yesButton.setText("彻底删除")
        box.cancelButton.setText("取消")
        if box.exec():
            self.ctx.bridge.call(self.ctx.manager.remove, t.id, True, True)
