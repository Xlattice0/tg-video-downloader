"""界面公用小工具。"""

from __future__ import annotations

import math
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QEvent, QObject, QRect, QRectF, QSize, QTimer, Qt, QUrl
from PySide6.QtGui import QColor, QDesktopServices, QFont, QImage, QPainter, QPainterPath, QPixmap
from PySide6.QtWidgets import QAbstractScrollArea, QWidget
from qfluentwidgets import InfoBar, InfoBarPosition, SmoothMode, isDarkTheme, themeColor

AVATAR_COLORS = ["#E17076", "#FAA774", "#A695E7", "#7BC862", "#6EC9CB", "#65AADD", "#EE7AAE"]


def pixmap_from_bytes(data: Optional[bytes]) -> Optional[QPixmap]:
    if not data:
        return None
    img = QImage.fromData(data)
    if img.isNull():
        return None
    return QPixmap.fromImage(img)


def cover_crop(pm: QPixmap, size: QSize, radius: float = 6.0, dpr: float = 1.0) -> QPixmap:
    """等比裁剪铺满 size，并做圆角。"""
    w, h = int(size.width() * dpr), int(size.height() * dpr)
    scaled = pm.scaled(w, h, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
    x = (scaled.width() - w) // 2
    y = (scaled.height() - h) // 2
    out = QPixmap(w, h)
    out.fill(Qt.transparent)
    p = QPainter(out)
    p.setRenderHint(QPainter.Antialiasing)
    path = QPainterPath()
    path.addRoundedRect(QRectF(0, 0, w, h), radius * dpr, radius * dpr)
    p.setClipPath(path)
    p.drawPixmap(0, 0, scaled, x, y, w, h)
    p.end()
    out.setDevicePixelRatio(dpr)
    return out


def circle_pixmap(pm: Optional[QPixmap], size: int, text: str = "", seed: int = 0, dpr: float = 1.0) -> QPixmap:
    s = int(round(size * dpr))
    out = QPixmap(s, s)
    out.fill(Qt.transparent)
    p = QPainter(out)
    p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform | QPainter.TextAntialiasing)
    inset = max(1.0, dpr)
    ellipse = QRectF(inset, inset, s - 2.0 * inset, s - 2.0 * inset)
    path = QPainterPath()
    path.addEllipse(ellipse)
    p.setClipPath(path)
    if pm is not None and not pm.isNull():
        scaled = pm.scaled(s, s, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
        p.drawPixmap(0, 0, scaled, (scaled.width() - s) // 2, (scaled.height() - s) // 2, s, s)
    else:
        p.fillRect(0, 0, s, s, QColor(AVATAR_COLORS[abs(seed) % len(AVATAR_COLORS)]))
        p.setPen(Qt.white)
        f = QFont()
        f.setPixelSize(int(s * 0.42))
        f.setBold(True)
        p.setFont(f)
        p.drawText(ellipse, Qt.AlignCenter, (text.strip()[:1] or "?").upper())
    p.end()
    out.setDevicePixelRatio(dpr)
    return out


def text_color(secondary: bool = False) -> QColor:
    if isDarkTheme():
        return QColor(248, 250, 252, 165 if secondary else 245)
    return QColor(15, 23, 42, 148 if secondary else 238)


def card_color(hover: bool = False, selected: bool = False) -> QColor:
    if selected:
        c = QColor(themeColor())
        c.setAlpha(58 if isDarkTheme() else 30)
        return c
    if isDarkTheme():
        return QColor(46, 51, 62, 242) if hover else QColor(36, 40, 49, 235)
    return QColor(255, 255, 255, 252) if hover else QColor(255, 255, 255, 236)


def border_color() -> QColor:
    return QColor(255, 255, 255, 26) if isDarkTheme() else QColor(15, 23, 42, 20)


def open_file(path: str) -> bool:
    if not path or not Path(path).exists():
        return False
    return QDesktopServices.openUrl(QUrl.fromLocalFile(path))


def reveal_in_folder(path: str) -> None:
    p = Path(path)
    if sys.platform == "win32" and p.exists():
        subprocess.Popen(["explorer", "/select,", str(p)])
    else:
        folder = p if p.is_dir() else p.parent
        folder.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))


def open_folder(path: str | os.PathLike) -> None:
    p = Path(path)
    p.mkdir(parents=True, exist_ok=True)
    QDesktopServices.openUrl(QUrl.fromLocalFile(str(p)))


class GentleSmoothWheel(QObject):
    """自研 120Hz 柔和滚轮平滑器：直接对滚动条值做三次缓出插值，绕过 qfluentwidgets 转发截断 Bug。"""

    def __init__(
        self,
        area: QAbstractScrollArea,
        *,
        pixels_per_notch: float = 72.0,
        duration_ms: int = 140,
        fps: int = 120,
    ) -> None:
        super().__init__(area)
        self._area = area
        self._pixels = float(pixels_per_notch)
        self._duration = max(60, int(duration_ms))
        self._animating = False
        self._start_val = 0.0
        self._target_val = 0.0
        self._start_t = 0.0
        self._timer = QTimer(self)
        self._timer.setInterval(max(8, int(1000 / max(30, fps))))
        self._timer.timeout.connect(self._step)

    def eventFilter(self, obj: QObject, e: QEvent) -> bool:  # noqa: N802
        if e.type() != QEvent.Type.Wheel:
            return False
        if e.modifiers() & Qt.ControlModifier:
            return False
        bar = self._area.verticalScrollBar()
        if bar is None or bar.maximum() <= bar.minimum():
            return False
        dy = e.angleDelta().y()
        if dy == 0:
            return False

        pd = e.pixelDelta().y() if not e.pixelDelta().isNull() else 0
        if pd != 0 and abs(dy) % 120 != 0:
            step = -float(pd)
        else:
            step = -(dy / 120.0) * self._pixels

        base = self._target_val if self._animating else float(bar.value())
        target = max(float(bar.minimum()), min(float(bar.maximum()), base + step))
        if abs(target - float(bar.value())) < 0.5:
            return False

        self._start_val = float(bar.value())
        self._target_val = target
        self._start_t = time.monotonic()
        self._animating = True
        self._timer.start()
        self._step()
        e.accept()
        return True

    def _step(self) -> None:
        bar = self._area.verticalScrollBar()
        if bar is None:
            self._animating = False
            self._timer.stop()
            return
        t = min(1.0, (time.monotonic() - self._start_t) / (self._duration / 1000.0))
        # 首帧至少推进一小步，保证即刻响应
        t_eff = max(0.08, t)
        ease = 1.0 - (1.0 - t_eff) ** 3
        val = int(round(self._start_val + (self._target_val - self._start_val) * ease))
        bar.setValue(val)
        if t >= 1.0:
            bar.setValue(int(round(self._target_val)))
            self._animating = False
            self._timer.stop()


def tune_smooth_scroll(
    widget: QAbstractScrollArea,
    *,
    pixels_per_notch: float = 72.0,
    duration: int = 140,
    fps: int = 120,
    single_step: int = 16,
    **kwargs,
) -> GentleSmoothWheel:
    """接管滚轮事件并启用 120Hz 柔和三次缓出，每格滚轮固定柔和移动约 64~84px。"""
    del kwargs
    vbar = widget.verticalScrollBar()
    if vbar is not None:
        vbar.setSingleStep(single_step)

    delegate = getattr(widget, "scrollDelegate", None) or getattr(widget, "scrollDelagate", None)
    if delegate is not None:
        for scroller in (getattr(delegate, "verticalSmoothScroll", None), getattr(delegate, "horizonSmoothScroll", None)):
            if scroller is not None:
                scroller.setSmoothMode(SmoothMode.NO_SMOOTH)

    old = getattr(widget, "_gentle_wheel", None)
    if old is not None and widget.viewport() is not None:
        widget.viewport().removeEventFilter(old)

    flt = GentleSmoothWheel(widget, pixels_per_notch=pixels_per_notch, duration_ms=duration, fps=fps)
    if widget.viewport() is not None:
        widget.viewport().installEventFilter(flt)
    widget._gentle_wheel = flt
    return flt


class _SmoothNavIndicatorDriver(QObject):
    """120Hz 单相三次缓出 + 轻微弹性拉伸导航指示条驱动器，消除原生两段式贝塞尔动画的卡顿感。"""

    def __init__(self, indicator: QWidget, *, duration_ms: int = 165, fps: int = 120) -> None:
        super().__init__(indicator)
        self._indicator = indicator
        self._duration = max(80, int(duration_ms))
        self._running = False
        self._cross_fade = False
        self._start_t = 0.0
        self._start_rect = QRectF()
        self._end_rect = QRectF()
        self._timer = QTimer(self)
        self._timer.setInterval(max(8, int(1000 / max(30, fps))))
        self._timer.timeout.connect(self._step)

    def startAnimation(self, startRect: QRectF, endRect: QRectF, useCrossFade: bool = False) -> None:  # noqa: N802, N803
        # 若正在过渡中再次点击目标，从当前可视位置无缝衔接，避免回弹跳变
        cur_start = QRectF(self._indicator.geometry()) if self._running else QRectF(startRect)
        self._timer.stop()
        self._start_rect = cur_start
        self._end_rect = QRectF(endRect)
        self._cross_fade = bool(useCrossFade)
        self._start_t = time.monotonic()
        self._running = True
        self._indicator.setGeometry(cur_start.toRect())
        self._indicator.show()
        self._step()
        if self._running:
            self._timer.start()

    def stopAnimation(self) -> None:  # noqa: N802
        self._running = False
        self._timer.stop()
        self._indicator.hide()

    def _step(self) -> None:
        t = min(1.0, (time.monotonic() - self._start_t) / (self._duration / 1000.0))
        t_eff = max(0.08, t)
        ease = 1.0 - (1.0 - t_eff) ** 3

        sx, sy, sw, sh = self._start_rect.x(), self._start_rect.y(), self._start_rect.width(), self._start_rect.height()
        ex, ey, ew, eh = self._end_rect.x(), self._end_rect.y(), self._end_rect.width(), self._end_rect.height()

        if self._cross_fade:
            cur_x, cur_w = ex, ew
            cur_h = max(2.0, eh * ease)
            cur_y = ey + (eh - cur_h) * 0.5
        else:
            dy = ey - sy
            cur_x = sx + (ex - sx) * ease
            cur_w = sw + (ew - sw) * ease
            stretch = math.sin(math.pi * t) * min(abs(dy) * 0.36, 20.0)
            raw_y = sy + dy * ease - stretch * 0.5
            raw_h = sh + (eh - sh) * ease + stretch
            lo_y = min(sy, ey)
            hi_y = max(sy + sh, ey + eh)
            cur_y = max(lo_y, raw_y)
            cur_h = min(hi_y - cur_y, raw_h)

        self._indicator.setGeometry(QRect(round(cur_x), round(cur_y), max(1, round(cur_w)), max(1, round(cur_h))))
        if t >= 1.0:
            self._indicator.setGeometry(self._end_rect.toRect())
            self._running = False
            self._timer.stop()
            self._indicator.aniFinished.emit()


def install_smooth_nav_indicator(nav_panel: object, *, duration_ms: int = 165, fps: int = 120) -> None:
    """用 120Hz 丝滑过渡驱动替换 qfluentwidgets NavigationIndicator 默认两段动画。"""
    ind = getattr(nav_panel, "indicator", None)
    if ind is None:
        return
    if getattr(ind, "_smooth_driver", None) is not None:
        return
    scale_ani = getattr(ind, "scaleSlideAni", None)
    if scale_ani is not None and hasattr(scale_ani, "stopAnimation"):
        scale_ani.stopAnimation()
    driver = _SmoothNavIndicatorDriver(ind, duration_ms=duration_ms, fps=fps)
    ind.startAnimation = driver.startAnimation  # type: ignore[method-assign]
    ind.stopAnimation = driver.stopAnimation  # type: ignore[method-assign]
    ind._smooth_driver = driver  # type: ignore[attr-defined]


def toast_ok(parent: QWidget, title: str, content: str = "", duration: int = 2500) -> None:
    InfoBar.success(title, content, duration=duration, position=InfoBarPosition.BOTTOM_RIGHT, parent=parent)


def toast_err(parent: QWidget, title: str, content: str = "", duration: int = 6000) -> None:
    InfoBar.error(title, content, duration=duration, position=InfoBarPosition.BOTTOM_RIGHT, parent=parent)


def toast_info(parent: QWidget, title: str, content: str = "", duration: int = 3000) -> None:
    InfoBar.info(title, content, duration=duration, position=InfoBarPosition.BOTTOM_RIGHT, parent=parent)


def toast_warn(parent: QWidget, title: str, content: str = "", duration: int = 5000) -> None:
    InfoBar.warning(title, content, duration=duration, position=InfoBarPosition.BOTTOM_RIGHT, parent=parent)
