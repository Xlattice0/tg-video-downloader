"""从 Telethon 消息里识别视频、清晰度、封面、文件名。纯函数，便于测试。"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlparse

from telethon.tl.types import (
    DocumentAttributeAnimated,
    DocumentAttributeAudio,
    DocumentAttributeSticker,
    DocumentAttributeVideo,
    MessageMediaDocument,
    MessageMediaPaidMedia,
    MessageMediaPhoto,
    MessageMediaWebPage,
    PhotoCachedSize,
    PhotoSize,
    PhotoSizeProgressive,
    PhotoStrippedSize,
)
from telethon.utils import stripped_photo_to_jpg

QUALITY_HIGHEST = "highest"
STANDARD_HEIGHTS = (4320, 2160, 1440, 1080, 720, 480, 360, 240, 144)
VIDEO_EXTS = {
    ".mp4", ".m4v", ".mov", ".mkv", ".webm", ".avi", ".mpeg", ".mpg",
    ".wmv", ".flv", ".ts", ".m2ts", ".3gp", ".ogv",
}
KIND_LABELS = {
    "video": "视频",
    "video_note": "圆形视频",
    "gif": "GIF",
    "webpage": "网页视频",
    "live": "实况照片",
    "stream": "直播",
}


@dataclass
class Quality:
    label: str
    width: int
    height: int
    size: int
    document: Any

    @property
    def doc_id(self) -> Optional[int]:
        did = getattr(self.document, "id", None)
        return int(did) if isinstance(did, int) else None


@dataclass
class VideoInfo:
    """对话列表 / 下载任务里用到的视频元信息。"""

    peer_id: int
    message_id: int
    date: Optional[datetime]
    kind: str
    caption: str
    filename: str
    duration: int
    size: int
    width: int
    height: int
    qualities: list[Quality] = field(default_factory=list)
    downloadable: bool = True
    note: str = ""
    grouped_id: Optional[int] = None
    thumb_inline: Optional[bytes] = None
    message: Any = None
    downloaded: bool = False

    @property
    def doc_ids(self) -> set[int]:
        return {q.doc_id for q in self.qualities if q.doc_id is not None}

    @property
    def primary_doc_id(self) -> Optional[int]:
        return self.qualities[0].doc_id if self.qualities else None

    @property
    def title(self) -> str:
        cap = (self.caption or "").strip()
        if cap:
            return cap.splitlines()[0].strip()[:120] or "视频"
        return self.filename or f"消息 #{self.message_id}"

    @property
    def quality_label(self) -> str:
        return self.qualities[0].label if self.qualities else ""


# ---------- documents ----------

def _attrs(doc: Any) -> list[Any]:
    return list(getattr(doc, "attributes", None) or [])


def _has(doc: Any, kind: type) -> bool:
    return any(isinstance(a, kind) for a in _attrs(doc))


def video_attr(doc: Any) -> Optional[DocumentAttributeVideo]:
    for a in _attrs(doc):
        if isinstance(a, DocumentAttributeVideo):
            return a
    return None


def doc_filename(doc: Any) -> str:
    for a in _attrs(doc):
        name = getattr(a, "file_name", None)
        if name:
            return str(name)
    return ""


def doc_mime(doc: Any) -> str:
    return str(getattr(doc, "mime_type", None) or "").lower()


def is_video_document(doc: Any) -> bool:
    if doc is None or _has(doc, DocumentAttributeSticker) or _has(doc, DocumentAttributeAudio):
        return False
    if video_attr(doc) is not None:
        return True
    mime = doc_mime(doc)
    if mime.startswith("video/"):
        return True
    if _has(doc, DocumentAttributeAnimated) and mime == "image/gif":
        return True
    return Path(doc_filename(doc)).suffix.lower() in VIDEO_EXTS


def message_documents(msg: Any) -> list[Any]:
    """主文件、备用清晰度、网页附带文件、实况照片视频、已解锁付费媒体。去重。"""
    docs: list[Any] = []
    seen: set[int] = set()

    def add(doc: Any) -> None:
        if doc is None or not (getattr(doc, "id", None) or getattr(doc, "mime_type", None)):
            return
        key = getattr(doc, "id", None)
        key = key if isinstance(key, int) else id(doc)
        if key not in seen:
            seen.add(key)
            docs.append(doc)

    def take(media: Any) -> None:
        if media is None:
            return
        add(getattr(media, "document", None))
        for alt in getattr(media, "alt_documents", None) or []:
            add(alt)
        add(getattr(media, "video", None))
        web = getattr(media, "webpage", None)
        if web is not None:
            add(getattr(web, "document", None))
        for ext in getattr(media, "extended_media", None) or []:
            take(getattr(ext, "media", None))

    take(getattr(msg, "media", None))
    return docs


def video_documents(msg: Any) -> list[Any]:
    return [d for d in message_documents(msg) if is_video_document(d)]


def _doc_kind(doc: Any) -> str:
    attr = video_attr(doc)
    if attr is not None and getattr(attr, "round_message", False):
        return "video_note"
    if _has(doc, DocumentAttributeAnimated):
        return "gif"
    return "video"


# ---------- quality ----------

def snap_height(n: int) -> int:
    n = int(n or 0)
    if n <= 0:
        return 0
    return min(STANDARD_HEIGHTS, key=lambda s: (abs(n - s), s))


def quality_label(w: int, h: int) -> str:
    short = min(w, h) if w and h else (w or h)
    snapped = snap_height(short)
    return f"{snapped}p" if snapped else "原画"


def list_qualities(msg: Any) -> list[Quality]:
    items: list[Quality] = []
    for doc in video_documents(msg):
        attr = video_attr(doc)
        w = int(getattr(attr, "w", 0) or 0) if attr else 0
        h = int(getattr(attr, "h", 0) or 0) if attr else 0
        items.append(Quality(quality_label(w, h), w, h, int(getattr(doc, "size", 0) or 0), doc))
    items.sort(key=lambda q: (q.width * q.height, q.size), reverse=True)
    best: dict[str, Quality] = {}
    for q in items:
        best.setdefault(q.label, q)
    return list(best.values())


def pick_quality(qualities: list[Quality], pref: Optional[str]) -> Optional[Quality]:
    """只在已有文件里挑，从不“发明”清晰度。找不到偏好时取不高于偏好的最高一档。"""
    if not qualities:
        return None
    digits = "".join(c for c in str(pref or "") if c.isdigit())
    if not digits or len(qualities) == 1:
        return qualities[0]
    want = snap_height(int(digits))
    for q in qualities:
        if snap_height(min(q.width, q.height) or max(q.width, q.height)) == want:
            return q
    lower = [q for q in qualities if 0 < snap_height(min(q.width, q.height) or max(q.width, q.height)) <= want]
    return lower[0] if lower else qualities[-1]


# ---------- classify ----------

def _duration(msg: Any, docs: list[Any]) -> int:
    for doc in docs:
        attr = video_attr(doc)
        if attr is not None and getattr(attr, "duration", None):
            try:
                return int(attr.duration)
            except (TypeError, ValueError):
                pass
    return 0


def inline_thumb(msg: Any) -> Optional[bytes]:
    """消息里自带的小缩略图（不需要网络）。"""
    best = None
    stripped = None
    for doc in video_documents(msg) + [getattr(getattr(msg, "media", None), "photo", None)]:
        for t in getattr(doc, "thumbs", None) or getattr(doc, "sizes", None) or []:
            if isinstance(t, PhotoCachedSize) and getattr(t, "bytes", None):
                best = t
            elif isinstance(t, PhotoStrippedSize) and getattr(t, "bytes", None):
                stripped = t
    try:
        if best is not None:
            return bytes(best.bytes)
        if stripped is not None:
            return stripped_photo_to_jpg(stripped.bytes)
    except Exception:
        return None
    return None


def best_thumb(msg: Any) -> tuple[Any, Any]:
    """返回 (承载对象, 最大静帧 PhotoSize)，用于下载高清封面。"""
    media = getattr(msg, "media", None)
    holders = [getattr(media, "video_cover", None)] + video_documents(msg) + [getattr(media, "photo", None)]
    best = (None, None)
    best_area = -1
    for obj in holders:
        if obj is None:
            continue
        for t in list(getattr(obj, "thumbs", None) or []) + list(getattr(obj, "sizes", None) or []):
            if not isinstance(t, (PhotoSize, PhotoSizeProgressive)):
                continue
            area = int(getattr(t, "w", 0) or 0) * int(getattr(t, "h", 0) or 0)
            if area > best_area:
                best, best_area = (obj, t), area
    return best


def peer_id_of(msg: Any) -> int:
    from telethon.utils import get_peer_id

    try:
        return int(get_peer_id(msg.peer_id))
    except Exception:
        return int(getattr(msg, "chat_id", 0) or 0)


def classify(msg: Any) -> Optional[VideoInfo]:
    """不是视频返回 None。下不了的（网页嵌入、未解锁付费）也返回，但 downloadable=False。"""
    if msg is None:
        return None
    media = getattr(msg, "media", None)
    docs = video_documents(msg)
    kind: Optional[str] = None
    note = ""
    downloadable = True
    if docs:
        kinds = [_doc_kind(d) for d in docs]
        kind = "video_note" if "video_note" in kinds else ("video" if "video" in kinds else "gif")
        if isinstance(media, MessageMediaPhoto):
            kind = "live"
            note = "实况照片，将下载其中的视频。"
    elif isinstance(media, MessageMediaWebPage):
        web = getattr(media, "webpage", None)
        wtype = str(getattr(web, "type", None) or "").lower()
        if wtype in {"video", "video_live"} or "video" in str(getattr(web, "embed_type", None) or ""):
            host = ""
            try:
                host = urlparse(str(getattr(web, "embed_url", None) or getattr(web, "url", None) or "")).netloc
            except Exception:
                pass
            kind, downloadable = "webpage", False
            note = f"网页嵌入视频{('（' + host + '）') if host else ''}，Telegram 不提供文件。"
    elif isinstance(media, MessageMediaPaidMedia):
        if any(getattr(e, "video_duration", None) for e in getattr(media, "extended_media", None) or []):
            kind, downloadable, note = "video", False, "未解锁的付费视频。"
    elif type(media).__name__ == "MessageMediaVideoStream":
        kind, downloadable, note = "stream", False, "直播没有可下载的录像文件。"
    elif isinstance(media, MessageMediaDocument) and getattr(media, "video", False):
        kind = "video_note" if getattr(media, "round", False) else "video"
    if kind is None:
        return None

    qualities = list_qualities(msg)
    top = qualities[0] if qualities else None
    caption = getattr(msg, "message", None) or ""
    filename = ""
    for d in docs:
        filename = doc_filename(d)
        if filename:
            break
    return VideoInfo(
        peer_id=peer_id_of(msg),
        message_id=int(getattr(msg, "id", 0) or 0),
        date=getattr(msg, "date", None),
        kind=kind,
        caption=str(caption).strip(),
        filename=filename,
        duration=_duration(msg, docs),
        size=top.size if top else 0,
        width=top.width if top else 0,
        height=top.height if top else 0,
        qualities=qualities,
        downloadable=downloadable and bool(qualities),
        note=note or ("" if qualities else "没有可下载的文件。"),
        grouped_id=getattr(msg, "grouped_id", None),
        thumb_inline=inline_thumb(msg),
        message=msg,
    )


# ---------- naming ----------

_WIN_INVALID = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_WIN_RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}
TEMPLATE_VARS = {
    "date": "发布日期 20250101",
    "time": "发布时间 2359",
    "chat": "对话名称",
    "msg_id": "消息 ID",
    "name": "原文件名（没有则用文案开头）",
    "caption": "文案开头",
    "quality": "清晰度 1080p",
    "doc_id": "文件 ID",
}


def sanitize(name: str, max_len: int = 80) -> str:
    name = _WIN_INVALID.sub("_", str(name or ""))
    name = re.sub(r"\s+", " ", name).strip().strip(".")
    if name.upper() in _WIN_RESERVED:
        name = f"_{name}"
    return name[:max_len].strip() or "_"


def guess_ext(doc: Any) -> str:
    ext = Path(doc_filename(doc)).suffix
    if 1 < len(ext) <= 6:
        return ext.lower()
    return {
        "video/mp4": ".mp4",
        "video/quicktime": ".mov",
        "video/webm": ".webm",
        "video/x-matroska": ".mkv",
        "video/mpeg": ".mpg",
        "image/gif": ".gif",
    }.get(doc_mime(doc), ".mp4")


def _local(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone()


def render_name(
    template: str,
    *,
    chat: str,
    message_id: int,
    date: Optional[datetime],
    filename: str,
    caption: str,
    quality: str,
    doc_id: Optional[int],
    ext: str,
) -> str:
    dt = _local(date)
    cap = sanitize((caption or "").splitlines()[0] if caption else "", 40) if caption else ""
    stem_name = Path(filename).stem if filename else ""
    values = {
        "date": dt.strftime("%Y%m%d") if dt else "",
        "time": dt.strftime("%H%M") if dt else "",
        "chat": sanitize(chat, 40),
        "msg_id": str(message_id),
        "name": sanitize(stem_name, 60) if stem_name else (cap if cap != "_" else ""),
        "caption": cap if cap != "_" else "",
        "quality": quality or "",
        "doc_id": str(doc_id or ""),
    }

    def repl(m: re.Match) -> str:
        return values.get(m.group(1), m.group(0))

    out = re.sub(r"\{(\w+)\}", repl, template or "{msg_id}")
    out = _WIN_INVALID.sub("_", out)
    out = re.sub(r"[_\- ]{2,}", lambda m: m.group(0)[0], out).strip("_- .")
    out = out or str(message_id)
    out = out[: 150 - len(ext)]
    return out + ext


def unique_path(directory: Path, filename: str, reserved: set[str] | None = None) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    reserved = reserved or set()
    dest = directory / filename
    stem, ext = dest.stem, dest.suffix
    i = 2
    while dest.exists() or Path(str(dest) + ".part").exists() or str(dest).lower() in reserved:
        dest = directory / f"{stem}_{i}{ext}"
        i += 1
    return dest


# ---------- formatting ----------

def fmt_bytes(n: float) -> str:
    n = float(n or 0)
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit in ("B", "KB") else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"


def fmt_duration(sec: int) -> str:
    sec = int(sec or 0)
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def fmt_eta(sec: float) -> str:
    if sec <= 0 or sec != sec or sec > 86400 * 7:
        return "--"
    sec = int(sec)
    if sec < 60:
        return f"{sec} 秒"
    m, s = divmod(sec, 60)
    if m < 60:
        return f"{m} 分 {s} 秒"
    h, m = divmod(m, 60)
    return f"{h} 时 {m} 分"


def fmt_date(dt: Optional[datetime]) -> str:
    d = _local(dt)
    return d.strftime("%Y-%m-%d %H:%M") if d else ""
