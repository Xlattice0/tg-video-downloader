"""高阶交互与可视化组件库：实时带宽波形图、玻璃态指标卡、呼吸态连接胶囊、链接解析标签、矢量空状态。"""

from __future__ import annotations

import math
from collections import deque
from typing import Callable, Optional

from PySide6.QtCore import QPointF, QRectF, QSize, QTimer, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QCursor,
    QFont,
    QFontMetrics,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
)
from PySide6.QtWidgets import QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget
from qfluentwidgets import (
    BodyLabel,
    CaptionLabel,
    FluentIconBase,
    PrimaryPushButton,
    PushButton,
    StrongBodyLabel,
    SubtitleLabel,
    TransparentToolButton,
    FluentIcon as FIF,
    isDarkTheme,
    qconfig,
    themeColor,
)

from tgdl.core import media as M
from tgdl.core.links import ParsedLink
from tgdl.ui.common import border_color, card_color, text_color
from tgdl.ui.icons import illustration_pixmap


# =====================================================================
# 1. 实时带宽流光面积图 (SpeedGraphWidget)
# =====================================================================

class SpeedGraphWidget(QWidget):
    """60 秒实时下载速率平滑曲线与面积渐变仪表盘。"""

    def __init__(self, samples: int = 60, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setMinimumHeight(112)
        self.setMaximumHeight(126)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self._history: deque[float] = deque([0.0] * samples, maxlen=samples)
        self._current = 0.0
        self._peak = 0.0
        self._active_tasks = 0
        self._parts = 4
        self._sub_note = "空闲待命"

    def push_speed(self, bps: float, active_tasks: int = 0, parts: int = 4, note: str = "") -> None:
        bps = max(0.0, float(bps))
        self._current = bps
        if bps > self._peak:
            self._peak = bps
        self._history.append(bps)
        self._active_tasks = active_tasks
        self._parts = parts
        self._sub_note = note or (
            f"{active_tasks} 任务并行 · 单文件 {parts} 分片加速" if active_tasks > 0 else "空闲待命 · 随时高速拉取"
        )
        self.update()

    def paintEvent(self, _e) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing | QPainter.SmoothPixmapTransform)
        dark = isDarkTheme()
        accent = QColor(themeColor())
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)

        # 玻璃底卡片
        card = QPainterPath()
        card.addRoundedRect(r, 12, 12)
        bg = QLinearGradient(r.topLeft(), r.bottomRight())
        if dark:
            bg.setColorAt(0.0, QColor(34, 39, 49, 210))
            bg.setColorAt(1.0, QColor(25, 28, 36, 210))
        else:
            bg.setColorAt(0.0, QColor(255, 255, 255, 238))
            bg.setColorAt(1.0, QColor(246, 250, 255, 235))
        p.fillPath(card, bg)
        p.setPen(QPen(border_color(), 1.0))
        p.drawPath(card)

        p.save()
        p.setClipPath(card)

        # 左侧实时读数
        pad_x = 18.0
        f_cap = QFont(self.font())
        f_cap.setPixelSize(12)
        f_cap.setWeight(QFont.DemiBold)
        p.setFont(f_cap)
        p.setPen(accent if self._active_tasks > 0 else text_color(True))
        p.drawText(QRectF(r.left() + pad_x, r.top() + 12, 220, 16), Qt.AlignLeft | Qt.AlignVCenter,
                   "● 实时传输带宽" if self._active_tasks > 0 else "○ 传输引擎就绪")

        f_big = QFont(self.font())
        f_big.setPixelSize(24)
        f_big.setWeight(QFont.Bold)
        p.setFont(f_big)
        p.setPen(text_color())
        speed_str = f"{M.fmt_bytes(self._current)}/s"
        p.drawText(QRectF(r.left() + pad_x, r.top() + 31, 240, 32), Qt.AlignLeft | Qt.AlignVCenter, speed_str)

        # 右侧波形图区域（与左侧读数留足安全间距）
        gx0 = max(r.left() + 286, r.width() * 0.45)
        gx1 = r.right() - 16
        gy0 = r.top() + 18
        gy1 = r.bottom() - 14
        gw = max(40.0, gx1 - gx0)
        gh = max(24.0, gy1 - gy0)

        f_sub = QFont(self.font())
        f_sub.setPixelSize(12)
        p.setFont(f_sub)
        p.setPen(text_color(True))
        peak_txt = f"峰值 {M.fmt_bytes(self._peak)}/s · {self._sub_note}" if self._peak > 0 else self._sub_note
        max_sub_w = int(max(80.0, gx0 - r.left() - pad_x - 14))
        p.drawText(
            QRectF(r.left() + pad_x, r.bottom() - 28, max_sub_w, 18),
            Qt.AlignLeft | Qt.AlignVCenter,
            QFontMetrics(f_sub).elidedText(peak_txt, Qt.ElideRight, max_sub_w),
        )

        # 细网格参考线
        grid_pen = QPen(QColor(255, 255, 255, 14) if dark else QColor(15, 23, 42, 12), 1.0, Qt.DashLine)
        p.setPen(grid_pen)
        for frac in (0.25, 0.65):
            yy = gy0 + gh * frac
            p.drawLine(QPointF(gx0, yy), QPointF(gx1, yy))

        vals = list(self._history)
        ceil_v = max(max(vals), 1024 * 256) * 1.12
        n = len(vals)
        pts = [
            QPointF(gx0 + (i / max(1, n - 1)) * gw, gy1 - (min(v, ceil_v) / ceil_v) * gh)
            for i, v in enumerate(vals)
        ]

        # 平滑三次曲线路径
        line_path = QPainterPath(pts[0])
        for i in range(len(pts) - 1):
            p0, p1 = pts[i], pts[i + 1]
            mx = (p0.x() + p1.x()) * 0.5
            line_path.cubicTo(QPointF(mx, p0.y()), QPointF(mx, p1.y()), p1)

        area_path = QPainterPath(line_path)
        area_path.lineTo(QPointF(gx1, gy1))
        area_path.lineTo(QPointF(gx0, gy1))
        area_path.closeSubpath()

        fill_grad = QLinearGradient(QPointF(0, gy0), QPointF(0, gy1))
        c_top = QColor(accent)
        c_top.setAlpha(95 if dark else 72)
        c_bot = QColor(accent)
        c_bot.setAlpha(4)
        fill_grad.setColorAt(0.0, c_top)
        fill_grad.setColorAt(1.0, c_bot)
        p.fillPath(area_path, fill_grad)

        stroke = QColor(accent)
        stroke.setAlpha(230 if (self._active_tasks > 0 or max(vals) > 0) else 95)
        p.setPen(QPen(stroke, 2.1, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.drawPath(line_path)

        # 末端发光采样点
        if self._active_tasks > 0:
            last_pt = pts[-1]
            glow = QColor(accent)
            glow.setAlpha(75)
            p.setPen(Qt.NoPen)
            p.setBrush(glow)
            p.drawEllipse(last_pt, 6.5, 6.5)
            p.setBrush(accent)
            p.drawEllipse(last_pt, 3.2, 3.2)

        p.restore()
        p.end()


# =====================================================================
# 2. 玻璃态统计指标小卡 (StatMetricCard)
# =====================================================================

class StatMetricCard(QWidget):
    def __init__(self, icon: FluentIconBase, label: str, value: str = "0", sub: str = "",
                 tint: str = "", parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._icon = icon
        self._tint = tint
        self.setMinimumWidth(168)
        self.setFixedHeight(112)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 13, 16, 12)
        lay.setSpacing(3)

        top = QHBoxLayout()
        top.setSpacing(8)
        self._badge = QWidget(self)
        self._badge.setFixedSize(26, 26)
        self.lbl_title = CaptionLabel(label, self)
        self.lbl_title.setTextColor("#64748B", "#94A3B8")
        top.addWidget(self._badge)
        top.addWidget(self.lbl_title)
        top.addStretch(1)
        lay.addLayout(top)

        self.lbl_val = SubtitleLabel(value, self)
        f = self.lbl_val.font()
        f.setPixelSize(22)
        f.setWeight(QFont.Bold)
        self.lbl_val.setFont(f)
        lay.addWidget(self.lbl_val)

        self.lbl_sub = CaptionLabel(sub, self)
        self.lbl_sub.setTextColor("#64748B", "#94A3B8")
        lay.addWidget(self.lbl_sub)

    def set_metric(self, value: str, sub: str = "") -> None:
        self.lbl_val.setText(value)
        if sub is not None:
            self.lbl_sub.setText(sub)

    def paintEvent(self, _e) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        path = QPainterPath()
        path.addRoundedRect(r, 12, 12)
        p.fillPath(path, card_color(False))
        p.setPen(QPen(border_color(), 1.0))
        p.drawPath(path)

        # 绘制左上角柔色图标徽章
        br = QRectF(self._badge.geometry())
        col = QColor(self._tint) if self._tint else QColor(themeColor())
        bg = QColor(col)
        bg.setAlpha(36 if isDarkTheme() else 24)
        bp = QPainterPath()
        bp.addRoundedRect(br, 7, 7)
        p.fillPath(bp, bg)
        self._icon.render(p, br.adjusted(5.5, 5.5, -5.5, -5.5), fill=col.name())
        p.end()


# =====================================================================
# 3. 顶部栏呼吸态状态胶囊 (StatusPillButton)
# =====================================================================

class StatusPillButton(QWidget):
    """顶栏右侧实时状态胶囊：连接状态 / 实时速率，带平滑悬停反馈与脉冲光点。"""

    clicked = Signal()

    def __init__(self, text: str = "未连接", state: str = "offline", parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._text = text
        self._state = state  # "online" | "connecting" | "speed" | "offline"
        self._hover = False
        self._phase = 0.0
        self.setCursor(QCursor(Qt.PointingHandCursor))
        self.setFixedHeight(28)

        self._timer = QTimer(self)
        self._timer.setInterval(60)
        self._timer.timeout.connect(self._tick)
        self._sync_timer()
        self._recalc_width()

    def set_status(self, text: str, state: str = "online") -> None:
        if (self._text, self._state) == (text, state):
            return
        self._text = text
        self._state = state
        self._sync_timer()
        self._recalc_width()
        self.update()

    def _sync_timer(self) -> None:
        if self._state in ("connecting", "speed"):
            if not self._timer.isActive():
                self._timer.start()
        else:
            self._timer.stop()

    def _tick(self) -> None:
        if not self.isVisible():
            return
        self._phase = (self._phase + 0.18) % (math.pi * 2)
        self.update()

    def _recalc_width(self) -> None:
        f = QFont(self.font())
        f.setPixelSize(12)
        f.setWeight(QFont.DemiBold)
        tw = QFontMetrics(f).horizontalAdvance(self._text)
        self.setFixedWidth(tw + 34)

    def enterEvent(self, e) -> None:  # noqa: N802
        self._hover = True
        self.update()
        super().enterEvent(e)

    def leaveEvent(self, e) -> None:  # noqa: N802
        self._hover = False
        self.update()
        super().leaveEvent(e)

    def mouseReleaseEvent(self, e) -> None:  # noqa: N802
        if e.button() == Qt.LeftButton and self.rect().contains(e.position().toPoint()):
            self.clicked.emit()
        super().mouseReleaseEvent(e)

    def _dot_color(self) -> QColor:
        return {
            "online": QColor("#10B981"),
            "connecting": QColor("#F59E0B"),
            "speed": QColor(themeColor()),
            "offline": QColor("#94A3B8"),
        }.get(self._state, QColor("#94A3B8"))

    def paintEvent(self, _e) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing | QPainter.SmoothPixmapTransform)
        dark = isDarkTheme()
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        pill = QPainterPath()
        pill.addRoundedRect(r, r.height() / 2, r.height() / 2)

        if dark:
            bg = QColor(255, 255, 255, 26 if self._hover else 15)
            bd = QColor(255, 255, 255, 28)
        else:
            bg = QColor(15, 23, 42, 16 if self._hover else 9)
            bd = QColor(15, 23, 42, 20)
        p.fillPath(pill, bg)
        p.setPen(QPen(bd, 1.0))
        p.drawPath(pill)

        dot_c = self._dot_color()
        cx, cy = r.left() + 13, r.center().y()
        if self._state in ("connecting", "speed"):
            pulse = 0.5 + 0.5 * math.sin(self._phase)
            halo = QColor(dot_c)
            halo.setAlpha(int(30 + 65 * pulse))
            p.setPen(Qt.NoPen)
            p.setBrush(halo)
            p.drawEllipse(QPointF(cx, cy), 4.0 + 2.5 * pulse, 4.0 + 2.5 * pulse)

        p.setPen(Qt.NoPen)
        p.setBrush(dot_c)
        p.drawEllipse(QPointF(cx, cy), 3.6, 3.6)

        f = QFont(self.font())
        f.setPixelSize(12)
        f.setWeight(QFont.DemiBold)
        p.setFont(f)
        p.setPen(text_color())
        p.drawText(QRectF(cx + 9, r.top(), r.right() - cx - 16, r.height()), Qt.AlignLeft | Qt.AlignVCenter, self._text)
        p.end()


# =====================================================================
# 4. 交互式链接解析胶囊 (ParsedLinkChip)
# =====================================================================

class ParsedLinkChip(QWidget):
    removed = Signal(str)  # raw link

    def __init__(self, parsed: ParsedLink, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.parsed = parsed
        self.setFixedHeight(32)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(11, 0, 4, 0)
        lay.setSpacing(6)

        is_priv = isinstance(parsed.entity, int)
        badge_txt = "私密" if is_priv else "公开"
        target_txt = str(parsed.entity).removeprefix("-100") if is_priv else f"@{parsed.entity}"
        extras = []
        if parsed.comment_id:
            extras.append(f"评论#{parsed.comment_id}")
        if parsed.single:
            extras.append("单条")
        extra_str = (" · " + "/".join(extras)) if extras else ""

        tag = QLabel(badge_txt, self)
        tag_col = "#7C3AED" if is_priv else "#0284C7"
        tag.setStyleSheet(
            f"background:{tag_col};color:white;border-radius:4px;padding:1px 6px;"
            "font-size:12px;font-weight:600;font-family:'Segoe UI Variable Text','Segoe UI','Microsoft YaHei UI';"
        )
        lay.addWidget(tag)

        lbl = CaptionLabel(f"{target_txt} · #{parsed.message_id}{extra_str}", self)
        f = lbl.font()
        f.setWeight(QFont.DemiBold)
        lbl.setFont(f)
        lay.addWidget(lbl)

        btn = TransparentToolButton(FIF.CLOSE, self)
        btn.setFixedSize(22, 22)
        btn.setIconSize(QSize(10, 10))
        btn.setToolTip("移除此条链接")
        btn.clicked.connect(lambda: self.removed.emit(parsed.raw))
        lay.addWidget(btn)
        self.setToolTip(parsed.raw)

    def paintEvent(self, _e) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = QPainterPath()
        path.addRoundedRect(r, 8, 8)
        p.fillPath(path, card_color(False))
        p.setPen(QPen(border_color(), 1.0))
        p.drawPath(path)
        p.end()


# =====================================================================
# 5. 双主题矢量空状态组件 (EmptyStateWidget)
# =====================================================================

class EmptyStateWidget(QWidget):
    def __init__(
        self,
        kind: str,
        title: str,
        subtitle: str,
        primary_text: str = "",
        primary_icon: Optional[FluentIconBase] = None,
        on_primary: Optional[Callable[[], None]] = None,
        secondary_text: str = "",
        on_secondary: Optional[Callable[[], None]] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._kind = kind
        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 32, 24, 32)
        lay.setSpacing(10)
        lay.setAlignment(Qt.AlignCenter)

        self.pic = QLabel(self)
        self.pic.setAlignment(Qt.AlignCenter)
        lay.addWidget(self.pic, 0, Qt.AlignCenter)

        self.title_lbl = StrongBodyLabel(title, self)
        f = self.title_lbl.font()
        f.setPixelSize(16)
        f.setWeight(QFont.DemiBold)
        self.title_lbl.setFont(f)
        self.title_lbl.setAlignment(Qt.AlignCenter)
        lay.addWidget(self.title_lbl, 0, Qt.AlignCenter)

        self.sub_lbl = BodyLabel(subtitle, self)
        self.sub_lbl.setAlignment(Qt.AlignCenter)
        self.sub_lbl.setWordWrap(True)
        self.sub_lbl.setMaximumWidth(440)
        self.sub_lbl.setTextColor("#64748B", "#94A3B8")
        lay.addWidget(self.sub_lbl, 0, Qt.AlignCenter)

        if primary_text or secondary_text:
            row = QHBoxLayout()
            row.setSpacing(10)
            row.setAlignment(Qt.AlignCenter)
            if primary_text:
                self.primary_btn = (
                    PrimaryPushButton(primary_icon, primary_text, self)
                    if primary_icon else PrimaryPushButton(primary_text, self)
                )
                if on_primary:
                    self.primary_btn.clicked.connect(on_primary)
                row.addWidget(self.primary_btn)
            if secondary_text:
                self.secondary_btn = PushButton(secondary_text, self)
                if on_secondary:
                    self.secondary_btn.clicked.connect(on_secondary)
                row.addWidget(self.secondary_btn)
            lay.addSpacing(6)
            lay.addLayout(row)

        qconfig.themeChanged.connect(self._refresh_art)
        self._refresh_art()

    def set_text(self, title: str, subtitle: str = "") -> None:
        self.title_lbl.setText(title)
        if subtitle:
            self.sub_lbl.setText(subtitle)

    def _refresh_art(self) -> None:
        dpr = self.devicePixelRatioF() or 1.0
        self.pic.setPixmap(illustration_pixmap(self._kind, 188, 128, dpr))
