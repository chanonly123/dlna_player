"""Build steps shared by the build_*.py scripts."""
import hashlib
import os
import re
import shutil
import subprocess
import sys
import tarfile
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PACKAGING = ROOT / "packaging"
BUILD = ROOT / "build"
DIST = ROOT / "dist"


def step(text: str) -> None:
    print(f"==> {text}", flush=True)


def run(*command, **options) -> str:
    return subprocess.run([str(c) for c in command], check=True, text=True,
                          stdout=subprocess.PIPE, **options).stdout


def app_version() -> str:
    text = (ROOT / "tvcast/__init__.py").read_text()
    return re.search(r'__version__ = "([^"]+)"', text)[1]


def fetch_python(url: str, sha256: str) -> Path:
    archive = BUILD / f"python-{sha256[:12]}.tar.gz"
    if not archive.exists():
        step("Downloading Python")
        partial = archive.with_suffix(".part")
        with urllib.request.urlopen(url) as source, open(partial, "wb") as target:
            shutil.copyfileobj(source, target)
        partial.rename(archive)
    if hashlib.sha256(archive.read_bytes()).hexdigest() != sha256:
        archive.unlink()
        sys.exit("The Python download doesn't match its checksum. It was deleted; try again.")
    return archive


def install_app(home: Path, python_url: str, python_sha256: str) -> Path:
    """Put Python, the dependencies and the app in `home`. Return site-packages."""
    with tarfile.open(fetch_python(python_url, python_sha256)) as archive:
        archive.extractall(home, filter="data")  # creates home/python
    python = python_in(home / "python")
    step("Installing dependencies")
    subprocess.run([python, "-I", "-m", "pip", "install", "--quiet", "--no-deps", "--no-compile",
                    "--only-binary=:all:", "--require-hashes", "--disable-pip-version-check",
                    "--no-warn-script-location",
                    "--cache-dir", BUILD / "pip", "-r", PACKAGING / "requirements.lock"],
                   check=True)
    site = site_packages(home / "python")
    shutil.copytree(ROOT / "tvcast", site / "tvcast",
                    ignore=shutil.ignore_patterns("__pycache__"))
    return site


def python_in(prefix: Path) -> Path:
    return prefix / ("python.exe" if sys.platform == "win32" else "bin/python3")


def site_packages(prefix: Path) -> Path:
    if sys.platform == "win32":
        return prefix / "Lib/site-packages"
    return next((prefix / "lib").glob("python3.*/site-packages"))


def remove(*paths: Path) -> None:
    for path in paths:
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(path)
        else:
            path.unlink(missing_ok=True)


def prune_python(prefix: Path, site: Path) -> None:
    library = site.parent
    remove(prefix / "include", prefix / "share", library / "idlelib", library / "tkinter",
           library / "turtledemo", library / "ensurepip", library / "test",
           *site.glob("pip*"), *library.glob("lib-dynload/_tkinter*"),
           *library.glob("config-3*"),
           *(p for pattern in ("tcl*", "tk*", "itcl*", "thread*", "libtcl*", "libtk*", "pkgconfig")
             for p in (prefix / "lib").glob(pattern)))
    remove(*(p for p in (prefix / "bin").iterdir() if not re.fullmatch(r"python3(\.\d+)?", p.name)))


def check_engine(python: Path) -> None:
    """Open the window and convert a video, using only what is in the bundle."""
    code = ("import asyncio, tempfile; from pathlib import Path\n"
            "from PySide6.QtWidgets import QApplication\n"
            "from PySide6.QtGui import QImageReader\n"
            "import tvcast.__main__ as m\n"
            "from tvcast.media.ffmpeg import Ffmpeg, find_ffmpeg\n"
            "app = QApplication([])\n"
            "m.MainWindow(m.DeviceBar(), m.PlayerPanel(), m.PlaylistPanel()).show()\n"
            "app.processEvents()\n"
            "assert b'jpeg' in QImageReader.supportedImageFormats(), 'no JPEG support'\n"
            "assert 'site-packages' in find_ffmpeg(), 'ffmpeg is not bundled'\n"
            "async def engine():\n"
            "    e = await m.build_engine(Path(tempfile.mkdtemp())); await e.close()\n"
            "asyncio.run(engine())\n"
            "asyncio.run(Ffmpeg(find_ffmpeg()).run(['-f', 'lavfi', '-i', 'testsrc=d=1',"
            " '-c:v', 'libx264', '-f', 'null', '-']))\n")
    if sys.platform == "win32":
        system = os.environ["SYSTEMROOT"]
        environment = {"SYSTEMROOT": system, "PATH": rf"{system}\System32;{system}",
                       "USERPROFILE": os.environ["USERPROFILE"], "TEMP": os.environ["TEMP"],
                       "TMP": os.environ["TEMP"]}
    else:
        environment = {"PATH": "/usr/bin:/bin", "HOME": os.environ.get("HOME", "/")}
    environment["QT_QPA_PLATFORM"] = "offscreen"
    subprocess.run([python, "-I", "-B", "-c", code], check=True, env=environment)
