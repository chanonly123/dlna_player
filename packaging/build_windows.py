#!/usr/bin/env python3
"""Build a standalone Windows app, as a .zip, with its own Python, Qt and ffmpeg.

    py packaging/build_windows.py

Needs 64-bit Windows with Python 3.12 or newer. Downloads Python and the Zig C compiler, for
the app's executable, into build/. The results are dist/TV Cast/ and
dist/tvcast_VERSION_windows_x64.zip. Update PYTHON_* and requirements.lock together (see
docs/PACKAGING.md).
"""
import argparse
import hashlib
import os
import platform
import shutil
import struct
import subprocess
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path

from common import (BUILD, DIST, PACKAGING, ROOT, app_version, check_engine, install_app,
                    python_in, remove, run, step)

PYTHON_URL = ("https://github.com/astral-sh/python-build-standalone/releases/download/20261211/"
              "cpython-3.14.11%2B20261211-x86_64-pc-windows-msvc-install_only_stripped.tar.gz")
PYTHON_SHA256 = "5247f95c0eb3fa100b7b74257a224e4a82678c3454f006128c52ddff3ac22b50"
ZIG_URL = "https://ziglang.org/download/0.17.1/zig-x86_64-windows-0.17.1.zip"
ZIG_SHA256 = "b03f477a1943673e02aca0f570e8030dffd536ce1f45cbc4d3326ec31159562e"
NAME = "TV Cast"

# Everything else in PySide6 is removed
QT_MODULES = {"QtCore", "QtGui", "QtWidgets"}
QT_LIBRARIES = {"Qt6Core", "Qt6Gui", "Qt6Widgets", "Qt6Svg"}
QT_PLUGINS = {"iconengines", "imageformats", "platforms", "styles"}
RUNTIME = ("msvcp140", "vcruntime140", "concrt140")  # Microsoft's C++ runtime, for Qt
ICON_SIZES = (16, 20, 24, 32, 40, 48, 64, 256)


def imported_dlls(binary: Path) -> list[str]:
    """The DLLs a Windows program or DLL needs, from its import table."""
    data = binary.read_bytes()
    header = struct.unpack_from("<I", data, 0x3C)[0]
    if data[header:header + 4] != b"PE\0\0":
        sys.exit(f"{binary.name} isn't a Windows program")
    count, optional_size = struct.unpack_from("<H", data, header + 6)[0], \
        struct.unpack_from("<H", data, header + 20)[0]
    optional = header + 24
    wide = struct.unpack_from("<H", data, optional)[0] == 0x20B  # 64-bit
    imports = struct.unpack_from("<I", data, optional + (112 if wide else 96) + 8)[0]
    sections = [struct.unpack_from("<IIII", data, optional + optional_size + 40 * i + 8)
                for i in range(count)]

    def offset(address: int) -> int:
        for size, start, raw_size, raw_start in sections:
            if start <= address < start + max(size, raw_size):
                return address - start + raw_start
        raise ValueError(f"{binary.name}: bad address")

    names = []
    entry = offset(imports) if imports else None
    while entry is not None and (name := struct.unpack_from("<I", data, entry + 12)[0]):
        start = offset(name)
        names.append(data[start:data.index(b"\0", start)].decode())
        entry += 20
    return names


def missing_qt(binary: Path, qt: Path) -> set[str]:
    return {name for name in imported_dlls(binary)
            if name.lower().startswith("qt6") and not (qt / name).exists()}


def prune_qt(qt: Path) -> None:
    keep = QT_MODULES | QT_LIBRARIES | {"__init__", "_config", "_git_pyside_version",
                                        "pyside6"}
    remove(*(p for p in qt.iterdir()
             if p.name not in {"plugins", "translations"}
             and p.name.partition(".")[0] not in keep and not p.name.startswith(RUNTIME)))
    remove(*qt.glob("*.lib"), *qt.glob("*.pyi"))
    remove(*(p for p in (qt / "plugins").iterdir() if p.name not in QT_PLUGINS))
    remove(*(p for p in (qt / "translations").iterdir() if not p.name.startswith("qtbase_")))
    # Drop optional plugins that need a library removed above
    for plugin in (qt / "plugins").rglob("*.dll"):
        if missing_qt(plugin, qt):
            plugin.unlink()


def prune_python(prefix: Path, site: Path) -> None:
    library = prefix / "Lib"
    remove(prefix / "Scripts", prefix / "tcl", library / "idlelib", library / "tkinter",
           library / "turtledemo", library / "ensurepip", library / "test", *site.glob("pip*"),
           *(prefix / "DLLs").glob("_tkinter*"), *(prefix / "DLLs").glob("tcl*.dll"),
           *(prefix / "DLLs").glob("tk*.dll"))


def check_bundle(python: Path, qt: Path) -> None:
    """Fail the build rather than ship something that can't start."""
    step("Checking the bundle")
    if not (qt / "plugins/platforms/qwindows.dll").exists():
        sys.exit("The Windows plugin was removed by mistake")
    for binary in [*qt.glob("*.dll"), *qt.glob("*.pyd"), *(qt / "plugins").rglob("*.dll")]:
        if missing := missing_qt(binary, qt):
            sys.exit(f"{binary.name} needs {', '.join(missing)}, which was removed")
    check_engine(python)
    # check_engine draws offscreen; this loads the plugin that draws on the screen
    subprocess.run([python, "-I", "-B", "-c",
                    "from PySide6.QtGui import QGuiApplication; QGuiApplication([])"],
                   check=True, env={**os.environ, "QT_QPA_PLATFORM": "windows"})


def make_icon(python: Path, target: Path) -> None:
    """Draw the SVG in every size with the bundled Qt, then pack the pictures as an .ico."""
    with tempfile.TemporaryDirectory() as folder:
        code = ("import sys; from PySide6.QtGui import QGuiApplication, QIcon\n"
                "app = QGuiApplication([])\n"
                "icon = QIcon(sys.argv[1])\n"
                f"for size in {ICON_SIZES}:\n"
                "    picture = icon.pixmap(size, size)\n"
                "    assert picture.width() == size\n"
                "    assert picture.save(f'{sys.argv[2]}/{size}.png')\n")
        subprocess.run([python, "-I", "-B", "-c", code, PACKAGING / "tvcast.svg", folder],
                       check=True, env={**os.environ, "QT_QPA_PLATFORM": "offscreen"})
        pictures = [(Path(folder) / f"{size}.png").read_bytes() for size in ICON_SIZES]
    position = 6 + 16 * len(pictures)
    header = struct.pack("<HHH", 0, 1, len(pictures))
    for size, picture in zip(ICON_SIZES, pictures):
        header += struct.pack("<BBBBHHII", size % 256, size % 256, 0, 0, 1, 32,
                              len(picture), position)
        position += len(picture)
    target.write_bytes(header + b"".join(pictures))


def fetch_zig() -> Path:
    zig = BUILD / Path(ZIG_URL).stem / "zig.exe"
    if zig.exists():
        return zig
    archive = BUILD / Path(ZIG_URL).name
    if not archive.exists():
        step("Downloading the Zig C compiler")
        partial = archive.with_suffix(".part")
        with urllib.request.urlopen(ZIG_URL) as source, open(partial, "wb") as target:
            shutil.copyfileobj(source, target)
        partial.rename(archive)
    if hashlib.sha256(archive.read_bytes()).hexdigest() != ZIG_SHA256:
        archive.unlink()
        sys.exit("The Zig download doesn't match its checksum. It was deleted; try again.")
    with zipfile.ZipFile(archive) as files:
        files.extractall(BUILD)
    return zig


def build_launcher(prefix: Path, target: Path, version: str, icon: Path) -> None:
    numbers = ",".join((version.split("+")[0].split(".") + ["0"] * 4)[:4])
    resources = BUILD / "windows_launcher.rc"
    resources.write_text(f"""\
1 ICON "{icon.as_posix()}"
1 VERSIONINFO
FILEVERSION {numbers}
PRODUCTVERSION {numbers}
BEGIN
  BLOCK "StringFileInfo"
  BEGIN
    BLOCK "040904B0"
    BEGIN
      VALUE "CompanyName", "TV Cast contributors"
      VALUE "FileDescription", "{NAME}"
      VALUE "FileVersion", "{version}"
      VALUE "LegalCopyright", "GPL-3.0-or-later"
      VALUE "OriginalFilename", "{NAME}.exe"
      VALUE "ProductName", "{NAME}"
      VALUE "ProductVersion", "{version}"
    END
  END
  BLOCK "VarFileInfo"
  BEGIN
    VALUE "Translation", 0x409, 1200
  END
END
""", encoding="utf-8")
    library = next((prefix / "libs").glob("python3??.lib"))
    zig = fetch_zig()
    # zig cc fails on an .rc file given to it directly (FileSystemFailure); zig rc does not.
    compiled = resources.with_suffix(".res")
    run(zig, "rc", resources, compiled)
    run(zig, "cc", "-target", "x86_64-windows-gnu", "-O2", "-s", "-municode",
        "-Wl,--subsystem,windows", "-I", prefix / "include", PACKAGING / "windows_launcher.c",
        compiled, library, "-o", target)
    remove(target.with_suffix(".pdb"))


def make_zip(app: Path, package: Path) -> None:
    step("Packing")
    with zipfile.ZipFile(package, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for path in sorted(app.rglob("*")):
            archive.write(path, path.relative_to(app.parent))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--version", default=app_version())
    options = parser.parse_args()
    if sys.platform != "win32" or platform.machine() != "AMD64":
        sys.exit("This builds for 64-bit Windows on Intel or AMD, so it must run there")

    BUILD.mkdir(exist_ok=True)
    DIST.mkdir(exist_ok=True)
    app = BUILD / NAME
    remove(app)
    app.mkdir()

    site = install_app(app, PYTHON_URL, PYTHON_SHA256)
    prefix = app / "python"
    python = python_in(prefix)
    step("Removing unused parts")
    prune_qt(site / "PySide6")
    prune_python(prefix, site)
    check_bundle(python, site / "PySide6")
    step("Making the executable")
    icon = BUILD / "tvcast.ico"
    make_icon(python, icon)
    build_launcher(prefix, app / f"{NAME}.exe", options.version, icon)
    run(python, "-I", "-m", "compileall", "-q", "--invalidation-mode", "unchecked-hash",
        "-s", app, prefix / "Lib")
    ffmpeg = next((site / "imageio_ffmpeg/binaries").glob("ffmpeg-*"))
    notice = (PACKAGING / "copyright-windows").read_text(encoding="utf-8")
    (app / "copyright.txt").write_text(
        notice.replace("@FFMPEG@", run(ffmpeg, "-version").split()[2]), encoding="utf-8")
    shutil.copy(ROOT / "LICENSE", app / "LICENSE.txt")
    # Only what building needed; the app's executable replaces python.exe
    remove(prefix / "include", prefix / "libs", python, prefix / "pythonw.exe")
    # Windows looks for the DLLs a program needs next to it, before it can run any code
    for dll in prefix.glob("*.dll"):
        dll.rename(app / dll.name)

    # A GUI program has no console to print to, so only its exit code tells
    if subprocess.run([app / f"{NAME}.exe", "--version"]).returncode:
        sys.exit(f"{NAME}.exe doesn't start")
    package = DIST / f"tvcast_{options.version}_windows_x64.zip"
    make_zip(app, package)
    final = DIST / NAME
    remove(final)
    app.rename(final)
    step(f"Built {package.relative_to(ROOT)} ({package.stat().st_size / 1e6:.0f} MB), "
         "for Windows 10 and newer")
    print("    Not signed: Windows SmartScreen warns about it (see docs/PACKAGING.md)")


if __name__ == "__main__":
    main()
