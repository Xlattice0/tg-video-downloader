"""Telegram 消息链接解析。"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional, Union
from urllib.parse import parse_qs, urlparse

from .errors import UserFacingError

TELEGRAM_HOSTS = {"t.me", "telegram.me", "telegram.dog"}
_BLOCKED = {
    "joinchat", "addstickers", "addemoji", "proxy", "socks", "share", "iv",
    "login", "boost", "invoice", "setlanguage", "addlist", "contact",
}
_LINK_RE = re.compile(
    r"(?:https?://)?(?:www\.)?(?:t\.me|telegram\.me|telegram\.dog)/[^\s<>\"'，。；、）)]+|tg://[^\s<>\"']+",
    re.I,
)


@dataclass(frozen=True)
class ParsedLink:
    entity: Union[str, int]  # 用户名或 -100 开头的频道 ID
    message_id: int
    comment_id: Optional[int] = None
    raw: str = ""
    single: bool = False  # 带 ?single：只要这一条，不展开相册


def find_links(text: str) -> list[str]:
    """从任意文本（剪贴板、粘贴框）里找出所有 Telegram 链接，按出现顺序去重。"""
    out: list[str] = []
    seen: set[str] = set()
    for m in _LINK_RE.finditer(text or ""):
        link = m.group(0).rstrip(".,;:!?")
        if link not in seen:
            seen.add(link)
            out.append(link)
    return out


def looks_like_post_link(text: str) -> bool:
    try:
        parse_link(text)
        return True
    except UserFacingError:
        return False


def _digits(v: object) -> Optional[int]:
    s = str(v or "")
    return int(s) if s.isdigit() else None


def parse_link(raw: str) -> ParsedLink:
    text = (raw or "").strip()
    if not text:
        raise UserFacingError("链接为空。")

    if text.lower().startswith("tg://"):
        u = urlparse(text)
        qs = parse_qs(u.query)
        post = _digits((qs.get("post") or qs.get("msg_id") or [None])[0])
        comment = _digits((qs.get("comment") or [None])[0])
        domain = (qs.get("domain") or [None])[0]
        channel = _digits((qs.get("channel") or [None])[0])
        if not post:
            raise UserFacingError("该 tg:// 链接里没有消息 ID。")
        if domain:
            return ParsedLink(domain.lstrip("@"), post, comment, raw)
        if channel:
            return ParsedLink(int(f"-100{channel}"), post, comment, raw)
        raise UserFacingError("无法解析该 tg:// 链接，请改用 https://t.me/... 链接。")

    if not re.match(r"^https?://", text, re.I):
        text = "https://" + text.lstrip("/")
    u = urlparse(text)
    host = u.netloc.lower().split(":")[0].removeprefix("www.")
    if host not in TELEGRAM_HOSTS:
        raise UserFacingError("不是 Telegram 链接（应为 t.me / telegram.me）。")
    parts = [p for p in u.path.split("/") if p]
    qs = parse_qs(u.query)
    if not parts:
        raise UserFacingError("链接不完整，应类似 https://t.me/用户名/123。")
    if parts[0].lower() == "s":
        parts = parts[1:]
        if not parts:
            raise UserFacingError("链接不完整。")
    first = parts[0]
    if first.lower() in _BLOCKED or first.startswith("+"):
        raise UserFacingError("这是邀请或功能链接，不是消息链接。")
    comment = _digits((qs.get("comment") or [None])[0])
    single = "single" in qs or "single" in u.query

    if first.lower() == "c":
        if len(parts) < 3:
            raise UserFacingError("私密频道链接缺少消息 ID（格式 t.me/c/频道ID/消息ID）。")
        cid = parts[1].removeprefix("-100")
        if not cid.isdigit() or not parts[-1].isdigit():
            raise UserFacingError("私密频道链接中的 ID 无效。")
        return ParsedLink(int(f"-100{cid}"), int(parts[-1]), comment, raw, single)

    username = first.lstrip("@")
    if not re.fullmatch(r"[A-Za-z0-9_]{4,64}", username):
        raise UserFacingError(f"用户名「{username}」无效。")
    nums = [p for p in parts[1:] if p.isdigit()]
    mid = int(nums[-1]) if nums else _digits((qs.get("post") or [None])[0])
    if not mid:
        raise UserFacingError("链接中没有消息 ID，请复制具体某条消息的链接。")
    return ParsedLink(username, mid, comment, raw, single)
