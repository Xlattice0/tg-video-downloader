"""高精度矢量图标、品牌主视觉生成与双主题插画绘制引擎。

完全基于 QPainter 矢量路径与渐变着色，在 100%~300% 任意 HiDPI 缩放及深浅色主题下保持绝对锐利。
"""

from __future__ import annotations

import struct
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QBuffer, QIODevice, QPointF, QRectF, QSize, Qt
from PySide6.QtGui import (
    QColor,
    QFont,
    QIcon,
    QImage,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QPolygonF,
    QRadialGradient,
)
from qfluentwidgets import isDarkTheme, themeColor


def render_brand_image(size: int = 256) -> QImage:
    """绘制旗舰级多层质感应用图标：深海蓝→电光青圆角方底 + 高光边缘 + 纸飞机与下载流光融合标志。"""
    img = QImage(size, size, QImage.Format_ARGB32_Premultiplied)
    img.fill(Qt.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing)

    s = float(size)
    pad = s * 0.06
    rect = QRectF(pad, pad, s - 2 * pad, s - 2 * pad)
    radius = s * 0.235

    # 1. 底部柔和投影
    shadow_rect = rect.translated(0, s * 0.022)
    shadow_path = QPainterPath()
    shadow_path.addRoundedRect(shadow_rect, radius, radius)
    p.fillPath(shadow_path, QColor(0, 32, 74, 58))

    # 2. 主体对角渐变圆角矩形 (Squircle-like rounded rect)
    body = QPainterPath()
    body.addRoundedRect(rect, radius, radius)
    grad = QLinearGradient(rect.topLeft(), rect.bottomRight())
    grad.setColorAt(0.0, QColor("#2AABEE"))
    grad.setColorAt(0.48, QColor("#0E7AE6"))
    grad.setColorAt(1.0, QColor("#0847B8"))
    p.fillPath(body, grad)

    # 3. 顶部柔光环境反射 (Ambient radial glow)
    p.save()
    p.setClipPath(body)
    glow = QRadialGradient(QPointF(s * 0.28, s * 0.16), s * 0.68)
    glow.setColorAt(0.0, QColor(145, 238, 255, 120))
    glow.setColorAt(0.55, QColor(56, 189, 248, 35))
    glow.setColorAt(1.0, QColor(0, 0, 0, 0))
    p.fillRect(rect, glow)

    # 底部微暗角增强体积感
    bottom_shade = QLinearGradient(QPointF(0, s * 0.55), QPointF(0, s))
    bottom_shade.setColorAt(0.0, QColor(0, 0, 0, 0))
    bottom_shade.setColorAt(1.0, QColor(3, 18, 56, 95))
    p.fillRect(rect, bottom_shade)
    p.restore()

    # 4. 玻璃高光描边 (1px top-lit rim)
    rim_grad = QLinearGradient(rect.topLeft(), rect.bottomLeft())
    rim_grad.setColorAt(0.0, QColor(255, 255, 255, 155))
    rim_grad.setColorAt(0.45, QColor(255, 255, 255, 45))
    rim_grad.setColorAt(1.0, QColor(255, 255, 255, 20))
    p.setPen(QPen(rim_grad, max(1.0, s * 0.012)))
    p.drawPath(body)

    # 5. 中心视觉符号：流线纸飞机翼 + 向下汇聚的下载箭头光束
    # 先画微偏移投影
    def make_plane_path(ox: float = 0.0, oy: float = 0.0) -> QPainterPath:
        pt = lambda x, y: QPointF(s * x + ox, s * y + oy)
        path = QPainterPath()
        # 飞翼外轮廓
        path.moveTo(pt(0.75, 0.24))
        path.lineTo(pt(0.21, 0.46))
        path.quadTo(pt(0.18, 0.475), pt(0.215, 0.495))
        path.lineTo(pt(0.37, 0.555))
        path.lineTo(pt(0.65, 0.34))
        path.lineTo(pt(0.445, 0.585))
        path.lineTo(pt(0.60, 0.65))
        path.quadTo(pt(0.635, 0.665), pt(0.65, 0.625))
        path.lineTo(pt(0.765, 0.27))
        path.quadTo(pt(0.772, 0.238), pt(0.75, 0.24))
        path.closeSubpath()
        return path

    p.setPen(Qt.NoPen)
    p.fillPath(make_plane_path(0, -s * 0.025 + s * 0.018), QColor(4, 26, 74, 70))

    plane_grad = QLinearGradient(QPointF(s * 0.22, s * 0.21), QPointF(s * 0.75, s * 0.65))
    plane_grad.setColorAt(0.0, QColor("#FFFFFF"))
    plane_grad.setColorAt(1.0, QColor("#DFF4FF"))
    p.fillPath(make_plane_path(0, -s * 0.025), plane_grad)

    # 纸飞机折痕半透明阴影翼
    fold = QPolygonF([
        QPointF(s * 0.37, s * 0.53),
        QPointF(s * 0.42, s * 0.675),
        QPointF(s * 0.495, s * 0.583),
        QPointF(s * 0.445, s * 0.56),
        QPointF(s * 0.65, s * 0.315),
    ])
    p.setBrush(QColor(186, 230, 255, 210))
    p.drawPolygon(fold)

    # 底部下载承接底座 + 居中青色发光下载箭头
    tray_rect = QRectF(s * 0.28, s * 0.79, s * 0.44, s * 0.05)
    tray = QPainterPath()
    tray.addRoundedRect(tray_rect, s * 0.025, s * 0.025)
    tray_grad = QLinearGradient(tray_rect.topLeft(), tray_rect.topRight())
    tray_grad.setColorAt(0.0, QColor("#7CE7FF"))
    tray_grad.setColorAt(0.5, QColor("#FFFFFF"))
    tray_grad.setColorAt(1.0, QColor("#7CE7FF"))
    p.fillPath(tray, tray_grad)

    arr = QPainterPath()
    cx, cy = s * 0.50, s * 0.715
    aw, ah = s * 0.068, s * 0.05
    arr.moveTo(cx - aw, cy - ah * 0.45)
    arr.lineTo(cx, cy + ah * 0.65)
    arr.lineTo(cx + aw, cy - ah * 0.45)
    pen = QPen(QColor("#9EF0FF"), max(1.8, s * 0.042), Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)
    p.drawPath(arr)

    p.end()
    return img


def brand_pixmap(size: int = 64, dpr: float = 1.0) -> QPixmap:
    px = max(16, int(round(size * dpr)))
    pm = QPixmap.fromImage(render_brand_image(px))
    pm.setDevicePixelRatio(dpr)
    return pm


def brand_icon() -> QIcon:
    icon = QIcon()
    for sz in (16, 24, 32, 48, 64, 128, 256):
        icon.addPixmap(QPixmap.fromImage(render_brand_image(sz)))
    return icon


def _qimage_to_ico_dib(img: QImage) -> bytes:
    """将 QImage 转为标准 Windows 32-bit BGRA DIB + 1bpp AND 掩码（供 16~128px ICO 条目使用）。"""
    argb = img.convertToFormat(QImage.Format_ARGB32)
    w, h = argb.width(), argb.height()
    bpl = argb.bytesPerLine()
    buf = bytes(argb.constBits())[: h * bpl]
    row_bytes = w * 4

    # BITMAPINFOHEADER (40 bytes): biHeight = h * 2（XOR + AND）
    bih = struct.pack("<IIIHHIIIIII", 40, w, h * 2, 1, 32, 0, row_bytes * h, 0, 0, 0, 0)
    xor_rows = [buf[y * bpl : y * bpl + row_bytes] for y in range(h - 1, -1, -1)]

    and_stride = ((w + 31) // 32) * 4
    and_rows: list[bytes] = []
    for y in range(h - 1, -1, -1):
        row = bytearray(and_stride)
        base = y * bpl
        for x in range(w):
            if buf[base + x * 4 + 3] == 0:
                row[x >> 3] |= 0x80 >> (x & 7)
        and_rows.append(bytes(row))

    return bih + b"".join(xor_rows) + b"".join(and_rows)


def export_brand_assets(root_dir: Path) -> None:
    """生成高清 app-icon-256.png, app-icon-64.png 与标准 DIB+PNG 多尺寸 Windows .ico 文件。"""
    img256 = render_brand_image(256)
    img64 = render_brand_image(64)
    img256.save(str(root_dir / "app-icon-256.png"), "PNG")
    img64.save(str(root_dir / "app-icon-64.png"), "PNG")

    sizes = [16, 24, 32, 48, 64, 128, 256]
    blobs: list[tuple[int, bytes]] = []
    for sz in sizes:
        im = render_brand_image(sz)
        if sz >= 256:
            buf = QBuffer()
            buf.open(QIODevice.WriteOnly)
            im.save(buf, "PNG")
            blobs.append((sz, bytes(buf.data())))
        else:
            blobs.append((sz, _qimage_to_ico_dib(im)))

    header = struct.pack("<HHH", 0, 1, len(blobs))
    offset = 6 + 16 * len(blobs)
    entries = []
    payloads = []
    for sz, blob in blobs:
        dim = 0 if sz >= 256 else sz
        entries.append(struct.pack("<BBBBHHII", dim, dim, 0, 0, 1, 32, len(blob), offset))
        payloads.append(blob)
        offset += len(blob)
    ico_bytes = header + b"".join(entries) + b"".join(payloads)

    for name in ("app-icon-v2.ico", "app-icon.ico"):
        (root_dir / name).write_bytes(ico_bytes)
        inst_ico = root_dir / "installer" / name
        if inst_ico.parent.is_dir():
            inst_ico.write_bytes(ico_bytes)


# =====================================================================
# 双主题定制矢量空状态插画
# =====================================================================

def illustration_pixmap(kind: str, width: int = 180, height: int = 130, dpr: float = 1.0) -> QPixmap:
    """绘制精致的双主题空状态矢量插画：'links' | 'chats' | 'downloads'。"""
    w, h = int(width * dpr), int(height * dpr)
    pm = QPixmap(w, h)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing | QPainter.SmoothPixmapTransform)
    p.scale(dpr, dpr)

    dark = isDarkTheme()
    accent = QColor(themeColor())
    cx, cy = width / 2.0, height / 2.0

    # 背景柔和光晕圆
    halo = QRadialGradient(QPointF(cx, cy), min(width, height) * 0.48)
    c0 = QColor(accent)
    c0.setAlpha(48 if dark else 32)
    c1 = QColor(accent)
    c1.setAlpha(0)
    halo.setColorAt(0.0, c0)
    halo.setColorAt(1.0, c1)
    p.setPen(Qt.NoPen)
    p.setBrush(halo)
    p.drawEllipse(QPointF(cx, cy), width * 0.44, height * 0.44)

    card_bg = QColor(38, 42, 52, 235) if dark else QColor(255, 255, 255, 245)
    card_border = QColor(255, 255, 255, 28) if dark else QColor(15, 23, 42, 24)
    muted = QColor(255, 255, 255, 42) if dark else QColor(15, 23, 42, 26)
    muted_strong = QColor(255, 255, 255, 85) if dark else QColor(15, 23, 42, 58)

    if kind == "chats":
        # 后层倾斜媒体卡片
        p.save()
        p.translate(cx - 18, cy - 4)
        p.rotate(-7)
        back = QPainterPath()
        back.addRoundedRect(QRectF(-44, -28, 88, 56), 10, 10)
        p.fillPath(back, QColor(accent.red(), accent.green(), accent.blue(), 45 if dark else 34))
        p.restore()

        # 前层高清视频帧卡片
        main_r = QRectF(cx - 48, cy - 30, 96, 62)
        mp = QPainterPath()
        mp.addRoundedRect(main_r, 12, 12)
        p.fillPath(mp, card_bg)
        p.setPen(QPen(card_border, 1.2))
        p.drawPath(mp)

        # 播放三角圆徽
        p.setPen(Qt.NoPen)
        p.setBrush(accent)
        p.drawEllipse(QPointF(cx, cy - 3), 15, 15)
        tri = QPolygonF([QPointF(cx - 4, cy - 9), QPointF(cx - 4, cy + 3), QPointF(cx + 7, cy - 3)])
        p.setBrush(Qt.white)
        p.drawPolygon(tri)

        # 底部时间轴装饰条
        bar = QPainterPath()
        bar.addRoundedRect(QRectF(cx - 34, cy + 19, 68, 4), 2, 2)
        p.fillPath(bar, muted)
        bar_on = QPainterPath()
        bar_on.addRoundedRect(QRectF(cx - 34, cy + 19, 38, 4), 2, 2)
        p.fillPath(bar_on, accent)

    elif kind == "downloads":
        # 下载队列叠层卡片
        for dy, w_scale, alpha in ((-16, 0.78, 110), (-8, 0.89, 170), (2, 1.0, 245)):
            rw = 108 * w_scale
            rr = QRectF(cx - rw / 2, cy - 16 + dy, rw, 36)
            rp = QPainterPath()
            rp.addRoundedRect(rr, 9, 9)
            bg = QColor(card_bg)
            bg.setAlpha(alpha)
            p.fillPath(rp, bg)
            p.setPen(QPen(card_border, 1.0))
            p.drawPath(rp)

        # 最前层卡片内容：青蓝下载圆标 + 进度条
        p.setPen(Qt.NoPen)
        p.setBrush(accent)
        p.drawEllipse(QPointF(cx - 34, cy + 4), 10, 10)
        # 白色小箭头
        p.setPen(QPen(Qt.white, 2.0, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.drawLine(QPointF(cx - 34, cy), QPointF(cx - 34, cy + 7))
        p.drawLine(QPointF(cx - 38, cy + 4), QPointF(cx - 34, cy + 8))
        p.drawLine(QPointF(cx - 30, cy + 4), QPointF(cx - 34, cy + 8))

        p.setPen(Qt.NoPen)
        t1 = QPainterPath()
        t1.addRoundedRect(QRectF(cx - 16, cy - 3, 46, 5), 2.5, 2.5)
        p.fillPath(t1, muted_strong)
        t2 = QPainterPath()
        t2.addRoundedRect(QRectF(cx - 16, cy + 7, 60, 4), 2, 2)
        p.fillPath(t2, muted)
        t3 = QPainterPath()
        t3.addRoundedRect(QRectF(cx - 16, cy + 7, 36, 4), 2, 2)
        p.fillPath(t3, accent)

    else:  # links
        pill_r = QRectF(cx - 56, cy - 20, 112, 40)
        pp = QPainterPath()
        pp.addRoundedRect(pill_r, 12, 12)
        p.fillPath(pp, card_bg)
        p.setPen(QPen(card_border, 1.2))
        p.drawPath(pp)

        p.setPen(Qt.NoPen)
        tag = QPainterPath()
        tag.addRoundedRect(QRectF(cx - 46, cy - 10, 32, 20), 6, 6)
        p.fillPath(tag, accent)
        f = QFont("Segoe UI", 11, QFont.Bold)
        f.setPixelSize(11)
        f.setHintingPreference(QFont.PreferNoHinting)
        p.setFont(f)
        p.setPen(Qt.white)
        p.drawText(QRectF(cx - 46, cy - 10, 32, 20), Qt.AlignCenter, "t.me")

        p.setPen(Qt.NoPen)
        l1 = QPainterPath()
        l1.addRoundedRect(QRectF(cx - 6, cy - 3, 50, 6), 3, 3)
        p.fillPath(l1, muted_strong)

    p.end()
    pm.setDevicePixelRatio(dpr)
    return pm


def media_badge_color(label: str) -> QColor:
    """清晰度/媒体类型语义色。"""
    u = (label or "").upper()
    if "2160" in u or "4K" in u or "4320" in u:
        return QColor("#D97706")  # 琥珀金 4K
    if "1440" in u or "2K" in u:
        return QColor("#7C3AED")  # 皇家紫 2K
    if "1080" in u:
        return QColor("#0284C7")  # 高清蓝 FHD
    if "GIF" in u:
        return QColor("#0D9488")
    return QColor("#475569")
