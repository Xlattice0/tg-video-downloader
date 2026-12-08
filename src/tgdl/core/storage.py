"""已下载索引（去重）与任务持久化。"""

from __future__ import annotations

import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Iterable, Optional

from .config import atomic_write_json, read_json


class DownloadIndex:
    """记录已经下好的文件。按 document_id 跨目录去重，文件被删掉后自动不算。

    文件格式与 1.x 的 downloads_index.json 兼容：{"version":1,"items":[...]}。
    """

    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = threading.RLock()
        self._items: list[dict] = []
        self._by_doc: dict[int, dict] = {}
        self._by_msg: dict[tuple[int, int], dict] = {}
        raw = read_json(path, {})
        items = raw.get("items") if isinstance(raw, dict) else None
        for it in items or []:
            if isinstance(it, dict):
                self._add(it)

    def _add(self, it: dict) -> None:
        self._items.append(it)
        did = it.get("document_id")
        if isinstance(did, int):
            self._by_doc[did] = it
        try:
            self._by_msg[(int(it.get("peer_id") or 0), int(it.get("message_id") or 0))] = it
        except (TypeError, ValueError):
            pass

    @staticmethod
    def _alive(it: Optional[dict]) -> Optional[str]:
        if not it:
            return None
        p = it.get("path")
        try:
            return p if p and Path(p).is_file() else None
        except OSError:
            return None

    def find(self, doc_ids: Iterable[int] = (), peer_id: int = 0, message_id: int = 0) -> Optional[str]:
        """返回已存在文件的路径；没有则 None。"""
        with self._lock:
            for did in doc_ids:
                hit = self._alive(self._by_doc.get(did))
                if hit:
                    return hit
            if peer_id and message_id:
                return self._alive(self._by_msg.get((int(peer_id), int(message_id))))
        return None

    def record(self, *, peer_id: int, message_id: int, document_id: Optional[int], path: str, url: str = "") -> None:
        with self._lock:
            self._add({
                "peer_id": int(peer_id),
                "message_id": int(message_id),
                "document_id": document_id,
                "path": str(path),
                "url": url,
                "time": int(time.time()),
            })
            atomic_write_json(self.path, {"version": 1, "items": self._items[-20000:]})

    def remove_path(self, path: str) -> None:
        """移除指向指定本地文件的已下载索引记录。"""
        if not path:
            return
        norm = str(Path(path)).lower()
        with self._lock:
            kept = [it for it in self._items if str(Path(it.get("path") or "")).lower() != norm]
            if len(kept) == len(self._items):
                return
            self._items.clear()
            self._by_doc.clear()
            self._by_msg.clear()
            for it in kept:
                self._add(it)
            atomic_write_json(self.path, {"version": 1, "items": self._items[-20000:]})


# ---------- tasks ----------

STATUS_QUEUED = "queued"
STATUS_RUNNING = "running"
STATUS_PAUSED = "paused"
STATUS_DONE = "done"
STATUS_FAILED = "failed"
STATUS_SKIPPED = "skipped"  # 已下载过，自动跳过

ACTIVE = {STATUS_QUEUED, STATUS_RUNNING}
FINISHED = {STATUS_DONE, STATUS_SKIPPED}

STATUS_TEXT = {
    STATUS_QUEUED: "排队中",
    STATUS_RUNNING: "下载中",
    STATUS_PAUSED: "已暂停",
    STATUS_DONE: "已完成",
    STATUS_FAILED: "失败",
    STATUS_SKIPPED: "已下载过",
}


@dataclass
class Task:
    id: str
    peer_id: int
    message_id: int
    account_id: str = ""
    chat_title: str = ""
    title: str = ""
    link: str = ""
    quality: str = "highest"
    document_id: Optional[int] = None
    status: str = STATUS_QUEUED
    total: int = 0
    done_bytes: int = 0
    path: str = ""  # 最终文件路径（开始下载时确定）
    error: str = ""
    created: float = field(default_factory=time.time)
    finished: float = 0.0
    # 运行时字段（不持久化）
    speed: float = 0.0
    eta: float = 0.0
    detail: str = ""

    RUNTIME = ("speed", "eta", "detail")

    def to_dict(self) -> dict:
        d = asdict(self)
        for k in self.RUNTIME:
            d.pop(k, None)
        return d

    @classmethod
    def from_dict(cls, d: dict) -> Optional["Task"]:
        try:
            known = {k: d[k] for k in cls.__dataclass_fields__ if k in d and k not in cls.RUNTIME}
            t = cls(**known)
            t.peer_id, t.message_id = int(t.peer_id), int(t.message_id)
            return t
        except (TypeError, ValueError, KeyError):
            return None

    @property
    def progress(self) -> float:
        return (self.done_bytes / self.total) if self.total else 0.0

    def copy(self) -> "Task":
        t = Task.from_dict(self.to_dict()) or self
        t.speed, t.eta, t.detail = self.speed, self.eta, self.detail
        return t


class TaskStore:
    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = threading.RLock()

    def load(self) -> list[Task]:
        raw = read_json(self.path, {})
        out: list[Task] = []
        for d in (raw.get("tasks") if isinstance(raw, dict) else None) or []:
            t = Task.from_dict(d) if isinstance(d, dict) else None
            if t is None:
                continue
            if t.status == STATUS_RUNNING:
                t.status = STATUS_QUEUED  # 上次退出时还在下载 → 重新排队，接着断点续传
            out.append(t)
        return out

    def save(self, tasks: Iterable[Task]) -> None:
        with self._lock:
            atomic_write_json(self.path, {"version": 2, "tasks": [t.to_dict() for t in tasks]})


# ---------- cache helpers ----------

def cache_usage_bytes(dirs: Iterable[Path]) -> int:
    total = 0
    for d in dirs:
        if not d.is_dir():
            continue
        for f in d.iterdir():
            try:
                if f.is_file():
                    total += f.stat().st_size
            except OSError:
                pass
    return total


def clear_cache_dirs(dirs: Iterable[Path]) -> int:
    freed = 0
    for d in dirs:
        if not d.is_dir():
            continue
        for f in d.iterdir():
            try:
                if f.is_file():
                    sz = f.stat().st_size
                    f.unlink(missing_ok=True)
                    freed += sz
            except OSError:
                pass
    return freed


def prune_cache_dir(directory: Path, max_bytes: int) -> None:
    """当缓存目录超过 max_bytes 时，按最近修改时间从旧到新清理至 80% 水位。"""
    if max_bytes <= 0 or not directory.is_dir():
        return
    entries: list[tuple[float, int, Path]] = []
    total = 0
    for f in directory.iterdir():
        try:
            if f.is_file():
                st = f.stat()
                total += st.st_size
                entries.append((st.st_mtime, st.st_size, f))
        except OSError:
            pass
    if total <= max_bytes:
        return
    entries.sort(key=lambda x: x[0])
    target = int(max_bytes * 0.8)
    for _mtime, sz, p in entries:
        if total <= target:
            break
        try:
            p.unlink(missing_ok=True)
            total -= sz
        except OSError:
            pass
