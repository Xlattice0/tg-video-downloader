"""Telegram 客户端封装：多账号、扫码/手机号登录、对话与视频扫描、封面头像。"""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from dataclasses import dataclass
from typing import Any, Optional

from telethon import TelegramClient, errors as te
from telethon.tl import types as tt
from telethon.tl.functions.messages import GetDiscussionMessageRequest
from telethon.utils import get_display_name, get_peer_id

from tgdl import APP_NAME, APP_VERSION
from . import media as M
from .config import Config
from .errors import CONNECT_HINT, NeedPasswordError, UserFacingError
from .links import parse_link
from .paths import Paths
from .proxy import telethon_proxy
from .storage import prune_cache_dir

log = logging.getLogger(__name__)

FILTERS = {
    "video": tt.InputMessagesFilterVideo,
    "round": tt.InputMessagesFilterRoundVideo,
    "gif": tt.InputMessagesFilterGif,
    "document": tt.InputMessagesFilterDocument,
    "all": None,
}


@dataclass
class DialogInfo:
    peer_id: int
    title: str
    kind: str  # channel / group / user / bot
    photo_id: Optional[int]
    unread: int = 0
    entity: Any = None


@dataclass
class VideoPage:
    items: list[M.VideoInfo]
    next_offset: Optional[int]  # None 表示到底了
    scanned: int


def _kind(d: Any) -> str:
    e = d.entity
    if d.is_user:
        return "bot" if getattr(e, "bot", False) else "user"
    if getattr(e, "broadcast", False):
        return "channel"
    return "group"


def _display_name(entity: Any) -> str:
    name = get_display_name(entity)
    if name:
        return name
    parts = [getattr(entity, "first_name", "") or "", getattr(entity, "last_name", "") or ""]
    joined = " ".join(p.strip() for p in parts if p and str(p).strip())
    return joined or str(getattr(entity, "title", "") or getattr(entity, "username", "") or "")


def _photo_id(entity: Any) -> Optional[int]:
    photo = getattr(entity, "photo", None)
    pid = getattr(photo, "photo_id", None)
    return int(pid) if isinstance(pid, int) else None


# =====================================================================
# 账号列表
# =====================================================================

class Accounts:
    def __init__(self, cfg: Config) -> None:
        self.cfg = cfg

    def all(self) -> list[dict]:
        return [a for a in (self.cfg.get("accounts") or []) if isinstance(a, dict) and a.get("id")]

    @property
    def active(self) -> str:
        ids = [a["id"] for a in self.all()]
        cur = self.cfg.get("active_account") or ""
        return cur if cur in ids else (ids[0] if ids else "")

    def new_id(self) -> str:
        return "acc_" + uuid.uuid4().hex[:8]

    def upsert(self, acc_id: str, me: Any, phone: str = "") -> None:
        disp = _display_name(me)
        label = f"@{me.username}" if getattr(me, "username", None) else (disp or "账号")
        items = self.all()
        uid = int(getattr(me, "id", 0) or 0)
        # 同一个 Telegram 用户只保留一份（重复登录时覆盖旧条目）
        items = [a for a in items if a["id"] == acc_id or not uid or a.get("user_id") != uid]
        rec = {"id": acc_id, "label": label, "name": disp, "user_id": uid,
               "phone": phone or getattr(me, "phone", "") or ""}
        for i, a in enumerate(items):
            if a["id"] == acc_id:
                items[i] = rec
                break
        else:
            items.append(rec)
        self.cfg.set(accounts=items, active_account=acc_id)

    def remove(self, acc_id: str) -> None:
        items = [a for a in self.all() if a["id"] != acc_id]
        active = self.cfg.get("active_account")
        self.cfg.set(accounts=items, active_account=(items[0]["id"] if items else "") if active == acc_id else active)

    def set_active(self, acc_id: str) -> None:
        self.cfg.set(active_account=acc_id)


# =====================================================================
# 服务
# =====================================================================

class TelegramService:
    def __init__(self, cfg: Config, paths: Paths, account_id: str) -> None:
        self.cfg = cfg
        self.paths = paths
        self.account_id = account_id
        api = cfg.effective_api()
        self.client = TelegramClient(
            str(paths.accounts / account_id),
            int(api["api_id"]),
            str(api["api_hash"]),
            proxy=telethon_proxy(cfg.snapshot()),
            timeout=10,
            connection_retries=3,
            retry_delay=2,
            auto_reconnect=True,
            flood_sleep_threshold=20,
            device_model=api["device_model"] or APP_NAME,
            system_version=api["system_version"] or "Windows",
            app_version=api["app_version"] or APP_VERSION,
            lang_code="zh",
            system_lang_code="zh-CN",
        )
        self._phone = ""
        self._qr: Any = None
        self._entities: dict[int, Any] = {}
        self._thumb_sem = asyncio.Semaphore(4)
        self._thumb_writes = 0
        self.me: Any = None

    # ---------- 连接 ----------
    async def connect(self) -> None:
        try:
            await asyncio.wait_for(self.client.connect(), timeout=25)
        except (asyncio.TimeoutError, OSError, ConnectionError) as exc:
            raise UserFacingError(CONNECT_HINT) from exc

    async def disconnect(self) -> None:
        try:
            await self.client.disconnect()
        except Exception:  # noqa: BLE001
            pass

    async def is_authorized(self) -> bool:
        ok = bool(await self.client.is_user_authorized())
        if ok:
            self.me = await self.client.get_me()
        return ok

    # ---------- 登录：扫码 ----------
    async def qr_start(self) -> str:
        self._qr = await self.client.qr_login()
        return self._qr.url

    async def qr_recreate(self) -> str:
        await self._qr.recreate()
        return self._qr.url

    async def qr_wait(self) -> Any:
        """等待扫码。过期抛 asyncio.TimeoutError；需要 2FA 抛 NeedPasswordError。"""
        remaining = max(1.0, (self._qr.expires.timestamp() - time.time()))
        try:
            await self._qr.wait(timeout=remaining)
        except te.SessionPasswordNeededError as exc:
            raise NeedPasswordError() from exc
        self.me = await self.client.get_me()
        return self.me

    # ---------- 登录：手机号 ----------
    async def send_code(self, phone: str) -> None:
        self._phone = normalize_phone(phone)
        await self.client.send_code_request(self._phone)

    async def sign_in_code(self, code: str) -> Any:
        code = "".join(c for c in (code or "") if c.isdigit())
        if not code:
            raise UserFacingError("请输入验证码。")
        try:
            await self.client.sign_in(phone=self._phone, code=code)
        except te.SessionPasswordNeededError as exc:
            raise NeedPasswordError() from exc
        self.me = await self.client.get_me()
        return self.me

    async def sign_in_password(self, password: str) -> Any:
        if not password:
            raise UserFacingError("请输入两步验证密码。")
        await self.client.sign_in(password=password)
        self.me = await self.client.get_me()
        return self.me

    async def logout(self) -> None:
        try:
            await self.client.log_out()
        except Exception:  # noqa: BLE001
            await self.disconnect()

    # ---------- 对话 ----------
    async def dialogs(self) -> list[DialogInfo]:
        out: list[DialogInfo] = []
        async for d in self.client.iter_dialogs(limit=None, ignore_migrated=True):
            pid = int(d.id)
            self._entities[pid] = d.entity
            out.append(DialogInfo(pid, d.name or _display_name(d.entity) or "未命名", _kind(d),
                                  _photo_id(d.entity), int(d.unread_count or 0), d.entity))
        return out

    async def entity(self, peer: Any) -> Any:
        if isinstance(peer, int) and peer in self._entities:
            return self._entities[peer]
        try:
            ent = await self.client.get_entity(peer)
        except ValueError:
            await self.client.get_dialogs(limit=500)
            try:
                ent = await self.client.get_entity(peer)
            except ValueError as exc:
                raise UserFacingError("无法识别该对话。请先在官方 Telegram 里打开一次，再回来下载。") from exc
        try:
            self._entities[int(get_peer_id(ent))] = ent
        except Exception:  # noqa: BLE001
            pass
        return ent

    async def chat_videos(self, peer_id: int, kind: str = "video", search: str = "",
                          offset_id: int = 0, limit: int = 40) -> VideoPage:
        ent = await self.entity(peer_id)
        flt = FILTERS.get(kind, tt.InputMessagesFilterVideo)
        budget = 600 if flt is None else limit * 2
        items: list[M.VideoInfo] = []
        scanned = 0
        last_id = offset_id
        async for msg in self.client.iter_messages(
            ent, limit=budget, offset_id=offset_id, filter=flt() if flt else None, search=search or None
        ):
            scanned += 1
            last_id = msg.id
            info = M.classify(msg)
            if info is not None:
                items.append(info)
                if len(items) >= limit:
                    break
        exhausted = scanned < budget and len(items) < limit
        return VideoPage(items, None if exhausted or not scanned else last_id, scanned)

    async def get_message(self, peer_id: int, message_id: int) -> Any:
        ent = await self.entity(peer_id)
        msg = await self.client.get_messages(ent, ids=message_id)
        if isinstance(msg, list):
            msg = msg[0] if msg else None
        if not msg or isinstance(msg, tt.MessageEmpty):
            raise UserFacingError("找不到这条消息，可能已被删除，或当前账号无权查看。")
        return msg

    # ---------- 链接 ----------
    async def resolve_link_videos(self, link: str) -> tuple[str, list[M.VideoInfo]]:
        p = parse_link(link)
        ent = await self.entity(p.entity)
        msg = await self.get_message(int(get_peer_id(ent)), p.message_id)
        if p.comment_id:
            res = await self.client(GetDiscussionMessageRequest(peer=ent, msg_id=msg.id))
            if not res.chats:
                raise UserFacingError("找不到该帖子的讨论群，请改用讨论群里那条评论的链接。")
            ent = res.chats[0]
            msg = await self.get_message(int(get_peer_id(ent)), p.comment_id)
        msgs = [msg]
        if msg.grouped_id and not p.single:
            ids = list(range(max(1, msg.id - 10), msg.id + 11))
            around = await self.client.get_messages(ent, ids=ids)
            msgs = sorted((m for m in around if m and getattr(m, "grouped_id", None) == msg.grouped_id), key=lambda m: m.id) or [msg]
        infos = [i for i in (M.classify(m) for m in msgs) if i is not None]
        return _display_name(ent) or "chat", infos

    # ---------- 图片 ----------
    async def thumb(self, info: M.VideoInfo) -> Optional[bytes]:
        key = info.primary_doc_id or f"{info.peer_id}_{info.message_id}"
        path = self.paths.thumbs / f"{key}.jpg"
        if path.is_file():
            try:
                return path.read_bytes()
            except OSError:
                pass
        holder, size = M.best_thumb(info.message)
        if holder is None:
            return None
        async with self._thumb_sem:
            try:
                data = await self.client.download_media(holder, file=bytes, thumb=size)
            except Exception as exc:  # noqa: BLE001
                log.debug("封面下载失败 %s: %r", key, exc)
                return None
        if data:
            try:
                path.write_bytes(data)
                self._thumb_writes += 1
                if self._thumb_writes % 40 == 0:
                    max_mb = int(self.cfg.get("thumb_cache_max_mb") or 200)
                    prune_cache_dir(self.paths.thumbs, max_mb * 1024 * 1024)
            except OSError:
                pass
        return data or None

    async def avatar(self, d: DialogInfo) -> Optional[bytes]:
        if not d.photo_id:
            return None
        path = self.paths.avatars / f"{d.peer_id}_{d.photo_id}.jpg"
        if path.is_file():
            try:
                return path.read_bytes()
            except OSError:
                pass
        async with self._thumb_sem:
            try:
                data = await self.client.download_profile_photo(d.entity, file=bytes, download_big=False)
            except Exception:  # noqa: BLE001
                return None
        if data:
            try:
                path.write_bytes(data)
                self._thumb_writes += 1
                if self._thumb_writes % 40 == 0:
                    max_mb = int(self.cfg.get("thumb_cache_max_mb") or 200)
                    prune_cache_dir(self.paths.avatars, min(max_mb, 100) * 1024 * 1024)
            except OSError:
                pass
        return data or None

    async def my_avatar(self) -> Optional[bytes]:
        if self.me is None:
            return None
        try:
            return await self.client.download_profile_photo(self.me, file=bytes, download_big=False)
        except Exception:  # noqa: BLE001
            return None


def normalize_phone(phone: str) -> str:
    p = "".join(c for c in (phone or "") if c.isdigit() or c == "+")
    if not p:
        raise UserFacingError("请输入手机号。")
    if len(p) == 11 and p.startswith("1"):
        p = "+86" + p
    elif not p.startswith("+"):
        p = "+" + p
    if not 8 <= len(p) <= 16:
        raise UserFacingError("手机号格式不正确，请带国际区号，例如 +86 138xxxxxxxx。")
    return p
