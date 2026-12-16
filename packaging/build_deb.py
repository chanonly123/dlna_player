#!/usr/bin/env python3
"""Build a standalone .deb with its own Python, Qt and ffmpeg.

    python3 packaging/build_deb.py

Needs only Python 3 and dpkg-deb. The result is dist/tvcast_VERSION_amd64.deb and works
on Ubuntu 22.04 and newer, whatever Ubuntu version this runs on. Downloads are kept in
build/. Update PYTHON_* and requirements.lock together (see docs/PACKAGING.md).
"""
import argparse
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

PYTHON_URL = ("https://github.com/astral-sh/python-build-standalone/releases/download/20261211/"
              "cpython-3.14.11%2B20261211-x86_64-unknown-linux-gnu-install_only_stripped.tar.gz")
PYTHON_SHA256 = "aaa35bdf0d0e1319bebdeb87b480c990ad47aecf3d76ac20bcfcb4f482907aaa"

# Libraries Qt and ffmpeg expect from the system
DEPENDS = [
    "libc6 (>= 2.34)", "libstdc++6", "libgcc-s1", "libatomic1", "zlib1g",
    "libglib2.0-0t64 | libglib2.0-0", "libdbus-1-3", "libfontconfig1", "libfreetype6",
    "libegl1", "libgl1", "libxkbcommon0", "libx11-6", "libxcb1",
    "libwayland-client0", "libwayland-cursor0", "libwayland-egl1",
]
# Needed only in X11 sessions. Some are in "universe", which isn't always enabled, and
# the app works on Wayland without them, so they must not block installation.
RECOMMENDS = [
    "libx11-xcb1", "libxkbcommon-x11-0", "libxcb-cursor0", "libxcb-icccm4", "libxcb-image0",
    "libxcb-keysyms1", "libxcb-randr0", "libxcb-render0", "libxcb-render-util0",
    "libxcb-shape0", "libxcb-shm0", "libxcb-sync1", "libxcb-util1", "libxcb-xfixes0",
    "libxcb-xkb1",
]

# Everything else in PySide6 is removed
QT_MODULES = {"QtCore", "QtGui", "QtWidgets"}
QT_LIBRARIES = {"Core", "Gui", "Widgets", "DBus", "Svg", "OpenGL", "XcbQpa", "WaylandClient"}
QT_PLUGINS = {"iconengines", "imageformats", "platforminputcontexts", "platforms",
              "platformthemes", "wayland-decoration-client", "wayland-graphics-integration-client",
              "wayland-shell-integration", "xcbglintegrations"}

LAUNCHER = """#!/bin/sh
# -I ignores the user's own Python packages and settings
exec /usr/lib/tvcast/python/bin/python3 -I -m tvcast "$@"
"""


def step(text: str) -> None:
    print(f"==> {text}", flush=True)


def run(*command, **options) -> str:
    return subprocess.run([str(c) for c in command], check=True, text=True,
                          stdout=subprocess.PIPE, **options).stdout


def app_version() -> str:
    text = (ROOT / "tvcast/__init__.py").read_text()
    return re.search(r'__version__ = "([^"]+)"', text)[1]


def fetch_python() -> Path:
    archive = BUILD / f"python-{PYTHON_SHA256[:12]}.tar.gz"
    if not archive.exists():
        step("Downloading Python")
        partial = archive.with_suffix(".part")
        with urllib.request.urlopen(PYTHON_URL) as source, open(partial, "wb") as target:
            shutil.copyfileobj(source, target)
        partial.rename(archive)
    if hashlib.sha256(archive.read_bytes()).hexdigest() != PYTHON_SHA256:
        archive.unlink()
        sys.exit("The Python download doesn't match its checksum. It was deleted; try again.")
    return archive


def install_app(home: Path) -> Path:
    """Put Python, the dependencies and the app in `home`. Return site-packages."""
    with tarfile.open(fetch_python()) as archive:
        archive.extractall(home, filter="data")  # creates home/python
    python = home / "python/bin/python3"
    step("Installing dependencies")
    subprocess.run([python, "-I", "-m", "pip", "install", "--quiet", "--no-deps", "--no-compile",
                    "--only-binary=:all:", "--require-hashes", "--disable-pip-version-check",
                    "--cache-dir", BUILD / "pip", "-r", PACKAGING / "requirements.lock"],
                   check=True)
    site = next((home / "python/lib").glob("python3.*/site-packages"))
    shutil.copytree(ROOT / "tvcast", site / "tvcast",
                    ignore=shutil.ignore_patterns("__pycache__"))
    return site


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


def prune_qt(qt: Path) -> None:
    keep = QT_MODULES | {"__init__", "_config", "_git_pyside_version"}
    remove(*(p for p in qt.iterdir()
             if p.name != "Qt" and not p.name.startswith("libpyside6.")
             and p.name.partition(".")[0] not in keep))
    remove(*(p for p in (qt / "Qt").iterdir() if p.name not in {"lib", "plugins", "translations"}))
    remove(*(p for p in (qt / "Qt/lib").iterdir()
             if (m := re.match(r"libQt6(\w+)\.so", p.name)) and m[1] not in QT_LIBRARIES))
    remove(*(p for p in (qt / "Qt/plugins").iterdir() if p.name not in QT_PLUGINS))
    if (qt / "Qt/translations").exists():
        remove(*(p for p in (qt / "Qt/translations").iterdir()
                 if not p.name.startswith("qtbase_")))
    # Drop optional plugins that need a library removed above
    for plugin in (qt / "Qt/plugins").rglob("*.so"):
        if "libQt6" in missing_libraries(plugin):
            plugin.unlink()


def missing_libraries(binary: Path) -> str:
    return " ".join(re.findall(r"(\S+) => not found", run("ldd", binary)))


def check_app(python: Path, qt: Path) -> None:
    """Fail the build rather than ship something that can't start."""
    step("Checking the bundle")
    for name in ("libqxcb.so", "libqoffscreen.so"):
        if not (qt / "Qt/plugins/platforms" / name).exists():
            sys.exit(f"{name} was removed by mistake")
    if not list((qt / "Qt/plugins/platforms").glob("libqwayland*.so")):
        sys.exit("The Wayland plugin was removed by mistake")
    for binary in [*qt.glob("*.so"), *(qt / "Qt/lib").glob("*.so.6")]:
        if "libQt6" in missing_libraries(binary):
            sys.exit(f"{binary.name} needs a Qt library that was removed")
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
    environment = {"PATH": "/usr/bin:/bin", "HOME": os.environ.get("HOME", "/"),
                   "QT_QPA_PLATFORM": "offscreen"}
    subprocess.run([python, "-I", "-B", "-c", code], check=True, env=environment)


def add_system_files(tree: Path, site: Path) -> None:
    ffmpeg = next((site / "imageio_ffmpeg/binaries").glob("ffmpeg-*"))
    version = run(ffmpeg, "-version").split()[2]
    notice = (PACKAGING / "copyright").read_text().replace("@FFMPEG@", version)
    for target, content in {
        "usr/bin/tvcast": LAUNCHER,
        "usr/share/applications/tvcast.desktop": (PACKAGING / "tvcast.desktop").read_text(),
        "usr/share/icons/hicolor/scalable/apps/tvcast.svg": (PACKAGING / "tvcast.svg").read_text(),
        "usr/share/doc/tvcast/copyright": notice,
    }.items():
        path = tree / target
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
    (tree / "usr/bin/tvcast").chmod(0o755)


def set_permissions(tree: Path) -> None:
    """Same result whatever the umask of whoever builds."""
    tree.chmod(0o755)
    for path in tree.rglob("*"):
        if not path.is_symlink():
            executable = path.is_dir() or path.stat().st_mode & 0o100
            path.chmod(0o755 if executable else 0o644)


def write_control(tree: Path, version: str, maintainer: str) -> None:
    files = sorted(p for p in (tree / "usr").rglob("*") if p.is_file() and not p.is_symlink())
    size = sum(p.stat().st_size for p in files) // 1024
    control = tree / "DEBIAN"
    control.mkdir()
    (control / "control").write_text(f"""\
Package: tvcast
Version: {version}
Section: video
Priority: optional
Architecture: amd64
Maintainer: {maintainer}
Installed-Size: {size}
Depends: {", ".join(DEPENDS)}
Recommends: {", ".join(RECOMMENDS)}
Description: play videos from this computer on your TV
 TV Cast plays local video files on a DLNA television, with a playlist
 and a choice of audio track and subtitles. The window is the remote control.
 .
 Python, Qt and ffmpeg are included.
""")
    (control / "md5sums").write_text("".join(
        f"{hashlib.md5(p.read_bytes()).hexdigest()}  {p.relative_to(tree)}\n" for p in files))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--version", default=app_version())
    parser.add_argument("--maintainer", default="TV Cast maintainers <maintainers@example.invalid>",
                        help='shown publicly in the package, as "Name <email>"')
    options = parser.parse_args()
    if sys.platform != "linux" or os.uname().machine != "x86_64":
        sys.exit("This builds for Intel/AMD Linux, so it must run on it")
    if not shutil.which("dpkg-deb"):
        sys.exit("dpkg-deb is missing. Install it with: sudo apt install dpkg")

    BUILD.mkdir(exist_ok=True)
    DIST.mkdir(exist_ok=True)
    tree = BUILD / "tree"
    remove(tree)
    home = tree / "usr/lib/tvcast"
    home.mkdir(parents=True)

    site = install_app(home)
    step("Removing unused parts")
    prune_python(home / "python", site)
    prune_qt(site / "PySide6")
    python = home / "python/bin/python3"
    check_app(python, site / "PySide6")
    run(python, "-I", "-m", "compileall", "-q", "--invalidation-mode", "unchecked-hash",
        "-s", tree, "-p", "/", site.parent)

    step("Packing")
    add_system_files(tree, site)
    set_permissions(tree)
    write_control(tree, options.version, options.maintainer)
    package = DIST / f"tvcast_{options.version}_amd64.deb"
    run("dpkg-deb", "--root-owner-group", "-Zxz", "--build", tree, package)
    remove(tree)
    step(f"Built {package.relative_to(ROOT)} ({package.stat().st_size / 1e6:.0f} MB)")
    if "example.invalid" in options.maintainer:
        print("    Before sharing it, set a contact with --maintainer \"Name <email>\"")


if __name__ == "__main__":
    main()
