# Packaging

`packaging/common.py` holds the steps both builds share.

## Linux

```bash
python3 packaging/build_deb.py --maintainer "Name <public-email>"
```

Creates `dist/tvcast_VERSION_amd64.deb`. Needs an Intel/AMD Linux computer with Python 3,
`dpkg-deb` and, the first time, internet access. It doesn't need root.

The package contains its own Python, Qt and ffmpeg in `/usr/lib/tvcast`, so it doesn't
depend on the Ubuntu version it is built on. The minimum is Ubuntu 22.04, set by Qt.

## macOS

```bash
python3 packaging/build_macos.py
```

Creates `dist/TV Cast.app` and `dist/tvcast_VERSION_macos_ARCH.dmg` for the processor of the
Mac it runs on. Needs Python 3.12 or newer and Apple's command line tools
(`xcode-select --install`). The minimum is macOS 14.4, set by Qt. PySide's own files are marked
26.0, but its wheel is for 14.0 and they use no newer system functions, so the build ignores
the mark. Not yet tried on a macOS older than 26.

`macos_launcher.c` is the app's executable. It runs the Python inside the bundle, so that macOS
treats the app as TV Cast and not as Python.

Without options the app has no identity: it runs on the Mac that built it, but a downloaded
copy is blocked until the user allows it in System Settings › Privacy & Security. To share it,
sign it and have Apple notarize it (not tried yet):

```bash
xcrun notarytool store-credentials tvcast-notary   # once; asks for the Apple account
python3 packaging/build_macos.py --notary-profile tvcast-notary \
    --sign "Developer ID Application: Name (TEAM)"
```

The name of the certificate is visible to everyone who gets the app.

## Windows

```bash
py packaging/build_windows.py
```

Creates `dist/TV Cast/` and `dist/tvcast_VERSION_windows_x64.zip`, which contains that
folder. Users unzip it anywhere and start `TV Cast.exe`; nothing is installed and nothing is
added to the Start menu. Needs 64-bit Windows with Python 3.12 or newer, and, the first time,
internet access. The minimum is Windows 10, set by Qt and Python.

`windows_launcher.c` is the app's executable, like `macos_launcher.c`. It runs the Python in
`python\`, so that Windows shows TV Cast, with its icon, in the taskbar, Task Manager and the
firewall question, and a pinned taskbar button starts the app. Python's own DLLs are moved next
to it, because Windows loads them before the launcher can run. It is compiled with Zig, which
the build downloads into `build/` with a fixed checksum (`ZIG_URL`, `ZIG_SHA256`), so no Visual
Studio is needed.

The app isn't signed, so SmartScreen warns about it on other computers ("Windows protected your
PC", then **More info › Run anyway**). Signing needs a code-signing certificate and is not done
yet.

## Releasing

1. Change `__version__` in `tvcast/__init__.py`
2. Run the tests, then build with a public `--maintainer` contact
3. Install the package on a clean system and play a video
4. Publish a GitHub release with a tag such as `v0.2.0`. The `Release packages` workflow
   (`.github/workflows/release.yml`) then builds the Windows `.zip`, the Linux `.deb` and the
   macOS `.dmg` (Apple processors, not signed) on GitHub and attaches them to the release,
   named after the tag without the `v`. Set the repository variable `DEB_MAINTAINER` to a
   public contact, `Name <email>`, for the `.deb`. For a release that already exists, run the
   workflow by hand from the Actions tab and give its tag
5. Publish it together with the matching source code. The GPL requires offering the source,
   including ffmpeg's; `packaging/copyright`, `copyright-macos` and `copyright-windows` list
   where each part comes from

## Updating dependencies

- **Python:** change `PYTHON_URL` and `PYTHON_SHA256` in `build_deb.py` and
  `build_windows.py`, and `PYTHON_URL` and `PYTHON` in `build_macos.py`, to the same version. Releases are at
  <https://github.com/astral-sh/python-build-standalone/releases>.
- **Packages:** `requirements.lock` lists exact wheels with SHA-256 hashes. Download the new
  wheel for that Python version with `pip download`, run `pip hash` on it, and replace the hash. Each system has its own.
- **Qt:** unused parts are removed by the `QT_*` lists in the build scripts. If the app starts
  using another Qt module, add it there. The build fails if a needed library is missing.
