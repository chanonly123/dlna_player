# TV Cast

Plays local videos on a DLNA TV, with a playlist, audio track and subtitle choice.
The video plays on the TV; the window is the remote control.

## Keys

| Key | Action |
|---|---|
| Up, Down | TV volume |
| Right, Left | Jump 10 seconds forward or back |
| Hover over the seek bar | Preview that moment |

## Download

Get the file for your computer from the
[latest release](https://github.com/chanonly123/dlna_player/releases/latest). Each one contains
its own Python, Qt and ffmpeg, so nothing else needs installing.

| Computer | File | Then |
|---|---|---|
| Windows 10 or newer, 64-bit | `tvcast_VERSION_windows_x64.zip` | Unzip it anywhere and start `TV Cast.exe` in the `TV Cast` folder |
| Ubuntu 22.04 or newer, Intel/AMD | `tvcast_VERSION_amd64.deb` | `sudo apt install ./tvcast_VERSION_amd64.deb`, then start TV Cast from the apps |
| Mac with an Apple processor, macOS 14.4 or newer | `tvcast_VERSION_macos_arm64.dmg` | Open it and drag TV Cast to Applications |

The builds aren't signed yet, so the first start shows a warning:

- **Windows:** "Windows protected your PC". Choose **More info › Run anyway**.
- **macOS:** the app is blocked. Open System Settings › Privacy & Security and choose
  **Open Anyway** next to TV Cast.

## Run from source

```bash
python3 -m venv .venv                      # needs python3-venv
.venv/bin/pip install -r requirements.txt  # includes ffmpeg
.venv/bin/python -m tvcast
```

On Windows, use `py -m venv .venv` and `.venv\Scripts\python.exe` instead.

Films that aren't 16:9 are converted while playing, with black bars, because some TVs stretch them.
If yours doesn't, turn off **Prevent stretching**. Subtitle files named after the video, such as
`Film.en.srt`, appear in the subtitle list by themselves.

**Share videos with TVs** lets the TV fetch the videos itself: the playlist appears on the TV
as “TV Cast (computer name)”, in its media or USB app. Videos that need subtitles, black bars or
another audio track are converted when the TV opens them, which can take a moment: if the TV
gives up, press play on it again. Use this if a TV won't play what the app sends it. Jumping in
a converted video is controlled by the TV, and slower than from the app.

**Turn on TV** wakes the TV over the network, and the app also does this before playing. The TV
must allow it (Wake on LAN or Wake on Wi-Fi in its network settings), and the app must have
found it switched on once, to learn its network card's address. That address also lets the
app find the TV again if its IP address changes.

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
sudo apt install ./dist/tvcast_0.2.0_amd64.deb
```

On a Mac, then drag TV Cast to Applications:

```bash
python3 packaging/build_macos.py
open dist/tvcast_0.2.0_macos_arm64.dmg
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
