"""v1 数据平滑迁移、多账号管理、跨目录去重索引与任务持久化测试。"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from tgdl.core.config import API_PRESETS, Config, migrate_v1
from tgdl.core.paths import Paths
from tgdl.core.storage import (
    STATUS_QUEUED,
    STATUS_RUNNING,
    DownloadIndex,
    Task,
    TaskStore,
    cache_usage_bytes,
    clear_cache_dirs,
    prune_cache_dir,
)
from tgdl.core.tg_client import Accounts, normalize_phone


def test_migrate_from_v1_preserves_old_files(tmp_path: Path) -> None:
    paths = Paths(tmp_path).ensure()
    paths.legacy_config.write_text(
        json.dumps({
            "api_id": "123456",
            "api_hash": "abcdef0123456789abcdef0123456789",
            "proxy_type": "socks5",
            "proxy_host": "127.0.0.1",
            "proxy_port": 7891,
            "last_save_folder": str(tmp_path / "my_videos"),
            "video_quality": "1080",
        }),
        encoding="utf-8",
    )
    paths.legacy_session.write_bytes(b"SQLite format 3\x00dummy-session-bytes")

    cfg = Config(paths)
    migrated = migrate_v1(paths, cfg)
    assert {"API 凭据", "代理设置", "保存目录", "登录会话"} <= set(migrated)
    assert cfg.has_api
    assert cfg.has_custom_api
    assert cfg.api_mode == "custom"
    assert cfg.effective_api()["api_id"] == 123456
    assert cfg.get("proxy_type") == "socks5"
    assert cfg.get("proxy_port") == 7891
    assert cfg.get("video_quality") == "1080"
    assert (paths.accounts / "acc_v1.session").is_file()
    # 旧版文件保持原样不被破坏
    assert paths.legacy_session.is_file()
    # 二次调用幂等
    assert migrate_v1(paths, cfg) == []


def test_multi_account_switch_and_dedup(tmp_path: Path) -> None:
    cfg = Config(Paths(tmp_path).ensure())
    accs = Accounts(cfg)

    a1 = accs.new_id()
    accs.upsert(a1, SimpleNamespace(id=1001, username="alice", first_name="Alice", last_name=""), "+8613800000001")
    a2 = accs.new_id()
    accs.upsert(a2, SimpleNamespace(id=1002, username="", first_name="Bob", last_name="Lee"), "+8613800000002")
    assert len(accs.all()) == 2
    assert accs.active == a2

    accs.set_active(a1)
    assert accs.active == a1

    # 同一个 Telegram user_id 用新会话重新登录时应合并而不产生重复账号
    a3 = accs.new_id()
    accs.upsert(a3, SimpleNamespace(id=1001, username="alice_new", first_name="Alice", last_name=""))
    assert len(accs.all()) == 2
    assert {a["label"] for a in accs.all()} == {"@alice_new", "Bob Lee"}

    accs.remove(a3)
    assert len(accs.all()) == 1
    assert accs.active == a2


def test_download_index_cross_folder_dedup_and_deleted_file(tmp_path: Path) -> None:
    idx_file = tmp_path / "downloads_index.json"
    idx = DownloadIndex(idx_file)
    saved = tmp_path / "sub" / "v.mp4"
    saved.parent.mkdir()
    saved.write_bytes(b"video")

    idx.record(peer_id=-1001, message_id=10, document_id=999888, path=str(saved))
    # 重新加载，按 document_id 跨对话查找仍能命中
    idx2 = DownloadIndex(idx_file)
    assert idx2.find([999888]) == str(saved)

    # 用户把磁盘上的文件删掉后，自动不再算已下载
    saved.unlink()
    assert idx2.find([999888], peer_id=-1001, message_id=10) is None


def test_task_store_recovers_running_as_queued(tmp_path: Path) -> None:
    store = TaskStore(tmp_path / "tasks_v2.json")
    t = Task(id="t1", peer_id=-1001, message_id=42, title="测试", status=STATUS_RUNNING, total=1000, done_bytes=500)
    store.save([t])
    loaded = store.load()
    assert len(loaded) == 1
    assert loaded[0].status == STATUS_QUEUED
    assert loaded[0].done_bytes == 500


def test_normalize_phone() -> None:
    assert normalize_phone("138 1234 5678") == "+8613812345678"
    assert normalize_phone("+1 (415) 555-0199") == "+14155550199"


def test_cache_usage_clear_and_lru_prune(tmp_path: Path) -> None:
    import os

    d = tmp_path / "thumbs"
    d.mkdir()
    f1 = d / "old.jpg"
    f2 = d / "mid.jpg"
    f3 = d / "new.jpg"
    f1.write_bytes(b"1" * 100)
    f2.write_bytes(b"2" * 100)
    f3.write_bytes(b"3" * 100)
    os.utime(f1, (1000, 1000))
    os.utime(f2, (2000, 2000))
    os.utime(f3, (3000, 3000))

    assert cache_usage_bytes([d]) == 300
    # 超过 250B 上限，按 LRU 从最旧文件删到 80%（<=200B）
    prune_cache_dir(d, 250)
    assert not f1.exists()
    assert f3.exists()
    assert cache_usage_bytes([d]) <= 200

    freed = clear_cache_dirs([d])
    assert freed > 0
    assert cache_usage_bytes([d]) == 0


def test_builtin_api_presets_and_custom_override(tmp_path: Path) -> None:
    paths = Paths(tmp_path).ensure()
    cfg = Config(paths)

    # 全新配置默认使用方案 B（Telegram Desktop 内置公开凭据），免填即可扫码登录
    assert cfg.api_mode == "tdesktop"
    assert cfg.has_api is True
    assert cfg.has_custom_api is False
    eff = cfg.effective_api()
    assert eff["mode"] == "tdesktop"
    assert eff["api_id"] == int(API_PRESETS["tdesktop"]["api_id"])
    assert eff["api_hash"] == API_PRESETS["tdesktop"]["api_hash"]

    # 切换备选内置预设
    cfg.set(api_mode="tandroid")
    assert cfg.effective_api()["api_id"] == int(API_PRESETS["tandroid"]["api_id"])
    cfg.set(api_mode="tmacos")
    assert cfg.effective_api()["api_id"] == int(API_PRESETS["tmacos"]["api_id"])

    # 切换为自定义模式但未填凭据时，has_api 为 False
    cfg.set(api_mode="custom", api_id="", api_hash="")
    assert cfg.has_api is False
    assert cfg.has_custom_api is False

    # 填入有效个人凭据后生效
    cfg.set(api_mode="custom", api_id="987654", api_hash="0123456789abcdef0123456789abcdef")
    assert cfg.has_api is True
    assert cfg.has_custom_api is True
    eff_c = cfg.effective_api()
    assert eff_c["mode"] == "custom"
    assert eff_c["api_id"] == 987654
    assert eff_c["api_hash"] == "0123456789abcdef0123456789abcdef"

    # 兼容旧版 config_v2.json（无 api_mode 字段但已填个人凭据）
    paths2 = Paths(tmp_path / "legacy_v2").ensure()
    paths2.config.write_text(
        json.dumps({"api_id": "24680", "api_hash": "fedcba9876543210fedcba9876543210"}),
        encoding="utf-8",
    )
    cfg2 = Config(paths2)
    assert cfg2.api_mode == "custom"
    assert cfg2.effective_api()["api_id"] == 24680

    # 损坏的 custom api_id（非数字）不应抛 ValueError
    cfg2.set(api_mode="custom", api_id="not_a_number", api_hash="fedcba9876543210fedcba9876543210")
    assert cfg2.has_api is False
    assert cfg2.effective_api()["api_id"] == 0


def test_thumb_cache_prunes_thumbs_dir_not_avatars(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import asyncio
    from tgdl.core import media as M
    from tgdl.core import tg_client

    paths = Paths(tmp_path).ensure()
    cfg = Config(paths)
    cfg.set(thumb_cache_max_mb=1)

    pruned: list[tuple[Path, int]] = []
    monkeypatch.setattr(tg_client, "prune_cache_dir", lambda d, limit: pruned.append((d, limit)))
    monkeypatch.setattr(M, "best_thumb", lambda _msg: (object(), object()))

    class _DummyClient:
        async def download_media(self, *_a, **_kw) -> bytes:
            return b"jpeg-bytes"

    svc = object.__new__(tg_client.TelegramService)
    svc.cfg = cfg
    svc.paths = paths
    svc.client = _DummyClient()
    svc._thumb_sem = asyncio.Semaphore(4)
    svc._thumb_writes = 39

    info = SimpleNamespace(primary_doc_id=999, peer_id=1, message_id=2, message=object())
    out = asyncio.run(svc.thumb(info))
    assert out == b"jpeg-bytes"
    assert pruned == [(paths.thumbs, 1 * 1024 * 1024)]
