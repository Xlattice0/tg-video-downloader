"""云更新模块单元测试：版本解析比对、发布资产匹配、防 Zip Slip 解压、便携版升级脚本、流式下载与取消清理。"""

from __future__ import annotations

import io
import threading
import zipfile
from pathlib import Path

import pytest

from tgdl.core import updater


class _FakeHeaders(dict):
    def get(self, key: str, default=None):  # noqa: D401
        for k, v in self.items():
            if k.lower() == key.lower():
                return v
        return default


class _FakeResponse:
    def __init__(self, payload: bytes, status: int = 200, chunk_size: int = 4) -> None:
        self.status = status
        self._buf = io.BytesIO(payload)
        self._chunk = chunk_size
        self._headers = _FakeHeaders({"Content-Length": str(len(payload))})

    def getheader(self, name: str, default=None):
        return self._headers.get(name, default)

    def read(self, n: int = -1) -> bytes:
        if n <= 0:
            return self._buf.read()
        return self._buf.read(min(n, self._chunk))


class _FakeConn:
    def __init__(self) -> None:
        self.closed = False

    def close(self) -> None:
        self.closed = True


def test_version_parsing_and_comparison() -> None:
    assert updater.parse_version("2.0.0") == (2, 0, 0, 1, 0)
    assert updater.parse_version("v2.0.1") > updater.parse_version("2.0.0")
    assert updater.is_newer("v2.0.1", "2.0.0") is True
    assert updater.is_newer("2.1.0", "2.0.9") is True
    assert updater.is_newer("v2.0.0", "2.0.0") is False
    assert updater.is_newer("2.0.0-beta.1", "2.0.0") is False
    assert updater.is_newer("2.0.0", "2.0.0-beta.2") is True
    assert updater.is_newer("invalid-tag", "2.0.0") is False


def test_select_release_asset_by_mode() -> None:
    assets = [
        {"name": "TGVideoDownloader-Portable-2.1.0.zip", "browser_download_url": "https://example.com/portable.zip", "size": 200},
        {"name": "TGVideoDownloader-Setup-2.1.0.exe", "browser_download_url": "https://example.com/setup.exe", "size": 100},
    ]

    name_i, url_i, sz_i, kind_i = updater.select_release_asset(assets, "installed")
    assert (name_i, kind_i, sz_i) == ("TGVideoDownloader-Setup-2.1.0.exe", "installer", 100)
    assert url_i.endswith("setup.exe")

    name_p, url_p, sz_p, kind_p = updater.select_release_asset(assets, "portable")
    assert (name_p, kind_p, sz_p) == ("TGVideoDownloader-Portable-2.1.0.zip", "portable", 200)
    assert url_p.endswith("portable.zip")

    name_s, _url_s, _sz_s, kind_s = updater.select_release_asset(assets, "source")
    assert (name_s, kind_s) == ("TGVideoDownloader-Setup-2.1.0.exe", "installer")

    assert updater.select_release_asset([], "installed") == ("", "", 0, "none")


def test_safe_extract_zip_and_zip_slip_guard(tmp_path: Path) -> None:
    good_zip = tmp_path / "good.zip"
    with zipfile.ZipFile(good_zip, "w") as zf:
        zf.writestr("TGVideoDownloader/TGVideoDownloader.exe", b"exe-bytes")
        zf.writestr("TGVideoDownloader/data/ignore.txt", b"data")

    content_dir = updater.safe_extract_zip(good_zip, tmp_path / "staging")
    assert (content_dir / "TGVideoDownloader.exe").read_bytes() == b"exe-bytes"

    bad_zip = tmp_path / "evil.zip"
    with zipfile.ZipFile(bad_zip, "w") as zf:
        zf.writestr("../../evil.txt", b"boom")

    with pytest.raises(RuntimeError, match="不安全路径"):
        updater.safe_extract_zip(bad_zip, tmp_path / "staging_bad")


def test_build_portable_updater_script(tmp_path: Path) -> None:
    script = updater.build_portable_updater_script(
        4321,
        tmp_path / "staging",
        tmp_path / "app_dir",
        "TGVideoDownloader.exe",
    )
    assert "chcp 65001 >nul" in script
    assert "PID=4321" in script
    assert '/XD "data" "downloads"' in script
    assert '/XF "portable.dat"' in script
    assert "TGVideoDownloader.exe" in script
    assert 'del "%~f0"' in script


def test_installer_iss_supports_version_override_and_autolaunch() -> None:
    iss = (Path(__file__).resolve().parents[1] / "installer" / "setup.iss").read_text(encoding="utf-8")
    assert "#ifndef MyAppVersion" in iss
    assert "DisableDirPage=no" in iss
    assert "ShouldAutoLaunch" in iss
    assert "LAUNCHAPP" in iss


def test_download_release_asset_progress_and_cancel(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    payload = b"0123456789ABCDEF"
    info = updater.ReleaseInfo(
        version="2.1.0",
        tag="v2.1.0",
        name="Release 2.1.0",
        notes="Fixes",
        html_url="https://github.com/Xlattice0/tg-video-downloader/releases/tag/v2.1.0",
        asset_name="TGVideoDownloader-Setup-2.1.0.exe",
        asset_url="https://github.com/Xlattice0/tg-video-downloader/releases/download/v2.1.0/Setup.exe",
        asset_size=len(payload),
        asset_kind="installer",
        has_update=True,
    )

    conns: list[_FakeConn] = []

    def fake_open(*_args, **_kwargs):
        c = _FakeConn()
        conns.append(c)
        return c, _FakeResponse(payload)

    monkeypatch.setattr(updater, "_open_https_response", fake_open)
    seen: list[tuple[int, int]] = []
    out = updater.download_release_asset(info, tmp_path, {}, on_progress=lambda d, t: seen.append((d, t)))
    assert out == tmp_path / info.asset_name
    assert out.read_bytes() == payload
    assert seen[-1] == (len(payload), len(payload))
    assert not (tmp_path / f"{info.asset_name}.part").exists()
    assert conns[-1].closed is True

    # 取消下载应立即中止并清理 .part
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(RuntimeError, match="已取消"):
        updater.download_release_asset(info, tmp_path, {}, cancel_event=cancel)
    assert not (tmp_path / f"{info.asset_name}.part").exists()


def test_updater_security_guards(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # 1. 禁止明文 HTTP 地址与 HTTPS -> HTTP 降级重定向
    with pytest.raises(RuntimeError, match="非 HTTPS"):
        updater._open_https_response("http://example.com/setup.exe", {}, {})

    class _DowngradeConn:
        def __init__(self, *_a, **_kw) -> None:
            self.closed = False

        def request(self, *_a, **_kw) -> None:
            pass

        def getresponse(self):
            class _Resp:
                status = 302

                def getheader(self, name: str, default=None):
                    return "http://evil.example.com/setup.exe" if name.lower() == "location" else default

                def read(self) -> bytes:
                    return b""

            return _Resp()

        def close(self) -> None:
            self.closed = True

    monkeypatch.setattr(updater, "_ProxiedHTTPSConnection", _DowngradeConn)
    with pytest.raises(RuntimeError, match="非 HTTPS"):
        updater._open_https_response("https://github.com/Xlattice0/tg-video-downloader/releases/latest", {}, {})

    # 2. 禁止 Release 资产文件名路径穿越
    for bad_name in ("../evil.exe", r"..\evil.exe", "sub/evil.exe", "C:evil.exe", ".."):
        bad_info = updater.ReleaseInfo(
            version="2.0.2",
            tag="v2.0.2",
            name="Bad",
            notes="",
            html_url="https://github.com/Xlattice0/tg-video-downloader",
            asset_name=bad_name,
            asset_url="https://github.com/Xlattice0/tg-video-downloader/releases/download/v2.0.2/a.exe",
            asset_size=10,
            asset_kind="installer",
            has_update=True,
        )
        with pytest.raises(RuntimeError, match="不安全路径"):
            updater.download_release_asset(bad_info, tmp_path, {})

    # 3. 便携版升级脚本转义 % 字符并拒绝非法引号/换行
    pct_dir = tmp_path / "100%safe"
    script = updater.build_portable_updater_script(1234, pct_dir / "stage", pct_dir / "app", "TGVideoDownloader.exe")
    assert "100%%safe" in script
    with pytest.raises(ValueError, match="非法字符"):
        updater.build_portable_updater_script(1234, tmp_path / 'bad"dir', tmp_path / "app", "TGVideoDownloader.exe")
    with pytest.raises(ValueError, match="非法字符"):
        updater.build_portable_updater_script(1234, tmp_path / "bad\ndir", tmp_path / "app", "TGVideoDownloader.exe")


def test_fetch_latest_release_detects_force_update(monkeypatch: pytest.MonkeyPatch) -> None:
    import json

    payload = json.dumps({
        "tag_name": "v2.0.2",
        "name": "v2.0.2 [强制更新]",
        "body": "安全修复版本",
        "html_url": "https://github.com/Xlattice0/tg-video-downloader/releases/tag/v2.0.2",
        "assets": [
            {
                "name": "TGVideoDownloader-Setup-2.0.2.exe",
                "browser_download_url": "https://github.com/Xlattice0/tg-video-downloader/releases/download/v2.0.2/Setup.exe",
                "size": 12345,
            }
        ],
    }).encode("utf-8")

    monkeypatch.setattr(updater, "_open_https_response", lambda *_a, **_kw: (_FakeConn(), _FakeResponse(payload)))
    info = updater.fetch_latest_release("Xlattice0/tg-video-downloader", {}, current_version="2.0.0", mode="installed")
    assert info.has_update is True
    assert info.force_update is True
