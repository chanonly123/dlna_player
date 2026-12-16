#!/usr/bin/env python3
"""Build a standalone macOS app and .dmg with their own Python, Qt and ffmpeg.

    python3 packaging/build_macos.py

Needs a Mac with Python 3.12 or newer and Apple's command line tools. Builds for the
processor it runs on. The results are dist/TV Cast.app and dist/tvcast_VERSION_macos_ARCH.dmg.
Without --sign, the app runs on this Mac, but other Macs warn about it (see
docs/PACKAGING.md). Update PYTHON and requirements.lock together.
"""
import argparse
import os
import plistlib
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from common import (BUILD, DIST, PACKAGING, ROOT, app_version, check_engine, install_app,
                    prune_python, remove, run, step)

PYTHON_URL = ("https://github.com/astral-sh/python-build-standalone/releases/download/20261211/"
              "cpython-3.14.11%2B20261211-{}-apple-darwin-install_only_stripped.tar.gz")
PYTHON = {  # processor: (name in the URL, SHA-256)
    "arm64": ("aarch64", "fc033ff8bcac2d58601590d86883d681631f3482132c143672e7fc3179954c47"),
    "x86_64": ("x86_64", "5b311f2a30a753001da0a43c004c54e11045fc94784a92cc2eb71c4b432d4ee7"),
}
NAME = "TV Cast"
BUNDLE_ID = "fyi.pixieduststudio.tvcast"

# Everything else in PySide6 is removed
QT_MODULES = {"QtCore", "QtGui", "QtWidgets"}
QT_FRAMEWORKS = {"QtCore", "QtGui", "QtWidgets", "QtDBus", "QtSvg"}
QT_PLUGINS = {"iconengines", "imageformats", "platforms", "styles"}

MACH_O = {b"\xcf\xfa\xed\xfe", b"\xca\xfe\xba\xbe"}  # one processor, several


def prune_qt(qt: Path) -> None:
    keep = QT_MODULES | {"__init__", "_config", "_git_pyside_version"}
    remove(*(p for p in qt.iterdir()
             if p.name != "Qt" and not p.name.startswith("libpyside6.")
             and p.name.partition(".")[0] not in keep))
    remove(*qt.glob("*.pyi"))
    remove(*(p for p in (qt / "Qt").iterdir() if p.name not in {"lib", "plugins", "translations"}))
    remove(*(p for p in (qt / "Qt/lib").iterdir() if p.stem not in QT_FRAMEWORKS))
    remove(*(p for p in (qt / "Qt/plugins").iterdir() if p.name not in QT_PLUGINS))
    if (qt / "Qt/translations").exists():
        remove(*(p for p in (qt / "Qt/translations").iterdir()
                 if not p.name.startswith("qtbase_")))
    # Drop optional plugins that need a framework removed above
    for plugin in (qt / "Qt/plugins").rglob("*.dylib"):
        if missing_frameworks(plugin, qt):
            plugin.unlink()


def repair_frameworks(qt: Path) -> None:
    """Wheels can't hold links, so frameworks arrive with copies, which can't be signed well."""
    for framework in (qt / "Qt/lib").glob("*.framework"):
        remove(*(p for p in framework.iterdir() if p.name != "Versions"))
        (framework / "Versions/Current").unlink(missing_ok=True)
        (framework / "Versions/Current").symlink_to("A")
        for name in (framework.stem, "Resources"):
            (framework / name).symlink_to(f"Versions/Current/{name}")


def missing_frameworks(binary: Path, qt: Path) -> set[str]:
    needed = set(re.findall(r"@rpath/(Qt\w+)\.framework", run("otool", "-L", binary)))
    return {name for name in needed if not (qt / f"Qt/lib/{name}.framework").exists()}


def binaries(folder: Path) -> list[Path]:
    found = []
    for path in folder.rglob("*"):
        if path.is_file() and not path.is_symlink():
            with open(path, "rb") as file:
                if file.read(4) in MACH_O:
                    found.append(path)
    return found


def keep_one_processor(folder: Path, arch: str) -> None:
    for path in binaries(folder):
        found = run("lipo", "-archs", path).split()
        if arch not in found:
            sys.exit(f"{path.name} isn't built for {arch}")
        if len(found) > 1:
            run("lipo", path, "-thin", arch, "-output", path)


def minimum_macos(folder: Path) -> str:
    """The newest requirement of anything in the bundle."""
    versions = [(0, 0)]
    for path in binaries(folder):
        if ".abi3." in path.name:
            continue  # PySide's own files say 26.0, but its wheel is for 14.0 and newer
        for major, minor in re.findall(r"(?:minos|LC_VERSION_MIN_MACOSX\n.*\n\s+version) (\d+)\.(\d+)",
                                       run("otool", "-l", path)):
            versions.append((int(major), int(minor)))
    return "{}.{}".format(*max(versions))


def check_bundle(python: Path, qt: Path) -> None:
    """Fail the build rather than ship something that can't start."""
    step("Checking the bundle")
    if not (qt / "Qt/plugins/platforms/libqcocoa.dylib").exists():
        sys.exit("The macOS plugin was removed by mistake")
    for binary in binaries(qt):
        if missing := missing_frameworks(binary, qt):
            sys.exit(f"{binary.name} needs {', '.join(missing)}, which was removed")
    check_engine(python)


def make_icon(python: Path, target: Path) -> None:
    """Draw the SVG in every size with the bundled Qt."""
    with tempfile.TemporaryDirectory(suffix=".iconset") as folder:
        code = ("import sys; from PySide6.QtGui import QGuiApplication, QIcon\n"
                "app = QGuiApplication([])\n"
                "icon = QIcon(sys.argv[1])\n"
                "for size in (16, 32, 128, 256, 512):\n"
                "    for scale, name in ((1, ''), (2, '@2x')):\n"
                "        picture = icon.pixmap(size * scale, size * scale)\n"
                "        assert picture.width() == size * scale\n"
                "        assert picture.save(f'{sys.argv[2]}/icon_{size}x{size}{name}.png')\n")
        subprocess.run([python, "-I", "-B", "-c", code, PACKAGING / "tvcast-macos.svg", folder],
                       check=True, env={**os.environ, "QT_QPA_PLATFORM": "offscreen"})
        run("iconutil", "--convert", "icns", "--output", target, folder)


def build_launcher(prefix: Path, target: Path, minimum: str) -> None:
    library = next((prefix / "lib").glob("libpython3.*.dylib"))
    include = next((prefix / "include").glob("python3.*"))
    target.parent.mkdir(parents=True)
    run("clang", "-O2", "-Wall", f"-mmacosx-version-min={minimum}", "-I", include,
        PACKAGING / "macos_launcher.c", library, "-o", target)
    linked = run("otool", "-D", library).splitlines()[-1]
    run("install_name_tool", "-change", linked,
        f"@executable_path/../Resources/python/lib/{library.name}", target)


def write_info(contents: Path, version: str, minimum: str) -> None:
    with open(contents / "Info.plist", "wb") as file:
        plistlib.dump({
            "CFBundleName": NAME,
            "CFBundleDisplayName": NAME,
            "CFBundleExecutable": NAME,
            "CFBundleIdentifier": BUNDLE_ID,
            "CFBundleIconFile": "tvcast",
            "CFBundlePackageType": "APPL",
            "CFBundleInfoDictionaryVersion": "6.0",
            "CFBundleDevelopmentRegion": "en",
            "CFBundleShortVersionString": version,
            "CFBundleVersion": version,
            "LSMinimumSystemVersion": minimum,
            "LSApplicationCategoryType": "public.app-category.video",
            "NSHighResolutionCapable": True,
            # The TV downloads from us while the window is hidden, so never slow us down
            "LSAppNapIsDisabled": True,
            "NSLocalNetworkUsageDescription":
                "TV Cast finds your TV on the local network and sends videos to it.",
        }, file)


def sign(app: Path, identity: str) -> None:
    """From the inside out. "-" means a signature without an identity, for this Mac."""
    step("Signing")
    options = ["--force", "--sign", identity]
    if identity != "-":
        options += ["--options", "runtime", "--timestamp"]  # needed for notarization
    launcher = app / "Contents/MacOS" / NAME
    for path in binaries(app):
        if path != launcher:
            run("codesign", *options, path, stderr=subprocess.DEVNULL)
    for framework in app.rglob("*.framework"):
        run("codesign", *options, framework, stderr=subprocess.DEVNULL)
    run("codesign", *options, app)
    run("codesign", "--verify", "--deep", "--strict", app)


def make_dmg(app: Path, package: Path, identity: str) -> None:
    step("Packing")
    with tempfile.TemporaryDirectory(dir=BUILD) as folder:
        run("ditto", app, Path(folder) / app.name)
        (Path(folder) / "Applications").symlink_to("/Applications")
        run("hdiutil", "create", "-quiet", "-ov", "-volname", NAME, "-srcfolder", folder,
            "-fs", "HFS+", "-format", "ULMO", package)
    if identity != "-":
        run("codesign", "--sign", identity, "--timestamp", package)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--version", default=app_version())
    parser.add_argument("--sign", default="-", metavar="IDENTITY",
                        help='a certificate in your keychain: "Developer ID Application: …"')
    parser.add_argument("--notary-profile", metavar="NAME",
                        help="also have Apple notarize it; made with `notarytool store-credentials`")
    options = parser.parse_args()
    if sys.platform != "darwin":
        sys.exit("This builds for macOS, so it must run on a Mac")
    if options.notary_profile and options.sign == "-":
        sys.exit("Apple only notarizes signed apps, so add --sign")
    if subprocess.run(["xcrun", "--find", "clang"], capture_output=True).returncode:
        sys.exit("Apple's command line tools are missing. Install them with: xcode-select --install")
    arch = os.uname().machine
    name, sha256 = PYTHON[arch]

    BUILD.mkdir(exist_ok=True)
    DIST.mkdir(exist_ok=True)
    app = BUILD / f"{NAME}.app"
    remove(app)
    contents = app / "Contents"
    resources = contents / "Resources"
    resources.mkdir(parents=True)

    site = install_app(resources, PYTHON_URL.format(name), sha256)
    prefix = resources / "python"
    python = prefix / "bin/python3"
    step("Removing unused parts")
    prune_qt(site / "PySide6")
    repair_frameworks(site / "PySide6")
    keep_one_processor(resources, arch)
    minimum = minimum_macos(resources)
    build_launcher(prefix, contents / "MacOS" / NAME, minimum)
    prune_python(prefix, site)
    # Changing a file breaks its signature, and Apple silicon runs nothing unsigned
    for path in binaries(app):
        run("codesign", "--force", "--sign", "-", path, stderr=subprocess.DEVNULL)
    check_bundle(python, site / "PySide6")
    make_icon(python, resources / "tvcast.icns")
    run(python, "-I", "-m", "compileall", "-q", "--invalidation-mode", "unchecked-hash",
        "-s", resources, site.parent)
    ffmpeg = next((site / "imageio_ffmpeg/binaries").glob("ffmpeg-*"))
    notice = (PACKAGING / "copyright-macos").read_text()
    (resources / "copyright").write_text(
        notice.replace("@FFMPEG@", run(ffmpeg, "-version").split()[2]))
    shutil.copy(ROOT / "LICENSE", resources / "LICENSE")
    remove(prefix / "bin")  # the launcher replaces it
    write_info(contents, options.version, minimum)

    sign(app, options.sign)
    run(contents / "MacOS" / NAME, "--version")  # loads Python, Qt and aiohttp
    package = DIST / f"tvcast_{options.version}_macos_{arch}.dmg"
    if options.notary_profile:
        step("Notarizing; this can take several minutes")
        archive = BUILD / "notarize.zip"
        run("ditto", "-c", "-k", "--keepParent", app, archive)
        run("xcrun", "notarytool", "submit", archive, "--wait",
            "--keychain-profile", options.notary_profile)
        remove(archive)
        run("xcrun", "stapler", "staple", app)
    make_dmg(app, package, options.sign)
    if options.notary_profile:
        run("xcrun", "notarytool", "submit", package, "--wait",
            "--keychain-profile", options.notary_profile)
        run("xcrun", "stapler", "staple", package)
    final = DIST / app.name
    remove(final)
    app.rename(final)
    step(f"Built {package.relative_to(ROOT)} ({package.stat().st_size / 1e6:.0f} MB), "
         f"for macOS {minimum} and newer")
    if not options.notary_profile:
        print("    Not notarized: other Macs will warn about it (see docs/PACKAGING.md)")


if __name__ == "__main__":
    main()
