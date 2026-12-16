# Packaging

```bash
python3 packaging/build_deb.py --maintainer "Name <public-email>"
```

Creates `dist/tvcast_VERSION_amd64.deb`. Needs an Intel/AMD Linux computer with Python 3,
`dpkg-deb` and, the first time, internet access. It doesn't need root.

The package contains its own Python, Qt and ffmpeg in `/usr/lib/tvcast`, so it doesn't
depend on the Ubuntu version it is built on. The minimum is Ubuntu 22.04, set by Qt.

## Releasing

1. Change `__version__` in `tvcast/__init__.py`
2. Run the tests, then build with a public `--maintainer` contact
3. Install the package on a clean system and play a video
4. Publish it together with the matching source code. The GPL requires offering the source,
   including ffmpeg's; `packaging/copyright` lists where each part comes from

## Updating dependencies

- **Python:** change `PYTHON_URL` and `PYTHON_SHA256` in `build_deb.py`. Releases are at
  <https://github.com/astral-sh/python-build-standalone/releases>.
- **Packages:** `requirements.lock` lists exact wheels with SHA-256 hashes. Download the new
  wheel for that Python version with `pip download`, run `pip hash` on it, and replace the line.
- **Qt:** unused parts are removed by the `QT_*` lists in `build_deb.py`. If the app starts
  using another Qt module, add it there. The build fails if a needed library is missing.
