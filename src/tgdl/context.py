"""界面与后台 asyncio 线程之间的桥，以及全局应用上下文。

Telethon 和下载引擎都跑在独立线程的事件循环里，界面线程永远不被网络或解密阻塞。
"""

from __future__ import annotations

import asyncio
import inspect
import logging
import threading
from concurrent.futures import Future
from typing import Any, Callable, Optional

from PySide6.QtCore import QObject, Signal

from tgdl.core.config import Config, migrate_v1
from tgdl.core.downloader import DownloadManager
from tgdl.core.errors import explain
from tgdl.core.paths import Paths
from tgdl.core.storage import DownloadIndex, Task, TaskStore
from tgdl.core.tg_client import Accounts, TelegramService

log = logging.getLogger(__name__)


class AsyncBridge(QObject):
    _deliver = Signal(object, object)  # (callback, value)

    def __init__(self) -> None:
        super().__init__()
        self.loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._run, name="tg-async", daemon=True)
        self._deliver.connect(self._on_deliver)
        self._thread.start()

    def _run(self) -> None:
        asyncio.set_event_loop(self.loop)
        self.loop.run_forever()

    @staticmethod
    def _on_deliver(cb: Callable, value: Any) -> None:
        try:
            cb(value)
        except Exception:  # noqa: BLE001
            log.exception("界面回调出错")

    def run(
        self,
        job: Any,
        ok: Optional[Callable[[Any], None]] = None,
        err: Optional[Callable[[str, BaseException], None]] = None,
    ) -> Future:
        """job 可以是协程、协程函数或普通函数（在循环线程里调用）。ok/err 在界面线程执行。"""

        async def wrapper() -> Any:
            if inspect.iscoroutine(job):
                return await job
            res = job()
            if inspect.isawaitable(res):
                res = await res
            return res

        fut = asyncio.run_coroutine_threadsafe(wrapper(), self.loop)

        def done(f: Future) -> None:
            if f.cancelled():
                return
            exc = f.exception()
            if exc is not None:
                if not isinstance(exc, asyncio.CancelledError):
                    log.debug("后台任务出错: %r", exc)
                if err is not None:
                    self._deliver.emit(lambda e: err(explain(e), e), exc)
            elif ok is not None:
                self._deliver.emit(ok, f.result())

        fut.add_done_callback(done)
        return fut

    def run_blocking(
        self,
        fn: Callable[..., Any],
        *args: Any,
        ok: Optional[Callable[[Any], None]] = None,
        err: Optional[Callable[[str, BaseException], None]] = None,
    ) -> Future:
        """在独立线程池执行同步阻塞函数（如 socket 测速、磁盘清理），不阻塞 asyncio 下载循环。"""

        async def _in_thread() -> Any:
            return await self.loop.run_in_executor(None, lambda: fn(*args))

        return self.run(_in_thread(), ok=ok, err=err)

    def call(self, fn: Callable, *args: Any) -> None:
        """在循环线程里执行一个同步函数（不关心结果）。"""
        self.loop.call_soon_threadsafe(fn, *args)

    def stop(self, timeout: float = 5.0) -> None:
        self.loop.call_soon_threadsafe(self.loop.stop)
        self._thread.join(timeout)


class AppContext(QObject):
    """全局状态：配置、账号、当前 Telegram 会话、下载管理器。"""

    task_changed = Signal(str, object)  # task_id, Task 或 None（已删除）
    session_changed = Signal()  # 登录/切换/退出

    def __init__(self, paths: Optional[Paths] = None) -> None:
        super().__init__()
        self.paths = (paths or Paths()).ensure()
        self.cfg = Config(self.paths)
        self.migrated = migrate_v1(self.paths, self.cfg)
        self.accounts = Accounts(self.cfg)
        self.index = DownloadIndex(self.paths.index)
        self.bridge = AsyncBridge()
        self.manager = DownloadManager(self.cfg, TaskStore(self.paths.tasks), self.index)
        self.manager.listeners.append(lambda tid, t: self.task_changed.emit(tid, t))
        self.service: Optional[TelegramService] = None
        self._session_lock: Optional[asyncio.Lock] = None
        self.bridge.call(self.manager.start)

    def _get_session_lock(self) -> asyncio.Lock:
        if self._session_lock is None:
            self._session_lock = asyncio.Lock()
        return self._session_lock

    @property
    def logged_in(self) -> bool:
        return self.service is not None and self.service.me is not None

    # ---------- 会话 ----------
    async def open_account(self, account_id: str) -> TelegramService:
        """建立指定账号的连接（不要求已登录）。串行加锁防 SQLite 会话锁死与并发竞态。"""
        async with self._get_session_lock():
            await self._close_session_unlocked()
            svc = TelegramService(self.cfg, self.paths, account_id)
            try:
                await svc.connect()
                authorized = await svc.is_authorized()
            except BaseException:
                await svc.disconnect()
                raise
            self.service = svc
            if authorized:
                self.accounts.upsert(account_id, svc.me)
                self.manager.service = svc
                self.manager._kick()
            return svc

    async def _close_session_unlocked(self) -> None:
        await self.manager.suspend_all()
        self.manager.service = None
        if self.service is not None:
            await self.service.disconnect()
        self.service = None

    async def close_session(self) -> None:
        async with self._get_session_lock():
            await self._close_session_unlocked()

    def on_login_success(self, svc: TelegramService, phone: str = "") -> None:
        """登录成功（在循环线程中调用）。"""
        self.accounts.upsert(svc.account_id, svc.me, phone)
        self.service = svc
        self.manager.service = svc
        self.manager._kick()

    async def logout_current(self) -> None:
        async with self._get_session_lock():
            svc = self.service
            if svc is None:
                return
            await self.manager.suspend_all()
            self.manager.service = None
            await svc.logout()
            self.accounts.remove(svc.account_id)
            for suffix in (".session", ".session-journal"):
                try:
                    (self.paths.accounts / f"{svc.account_id}{suffix}").unlink(missing_ok=True)
                except OSError:
                    pass
            self.service = None

    def tasks(self) -> list[Task]:
        return self.manager.snapshot()

    def shutdown(self) -> None:
        fut = self.bridge.run(self.close_session())
        try:
            fut.result(timeout=6)
        except Exception:  # noqa: BLE001
            pass
        self.bridge.stop()
