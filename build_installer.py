"""构建 Windows 安装包（先打包 PyInstaller 目录版，再用 Inno Setup 6 生成 Setup.exe）。"""

from __future__ import annotations

import os
import subprocess
import sys
import urllib.request
from pathlib import Path
from shutil import which

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))
from tgdl import APP_VERSION  # noqa: E402

ISS = ROOT / "installer" / "setup.iss"
DIST_SETUP = ROOT / "dist" / f"TGVideoDownloader-Setup-{APP_VERSION}.exe"
INNO_INSTALLER = ROOT / "build" / "innosetup-install.exe"
INNO_URL = "https://files.jrsoftware.org/is/6/innosetup-6.5.4.exe"

ISCC_CANDIDATES = [
    Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Inno Setup 6" / "ISCC.exe",
    Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Inno Setup 6" / "ISCC.exe",
    Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Inno Setup 6" / "ISCC.exe",
]


def run(cmd: list[str]) -> None:
    print("+", " ".join(cmd), flush=True)
    subprocess.check_call(cmd, cwd=str(ROOT))


def find_iscc() -> Path | None:
    for p in ISCC_CANDIDATES:
        if p and p.is_file():
            return p
    found = which("ISCC") or which("iscc")
    return Path(found) if found else None


def install_inno_setup() -> None:
    INNO_INSTALLER.parent.mkdir(parents=True, exist_ok=True)
    if not INNO_INSTALLER.is_file():
        print(f"Downloading Inno Setup from {INNO_URL} ...", flush=True)
        urllib.request.urlretrieve(INNO_URL, INNO_INSTALLER)
    run([str(INNO_INSTALLER), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/SP-"])


def main() -> int:
    run([sys.executable, str(ROOT / "build_windows.py")])
    iscc = find_iscc()
    if iscc is None:
        install_inno_setup()
        iscc = find_iscc()
    if iscc is None:
        raise SystemExit("未找到 Inno Setup 6 (ISCC.exe)。")
    run([str(iscc), f"/DMyAppVersion={APP_VERSION}", str(ISS)])
    if not DIST_SETUP.is_file():
        raise SystemExit(f"未生成安装包：{DIST_SETUP}")
    print(f"OK: {DIST_SETUP} ({DIST_SETUP.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
