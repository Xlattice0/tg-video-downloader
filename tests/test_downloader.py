"""分片并发下载引擎、断点续传、断网自动重试测试。"""

from __future__ import annotations

import asyncio
import os
import shutil
import time
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from tgdl.core import media as M
from tgdl.core.config import Config
from tgdl.core.downloader import CHUNK, ChunkState, DownloadManager, RateLimiter, download_file
from tgdl.core.errors import UserFacingError
from tgdl.core.paths import Paths
from tgdl.core.storage import STATUS_DONE, STATUS_QUEUED, DownloadIndex, Task, TaskStore


class FakeClient:
    """模拟 Telethon 的 iter_download(doc, offset=..., limit=..., request_size=CHUNK)。"""

    def __init__(self, payload: bytes, fail_first_n: int = 0, abort_after_chunks: int = 0) -> None:
        self.payload = payload
        self.fail_remaining = fail_first_n
        self.abort_after = abort_after_chunks
        self.emitted = 0

    async def iter_download(self, _doc, *, offset: int = 0, limit: int = 1, request_size: int = CHUNK, **_kw):
        for i in range(limit):
            if self.fail_remaining > 0:
                self.fail_remaining -= 1
                raise ConnectionError("模拟连接闪断")
            pos = offset + i * request_size
            if pos >= len(self.payload):
                break
            await asyncio.sleep(0.002)
            self.emitted += 1
            yield self.payload[pos : pos + request_size]
            if self.abort_after and self.emitted >= self.abort_after:
                raise asyncio.CancelledError()


def test_chunk_state_ranges_and_tail_bytes(tmp_path: Path) -> None:
    total = CHUNK * 3 + 12345  # 4 块，最后一块不满 512KB
    meta = tmp_path / "v.mp4.part.json"
    st = ChunkState(meta, total, doc_id=777)
    assert st.count == 4
    st.done.update({0, 1, 3})
    st.save()

    st2 = ChunkState.load_or_new(meta, total, doc_id=777)
    assert st2.done == {0, 1, 3}
    assert st2.done_bytes == CHUNK * 2 + 12345
    assert st2.missing_runs() == [(2, 1)]


def test_parallel_download_and_true_resume_and_retry(tmp_path: Path) -> None:
    payload = os.urandom(CHUNK * 5 + 77777)  # 6 个分片，约 2.6MB
    dest = tmp_path / "movie.mp4"
    doc = SimpleNamespace(id=4242)

    async def get_doc(_refresh: bool):
        return doc

    # 第一次下载：下完 3 个分片后模拟用户暂停（CancelledError）
    c1 = FakeClient(payload, abort_after_chunks=3)
    try:
        asyncio.run(download_file(c1, get_doc, dest, len(payload), doc_id=4242, parts=2))
    except asyncio.CancelledError:
        pass

    part_file = tmp_path / "movie.mp4.part"
    meta_file = tmp_path / "movie.mp4.part.json"
    assert part_file.is_file() and meta_file.is_file()
    saved_state = ChunkState.load_or_new(meta_file, len(payload), 4242)
    already_done = len(saved_state.done)
    assert 1 <= already_done < 6

    # 第二次续传：同时模拟前 2 次网络闪断自动重试，验证只拉取剩余缺失分片且最终字节 100% 一致
    c2 = FakeClient(payload, fail_first_n=2)
    progress_calls: list[int] = []
    final = asyncio.run(
        download_file(
            c2,
            get_doc,
            dest,
            len(payload),
            doc_id=4242,
            parts=4,
            on_progress=lambda cur, _tot: progress_calls.append(cur),
        )
    )
    assert final == dest
    assert final.read_bytes() == payload
    assert not part_file.exists()
    assert not meta_file.exists()
    assert c2.emitted == 6 - already_done
    assert progress_calls[-1] == len(payload)


def _fake_video_info(peer_id: int, msg_id: int, doc_id: int, payload_size: int) -> M.VideoInfo:
    doc = SimpleNamespace(id=doc_id, mime_type="video/mp4", size=payload_size, attributes=[], thumbs=[])
    return M.VideoInfo(
        peer_id=peer_id,
        message_id=msg_id,
        date=datetime(2026, 6, 1, tzinfo=timezone.utc),
        kind="video",
        caption=f"视频 {msg_id}",
        filename=f"v{msg_id}.mp4",
        duration=10,
        size=payload_size,
        width=1920,
        height=1080,
        qualities=[M.Quality("1080p", 1920, 1080, payload_size, doc)],
        downloadable=True,
        message=SimpleNamespace(
            id=msg_id,
            peer_id=None,
            chat_id=peer_id,
            date=datetime(2026, 6, 1, tzinfo=timezone.utc),
            message=f"视频 {msg_id}",
            media=SimpleNamespace(document=doc, alt_documents=[]),
        ),
    )


def test_suspend_all_keeps_tasks_queued_and_account_isolation(tmp_path: Path) -> None:
    paths = Paths(tmp_path).ensure()
    cfg = Config(paths)
    cfg.set(download_dir=str(tmp_path / "dl"), subfolder_per_chat=False)
    store = TaskStore(paths.tasks)
    index = DownloadIndex(paths.index)
    payload = b"x" * (CHUNK * 2)

    class SlowClient(FakeClient):
        async def iter_download(self, _doc, *, offset: int = 0, limit: int = 1, request_size: int = CHUNK, **_kw):
            await asyncio.sleep(0.25)
            async for chunk in super().iter_download(_doc, offset=offset, limit=limit, request_size=request_size):
                yield chunk

    class SlowService:
        def __init__(self, acc_id: str) -> None:
            self.account_id = acc_id
            self.client = SlowClient(payload)

        async def get_message(self, peer_id: int, message_id: int):
            await asyncio.sleep(0.25)
            return _fake_video_info(peer_id, message_id, 1000 + message_id, len(payload)).message

    async def scenario() -> None:
        mgr = DownloadManager(cfg, store, index)
        mgr.service = SlowService("acc_A")
        mgr.start()
        v1 = _fake_video_info(-1001, 1, 1001, len(payload))
        added = mgr.add_videos([v1], "频道A")
        assert added[0].account_id == "acc_A"
        await asyncio.sleep(0.05)

        # Bug #1：suspend_all 挂起后状态必须保持 queued，而非误变成 paused
        await mgr.suspend_all()
        assert mgr.tasks[added[0].id].status == STATUS_QUEUED

        # Bug #4：切换到账号 B 后，属于账号 A 的任务不能被账号 B 调度抢跑
        mgr.service = SlowService("acc_B")
        mgr._kick()
        await asyncio.sleep(0.1)
        assert mgr.tasks[added[0].id].status == STATUS_QUEUED
        assert len(mgr._running) == 0

    asyncio.run(scenario())


def test_requeue_deleted_file_and_remove_cleans_partials_and_file(tmp_path: Path) -> None:
    paths = Paths(tmp_path).ensure()
    cfg = Config(paths)
    dl_dir = tmp_path / "dl"
    cfg.set(download_dir=str(dl_dir), subfolder_per_chat=False)
    store = TaskStore(paths.tasks)
    index = DownloadIndex(paths.index)
    mgr = DownloadManager(cfg, store, index)
    mgr.service = SimpleNamespace(account_id="acc_1")

    # Bug #3：已完成的视频若磁盘文件被删，再点下载应重新入队而非静默忽略
    saved = dl_dir / "old.mp4"
    saved.parent.mkdir(parents=True, exist_ok=True)
    saved.write_bytes(b"video")
    index.record(peer_id=-1001, message_id=55, document_id=5500, path=str(saved))
    done_task = Task(id="done1", peer_id=-1001, message_id=55, account_id="acc_1", document_id=5500,
                     status=STATUS_DONE, total=5, done_bytes=5, path=str(saved))
    mgr.tasks[done_task.id] = done_task

    v = _fake_video_info(-1001, 55, 5500, 5)
    # 文件还在时不会重复建新任务
    assert mgr.add_videos([v], "频道") == []

    # 文件被删除后再次加入，原任务应自动重置为 queued 并返回
    saved.unlink()
    requeued = mgr.add_videos([v], "频道")
    assert len(requeued) == 1
    assert requeued[0].id == "done1"
    assert requeued[0].status == STATUS_QUEUED

    # delete_file=True 时同步删掉磁盘文件与去重索引
    saved.write_bytes(b"video2")
    index.record(peer_id=-1001, message_id=56, document_id=5600, path=str(saved))
    t2 = Task(id="done2", peer_id=-1001, message_id=56, account_id="acc_1", document_id=5600,
              status=STATUS_DONE, total=6, done_bytes=6, path=str(saved))
    mgr.tasks[t2.id] = t2
    mgr.remove("done2", delete_partial=True, delete_file=True)
    assert not saved.exists()
    assert index.find([5600]) is None

    # Bug #7：正在运行的任务被 remove 时，必须等协程释放句柄后再清理 .part 与 .part.json
    async def test_cancel_cleanup() -> None:
        part_target = dl_dir / "active.mp4"
        Path(str(part_target) + ".part").write_bytes(b"partial")
        Path(str(part_target) + ".part.json").write_text("{}", encoding="utf-8")
        t_run = Task(id="run1", peer_id=-1001, message_id=77, status=STATUS_QUEUED, path=str(part_target))
        mgr.tasks[t_run.id] = t_run

        async def sleeper():
            await asyncio.sleep(10)

        mgr._running[t_run.id] = asyncio.ensure_future(sleeper())
        mgr.remove(t_run.id, delete_partial=True)
        await asyncio.sleep(0.05)
        assert not Path(str(part_target) + ".part").exists()
        assert not Path(str(part_target) + ".part.json").exists()

    asyncio.run(test_cancel_cleanup())


def test_rate_limiter_throttles_bytes() -> None:
    async def run() -> float:
        lim = RateLimiter()
        t0 = time.monotonic()
        # 500KB 限速 1MB/s + 预支 0.35s 窗口，连发 3 次 500KB (~1.5MB) 至少应耗时 > 0.45s
        for _ in range(3):
            await lim.acquire(512 * 1024, 1024 * 1024)
        return time.monotonic() - t0

    elapsed = asyncio.run(run())
    assert elapsed >= 0.40


def test_add_links_requires_service_and_suspend_clears_msg_cache_and_disk_check(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = Paths(tmp_path).ensure()
    cfg = Config(paths)
    store = TaskStore(paths.tasks)
    index = DownloadIndex(paths.index)
    mgr = DownloadManager(cfg, store, index)

    with pytest.raises(UserFacingError, match="请先连接"):
        asyncio.run(mgr.add_links(["https://t.me/telegram/1"]))

    mgr._messages[(-1001, 10)] = object()
    asyncio.run(mgr.suspend_all())
    assert mgr._messages == {}

    monkeypatch.setattr(shutil, "disk_usage", lambda _p: SimpleNamespace(total=100, used=90, free=1024))
    doc = SimpleNamespace(id=999)

    async def get_doc(_r: bool):
        return doc

    with pytest.raises(UserFacingError, match="剩余空间不足"):
        asyncio.run(download_file(FakeClient(b"x"), get_doc, tmp_path / "big.mp4", 50 * 1024 * 1024, doc_id=999))
