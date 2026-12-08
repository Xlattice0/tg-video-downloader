"""影院级对话媒体浏览器：左侧分类导航 + 右侧高清封面画廊（悬停一键直下/播放、Shift 范围连选、多维排序筛选、视频流详情检视器）。"""

from __future__ import annotations

from pathlib import Path
from typing import Callable, Optional

from PySide6.QtCore import (
    QAbstractListModel,
    QEvent,
    QModelIndex,
    QPoint,
    QRect,
    QRectF,
    QSize,
    QSortFilterProxyModel,
    Qt,
    Signal,
)
from PySide6.QtGui import QColor, QFont, QFontMetrics, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QLabel,
    QListView,
    QSplitter,
    QStackedWidget,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QVBoxLayout,
    QWidget,
)
from qfluentwidgets import (
    Action,
    BodyLabel,
    CaptionLabel,
    CardWidget,
    CheckBox,
    ComboBox,
    FluentIcon as FIF,
    IndeterminateProgressRing,
    ListView,
    MessageBoxBase,
    PillPushButton,
    PlainTextEdit,
    PrimaryPushButton,
    PushButton,
    RoundMenu,
    SearchLineEdit,
    SegmentedWidget,
    StrongBodyLabel,
    SubtitleLabel,
    ToolButton,
    TransparentPushButton,
    TransparentToolButton,
    isDarkTheme,
    themeColor,
)

from tgdl.context import AppContext
from tgdl.core import media as M
from tgdl.core.storage import STATUS_DONE, STATUS_SKIPPED, Task
from tgdl.core.tg_client import DialogInfo, VideoPage
from tgdl.ui.common import (
    border_color,
    card_color,
    circle_pixmap,
    cover_crop,
    open_file,
    open_folder,
    pixmap_from_bytes,
    reveal_in_folder,
    text_color,
    toast_err,
    toast_info,
    toast_ok,
    tune_smooth_scroll,
)
from tgdl.ui.icons import media_badge_color
from tgdl.ui.pages.links_page import populate_quality_combo
from tgdl.ui.widgets import EmptyStateWidget

DialogRole = Qt.UserRole + 1
AvatarRole = Qt.UserRole + 2
SelectedCountRole = Qt.UserRole + 3

VideoRole = Qt.UserRole + 10
ThumbRole = Qt.UserRole + 11
CheckedRole = Qt.UserRole + 12

KIND_NAMES = {"channel": "频道", "group": "群组", "user": "私聊", "bot": "机器人"}
KIND_COLORS = {"channel": "#0284C7", "group": "#7C3AED", "user": "#10B981", "bot": "#D97706"}

SIZE_FILTERS: list[tuple[str, int, int]] = [
    ("全部大小", 0, 0),
    ("< 50 MB", 0, 50 * 1024 * 1024),
    ("≥ 10 MB", 10 * 1024 * 1024, 0),
    ("≥ 50 MB", 50 * 1024 * 1024, 0),
    ("≥ 100 MB", 100 * 1024 * 1024, 0),
    ("≥ 500 MB", 500 * 1024 * 1024, 0),
]

DUR_FILTERS: list[tuple[str, int, int]] = [
    ("全部时长", 0, 0),
    ("< 1 分钟", 0, 60),
    ("1 ~ 10 分钟", 60, 600),
    ("10 ~ 30 分钟", 600, 1800),
    ("≥ 30 分钟", 1800, 0),
]

SOURCE_FILTERS: list[tuple[str, str]] = [
    ("video", "普通视频"),
    ("all", "全部(含文件视频)"),
    ("round", "圆形视频"),
    ("gif", "动态 GIF"),
]

SORT_MODES: list[tuple[str, str]] = [
    ("newest", "最新优先"),
    ("size_desc", "体积最大"),
    ("dur_desc", "时长最长"),
]


# =====================================================================
# 视频详情与多流检视弹窗 (VideoInspectorDialog)
# =====================================================================

class VideoInspectorDialog(MessageBoxBase):
    """查看高清大图、完整可复制文案及全部可选分辨率直下入口。"""

    def __init__(
        self,
        video: M.VideoInfo,
        chat_title: str,
        thumb: Optional[QPixmap],
        existing_path: Optional[str],
        on_download_quality: Callable[[str], None],
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.viewLayout.setSpacing(12)
        self.viewLayout.addWidget(SubtitleLabel(f"视频详情 · #{video.message_id}"))

        top = QHBoxLayout()
        top.setSpacing(14)

        cov = QLabel(self)
        cov.setFixedSize(240, 135)
        cov.setAlignment(Qt.AlignCenter)
        dpr = self.devicePixelRatioF() or 1.0
        if thumb is not None and not thumb.isNull():
            cov.setPixmap(cover_crop(thumb, QSize(240, 135), 10.0, dpr))
        else:
            cov.setText("暂无封面预览")
            cov.setStyleSheet("background:rgba(100,116,139,0.15);border-radius:10px;color:#64748B;")
        top.addWidget(cov)

        info_col = QVBoxLayout()
        info_col.setSpacing(5)
        info_col.addWidget(StrongBodyLabel(chat_title))
        lines = [
            f"类型：{M.KIND_LABELS.get(video.kind, video.kind)}",
            f"时长：{M.fmt_duration(video.duration) if video.duration else '未知'}",
            f"分辨率：{video.width}×{video.height}" if video.width else "分辨率：原文件",
            f"发布时间：{M.fmt_date(video.date) or '未知'}",
        ]
        if video.filename:
            lines.append(f"原文件名：{video.filename}")
        for ln in lines:
            c = CaptionLabel(ln, self)
            c.setTextColor("#64748B", "#94A3B8")
            info_col.addWidget(c)
        info_col.addStretch(1)
        top.addLayout(info_col, 1)
        self.viewLayout.addLayout(top)

        if video.caption:
            cap_box = PlainTextEdit(self)
            cap_box.setReadOnly(True)
            cap_box.setPlainText(video.caption)
            cap_box.setFixedHeight(96)
            self.viewLayout.addWidget(cap_box)

        if existing_path:
            exist_row = QHBoxLayout()
            lbl = CaptionLabel(f"✓ 本地已保存：{Path(existing_path).name}", self)
            lbl.setTextColor("#10B981", "#34D399")
            exist_row.addWidget(lbl, 1)
            b_play = PrimaryPushButton(FIF.PLAY, "立即播放", self)
            b_play.clicked.connect(lambda: open_file(existing_path))
            b_dir = PushButton(FIF.FOLDER, "定位文件", self)
            b_dir.clicked.connect(lambda: reveal_in_folder(existing_path))
            exist_row.addWidget(b_play)
            exist_row.addWidget(b_dir)
            self.viewLayout.addLayout(exist_row)

        if video.downloadable and video.qualities:
            self.viewLayout.addWidget(StrongBodyLabel("可选画质流（点击直接入队下载）"))
            q_row = QHBoxLayout()
            q_row.setSpacing(8)
            for i, q in enumerate(video.qualities[:4]):
                sz = f" · {M.fmt_bytes(q.size)}" if q.size else ""
                txt = f"{q.label}{sz}"
                btn = PrimaryPushButton(FIF.DOWNLOAD, txt, self) if (i == 0 and not existing_path) else PushButton(FIF.DOWNLOAD, txt, self)
                btn.clicked.connect(lambda _=False, ql=q.label: (on_download_quality(ql), self.accept()))
                q_row.addWidget(btn)
            q_row.addStretch(1)
            self.viewLayout.addLayout(q_row)
        elif not video.downloadable:
            warn = BodyLabel(video.note or "该消息没有可下载的视频文件。", self)
            warn.setTextColor("#DC2626", "#FCA5A5")
            self.viewLayout.addWidget(warn)

        self.yesButton.hide()
        self.cancelButton.setText("关闭")
        self.widget.setMinimumWidth(560)


class SelectedBasketDialog(MessageBoxBase):
    """跨频道已选视频汇总清单：按对话分组查看、单个移除、按频道清空或一键全部下载。"""

    def __init__(
        self,
        get_items: Callable[[], list[tuple[str, M.VideoInfo]]],
        pref_quality: str,
        on_remove: Callable[[tuple[int, int]], None],
        on_clear_peer: Callable[[int], None],
        on_clear_all: Callable[[], None],
        on_download_all: Callable[[], None],
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._get_items = get_items
        self._on_remove = on_remove
        self._on_clear_peer = on_clear_peer
        self._on_clear_all = on_clear_all
        self._on_download_all = on_download_all
        self._pref_quality = pref_quality

        self.viewLayout.setSpacing(10)
        self.viewLayout.addWidget(SubtitleLabel("跨频道已选下载清单"))

        from qfluentwidgets import ScrollArea

        self.summary_lbl = CaptionLabel("", self)
        self.summary_lbl.setTextColor("#64748B", "#94A3B8")
        self.viewLayout.addWidget(self.summary_lbl)

        self.scroll = ScrollArea(self)
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.setMinimumSize(520, 340)
        self.scroll.setMaximumHeight(440)
        self.scroll.setStyleSheet("QScrollArea { border: none; background: transparent; }")
        tune_smooth_scroll(self.scroll, pixels_per_notch=72, duration=140, fps=120, single_step=16)

        self.container = QWidget()
        self.container.setStyleSheet("background: transparent;")
        self.list_lay = QVBoxLayout(self.container)
        self.list_lay.setContentsMargins(0, 0, 6, 0)
        self.list_lay.setSpacing(10)
        self.scroll.setWidget(self.container)
        self.viewLayout.addWidget(self.scroll)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)
        self.clear_btn = TransparentPushButton(FIF.DELETE, "清空全部已选", self)
        self.clear_btn.clicked.connect(self._handle_clear_all)
        btn_row.addWidget(self.clear_btn)
        btn_row.addStretch(1)
        self.dl_btn = PrimaryPushButton(FIF.DOWNLOAD, "立即全部下载", self)
        self.dl_btn.clicked.connect(self._handle_download_all)
        btn_row.addWidget(self.dl_btn)
        self.viewLayout.addLayout(btn_row)

        self.yesButton.hide()
        self.cancelButton.setText("关闭")
        self.widget.setMinimumWidth(580)
        self._populate(self._get_items())

    def _populate(self, basket_items: list[tuple[str, M.VideoInfo]]) -> None:
        while self.list_lay.count():
            it = self.list_lay.takeAt(0)
            if it.widget():
                it.widget().deleteLater()

        groups: dict[tuple[int, str], list[M.VideoInfo]] = {}
        total_bytes = 0
        for chat_title, v in basket_items:
            groups.setdefault((v.peer_id, chat_title or "对话"), []).append(v)
            ch = M.pick_quality(v.qualities, self._pref_quality)
            total_bytes += ch.size if ch else v.size

        self.summary_lbl.setText(
            f"共 {len(groups)} 个对话 · {len(basket_items)} 个视频 · 合计约 {M.fmt_bytes(total_bytes)}"
            if basket_items else "当前没有已选视频"
        )
        self.dl_btn.setEnabled(bool(basket_items))
        self.clear_btn.setEnabled(bool(basket_items))

        for (pid, ctitle), vids in groups.items():
            card = CardWidget(self.container)
            clay = QVBoxLayout(card)
            clay.setContentsMargins(14, 10, 14, 10)
            clay.setSpacing(6)

            ch = QHBoxLayout()
            ch.addWidget(StrongBodyLabel(f"{ctitle}  ({len(vids)})"))
            ch.addStretch(1)
            clr_p = TransparentPushButton("移除本频道")
            clr_p.clicked.connect(lambda _=False, p=pid: self._handle_clear_peer(p))
            ch.addWidget(clr_p)
            clay.addLayout(ch)

            for v in vids:
                row = QHBoxLayout()
                row.setSpacing(8)
                chosen = M.pick_quality(v.qualities, self._pref_quality)
                sz = chosen.size if chosen else v.size
                ql = chosen.label if chosen else ""
                meta = " · ".join(x for x in (ql, M.fmt_bytes(sz) if sz else "", f"#{v.message_id}") if x)
                t_lbl = BodyLabel(v.title, card)
                t_lbl.setToolTip(v.title)
                t_lbl.setText(QFontMetrics(t_lbl.font()).elidedText(v.title, Qt.ElideRight, 310))
                m_lbl = CaptionLabel(meta, card)
                m_lbl.setTextColor("#64748B", "#94A3B8")
                rm = TransparentToolButton(FIF.CLOSE, card)
                rm.setFixedSize(24, 24)
                rm.setIconSize(QSize(11, 11))
                rm.setToolTip("从清单移除")
                rm.clicked.connect(lambda _=False, k=(v.peer_id, v.message_id): self._handle_remove(k))
                row.addWidget(t_lbl, 1)
                row.addWidget(m_lbl)
                row.addWidget(rm)
                clay.addLayout(row)

            self.list_lay.addWidget(card)
        self.list_lay.addStretch(1)

    def _handle_remove(self, key: tuple[int, int]) -> None:
        self._on_remove(key)
        items = self._get_items()
        if items:
            self._populate(items)
        else:
            self.accept()

    def _handle_clear_peer(self, peer_id: int) -> None:
        self._on_clear_peer(peer_id)
        items = self._get_items()
        if items:
            self._populate(items)
        else:
            self.accept()

    def _handle_clear_all(self) -> None:
        self._on_clear_all()
        self.accept()

    def _handle_download_all(self) -> None:
        self._on_download_all()
        self.accept()


# =====================================================================
# 左侧：对话模型与精致绘制
# =====================================================================

class DialogModel(QAbstractListModel):
    def __init__(self) -> None:
        super().__init__()
        self.items: list[DialogInfo] = []
        self.avatars: dict[int, QPixmap] = {}
        self.selected_counts: dict[int, int] = {}
        self._row_by_id: dict[int, int] = {}

    def rowCount(self, parent=QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(self.items)

    def data(self, index: QModelIndex, role: int = Qt.DisplayRole):
        if not index.isValid():
            return None
        d = self.items[index.row()]
        if role == DialogRole:
            return d
        if role == AvatarRole:
            return self.avatars.get(d.peer_id)
        if role == SelectedCountRole:
            return self.selected_counts.get(d.peer_id, 0)
        if role == Qt.DisplayRole:
            return d.title
        return None

    def set_items(self, items: list[DialogInfo]) -> None:
        self.beginResetModel()
        self.items = items
        self._row_by_id = {d.peer_id: i for i, d in enumerate(items)}
        self.endResetModel()

    def set_avatar(self, peer_id: int, pm: QPixmap) -> None:
        self.avatars[peer_id] = pm
        row = self._row_by_id.get(peer_id)
        if row is not None:
            idx = self.index(row)
            self.dataChanged.emit(idx, idx, [AvatarRole])

    def set_selected_counts(self, counts: dict[int, int]) -> None:
        if counts == self.selected_counts:
            return
        self.selected_counts = dict(counts)
        if self.items:
            self.dataChanged.emit(self.index(0), self.index(len(self.items) - 1), [SelectedCountRole])


class DialogFilter(QSortFilterProxyModel):
    def __init__(self) -> None:
        super().__init__()
        self.kind = "all"
        self.keyword = ""

    def set_kind(self, kind: str) -> None:
        self.kind = kind
        self.invalidate()

    def set_keyword(self, kw: str) -> None:
        self.keyword = (kw or "").strip().lower()
        self.invalidate()

    def filterAcceptsRow(self, row: int, parent: QModelIndex) -> bool:  # noqa: N802
        d: DialogInfo = self.sourceModel().index(row, 0, parent).data(DialogRole)
        if d is None:
            return False
        if self.kind != "all" and d.kind != self.kind:
            return False
        if self.keyword and self.keyword not in d.title.lower():
            return False
        return True


class DialogDelegate(QStyledItemDelegate):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._avatar_cache: dict[tuple[int, int, int, bool], QPixmap] = {}

    def sizeHint(self, option, index) -> QSize:  # noqa: N802
        return QSize(option.rect.width(), 58)

    def _cached_avatar(self, d: DialogInfo, raw_pm: Optional[QPixmap], dpr: float) -> QPixmap:
        key = (d.peer_id, int(raw_pm.cacheKey()) if (raw_pm and not raw_pm.isNull()) else 0, int(round(dpr * 100)), True)
        cached = self._avatar_cache.get(key)
        if cached is None:
            if len(self._avatar_cache) > 600:
                self._avatar_cache.clear()
            cached = circle_pixmap(raw_pm, 38, d.title, d.peer_id, dpr)
            self._avatar_cache[key] = cached
        return cached

    def paint(self, p: QPainter, option: QStyleOptionViewItem, index: QModelIndex) -> None:
        d: DialogInfo = index.data(DialogRole)
        if d is None:
            return
        p.save()
        p.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing | QPainter.SmoothPixmapTransform)
        r = option.rect.adjusted(4, 2, -4, -2)
        selected = bool(option.state & QStyle.State_Selected)
        hover = bool(option.state & QStyle.State_MouseOver)
        sel_count = int(index.data(SelectedCountRole) or 0)

        path = QPainterPath()
        path.addRoundedRect(QRectF(r), 8, 8)
        if selected or hover:
            p.fillPath(path, card_color(hover, selected))
        if selected:
            bar = QPainterPath()
            bar.addRoundedRect(QRectF(r.left() + 2, r.center().y() - 11, 3.2, 22), 1.6, 1.6)
            p.fillPath(bar, themeColor())

        dpr = p.device().devicePixelRatioF() if p.device() else 1.0
        av = self._cached_avatar(d, index.data(AvatarRole), dpr)
        p.drawPixmap(r.left() + 10, r.center().y() - 19, av)

        badge_space = 0
        if sel_count > 0:
            b_txt = f"已选 {sel_count}"
            fb = QFont(option.font)
            fb.setPixelSize(12)
            fb.setWeight(QFont.DemiBold)
            fb.setHintingPreference(QFont.PreferNoHinting)
            p.setFont(fb)
            bw = int(QFontMetrics(fb).horizontalAdvance(b_txt)) + 16
            bx = round(r.right() - bw - 8)
            by = round(r.center().y() - 11)
            br = QRectF(bx, by, bw, 22)
            bp = QPainterPath()
            bp.addRoundedRect(br, 11.0, 11.0)
            p.fillPath(bp, themeColor())
            p.setPen(QPen(QColor(255, 255, 255, 52), 1.0))
            p.drawPath(bp)
            p.setPen(QColor("#FFFFFF"))
            p.drawText(br, Qt.AlignCenter, b_txt)
            badge_space = bw + 14

        tx = r.left() + 58
        tw = max(10, r.right() - tx - 10 - badge_space)
        f = QFont(option.font)
        f.setPixelSize(13)
        f.setWeight(QFont.DemiBold if selected else QFont.Medium)
        f.setHintingPreference(QFont.PreferNoHinting)
        p.setFont(f)
        p.setPen(text_color())
        p.drawText(QRect(tx, r.top() + 8, tw, 20), Qt.AlignLeft | Qt.AlignVCenter,
                   QFontMetrics(f).elidedText(d.title, Qt.ElideRight, tw))

        # 语义色类型小胶囊
        k_txt = KIND_NAMES.get(d.kind, d.kind)
        k_col = QColor(KIND_COLORS.get(d.kind, "#64748B"))
        f2 = QFont(option.font)
        f2.setPixelSize(12)
        f2.setWeight(QFont.DemiBold)
        f2.setHintingPreference(QFont.PreferNoHinting)
        p.setFont(f2)
        kw = int(QFontMetrics(f2).horizontalAdvance(k_txt)) + 12
        kr = QRectF(tx, r.top() + 31, kw, 18)
        kp = QPainterPath()
        kp.addRoundedRect(kr, 4.5, 4.5)
        kbg = QColor(k_col)
        kbg.setAlpha(32 if isDarkTheme() else 20)
        p.fillPath(kp, kbg)
        p.setPen(k_col)
        p.drawText(kr, Qt.AlignCenter, k_txt)
        p.restore()


# =====================================================================
# 右侧：视频模型、多维排序过滤与影院级双视图绘制
# =====================================================================

class VideoModel(QAbstractListModel):
    selectionChanged = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.items: list[M.VideoInfo] = []
        self.thumbs: dict[int, QPixmap] = {}
        # 跨频道持久化已选篮子：(peer_id, message_id) -> (chat_title, VideoInfo)
        self.basket: dict[tuple[int, int], tuple[str, M.VideoInfo]] = {}
        self.current_peer_id: int = 0
        self.current_chat_title: str = ""
        self._row_by_msg: dict[int, int] = {}

    @property
    def checked(self) -> set[int]:
        """当前展示频道内已勾选的 message_id 集合（兼容原有单频道接口）。"""
        if self.current_peer_id:
            return {mid for (pid, mid) in self.basket if pid == self.current_peer_id}
        active_peers = {v.peer_id for v in self.items}
        return {mid for (pid, mid) in self.basket if not active_peers or pid in active_peers}

    def set_context(self, peer_id: int, chat_title: str) -> None:
        self.current_peer_id = int(peer_id)
        self.current_chat_title = str(chat_title or "")

    def rowCount(self, parent=QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(self.items)

    def data(self, index: QModelIndex, role: int = Qt.DisplayRole):
        if not index.isValid():
            return None
        v = self.items[index.row()]
        if role == VideoRole:
            return v
        if role == ThumbRole:
            return self.thumbs.get(v.message_id)
        if role == CheckedRole:
            return (v.peer_id, v.message_id) in self.basket
        if role == Qt.DisplayRole:
            return v.title
        return None

    def clear(self, clear_basket: bool = False) -> None:
        self.beginResetModel()
        self.items.clear()
        self.thumbs.clear()
        self._row_by_msg.clear()
        if clear_basket:
            self.basket.clear()
        self.endResetModel()
        self.selectionChanged.emit()

    def append_items(self, new_items: list[M.VideoInfo]) -> list[M.VideoInfo]:
        fresh = [v for v in new_items if v.message_id not in self._row_by_msg]
        if not fresh:
            return []
        start = len(self.items)
        self.beginInsertRows(QModelIndex(), start, start + len(fresh) - 1)
        for v in fresh:
            self._row_by_msg[v.message_id] = len(self.items)
            self.items.append(v)
            if v.thumb_inline:
                pm = pixmap_from_bytes(v.thumb_inline)
                if pm is not None:
                    self.thumbs[v.message_id] = pm
        self.endInsertRows()
        return fresh

    def set_thumb(self, message_id: int, pm: QPixmap) -> None:
        row = self._row_by_msg.get(message_id)
        if row is not None:
            self.thumbs[message_id] = pm
            idx = self.index(row)
            self.dataChanged.emit(idx, idx, [ThumbRole])

    def _chat_label_for(self, v: M.VideoInfo) -> str:
        if self.current_chat_title and (not self.current_peer_id or v.peer_id == self.current_peer_id):
            return self.current_chat_title
        return self.current_chat_title or f"对话 {v.peer_id}"

    def toggle(self, message_id: int) -> bool:
        """返回切换后的选中状态。"""
        row = self._row_by_msg.get(message_id)
        if row is None or not self.items[row].downloadable:
            return False
        v = self.items[row]
        key = (v.peer_id, v.message_id)
        now_checked = key not in self.basket
        if now_checked:
            self.basket[key] = (self._chat_label_for(v), v)
        else:
            self.basket.pop(key, None)
        idx = self.index(row)
        self.dataChanged.emit(idx, idx, [CheckedRole])
        self.selectionChanged.emit()
        return now_checked

    def set_checked_ids(self, ids: set[int], value: bool) -> None:
        for mid in ids:
            row = self._row_by_msg.get(mid)
            if row is None:
                continue
            v = self.items[row]
            if not v.downloadable:
                continue
            key = (v.peer_id, v.message_id)
            if value:
                self.basket[key] = (self._chat_label_for(v), v)
            else:
                self.basket.pop(key, None)
        if self.items:
            self.dataChanged.emit(self.index(0), self.index(len(self.items) - 1), [CheckedRole])
        self.selectionChanged.emit()

    def invert_ids(self, ids: set[int]) -> None:
        for mid in ids:
            row = self._row_by_msg.get(mid)
            if row is None:
                continue
            v = self.items[row]
            if not v.downloadable:
                continue
            key = (v.peer_id, v.message_id)
            if key in self.basket:
                self.basket.pop(key, None)
            else:
                self.basket[key] = (self._chat_label_for(v), v)
        if self.items:
            self.dataChanged.emit(self.index(0), self.index(len(self.items) - 1), [CheckedRole])
        self.selectionChanged.emit()

    def remove_from_basket(self, key: tuple[int, int]) -> None:
        if self.basket.pop(key, None) is not None:
            if self.items:
                self.dataChanged.emit(self.index(0), self.index(len(self.items) - 1), [CheckedRole])
            self.selectionChanged.emit()

    def clear_basket(self, peer_id: Optional[int] = None) -> None:
        if peer_id is None:
            self.basket.clear()
        else:
            for k in [k for k in self.basket if k[0] == peer_id]:
                self.basket.pop(k, None)
        if self.items:
            self.dataChanged.emit(self.index(0), self.index(len(self.items) - 1), [CheckedRole])
        self.selectionChanged.emit()

    def basket_counts_by_peer(self) -> dict[int, int]:
        counts: dict[int, int] = {}
        for pid, _mid in self.basket:
            counts[pid] = counts.get(pid, 0) + 1
        return counts

    def basket_items(self) -> list[tuple[str, M.VideoInfo]]:
        return list(self.basket.values())

    def mark_downloaded(self, index_finder) -> None:
        changed = False
        for v in self.items:
            hit = bool(index_finder(v.doc_ids, v.peer_id, v.message_id))
            if v.downloaded != hit:
                v.downloaded = hit
                changed = True
        if changed and self.items:
            self.dataChanged.emit(self.index(0), self.index(len(self.items) - 1))


class VideoFilter(QSortFilterProxyModel):
    def __init__(self) -> None:
        super().__init__()
        self.keyword = ""
        self.min_size = 0
        self.max_size = 0
        self.min_dur = 0
        self.max_dur = 0
        self.hide_downloaded = False
        self.sort_mode = "newest"
        self.setDynamicSortFilter(True)

    def set_sort_mode(self, mode: str) -> None:
        self.sort_mode = mode
        self.invalidate()
        self.sort(0, Qt.AscendingOrder)

    def filterAcceptsRow(self, row: int, parent: QModelIndex) -> bool:  # noqa: N802
        v: M.VideoInfo = self.sourceModel().index(row, 0, parent).data(VideoRole)
        if v is None:
            return False
        if self.hide_downloaded and v.downloaded:
            return False
        if self.keyword:
            hay = f"{v.caption}\n{v.filename}\n{v.message_id}".lower()
            if self.keyword not in hay:
                return False
        if self.min_size and v.size < self.min_size:
            return False
        if self.max_size and (v.size <= 0 or v.size >= self.max_size):
            return False
        if self.min_dur and v.duration < self.min_dur:
            return False
        if self.max_dur and v.duration >= self.max_dur:
            return False
        return True

    def lessThan(self, left: QModelIndex, right: QModelIndex) -> bool:  # noqa: N802
        a: M.VideoInfo = left.data(VideoRole)
        b: M.VideoInfo = right.data(VideoRole)
        if not a or not b:
            return False
        if self.sort_mode == "size_desc":
            return (a.size, a.message_id) > (b.size, b.message_id)
        if self.sort_mode == "dur_desc":
            return (a.duration, a.message_id) > (b.duration, b.message_id)
        return a.message_id > b.message_id


class VideoDelegate(QStyledItemDelegate):
    quickActionRequested = Signal(str, object)  # ("download" | "play" | "inspect", VideoInfo)

    GRID_SIZE = QSize(238, 226)
    LIST_H = 92

    def __init__(self, view: QListView) -> None:
        super().__init__(view)
        self.view = view
        self.grid_mode = True
        self.pref_quality = "highest"
        self.hover_row = -1
        self.hover_action = ""
        self._last_anchor_row: Optional[int] = None
        self._cover_cache: dict[tuple[int, int, int, int], QPixmap] = {}

    def clear_cache(self) -> None:
        self._cover_cache.clear()
        self._last_anchor_row = None

    def invalidate_msg(self, mid: int) -> None:
        for k in [k for k in self._cover_cache if k[0] == mid]:
            self._cover_cache.pop(k, None)

    def sizeHint(self, option, index) -> QSize:  # noqa: N802
        if self.grid_mode:
            return self.GRID_SIZE
        return QSize(max(340, self.view.viewport().width() - 8), self.LIST_H)

    def _cover(self, mid: int, pm: Optional[QPixmap], w: int, h: int, dpr: float) -> Optional[QPixmap]:
        if pm is None or pm.isNull():
            return None
        key = (mid, w, h, int(pm.cacheKey() & 0xFFFFFFFF))
        cached = self._cover_cache.get(key)
        if cached is None:
            cached = cover_crop(pm, QSize(w, h), 8.0, dpr)
            if len(self._cover_cache) > 600:
                self._cover_cache.clear()
            self._cover_cache[key] = cached
        return cached

    def _action_rects(self, item_rect: QRect, v: M.VideoInfo) -> list[tuple[str, FIF, str, QRect]]:
        """返回悬停快捷按钮区域列表：(action, icon, label, QRect)。"""
        r = item_rect.adjusted(5, 5, -5, -5) if self.grid_mode else item_rect.adjusted(4, 3, -4, -3)
        acts: list[tuple[str, FIF, str, QRect]] = []
        if self.grid_mode:
            cov_r = QRect(r.left() + 8, r.top() + 8, r.width() - 16, 122)
            cy = cov_r.top() + 34
            info_r = QRect(cov_r.right() - 32, cy, 26, 26)
            acts.append(("inspect", FIF.INFO, "", info_r))
            if v.downloaded:
                acts.append(("play", FIF.PLAY, "播放", QRect(cov_r.right() - 94, cy, 58, 26)))
            elif v.downloadable:
                acts.append(("download", FIF.DOWNLOAD, "直下", QRect(cov_r.right() - 94, cy, 58, 26)))
        else:
            x = r.right() - 44
            cy = r.center().y() - 15
            acts.append(("inspect", FIF.INFO, "", QRect(x, cy, 30, 30)))
            x -= 70
            if v.downloaded:
                acts.append(("play", FIF.PLAY, "播放", QRect(x, cy, 64, 30)))
            elif v.downloadable:
                acts.append(("download", FIF.DOWNLOAD, "直下", QRect(x, cy, 64, 30)))
        return acts

    def hit_action(self, pos: QPoint, index: QModelIndex) -> str:
        v: Optional[M.VideoInfo] = index.data(VideoRole)
        if v is None:
            return ""
        vr = self.view.visualRect(index)
        for act, _ic, _lbl, ar in self._action_rects(vr, v):
            if ar.contains(pos):
                return act
        return ""

    def paint(self, p: QPainter, option: QStyleOptionViewItem, index: QModelIndex) -> None:
        v: M.VideoInfo = index.data(VideoRole)
        if v is None:
            return
        hover = index.row() == self.hover_row or bool(option.state & QStyle.State_MouseOver)
        checked = bool(index.data(CheckedRole))
        pm: Optional[QPixmap] = index.data(ThumbRole)
        p.save()
        p.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing | QPainter.SmoothPixmapTransform)
        if self.grid_mode:
            self._paint_grid(p, option, index, v, pm, checked, hover)
        else:
            self._paint_list(p, option, index, v, pm, checked, hover)
        p.restore()

    def _draw_cover_box(self, p: QPainter, rect: QRect, v: M.VideoInfo, pm: Optional[QPixmap]) -> None:
        dpr = p.device().devicePixelRatioF() if p.device() else 1.0
        cov = self._cover(v.message_id, pm, rect.width(), rect.height(), dpr)
        path = QPainterPath()
        path.addRoundedRect(QRectF(rect), 8, 8)
        if cov is not None:
            p.drawPixmap(rect.topLeft(), cov)
        else:
            grad = QLinearGradient(rect.topLeft(), rect.bottomRight())
            if isDarkTheme():
                grad.setColorAt(0.0, QColor(42, 48, 60))
                grad.setColorAt(1.0, QColor(28, 32, 41))
            else:
                grad.setColorAt(0.0, QColor(226, 232, 240))
                grad.setColorAt(1.0, QColor(203, 213, 225))
            p.fillPath(path, grad)
            FIF.VIDEO.render(p, QRectF(rect.center().x() - 14, rect.center().y() - 14, 28, 28))

        # 底部电影级渐变遮罩，让分辨率与时长角标永远清晰
        p.save()
        p.setClipPath(path)
        scrim = QLinearGradient(0, rect.bottom() - 34, 0, rect.bottom())
        scrim.setColorAt(0.0, QColor(0, 0, 0, 0))
        scrim.setColorAt(1.0, QColor(0, 0, 0, 168))
        p.fillRect(QRect(rect.left(), rect.bottom() - 34, rect.width(), 34), scrim)
        p.restore()

        # 左下角分辨率 / GIF 语义色徽章
        chosen = M.pick_quality(v.qualities, self.pref_quality)
        q_lbl = "GIF" if v.kind == "gif" else (chosen.label if chosen else "")
        if q_lbl:
            f = QFont()
            f.setFamilies(["Segoe UI Variable Text", "Segoe UI", "Microsoft YaHei UI"])
            f.setPixelSize(11)
            f.setWeight(QFont.DemiBold)
            f.setHintingPreference(QFont.PreferNoHinting)
            p.setFont(f)
            qw = QFontMetrics(f).horizontalAdvance(q_lbl) + 12
            qr = QRectF(rect.left() + 6, rect.bottom() - 24, qw, 18)
            qp = QPainterPath()
            qp.addRoundedRect(qr, 4, 4)
            qc = media_badge_color(q_lbl)
            qc.setAlpha(225)
            p.fillPath(qp, qc)
            p.setPen(Qt.white)
            p.drawText(qr, Qt.AlignCenter, q_lbl)

        # 右下角时长角标
        if v.duration > 0:
            dur_text = M.fmt_duration(v.duration)
            f = QFont()
            f.setFamilies(["Segoe UI Variable Text", "Segoe UI", "Microsoft YaHei UI"])
            f.setPixelSize(11)
            f.setWeight(QFont.DemiBold)
            f.setHintingPreference(QFont.PreferNoHinting)
            p.setFont(f)
            tw = QFontMetrics(f).horizontalAdvance(dur_text) + 12
            br = QRectF(rect.right() - tw - 6, rect.bottom() - 24, tw, 18)
            bp = QPainterPath()
            bp.addRoundedRect(br, 4, 4)
            p.fillPath(bp, QColor(0, 0, 0, 180))
            p.setPen(Qt.white)
            p.drawText(br, Qt.AlignCenter, dur_text)

        # 右上角翡翠绿「✓ 已下载」徽章
        if v.downloaded:
            f = QFont()
            f.setFamilies(["Segoe UI Variable Text", "Segoe UI", "Microsoft YaHei UI"])
            f.setPixelSize(11)
            f.setWeight(QFont.DemiBold)
            f.setHintingPreference(QFont.PreferNoHinting)
            p.setFont(f)
            dl_txt = "✓ 已下载"
            dw = QFontMetrics(f).horizontalAdvance(dl_txt) + 12
            br = QRectF(rect.right() - dw - 6, rect.top() + 6, dw, 19)
            bp = QPainterPath()
            bp.addRoundedRect(br, 5, 5)
            p.fillPath(bp, QColor(16, 185, 129, 232))
            p.setPen(Qt.white)
            p.drawText(br, Qt.AlignCenter, dl_txt)

    def _draw_checkbox(self, p: QPainter, rect: QRect, checked: bool, enabled: bool, on_cover: bool = False) -> None:
        path = QPainterPath()
        path.addRoundedRect(QRectF(rect), 5.5, 5.5)
        if not enabled:
            p.fillPath(path, QColor(128, 128, 128, 85))
            return
        if checked:
            p.fillPath(path, themeColor())
            FIF.ACCEPT.render(p, QRectF(rect.adjusted(4, 4, -4, -4)), fill="#ffffff")
        else:
            bg = QColor(15, 23, 42, 135) if on_cover else (QColor(255, 255, 255, 20) if isDarkTheme() else QColor(255, 255, 255, 225))
            p.fillPath(path, bg)
            p.setPen(QPen(QColor(255, 255, 255, 200) if on_cover else QColor(130, 130, 130, 170), 1.1))
            p.drawPath(path)

    def _draw_hover_actions(self, p: QPainter, item_rect: QRect, v: M.VideoInfo, on_cover: bool) -> None:
        accent = QColor(themeColor())
        for act, ic, lbl, ar in self._action_rects(item_rect, v):
            is_hot = self.hover_action == act
            ap = QPainterPath()
            ap.addRoundedRect(QRectF(ar), 6, 6)
            if act in ("download", "play") and is_hot:
                p.fillPath(ap, accent)
                fg = "#FFFFFF"
            elif on_cover:
                p.fillPath(ap, QColor(15, 23, 42, 215 if is_hot else 182))
                fg = "#FFFFFF"
            else:
                p.fillPath(ap, QColor(255, 255, 255, 26 if is_hot else 14) if isDarkTheme() else QColor(15, 23, 42, 18 if is_hot else 9))
                fg = "#FFFFFF" if isDarkTheme() else "#0F172A"

            if lbl:
                ic.render(p, QRectF(ar.left() + 7, ar.center().y() - 6, 12, 12), fill=fg)
                f = QFont()
                f.setPixelSize(12)
                f.setWeight(QFont.DemiBold)
                p.setFont(f)
                p.setPen(QColor(fg))
                p.drawText(QRectF(ar.left() + 21, ar.top(), ar.width() - 24, ar.height()), Qt.AlignCenter, lbl)
            else:
                ic.render(p, QRectF(ar.center().x() - 6.5, ar.center().y() - 6.5, 13, 13), fill=fg)

    def _meta_line(self, v: M.VideoInfo) -> str:
        if not v.downloadable:
            return v.note or "无法下载"
        chosen = M.pick_quality(v.qualities, self.pref_quality)
        parts = []
        size = chosen.size if chosen else v.size
        if size:
            parts.append(M.fmt_bytes(size))
        dt = M.fmt_date(v.date)
        if dt:
            parts.append(dt.split(" ")[0])
        parts.append(f"#{v.message_id}")
        return " · ".join(parts)

    def _paint_grid(self, p: QPainter, option: QStyleOptionViewItem, index: QModelIndex, v: M.VideoInfo,
                    pm: Optional[QPixmap], checked: bool, hover: bool) -> None:
        r = option.rect.adjusted(5, 5, -5, -5)
        path = QPainterPath()
        path.addRoundedRect(QRectF(r), 10, 10)
        p.fillPath(path, card_color(hover, checked))
        pen_col = themeColor() if checked else (QColor(themeColor().red(), themeColor().green(), themeColor().blue(), 115) if hover else border_color())
        p.setPen(QPen(pen_col, 1.4 if checked else 1.0))
        p.drawPath(path)

        cov_r = QRect(r.left() + 8, r.top() + 8, r.width() - 16, 122)
        self._draw_cover_box(p, cov_r, v, pm)
        cb_r = QRect(cov_r.left() + 6, cov_r.top() + 6, 20, 20)
        self._draw_checkbox(p, cb_r, checked, v.downloadable, on_cover=True)
        if index.row() == self.hover_row:
            self._draw_hover_actions(p, option.rect, v, on_cover=True)

        tx = r.left() + 10
        tw = r.width() - 20
        f = QFont(option.font)
        f.setPixelSize(13)
        f.setWeight(QFont.DemiBold)
        p.setFont(f)
        p.setPen(text_color(not v.downloadable))
        title = QFontMetrics(f).elidedText(v.title, Qt.ElideRight, tw * 2 - 14)
        p.drawText(QRect(tx, cov_r.bottom() + 8, tw, 38), Qt.AlignLeft | Qt.AlignTop | Qt.TextWordWrap, title)

        f2 = QFont(option.font)
        f2.setPixelSize(12)
        p.setFont(f2)
        p.setPen(QColor("#EF4444") if not v.downloadable else text_color(True))
        meta = QFontMetrics(f2).elidedText(self._meta_line(v), Qt.ElideRight, tw)
        p.drawText(QRect(tx, r.bottom() - 22, tw, 16), Qt.AlignLeft | Qt.AlignVCenter, meta)

    def _paint_list(self, p: QPainter, option: QStyleOptionViewItem, index: QModelIndex, v: M.VideoInfo,
                    pm: Optional[QPixmap], checked: bool, hover: bool) -> None:
        r = option.rect.adjusted(4, 3, -4, -3)
        path = QPainterPath()
        path.addRoundedRect(QRectF(r), 10, 10)
        p.fillPath(path, card_color(hover, checked))
        p.setPen(QPen(themeColor() if checked else border_color(), 1.4 if checked else 1.0))
        p.drawPath(path)

        cb_r = QRect(r.left() + 12, r.center().y() - 10, 20, 20)
        self._draw_checkbox(p, cb_r, checked, v.downloadable, on_cover=False)

        cov_r = QRect(cb_r.right() + 10, r.center().y() - 36, 128, 72)
        self._draw_cover_box(p, cov_r, v, pm)

        tx = cov_r.right() + 14
        right_pad = 128 if index.row() == self.hover_row else 16
        tw = max(20, r.right() - tx - right_pad)
        f = QFont(option.font)
        f.setPixelSize(14)
        f.setWeight(QFont.DemiBold)
        p.setFont(f)
        p.setPen(text_color(not v.downloadable))
        p.drawText(QRect(tx, r.top() + 14, tw, 22), Qt.AlignLeft | Qt.AlignVCenter,
                   QFontMetrics(f).elidedText(v.title, Qt.ElideRight, tw))

        f2 = QFont(option.font)
        f2.setPixelSize(12)
        p.setFont(f2)
        p.setPen(QColor("#EF4444") if not v.downloadable else text_color(True))
        meta = self._meta_line(v)
        if len(v.qualities) > 1:
            meta += " · 多流可选 " + "/".join(q.label for q in v.qualities)
        p.drawText(QRect(tx, r.top() + 44, tw, 20), Qt.AlignLeft | Qt.AlignVCenter,
                   QFontMetrics(f2).elidedText(meta, Qt.ElideRight, tw))

        if index.row() == self.hover_row:
            self._draw_hover_actions(p, option.rect, v, on_cover=False)

    def editorEvent(self, event, model, option, index) -> bool:  # noqa: N802
        v: Optional[M.VideoInfo] = index.data(VideoRole)
        if v is None:
            return False

        if event.type() == QEvent.MouseButtonDblClick and event.button() == Qt.LeftButton:
            self.quickActionRequested.emit("play" if v.downloaded else "inspect", v)
            return True

        if event.type() == QEvent.MouseButtonRelease and event.button() == Qt.LeftButton:
            pos = event.position().toPoint()
            act = self.hit_action(pos, index)
            if act:
                self.quickActionRequested.emit(act, v)
                return True
            if v.downloadable:
                proxy: QSortFilterProxyModel = model if isinstance(model, QSortFilterProxyModel) else None
                src: VideoModel = proxy.sourceModel() if proxy else model
                # Shift + 左键：范围连选
                if (event.modifiers() & Qt.ShiftModifier) and proxy is not None and self._last_anchor_row is not None:
                    lo, hi = sorted((self._last_anchor_row, index.row()))
                    anchor_checked = bool(proxy.index(self._last_anchor_row, 0).data(CheckedRole))
                    ids = set()
                    for r in range(lo, hi + 1):
                        rv: M.VideoInfo = proxy.index(r, 0).data(VideoRole)
                        if rv and rv.downloadable:
                            ids.add(rv.message_id)
                    src.set_checked_ids(ids, anchor_checked)
                else:
                    src.toggle(v.message_id)
                    self._last_anchor_row = index.row()
                return True
        return super().editorEvent(event, model, option, index)


class CinemaVideoView(ListView):
    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setMouseTracking(True)
        self.setSelectionMode(QListView.NoSelection)
        self.setVerticalScrollMode(QListView.ScrollPerPixel)
        tune_smooth_scroll(self, pixels_per_notch=84, duration=140, fps=120, single_step=16)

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
        d: VideoDelegate = self.itemDelegate()
        pos = e.position().toPoint()
        idx = self.indexAt(pos)
        row = idx.row() if idx.isValid() else -1
        act = d.hit_action(pos, idx) if idx.isValid() else ""
        if (row, act) != (d.hover_row, d.hover_action):
            old_row = d.hover_row
            d.hover_row, d.hover_action = row, act
            self._update_rows(old_row, row)
        self.viewport().setCursor(Qt.PointingHandCursor if act else Qt.ArrowCursor)
        super().mouseMoveEvent(e)

    def leaveEvent(self, e) -> None:  # noqa: N802
        d: VideoDelegate = self.itemDelegate()
        old_row = d.hover_row
        d.hover_row, d.hover_action = -1, ""
        self._update_rows(old_row)
        super().leaveEvent(e)


# =====================================================================
# 对话浏览整页
# =====================================================================

class ChatsPage(QWidget):
    requestLogin = Signal()
    goToDownloads = Signal()

    def __init__(self, ctx: AppContext, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setObjectName("chatsPage")
        self.ctx = ctx
        self.current_dialog: Optional[DialogInfo] = None
        self.next_offset: Optional[int] = None
        self._scan_token = 0
        self._loading = False
        self._active_account_id = ""

        root = QVBoxLayout(self)
        root.setContentsMargins(24, 18, 24, 16)
        root.setSpacing(10)

        self.splitter = splitter = QSplitter(Qt.Horizontal, self)
        splitter.setChildrenCollapsible(False)
        splitter.setHandleWidth(8)
        splitter.setStyleSheet("QSplitter::handle { background: transparent; }")
        root.addWidget(splitter, 1)

        # -------- 左栏：对话导航器卡片 --------
        left = CardWidget(self)
        left.setMinimumWidth(298)
        left.setMaximumWidth(380)
        l_lay = QVBoxLayout(left)
        l_lay.setContentsMargins(12, 12, 12, 12)
        l_lay.setSpacing(8)

        lh = QHBoxLayout()
        self.dialogs_header_lbl = StrongBodyLabel("对话目录")
        lh.addWidget(self.dialogs_header_lbl)
        lh.addStretch(1)
        self.refresh_chats_btn = ToolButton(FIF.SYNC)
        self.refresh_chats_btn.setToolTip("刷新对话列表")
        self.refresh_chats_btn.clicked.connect(self.reload_dialogs)
        lh.addWidget(self.refresh_chats_btn)
        l_lay.addLayout(lh)

        self.chat_search = SearchLineEdit()
        self.chat_search.setPlaceholderText("搜索频道 / 群组 / 私聊…")
        l_lay.addWidget(self.chat_search)

        self.chat_seg = SegmentedWidget()
        for k, label in (("all", "全部"), ("channel", "频道"), ("group", "群组"), ("user", "私聊"), ("bot", "Bot")):
            self.chat_seg.addItem(k, label, onClick=lambda key=k: self.dialog_proxy.set_kind(key))
        self.chat_seg.setCurrentItem("all")
        l_lay.addWidget(self.chat_seg)

        self.dialog_model = DialogModel()
        self.dialog_proxy = DialogFilter()
        self.dialog_proxy.setSourceModel(self.dialog_model)
        self.chat_search.textChanged.connect(self.dialog_proxy.set_keyword)

        self.dialog_view = ListView()
        self.dialog_view.setModel(self.dialog_proxy)
        self.dialog_view.setItemDelegate(DialogDelegate(self.dialog_view))
        self.dialog_view.setUniformItemSizes(True)
        tune_smooth_scroll(self.dialog_view, pixels_per_notch=64, duration=140, fps=120, single_step=16)
        self.dialog_view.clicked.connect(self._on_dialog_clicked)
        l_lay.addWidget(self.dialog_view, 1)

        self.login_hint_btn = PrimaryPushButton(FIF.QRCODE, "扫码登录查看对话")
        self.login_hint_btn.clicked.connect(self.requestLogin.emit)
        l_lay.addWidget(self.login_hint_btn)
        splitter.addWidget(left)

        # -------- 右栏：影院级媒体舞台 --------
        right = QWidget()
        r_lay = QVBoxLayout(right)
        r_lay.setContentsMargins(8, 0, 0, 0)
        r_lay.setSpacing(10)

        # 1. 对话横幅头卡
        hero = CardWidget(right)
        rh = QHBoxLayout(hero)
        rh.setContentsMargins(16, 11, 16, 11)
        rh.setSpacing(12)

        self.hero_avatar = QLabel(hero)
        self.hero_avatar.setFixedSize(38, 38)
        self.hero_avatar.setPixmap(circle_pixmap(None, 38, "TG", 2))
        rh.addWidget(self.hero_avatar)

        title_col = QVBoxLayout()
        title_col.setSpacing(1)
        self.chat_title = StrongBodyLabel("尚未选择对话")
        f_ct = self.chat_title.font()
        f_ct.setPixelSize(16)
        self.chat_title.setFont(f_ct)
        self.status_label = CaptionLabel("从左侧点选任意已加入的频道或群组，支持 Shift 连选与悬停一键直下")
        self.status_label.setTextColor("#64748B", "#94A3B8")
        title_col.addWidget(self.chat_title)
        title_col.addWidget(self.status_label)
        rh.addLayout(title_col, 1)

        self.ring = IndeterminateProgressRing()
        self.ring.setFixedSize(20, 20)
        self.ring.hide()
        rh.addWidget(self.ring)

        self.open_chat_dir_btn = TransparentToolButton(FIF.FOLDER, hero)
        self.open_chat_dir_btn.setToolTip("打开当前对话的本地视频归档目录")
        self.open_chat_dir_btn.clicked.connect(self._open_current_chat_folder)
        rh.addWidget(self.open_chat_dir_btn)

        self.source_combo = ComboBox()
        for val, label in SOURCE_FILTERS:
            self.source_combo.addItem(label, userData=val)
        self.source_combo.currentIndexChanged.connect(lambda _: self._start_scan(reset=True))
        rh.addWidget(self.source_combo)

        self.quality_combo = ComboBox()
        populate_quality_combo(self.quality_combo, ctx.cfg.get("video_quality"))
        self.quality_combo.currentIndexChanged.connect(self._on_quality_changed)
        rh.addWidget(self.quality_combo)

        self.btn_grid = PillPushButton(FIF.TILES, "画廊")
        self.btn_list = PillPushButton(FIF.ALIGNMENT, "列表")
        self.btn_grid.clicked.connect(lambda: self._set_view_mode(True))
        self.btn_list.clicked.connect(lambda: self._set_view_mode(False))
        rh.addWidget(self.btn_grid)
        rh.addWidget(self.btn_list)
        r_lay.addWidget(hero)

        # 2. 多维筛选与排序条
        fb = QHBoxLayout()
        fb.setSpacing(8)
        self.video_search = SearchLineEdit()
        self.video_search.setPlaceholderText("过滤文案 / 文件名（按回车在全频道搜索）…")
        self.video_search.textChanged.connect(self._on_local_search)
        self.video_search.searchSignal.connect(lambda _: self._start_scan(reset=True))
        self.video_search.clearSignal.connect(lambda: self._start_scan(reset=True))
        fb.addWidget(self.video_search, 1)

        self.size_combo = ComboBox()
        for label, _lo, _hi in SIZE_FILTERS:
            self.size_combo.addItem(label)
        self.size_combo.currentIndexChanged.connect(self._apply_filters)
        fb.addWidget(self.size_combo)

        self.dur_combo = ComboBox()
        for label, _lo, _hi in DUR_FILTERS:
            self.dur_combo.addItem(label)
        self.dur_combo.currentIndexChanged.connect(self._apply_filters)
        fb.addWidget(self.dur_combo)

        self.sort_combo = ComboBox()
        for val, label in SORT_MODES:
            self.sort_combo.addItem(label, userData=val)
        self.sort_combo.currentIndexChanged.connect(
            lambda _: self.video_proxy.set_sort_mode(self.sort_combo.currentData() or "newest")
        )
        fb.addWidget(self.sort_combo)

        self.hide_dl_chk = CheckBox("隐藏已下载")
        self.hide_dl_chk.stateChanged.connect(self._apply_filters)
        fb.addWidget(self.hide_dl_chk)
        r_lay.addLayout(fb)

        # 3. 视频视图 / 定制矢量空状态栈
        self.video_model = VideoModel()
        self.video_proxy = VideoFilter()
        self.video_proxy.setSourceModel(self.video_model)
        self.video_proxy.sort(0, Qt.AscendingOrder)

        self.stage_stack = QStackedWidget(right)
        self.video_view = CinemaVideoView(right)
        self.video_view.setModel(self.video_proxy)
        self.video_delegate = VideoDelegate(self.video_view)
        self.video_delegate.pref_quality = str(ctx.cfg.get("video_quality") or "highest")
        self.video_delegate.quickActionRequested.connect(self._on_quick_action)
        self.video_view.setItemDelegate(self.video_delegate)
        self.video_view.setContextMenuPolicy(Qt.CustomContextMenu)
        self.video_view.customContextMenuRequested.connect(self._video_menu)
        self.video_view.verticalScrollBar().valueChanged.connect(self._on_video_scroll)

        self.empty_stage = EmptyStateWidget(
            "chats",
            "探索你的频道与群组视频库",
            "在左侧点选任意对话，即可按高清画廊或列表浏览视频。支持悬停一键直下、双击查看多清晰度详情、Shift+点击区间连选。",
            primary_text="扫码连接 Telegram",
            primary_icon=FIF.QRCODE,
            on_primary=self.requestLogin.emit,
            parent=right,
        )
        self.stage_stack.addWidget(self.video_view)
        self.stage_stack.addWidget(self.empty_stage)
        self.stage_stack.setCurrentWidget(self.empty_stage)
        r_lay.addWidget(self.stage_stack, 1)

        # 4. 底部批量控制坞 (Action Dock)
        dock = CardWidget(right)
        bot = QHBoxLayout(dock)
        bot.setContentsMargins(14, 9, 14, 9)
        bot.setSpacing(8)
        btn_all = PushButton("全选可见")
        btn_all.clicked.connect(lambda: self._select_visible(True))
        btn_inv = TransparentPushButton("反选")
        btn_inv.clicked.connect(lambda: self.video_model.invert_ids(self._visible_ids()))
        btn_none = TransparentPushButton("清空选择")
        btn_none.clicked.connect(lambda: self._select_visible(False))
        self.sel_label = BodyLabel("未选择视频")
        self.sel_label.setTextColor("#64748B", "#94A3B8")
        bot.addWidget(btn_all)
        bot.addWidget(btn_inv)
        bot.addWidget(btn_none)
        bot.addSpacing(4)
        bot.addWidget(self.sel_label)
        self.basket_btn = TransparentPushButton(FIF.VIEW, "已选清单")
        self.basket_btn.setToolTip("查看并管理跨频道勾选的全部视频")
        self.basket_btn.clicked.connect(self._open_basket_dialog)
        self.basket_btn.hide()
        bot.addWidget(self.basket_btn)
        bot.addStretch(1)

        self.more_btn = PushButton(FIF.SYNC, "加载更多")
        self.more_btn.setEnabled(False)
        self.more_btn.clicked.connect(lambda: self._start_scan(reset=False))
        bot.addWidget(self.more_btn)

        self.dl_btn = PrimaryPushButton(FIF.DOWNLOAD, "下载选中")
        self.dl_btn.setEnabled(False)
        self.dl_btn.clicked.connect(self._download_selected)
        bot.addWidget(self.dl_btn)
        r_lay.addWidget(dock)

        splitter.addWidget(right)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        saved_sizes = ctx.cfg.get("chats_splitter_sizes")
        if isinstance(saved_sizes, list) and len(saved_sizes) == 2 and all(isinstance(x, int) and x > 120 for x in saved_sizes):
            splitter.setSizes(saved_sizes)
        splitter.splitterMoved.connect(lambda _p, _i: self.ctx.cfg.set(chats_splitter_sizes=self.splitter.sizes()))

        self._set_view_mode(ctx.cfg.get("chat_view_mode") != "list")
        self.video_model.selectionChanged.connect(self._update_selection_summary)
        ctx.session_changed.connect(self._on_session_changed)
        ctx.task_changed.connect(self._on_task_changed)
        self._on_session_changed()

    def _open_current_chat_folder(self) -> None:
        base = self.ctx.cfg.download_dir
        if self.current_dialog and self.ctx.cfg.get("subfolder_per_chat"):
            sub = base / M.sanitize(self.current_dialog.title, 60)
            if sub.is_dir():
                open_folder(sub)
                return
        open_folder(base)

    # ---------- 视图与筛选 ----------
    def _set_view_mode(self, grid: bool) -> None:
        self.video_delegate.grid_mode = grid
        self.btn_grid.setChecked(grid)
        self.btn_list.setChecked(not grid)
        if grid:
            self.video_view.setViewMode(QListView.IconMode)
            self.video_view.setResizeMode(QListView.Adjust)
            self.video_view.setWrapping(True)
            self.video_view.setUniformItemSizes(True)
            self.video_view.setGridSize(VideoDelegate.GRID_SIZE)
        else:
            self.video_view.setViewMode(QListView.ListMode)
            self.video_view.setResizeMode(QListView.Adjust)
            self.video_view.setWrapping(False)
            self.video_view.setUniformItemSizes(False)
            self.video_view.setGridSize(QSize())
        self.ctx.cfg.set(chat_view_mode="grid" if grid else "list")
        self.video_view.doItemsLayout()

    def _on_quality_changed(self) -> None:
        val = self.quality_combo.currentData()
        if val:
            self.ctx.cfg.set(video_quality=val)
            self.video_delegate.pref_quality = val
            self.video_view.viewport().update()
            self._update_selection_summary()

    def _on_local_search(self, text: str) -> None:
        self.video_proxy.keyword = (text or "").strip().lower()
        self.video_proxy.invalidate()
        self._sync_stage_view()
        self._update_selection_summary()

    def _apply_filters(self) -> None:
        _, lo_s, hi_s = SIZE_FILTERS[max(0, self.size_combo.currentIndex())]
        _, lo_d, hi_d = DUR_FILTERS[max(0, self.dur_combo.currentIndex())]
        self.video_proxy.min_size, self.video_proxy.max_size = lo_s, hi_s
        self.video_proxy.min_dur, self.video_proxy.max_dur = lo_d, hi_d
        self.video_proxy.hide_downloaded = self.hide_dl_chk.isChecked()
        self.video_proxy.invalidate()
        self._sync_stage_view()
        self._update_selection_summary()

    def _sync_stage_view(self) -> None:
        has_rows = self.video_proxy.rowCount() > 0
        if has_rows:
            self.stage_stack.setCurrentWidget(self.video_view)
            return
        if hasattr(self.empty_stage, "primary_btn"):
            self.empty_stage.primary_btn.setVisible(not self.ctx.logged_in)
        if not self.ctx.logged_in:
            self.empty_stage.set_text(
                "连接账号以浏览全部私密/公开对话",
                "支持手机 Telegram 扫码一键登录，自动读取你已加入的频道、群组与收藏夹视频。",
            )
        elif self.current_dialog is None:
            self.empty_stage.set_text(
                "从左侧目录选择一个对话",
                "点选任意频道或群组后，右侧将以 16:9 画廊呈现视频封面，支持 Shift 连选与悬停一键直下。",
            )
        elif self._loading:
            self.empty_stage.set_text("正在扫描该对话的视频时间线…", "正在从 Telegram 数据中心拉取消息与缩略封面。")
        elif self.video_model.items:
            self.empty_stage.set_text("当前过滤条件下没有匹配的视频", "可放宽大小/时长筛选、取消「隐藏已下载」，或点底部「加载更多」。")
        else:
            self.empty_stage.set_text("此对话中暂未找到可识别的视频", "可尝试把右上角来源切换为「全部(含文件视频)」再次扫描。")
        self.stage_stack.setCurrentWidget(self.empty_stage)

    def _visible_ids(self) -> set[int]:
        ids: set[int] = set()
        for r in range(self.video_proxy.rowCount()):
            v: M.VideoInfo = self.video_proxy.index(r, 0).data(VideoRole)
            if v and v.downloadable:
                ids.add(v.message_id)
        return ids

    def _select_visible(self, checked: bool) -> None:
        if checked:
            if self.current_dialog is not None:
                self.video_model.set_context(self.current_dialog.peer_id, self.current_dialog.title)
            self.video_model.set_checked_ids(self._visible_ids(), True)
        else:
            self.video_model.clear_basket()

    def _update_selection_summary(self) -> None:
        q = self.quality_combo.currentData() or "highest"
        self.dialog_model.set_selected_counts(self.video_model.basket_counts_by_peer())
        basket_entries = self.video_model.basket_items()
        total = 0
        peers: set[int] = set()
        for _ct, v in basket_entries:
            peers.add(v.peer_id)
            ch = M.pick_quality(v.qualities, q)
            total += ch.size if ch else v.size
        if basket_entries:
            n = len(basket_entries)
            if len(peers) > 1:
                self.sel_label.setText(f"跨 {len(peers)} 个对话已选 {n} 个视频 · 合计约 {M.fmt_bytes(total)}")
            else:
                self.sel_label.setText(f"已选 {n} 个视频 · 合计约 {M.fmt_bytes(total)}")
            self.basket_btn.setText(f"已选清单 ({n})")
            self.basket_btn.show()
            self.dl_btn.setText(f"下载选中 ({n})")
            self.dl_btn.setEnabled(True)
        else:
            self.sel_label.setText(f"可见 {self.video_proxy.rowCount()} / 已加载 {len(self.video_model.items)}")
            self.basket_btn.hide()
            self.dl_btn.setText("下载选中")
            self.dl_btn.setEnabled(False)

    def _on_video_scroll(self, val: int) -> None:
        bar = self.video_view.verticalScrollBar()
        if (
            bar.maximum() > 0
            and val >= bar.maximum() - 180
            and self.next_offset is not None
            and not self._loading
            and self.current_dialog is not None
        ):
            self._start_scan(reset=False)

    def _open_basket_dialog(self) -> None:
        if not self.video_model.basket_items():
            return
        q = self.quality_combo.currentData() or "highest"
        dlg = SelectedBasketDialog(
            self.video_model.basket_items,
            q,
            on_remove=self.video_model.remove_from_basket,
            on_clear_peer=self.video_model.clear_basket,
            on_clear_all=lambda: self.video_model.clear_basket(None),
            on_download_all=self._download_selected,
            parent=self.window(),
        )
        dlg.exec()

    # ---------- 对话列表 ----------
    def _on_session_changed(self) -> None:
        logged = self.ctx.logged_in
        cur_acc = self.ctx.service.account_id if (logged and self.ctx.service is not None) else ""
        switched = bool(self._active_account_id and cur_acc != self._active_account_id)
        self.login_hint_btn.setVisible(not logged)
        if not logged or switched:
            self._scan_token += 1
            self._loading = False
            self.ring.hide()
            self.dialog_model.set_items([])
            self.dialogs_header_lbl.setText("对话目录")
            self.video_model.clear(clear_basket=True)
            self.video_delegate.clear_cache()
            self.current_dialog = None
            self.next_offset = None
            self.more_btn.setEnabled(False)
            self.more_btn.setText("加载更多")
            self.chat_title.setText("尚未登录" if not logged else "正在加载新账号对话…")
            self.hero_avatar.setPixmap(circle_pixmap(None, 38, "TG", 2))
            self._update_selection_summary()
        self._active_account_id = cur_acc
        if logged:
            self.reload_dialogs()
        self._sync_stage_view()

    def reload_dialogs(self) -> None:
        if not self.ctx.logged_in or self.ctx.service is None:
            return
        self.refresh_chats_btn.setEnabled(False)
        svc = self.ctx.service

        def on_ok(items: list[DialogInfo]) -> None:
            self.refresh_chats_btn.setEnabled(True)
            self.dialog_model.set_items(items)
            self.dialogs_header_lbl.setText(f"对话目录 · {len(items)}")
            for d in items[:120]:
                if d.photo_id and d.peer_id not in self.dialog_model.avatars:
                    self.ctx.bridge.run(svc.avatar(d), ok=lambda raw, pid=d.peer_id: self._apply_avatar(pid, raw))

        def on_err(msg: str, _e: BaseException) -> None:
            self.refresh_chats_btn.setEnabled(True)
            toast_err(self.window(), "加载对话列表失败", msg)

        self.ctx.bridge.run(svc.dialogs(), ok=on_ok, err=on_err)

    def _apply_avatar(self, peer_id: int, raw: Optional[bytes]) -> None:
        pm = pixmap_from_bytes(raw)
        if pm is not None:
            self.dialog_model.set_avatar(peer_id, pm)
            if self.current_dialog and self.current_dialog.peer_id == peer_id:
                dpr = self.devicePixelRatioF() or 1.0
                self.hero_avatar.setPixmap(circle_pixmap(pm, 38, self.current_dialog.title, peer_id, dpr))

    # ---------- 视频扫描 ----------
    def _on_dialog_clicked(self, proxy_idx: QModelIndex) -> None:
        d: DialogInfo = proxy_idx.data(DialogRole)
        if d is None:
            return
        self.current_dialog = d
        self.video_model.set_context(d.peer_id, d.title)
        self.chat_title.setText(d.title)
        dpr = self.devicePixelRatioF() or 1.0
        av_pm = self.dialog_model.avatars.get(d.peer_id)
        self.hero_avatar.setPixmap(circle_pixmap(av_pm, 38, d.title, d.peer_id, dpr))
        self._start_scan(reset=True)

    def _start_scan(self, reset: bool) -> None:
        if self.current_dialog is None or not self.ctx.logged_in or self.ctx.service is None:
            return
        if self._loading and not reset:
            return
        if reset:
            self._scan_token += 1
            self.next_offset = 0
            self.video_model.set_context(self.current_dialog.peer_id, self.current_dialog.title)
            self.video_model.clear(clear_basket=False)
            self.video_delegate.clear_cache()
        elif self.next_offset is None:
            return

        token = self._scan_token
        self._loading = True
        self.ring.show()
        self.more_btn.setEnabled(False)
        self._sync_stage_view()
        svc = self.ctx.service
        peer_id = self.current_dialog.peer_id
        kind = self.source_combo.currentData() or "video"
        search = self.video_search.text().strip()
        offset = self.next_offset or 0
        self.status_label.setText(f"{KIND_NAMES.get(self.current_dialog.kind, '对话')} · 正在扫描视频消息…")

        def on_ok(page: VideoPage) -> None:
            if token != self._scan_token:
                return
            self._loading = False
            self.ring.hide()
            for v in page.items:
                v.downloaded = bool(self.ctx.index.find(v.doc_ids, v.peer_id, v.message_id))
            fresh = self.video_model.append_items(page.items)
            self.next_offset = page.next_offset
            self.more_btn.setEnabled(page.next_offset is not None)
            self.more_btn.setText("加载更多" if page.next_offset is not None else "已到底部")
            kname = KIND_NAMES.get(self.current_dialog.kind, "对话") if self.current_dialog else "对话"
            self.status_label.setText(
                f"{kname} · 已加载 {len(self.video_model.items)} 条视频"
                + ("（全部扫描完毕）" if page.next_offset is None else " · 支持 Shift 连选或双击看详情")
            )
            self._sync_stage_view()
            self._update_selection_summary()
            for v in fresh:
                self.ctx.bridge.run(svc.thumb(v), ok=lambda raw, mid=v.message_id: self._apply_thumb(token, mid, raw))

        def on_err(msg: str, _e: BaseException) -> None:
            if token != self._scan_token:
                return
            self._loading = False
            self.ring.hide()
            self.more_btn.setEnabled(self.next_offset is not None)
            self.status_label.setText(f"扫描出错：{msg}")
            self._sync_stage_view()
            toast_err(self.window(), "扫描对话视频失败", msg)

        self.ctx.bridge.run(
            svc.chat_videos(peer_id, kind=kind, search=search, offset_id=offset, limit=40),
            ok=on_ok,
            err=on_err,
        )

    def _apply_thumb(self, token: int, message_id: int, raw: Optional[bytes]) -> None:
        if token != self._scan_token or not raw:
            return
        pm = pixmap_from_bytes(raw)
        if pm is not None:
            self.video_delegate.invalidate_msg(message_id)
            self.video_model.set_thumb(message_id, pm)

    def _on_task_changed(self, _tid: str, task: Optional[Task]) -> None:
        if task and task.status in (STATUS_DONE, STATUS_SKIPPED):
            self.video_model.mark_downloaded(self.ctx.index.find)
            self.video_proxy.invalidate()
            self._sync_stage_view()

    # ---------- 悬停直下 / 详情检视 / 右键菜单 ----------
    def _enqueue_single(self, v: M.VideoInfo, quality: Optional[str] = None) -> None:
        if self.current_dialog is None or not v.downloadable:
            return
        q = quality or self.quality_combo.currentData() or "highest"
        chat_title = self.current_dialog.title
        self.ctx.bridge.run(
            lambda: self.ctx.manager.add_videos([v], chat_title, q),
            ok=lambda added: (
                toast_ok(self.window(), "已加入高速下载队列", v.title)
                if added else toast_info(self.window(), "已在传输队列中", v.title)
            ),
        )

    def _on_quick_action(self, act: str, v: M.VideoInfo) -> None:
        if act == "download":
            self._enqueue_single(v)
        elif act == "play":
            existing = self.ctx.index.find(v.doc_ids, v.peer_id, v.message_id)
            if existing:
                open_file(existing)
            else:
                self._open_inspector(v)
        elif act == "inspect":
            self._open_inspector(v)

    def _open_inspector(self, v: M.VideoInfo) -> None:
        chat_title = self.current_dialog.title if self.current_dialog else "对话"
        thumb = self.video_model.thumbs.get(v.message_id)
        existing = self.ctx.index.find(v.doc_ids, v.peer_id, v.message_id)
        dlg = VideoInspectorDialog(
            v,
            chat_title,
            thumb,
            existing,
            on_download_quality=lambda ql: self._enqueue_single(v, ql),
            parent=self.window(),
        )
        dlg.exec()

    def _download_selected(self) -> None:
        entries = self.video_model.basket_items()
        if not entries:
            return
        q = self.quality_combo.currentData() or "highest"
        grouped: dict[tuple[int, str], list[M.VideoInfo]] = {}
        for chat_title, v in entries:
            if v.downloadable:
                grouped.setdefault((v.peer_id, chat_title or "chat"), []).append(v)
        if not grouped:
            return

        def job() -> tuple[int, int]:
            total_added = 0
            for (_pid, ctitle), vids in grouped.items():
                added = self.ctx.manager.add_videos(vids, ctitle, q)
                total_added += len(added)
            return total_added, len(grouped)

        def on_ok(res: tuple[int, int]) -> None:
            total_added, n_chats = res
            self.video_model.clear_basket()
            if total_added:
                src_note = (
                    f"来自 {n_chats} 个对话（已分别归档）"
                    if n_chats > 1 else f"来源：{next(iter(grouped))[1]}"
                )
                toast_ok(self.window(), f"已加入 {total_added} 个视频下载任务", src_note)
            else:
                toast_info(self.window(), "所选视频已在下载队列中")

        self.ctx.bridge.run(job, ok=on_ok)

    def _video_menu(self, pos: QPoint) -> None:
        idx = self.video_view.indexAt(pos)
        if not idx.isValid() or self.current_dialog is None:
            return
        v: M.VideoInfo = idx.data(VideoRole)
        menu = RoundMenu(parent=self)
        menu.addAction(Action(FIF.INFO, "查看视频详情与多画质流", triggered=lambda: self._open_inspector(v)))
        if v.downloadable:
            menu.addAction(Action(FIF.DOWNLOAD, "按偏好画质立即下载", triggered=lambda: self._enqueue_single(v)))
            if len(v.qualities) > 1:
                sub = RoundMenu("指定画质流下载", menu)
                sub.setIcon(FIF.VIDEO)
                for qo in v.qualities:
                    label = f"{qo.label} ({M.fmt_bytes(qo.size)})" if qo.size else qo.label
                    sub.addAction(Action(label, triggered=lambda _=False, ql=qo.label: self._enqueue_single(v, ql)))
                menu.addMenu(sub)

        existing = self.ctx.index.find(v.doc_ids, v.peer_id, v.message_id)
        if existing:
            menu.addSeparator()
            menu.addAction(Action(FIF.PLAY, "播放本地已存视频", triggered=lambda: open_file(existing)))
            menu.addAction(Action(FIF.FOLDER, "在资源管理器中定位", triggered=lambda: reveal_in_folder(existing)))

        if v.caption:
            menu.addSeparator()
            menu.addAction(Action(FIF.COPY, "复制完整视频文案", triggered=lambda: QApplication.clipboard().setText(v.caption)))
        menu.exec(self.video_view.viewport().mapToGlobal(pos))
