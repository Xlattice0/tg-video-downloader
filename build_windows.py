"""打包 Windows 目录版与便携压缩包（PyInstaller）。"""

from __future__ import annotations

import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SRC = ROOT / "src"
sys.path.insert(0, str(SRC))
from tgdl import APP_VERSION  # noqa: E402

SPEC = ROOT / "tg-video-downloader.spec"
DIST_DIR = ROOT / "dist" / "TGVideoDownloader"
DIST_EXE = DIST_DIR / "TGVideoDownloader.exe"
PORTABLE_ZIP = ROOT / "dist" / f"TGVideoDownloader-Portable-{APP_VERSION}.zip"


def ensure_pyinstaller() -> None:
    try:
        import PyInstaller  # noqa: F401
    except ImportError:
        subprocess.check_call([sys.executable, "-m", "pip", "install", "pyinstaller>=6.0"])


def make_portable_zip() -> None:
    with zipfile.ZipFile(PORTABLE_ZIP, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for file in DIST_DIR.rglob("*"):
            if file.is_file():
                arc = Path("TGVideoDownloader") / file.relative_to(DIST_DIR)
                zf.write(file, str(arc))
        portable_dat = ROOT / "installer" / "portable.dat"
        zf.writestr("TGVideoDownloader/portable.dat", portable_dat.read_text(encoding="utf-8") if portable_dat.is_file() else "portable=1\n")


def main() -> int:
    ensure_pyinstaller()
    if DIST_DIR.exists():
        shutil.rmtree(DIST_DIR)
    subprocess.check_call([sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", str(SPEC)], cwd=str(ROOT))
    if not DIST_EXE.is_file():
        raise SystemExit(f"打包失败：未生成 {DIST_EXE}")
    make_portable_zip()
    print(f"OK: {DIST_EXE}")
    print(f"OK: {PORTABLE_ZIP}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
