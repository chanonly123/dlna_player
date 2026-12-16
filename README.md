# TV Cast

Plays local videos on a DLNA TV, with a playlist, audio track and subtitle choice.
The video plays on the TV; the window is the remote control.

## Keys

| Key | Action |
|---|---|
| Up, Down | TV volume |
| Right, Left | Jump 10 seconds forward or back |
| Hover over the seek bar | Preview that moment |

## Run

```bash
python3 -m venv .venv                      # needs python3-venv
.venv/bin/pip install -r requirements.txt  # includes ffmpeg
.venv/bin/python -m tvcast
```

On Windows, use `py -m venv .venv` and `.venv\Scripts\python.exe` instead.

Films that aren't 16:9 are converted while playing, with black bars, because some TVs stretch them.
If yours doesn't, turn off **Prevent stretching**. Subtitle files named after the video, such as
`Film.en.srt`, appear in the subtitle list by themselves.

Each video continues where you left it, with the same audio and subtitles. If something goes
wrong, **Report a problem…** saves the log of the last day as a text file you can send.

The TV streams from this computer, so keep the app open while watching. The first
time, the TV may ask you to allow this device. macOS also asks to allow TV Cast on the local
network; without that, it can't find the TV. Windows asks whether TV Cast may use the network:
allow it on private networks, and make sure your home network is set to private, or the TV can't
download the video.

In VS Code, choose a configuration in **Run and Debug**, then press F5. No extension is needed.
`packaging/run_release.sh` runs the newest build without installing it (`run_release.cmd` on
Windows).

## Build the package

On Ubuntu:

```bash
python3 packaging/build_deb.py
sudo apt install ./dist/tvcast_0.1.0_amd64.deb
```

On a Mac, then drag TV Cast to Applications:

```bash
python3 packaging/build_macos.py
open dist/tvcast_0.1.0_macos_arm64.dmg
```

On Windows, then unzip it anywhere and start `TV Cast.exe`:

```bash
py packaging/build_windows.py
```

See [docs/PACKAGING.md](docs/PACKAGING.md).

## Test

```bash
.venv/bin/python -m unittest        # Windows: .venv\Scripts\python.exe -m unittest
```

Tests use a fake TV and never touch a real one.

## Documentation

- [docs/STATUS.md](docs/STATUS.md): what works, what's next. **Start here to continue.**
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md): components and how they connect
- [docs/TV_NOTES.md](docs/TV_NOTES.md): how the Toshiba TV really behaves

## Licence

GPL-3.0-or-later, see [LICENSE](LICENSE).
