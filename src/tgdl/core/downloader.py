"""高性能下载引擎。

- 单文件分片并发：把文件切成 512KB 块，多个协程同时拉取不同区段（MTProto 管线化，隐藏延迟）
- 真正断点续传：.part 文件 + .part.json 记录已完成的块，暂停/重启后只下缺的块
- 多任务并发：DownloadManager 按设置同时跑 N 个任务
- 自动重试：网络错误指数退避；FloodWait 全局等待；文件引用过期自动刷新消息
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil
import time
import uuid
from pathlib import Path
from typing import Any, Awaitable, Callable, Iterable, Optional

from telethon import errors as te

from . import media as M
from .config import Config
from .errors import StopRequested, UserFacingError, explain, is_network_error
from .storage import (
    ACTIVE,
    STATUS_DONE,
    STATUS_FAILED,
    STATUS_PAUSED,
    STATUS_QUEUED,
    STATUS_RUNNING,
    STATUS_SKIPPED,
    DownloadIndex,
    Task,
    TaskStore,
)

log = logging.getLogger(__name__)

CHUNK = 512 * 1024
_FILEREF_ERRORS = tuple(
    e for e in (getattr(te, "FileReferenceExpiredError", None), getattr(te, "FilerefUpgradeNeededError", None)) if e
)
RUN_CHUNKS = 8  # 每个工作单元最多 8 块（4MB），越小负载越均衡


# =====================================================================
# 断点状态
# =====================================================================

class ChunkState:
    """记录哪些块已经写进 .part。保存在 <dest>.part.json。"""

    def __init__(self, path: Path, total: int, doc_id: Optional[int]) -> None:
        self.path = path
        self.total = int(total)
        self.doc_id = doc_id
        self.count = max(1, (self.total + CHUNK - 1) // CHUNK)
        self.done: set[int] = set()

    @classmethod
    def load_or_new(cls, path: Path, total: int, doc_id: Optional[int]) -> "ChunkState":
        st = cls(path, total, doc_id)
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if raw.get("total") == st.total and raw.get("chunk") == CHUNK and raw.get("doc_id") == doc_id:
                for a, b in raw.get("ranges") or []:
                    st.done.update(range(int(a), int(b)))
        except (OSError, ValueError, TypeError, AttributeError):
            pass
        return st

    def ranges(self) -> list[list[int]]:
        out: list[list[int]] = []
        for i in sorted(self.done):
            if out and out[-1][1] == i:
                out[-1][1] = i + 1
            else:
                out.append([i, i + 1])
        return out

    def save(self) -> None:
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text(
            json.dumps({"total": self.total, "chunk": CHUNK, "doc_id": self.doc_id, "ranges": self.ranges()}),
            encoding="utf-8",
        )
        os.replace(tmp, self.path)

    def missing_runs(self, max_len: int = RUN_CHUNKS) -> list[tuple[int, int]]:
        """缺失块切成 (起始块, 块数) 的工作单元。"""
        runs: list[tuple[int, int]] = []
        start = None
        for i in range(self.count + 1):
            missing = i < self.count and i not in self.done
            if missing and start is None:
                start = i
            if start is not None and (not missing or i - start >= max_len):
                runs.append((start, i - start))
                start = i if missing else None
        return runs

    @property
    def done_bytes(self) -> int:
        n = len(self.done) * CHUNK
        if (self.count - 1) in self.done:
            n -= self.count * CHUNK - self.total
        return max(0, min(n, self.total))


# =====================================================================
# 单文件下载
# =====================================================================

class FloodGate:
    """FloodWait 时让所有下载一起等。"""

    def __init__(self) -> None:
        self.until = 0.0

    def hit(self, seconds: int) -> None:
        self.until = max(self.until, time.monotonic() + int(seconds) + 1)

    @property
    def remaining(self) -> int:
        return max(0, int(self.until - time.monotonic()))

    async def wait(self) -> None:
        while self.remaining > 0:
            await asyncio.sleep(min(1.0, self.remaining))


class RateLimiter:
    """基于令牌桶的异步全局带宽限速器。"""

    def __init__(self) -> None:
        self._lock: Optional[asyncio.Lock] = None
        self._next_time = 0.0

    async def acquire(self, n_bytes: int, limit_bps: float) -> None:
        if limit_bps <= 0 or n_bytes <= 0:
            return
        if self._lock is None:
            self._lock = asyncio.Lock()
        delay = 0.0
        async with self._lock:
            now = time.monotonic()
            cost = n_bytes / float(limit_bps)
            base = max(now, self._next_time)
            # 最多允许提前预支 0.35s 突发，防止首包卡顿
            if base - now > 0.35:
                delay = base - now
            self._next_time = base + cost
        if delay > 0:
            await asyncio.sleep(delay)


async def download_file(
    client: Any,
    get_document: Callable[[bool], Awaitable[Any]],
    dest: Path,
    total: int,
    *,
    doc_id: Optional[int],
    parts: int = 4,
    max_retries: int = 5,
    flood: Optional[FloodGate] = None,
    limiter: Optional[RateLimiter] = None,
    get_limit_bps: Optional[Callable[[], float]] = None,
    on_progress: Optional[Callable[[int, int], None]] = None,
    on_detail: Optional[Callable[[str], None]] = None,
) -> Path:
    """把文档下载到 dest。get_document(refresh) 返回当前可用的 Document；refresh=True 时重新拉消息。

    被取消（CancelledError）时保留 .part 与进度，下次调用自动续传。
    """
    flood = flood or FloodGate()
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    meta = dest.with_name(dest.name + ".part.json")

    if total <= 0:
        # 大小未知（极少见）：退回 Telethon 普通下载
        doc = await get_document(False)
        await client.download_media(doc, file=str(part), progress_callback=on_progress)
        os.replace(part, dest)
        return dest

    existing_sz = part.stat().st_size if part.exists() else 0
    need = max(0, total - existing_sz)
    try:
        free_bytes = shutil.disk_usage(dest.parent).free
    except OSError:
        free_bytes = None
    if free_bytes is not None and free_bytes < need + 16 * 1024 * 1024:
        raise UserFacingError(
            f"目标磁盘剩余空间不足（还需约 {M.fmt_bytes(need)}，当前仅剩 {M.fmt_bytes(free_bytes)}）。"
        )

    state = ChunkState.load_or_new(meta, total, doc_id)
    if not part.exists():
        state.done.clear()
    cleanup_empty_on_err = False
    fh = open(part, "r+b" if part.exists() else "w+b")
    try:
        if os.fstat(fh.fileno()).st_size != total:
            fh.truncate(total)
        doc_holder: dict[str, Any] = {"doc": await get_document(False)}
        queue: asyncio.Queue[tuple[int, int]] = asyncio.Queue()
        for run in state.missing_runs():
            queue.put_nowait(run)
        if on_progress:
            on_progress(state.done_bytes, total)
        last_save = [time.monotonic()]
        refresh_lock = asyncio.Lock()
        failures = [0]

        async def refresh_doc() -> None:
            async with refresh_lock:
                doc_holder["doc"] = await get_document(True)

        async def fetch_run(start: int, count: int) -> None:
            idx = start
            stream = client.iter_download(
                doc_holder["doc"],
                offset=start * CHUNK,
                limit=count,
                request_size=CHUNK,
                file_size=total,
            )
            async for data in stream:
                fh.seek(idx * CHUNK)
                fh.write(data)
                state.done.add(idx)
                idx += 1
                failures[0] = 0
                if limiter is not None and get_limit_bps is not None:
                    limit_bps = get_limit_bps()
                    if limit_bps > 0:
                        await limiter.acquire(len(data), limit_bps)
                if on_progress:
                    on_progress(state.done_bytes, total)
                if time.monotonic() - last_save[0] > 2:
                    fh.flush()
                    state.save()
                    last_save[0] = time.monotonic()
                if idx >= start + count:
                    break
            if idx < start + count:
                raise ConnectionError("数据流提前结束")

        async def worker() -> None:
            while True:
                try:
                    start, count = queue.get_nowait()
                except asyncio.QueueEmpty:
                    return
                await flood.wait()
                try:
                    await fetch_run(start, count)
                except te.FloodWaitError as exc:
                    flood.hit(exc.seconds)
                    if on_detail:
                        on_detail(f"Telegram 限流，等待 {exc.seconds} 秒")
                    _requeue(start, count)
                except _FILEREF_ERRORS:
                    await refresh_doc()
                    _requeue(start, count)
                except Exception as exc:  # noqa: BLE001
                    if not is_network_error(exc):
                        raise
                    failures[0] += 1
                    if failures[0] > max_retries * max(1, parts):
                        raise
                    delay = min(30, 2 ** min(failures[0], 5) / max(1, parts) + 1)
                    if on_detail:
                        on_detail(f"网络波动，{delay:.0f} 秒后重试")
                    log.info("分片 %s 网络错误 %r，%.1fs 后重试", start, exc, delay)
                    await asyncio.sleep(delay)
                    _requeue(start, count)

        def _requeue(start: int, count: int) -> None:
            for i in range(start, start + count):
                if i not in state.done:
                    queue.put_nowait((i, start + count - i))
                    return

        n = max(1, min(int(parts), 16))
        workers = [asyncio.ensure_future(worker()) for _ in range(n)]
        try:
            while True:
                done, _ = await asyncio.wait(workers, return_when=asyncio.FIRST_EXCEPTION)
                for w in done:
                    if w.exception():
                        raise w.exception()
                if all(w.done() for w in workers):
                    # 重新入队的单元可能在所有工作协程退出后才出现
                    if not queue.empty():
                        workers = [asyncio.ensure_future(worker()) for _ in range(n)]
                        continue
                    break
        finally:
            for w in workers:
                w.cancel()
            await asyncio.gather(*workers, return_exceptions=True)
            fh.flush()
            state.save()
        if len(state.done) < state.count:
            raise ConnectionError("仍有未完成的分片")
    except asyncio.CancelledError:
        raise
    except Exception:
        if len(state.done) == 0:
            cleanup_empty_on_err = True
        raise
    finally:
        fh.close()
        if cleanup_empty_on_err:
            _remove_partials(dest)
    final, i = dest, 2
    while final.exists():
        final = dest.with_name(f"{dest.stem}_{i}{dest.suffix}")
        i += 1
    os.replace(part, final)
    try:
        meta.unlink(missing_ok=True)
    except OSError:
        pass
    return final


# =====================================================================
# 任务管理
# =====================================================================

class DownloadManager:
    """运行在后台 asyncio 线程里。界面通过 listener 收到任务快照。"""

    def __init__(self, cfg: Config, store: TaskStore, index: DownloadIndex) -> None:
        self.cfg = cfg
        self.store = store
        self.index = index
        self.service: Any = None  # TelegramService，登录后设置
        self.tasks: dict[str, Task] = {t.id: t for t in store.load()}
        self.listeners: list[Callable[[str, Optional[Task]], None]] = []
        self.flood = FloodGate()
        self.limiter = RateLimiter()
        self._running: dict[str, asyncio.Task] = {}
        self._messages: dict[tuple[int, int], Any] = {}
        self._wake: Optional[asyncio.Event] = None
        self._loop_task: Optional[asyncio.Task] = None
        self._last_emit: dict[str, float] = {}
        self._suspending = False
        self._dirty = False

    # ---------- 通知 ----------
    def _emit(self, task: Task, force: bool = True) -> None:
        now = time.monotonic()
        if not force and now - self._last_emit.get(task.id, 0) < 0.25:
            return
        self._last_emit[task.id] = now
        snap = task.copy()
        for cb in list(self.listeners):
            try:
                cb(task.id, snap)
            except Exception:  # noqa: BLE001
                log.exception("listener error")

    def _emit_removed(self, task_id: str) -> None:
        for cb in list(self.listeners):
            cb(task_id, None)

    def _persist(self) -> None:
        try:
            self.store.save(self.tasks.values())
        except OSError as exc:
            log.warning("保存任务列表失败: %s", exc)

    def snapshot(self) -> list[Task]:
        return [t.copy() for t in self.tasks.values()]

    # ---------- 生命周期 ----------
    def start(self) -> None:
        self._wake = asyncio.Event()
        if self._loop_task is None or self._loop_task.done():
            self._loop_task = asyncio.ensure_future(self._scheduler())

    def _kick(self) -> None:
        if self._wake is not None:
            self._wake.set()

    async def _scheduler(self) -> None:
        assert self._wake is not None
        while True:
            self._wake.clear()
            if self.service is not None and not self._suspending:
                cur_acc = getattr(self.service, "account_id", "") or ""
                limit = max(1, min(int(self.cfg.get("max_concurrent") or 2), 8))
                for t in list(self.tasks.values()):
                    if len(self._running) >= limit:
                        break
                    if t.account_id and cur_acc and t.account_id != cur_acc:
                        continue
                    if t.status == STATUS_QUEUED and t.id not in self._running:
                        self._running[t.id] = asyncio.ensure_future(self._run(t))
            try:
                await asyncio.wait_for(self._wake.wait(), timeout=1.0)
            except asyncio.TimeoutError:
                pass

    async def suspend_all(self) -> None:
        """切换账号/退出前：正在下的退回排队（保留进度），稍后继续。"""
        running = list(self._running.items())
        self._suspending = True
        try:
            for _tid, job in running:
                job.cancel()
            if running:
                await asyncio.gather(*(j for _, j in running), return_exceptions=True)
        finally:
            self._suspending = False
        for tid, _ in running:
            t = self.tasks.get(tid)
            if t and t.status in (STATUS_RUNNING, STATUS_QUEUED):
                t.status = STATUS_QUEUED
                t.speed = 0
                t.detail = ""
                self._emit(t)
        self._messages.clear()
        self._persist()

    # ---------- 添加 ----------
    def _new_task(self, **kw: Any) -> Task:
        t = Task(id=uuid.uuid4().hex[:12], **kw)
        self.tasks[t.id] = t
        self._emit(t)
        return t

    def _existing(self, peer_id: int, message_id: int, doc_id: Optional[int]) -> Optional[Task]:
        for t in self.tasks.values():
            if t.peer_id == peer_id and t.message_id == message_id and (doc_id is None or t.document_id in (None, doc_id)):
                return t
        return None

    def add_videos(self, videos: Iterable[M.VideoInfo], chat_title: str, quality: Optional[str] = None, link: str = "") -> list[Task]:
        added: list[Task] = []
        q = quality or self.cfg.get("video_quality")
        acc_id = getattr(self.service, "account_id", "") or str(self.cfg.get("active_account") or "")
        for v in videos:
            if not v.downloadable:
                continue
            chosen = M.pick_quality(v.qualities, q)
            doc_id = chosen.doc_id if chosen else v.primary_doc_id
            old = self._existing(v.peer_id, v.message_id, doc_id)
            if old is not None:
                if old.status in (STATUS_FAILED, STATUS_PAUSED):
                    old.status, old.error, old.detail = STATUS_QUEUED, "", ""
                    if acc_id:
                        old.account_id = acc_id
                    self._emit(old)
                    added.append(old)
                elif old.status in (STATUS_DONE, STATUS_SKIPPED) and not (old.path and Path(old.path).is_file()):
                    old.status, old.done_bytes, old.path, old.error, old.detail = STATUS_QUEUED, 0, "", "", ""
                    if acc_id:
                        old.account_id = acc_id
                    self._emit(old)
                    added.append(old)
                continue
            if v.message is not None:
                self._messages[(v.peer_id, v.message_id)] = v.message
            t = self._new_task(
                peer_id=v.peer_id,
                message_id=v.message_id,
                account_id=acc_id,
                chat_title=chat_title,
                title=v.title,
                link=link,
                quality=q,
                document_id=doc_id,
                total=chosen.size if chosen else v.size,
            )
            added.append(t)
        self._persist()
        self._kick()
        return added

    async def add_links(self, links: list[str], quality: Optional[str] = None) -> tuple[list[Task], list[tuple[str, str]]]:
        """解析链接并入队。返回 (新任务, [(链接, 错误)])。"""
        if self.service is None:
            raise UserFacingError("请先连接 Telegram 账号后再解析链接。")
        added: list[Task] = []
        errors: list[tuple[str, str]] = []
        for link in links:
            try:
                chat_title, videos = await self.service.resolve_link_videos(link)
                if not videos:
                    raise UserFacingError("这条消息里没有视频。")
                ok = [v for v in videos if v.downloadable]
                if not ok:
                    raise UserFacingError(videos[0].note or "这条视频无法下载。")
                added += self.add_videos(ok, chat_title, quality, link=link)
            except Exception as exc:  # noqa: BLE001
                log.info("链接解析失败 %s: %r", link, exc)
                errors.append((link, explain(exc)))
        return added, errors

    # ---------- 控制 ----------
    def pause(self, task_id: str) -> None:
        t = self.tasks.get(task_id)
        if not t:
            return
        job = self._running.get(task_id)
        if job:
            job.cancel()
        if t.status in ACTIVE:
            t.status, t.speed, t.detail = STATUS_PAUSED, 0, ""
            self._emit(t)
            self._persist()

    def resume(self, task_id: str) -> None:
        t = self.tasks.get(task_id)
        if t and t.status in (STATUS_PAUSED, STATUS_FAILED):
            t.status, t.error, t.detail = STATUS_QUEUED, "", ""
            self._emit(t)
            self._persist()
            self._kick()

    def pause_all(self) -> None:
        for tid in list(self.tasks):
            self.pause(tid)

    def resume_all(self) -> None:
        for tid in list(self.tasks):
            self.resume(tid)

    def remove(self, task_id: str, delete_partial: bool = True, delete_file: bool = False) -> None:
        t = self.tasks.pop(task_id, None)
        if t is not None:
            self._messages.pop((t.peer_id, t.message_id), None)
        job = self._running.pop(task_id, None)
        if job:
            job.cancel()
        if t and t.path:
            dest = Path(t.path)
            if delete_file and t.status in (STATUS_DONE, STATUS_SKIPPED):
                try:
                    dest.unlink(missing_ok=True)
                except OSError:
                    pass
                self.index.remove_path(t.path)
            elif delete_partial and t.status not in (STATUS_DONE, STATUS_SKIPPED):
                if job and not job.done():
                    job.add_done_callback(lambda _f, p=dest: _remove_partials(p))
                else:
                    _remove_partials(dest)
        self._emit_removed(task_id)
        self._persist()

    def clear_finished(self) -> None:
        for tid, t in list(self.tasks.items()):
            if t.status in (STATUS_DONE, STATUS_SKIPPED):
                self.tasks.pop(tid)
                self._emit_removed(tid)
        self._persist()

    # ---------- 执行 ----------
    async def _get_message(self, t: Task, refresh: bool) -> Any:
        key = (t.peer_id, t.message_id)
        if not refresh and key in self._messages:
            return self._messages[key]
        msg = await self.service.get_message(t.peer_id, t.message_id)
        self._messages[key] = msg
        return msg

    async def _run(self, t: Task) -> None:
        t.status, t.error, t.detail = STATUS_RUNNING, "", "准备中"
        self._emit(t)
        speed = _Speed()
        try:
            await self.flood.wait()
            msg = await self._get_message(t, False)
            info = M.classify(msg)
            if info is None or not info.downloadable:
                raise UserFacingError((info.note if info else "") or "这条消息里没有可下载的视频。")
            chosen = None
            if t.document_id:
                chosen = next((q for q in info.qualities if q.doc_id == t.document_id), None)
            chosen = chosen or M.pick_quality(info.qualities, t.quality)
            if chosen is None:
                raise UserFacingError("没有可下载的文件。")
            t.document_id, t.total = chosen.doc_id, chosen.size
            if not t.title:
                t.title = info.title

            if self.cfg.get("skip_downloaded"):
                hit = self.index.find(info.doc_ids if not t.document_id else [t.document_id])
                if hit:
                    t.status, t.path, t.done_bytes, t.detail = STATUS_SKIPPED, hit, t.total, ""
                    t.finished = time.time()
                    return

            dest = Path(t.path) if t.path and Path(t.path + ".part").exists() else self._plan_path(t, info, chosen)
            t.path = str(dest)
            self._persist()

            async def get_doc(refresh: bool) -> Any:
                if not refresh:
                    return chosen.document
                fresh = M.classify(await self._get_message(t, True))
                for q in (fresh.qualities if fresh else []):
                    if q.doc_id == t.document_id:
                        return q.document
                raise UserFacingError("文件已不可用（消息可能被删除或修改）。")

            def on_progress(cur: int, total: int) -> None:
                t.done_bytes, t.total = cur, total or t.total
                t.speed = speed.update(cur)
                t.eta = (t.total - cur) / t.speed if t.speed > 0 else 0
                if self.flood.remaining:
                    t.detail = f"Telegram 限流，等待 {self.flood.remaining} 秒"
                elif t.detail and not t.detail.startswith("网络"):
                    t.detail = ""
                self._emit(t, force=False)

            def on_detail(text: str) -> None:
                t.detail = text
                self._emit(t, force=False)

            t.detail = ""
            final = await download_file(
                self.service.client,
                get_doc,
                dest,
                t.total,
                doc_id=t.document_id,
                parts=int(self.cfg.get("parts_per_file") or 4),
                max_retries=int(self.cfg.get("max_retries") or 5),
                flood=self.flood,
                limiter=self.limiter,
                get_limit_bps=lambda: max(0.0, float(self.cfg.get("speed_limit_mbps") or 0)) * 1024 * 1024,
                on_progress=on_progress,
                on_detail=on_detail,
            )
            t.path = str(final)
            t.status, t.done_bytes, t.finished, t.detail = STATUS_DONE, t.total, time.time(), ""
            self.index.record(peer_id=t.peer_id, message_id=t.message_id, document_id=t.document_id, path=t.path, url=t.link)
        except asyncio.CancelledError:
            if self._suspending:
                t.status = STATUS_QUEUED
            elif t.status == STATUS_RUNNING:
                t.status = STATUS_PAUSED
            raise
        except te.FloodWaitError as exc:
            self.flood.hit(exc.seconds)
            t.status, t.detail = STATUS_QUEUED, f"Telegram 限流，等待 {exc.seconds} 秒"
        except StopRequested:
            t.status = STATUS_PAUSED
        except Exception as exc:  # noqa: BLE001
            log.warning("任务失败 %s/%s: %r", t.peer_id, t.message_id, exc)
            t.status, t.error, t.detail = STATUS_FAILED, explain(exc), ""
        finally:
            t.speed = 0
            self._running.pop(t.id, None)
            if t.id in self.tasks:
                if t.status in (STATUS_DONE, STATUS_SKIPPED):
                    self._messages.pop((t.peer_id, t.message_id), None)
                self._emit(t)
                self._persist()
            else:
                self._messages.pop((t.peer_id, t.message_id), None)
            if not self._suspending:
                self._kick()

    def _plan_path(self, t: Task, info: M.VideoInfo, chosen: M.Quality) -> Path:
        base = self.cfg.download_dir
        if self.cfg.get("subfolder_per_chat") and t.chat_title:
            base = base / M.sanitize(t.chat_title, 60)
        name = M.render_name(
            self.cfg.get("name_template"),
            chat=t.chat_title or "chat",
            message_id=t.message_id,
            date=info.date,
            filename=info.filename,
            caption=info.caption,
            quality=chosen.label if len(info.qualities) > 1 else "",
            doc_id=chosen.doc_id,
            ext=M.guess_ext(chosen.document),
        )
        reserved = {str(Path(x.path)).lower() for x in self.tasks.values() if x.path and x.id != t.id}
        return M.unique_path(base, name, reserved)


class _Speed:
    """滑动窗口测速。"""

    def __init__(self, window: float = 3.0) -> None:
        self.window = window
        self.samples: list[tuple[float, int]] = []

    def update(self, cur: int) -> float:
        now = time.monotonic()
        self.samples.append((now, cur))
        while len(self.samples) > 2 and now - self.samples[0][0] > self.window:
            self.samples.pop(0)
        t0, b0 = self.samples[0]
        return (cur - b0) / (now - t0) if now > t0 else 0.0


def _remove_partials(dest: Path) -> None:
    for p in (Path(str(dest) + ".part"), Path(str(dest) + ".part.json")):
        try:
            p.unlink(missing_ok=True)
        except OSError:
            pass
