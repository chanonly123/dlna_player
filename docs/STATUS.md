# Development status

Last updated: 2026-12-28. Update this file at the end of every session.

## Now

Version 0.1.0 runs from source and builds as a standalone `.deb` and a macOS `.dmg`. On
Windows it runs from source and its tests pass; the Windows `.zip` builds and its app starts
(see Next). Next: **install the packages and use them**, then decide
how to publish it.

## Done

| Feature | Fake-TV tests | Real TV |
|---|---|---|
| Find TVs (SSDP and VIDAA port scan) | No (parsing only) | Yes |
| Play a file directly, pause, resume, stop | Yes | Yes |
| Seek, direct file | Yes | Yes |
| Subtitles drawn into the picture, converted while playing | Yes | Yes, full-length film |
| Seek with subtitles on, to any time, converted or not | Yes | Yes. 4 of 4, then 3 of 3 in the user's own run, up to 45 min away |
| Start with subtitles mid-film, or change them while playing | Yes | Yes, 3 of 3, about 23 to 30 s |
| Jumps pressed while a video is being prepared | Yes | **No** |
| Several jumps at once: only the last is carried out | Yes | Yes |
| Restart a TV that is stuck, at the wanted time | Yes | **No** |
| Pause the TV while a jump is prepared, and stay paused after a jump made while paused | Yes | Yes |
| Preview picture while hovering over the seek bar | Yes | Not needed |
| Previews made in advance and kept on disk for 30 days | Yes | Not needed. 67 s for a 2-hour film; slower with subtitles |
| Continue each video where it was left, with its tracks, also after a restart | Yes | Starting at a saved time: yes. The window itself: **No** |
| Careful commands: one at a time, rests, no jump to the very end | Yes | Yes |
| Logs of the last day, and "Report a problem…" | Yes | Not needed |
| Turn subtitles off mid-film, same position | No | Yes |
| Choose another audio track (copy without re-encoding) | Yes | **No** |
| External subtitle file (.srt .ass .ssa .vtt) | Decoding only | **No** |
| Lower quality when the computer is too slow | Yes | Yes, 1080p to 720p |
| Volume | Yes | Needs approval on the TV; retest after approving |
| Black bars so films aren't stretched, with or without subtitles | Yes | **Not confirmed** |
| Playlist: add, remove, play next | Yes | **No** |
| Drop files or folders on the window | Yes | Not needed. Works from GNOME Files in a headless GNOME session |
| Reorder the playlist by dragging | No | Not needed; confirm on a real desktop |
| Window, settings saved between runs | Yes | Yes, used by hand |
| Freeze the picture while changing tracks | Yes | **Not confirmed** |
| Arrow keys: volume and 10-second jumps | Yes | **Not confirmed** |
| Standalone `.deb` | Tests pass inside it | Install only simulated |
| macOS app and `.dmg` (Apple silicon) | Playback tests pass with its Python and ffmpeg; the app opens and closes | Yes, from macOS 26: starts mid-film and jumps |
| Windows, from source | All pass (Windows 11, 2026-12-16) | **No** |
| Windows `.zip` with `TV Cast.exe` | Builds; `TV Cast.exe` opens its window (2026-12-25) | **No** |
| Keep computer awake | Windows only | No |
| Share videos with TVs (DLNA media server: TVs browse the playlist and fetch videos) | Yes, browse, fetch, convert, events | **No**. Seen on this network by an SSDP search (2026-12-28) |
| Wake the TV (Wake-on-LAN), also before playing; find it again by its network card | Yes (fake network) | **No** |
| "Can't reach the TV" told apart from "the TV doesn't answer" | No | **No** |

## Next

1. [ ] Check on the TV that films with subtitles are no longer stretched
2. [ ] Check the same **without** subtitles. Originals were stretched (1904x784, 2026-12-16), so
       these are now converted too, unless "Prevent stretching" is off
3. [ ] Check on the TV that changing subtitles freezes the picture instead of leaving the player
4. [ ] Online subtitle search (see below). Wanted; waiting for a choice of service and an API key
5. [ ] Install the `.deb` on Ubuntu 22.04, 24.04 and 26.04
6. [ ] Publish: choose a public contact, put the code on GitHub, attach the `.deb`
7. [x] macOS: play on the TV with the app (2026-12-16)
8. [ ] macOS: sign with a Developer ID and notarize (see PACKAGING.md), then try it on another Mac,
       ideally with macOS 14 or 15. An Intel build is prepared but was never made
9. [x] Windows: run the tests there, keep the computer awake (2026-12-16)
10. [ ] Windows: play on the TV with the `.zip` app (built 2026-12-25), and check the firewall
        question names TV Cast
11. [ ] Windows: an installer with a Start menu entry, and signing, if the `.zip` is not enough
12. [ ] A second VIDAA TV at 192.168.31.106 (2026-12-28): every "play" got no answer, and it
        was unreachable afterwards, even by ping. Retry with it fully on; the log now says which
        of the two it was. Then try **Share videos with TVs** with it
13. [ ] Wake the TV: turn on Wake on LAN / Wake on Wi-Fi on the TV, press Find TVs while it's
        on (the app learns its address), switch it to standby, then press **Turn on TV**
14. [ ] Sharing: open the shared list on the TV, play a plain film, then one with subtitles,
        and jump in both. Check whether the TV freezes when a converted video makes it wait
        (see TV_NOTES: about 5 s of silence)

### Online subtitle search

Proposed: OpenSubtitles.com. Its help page gives 5 downloads a day without an account and 20
with a free one. Other sources say the app also needs a free API key; check its terms before
shipping a shared key. SubDL is an alternative, also with a key; its limits weren't found.

Checked on 2026-12-16: OpenSubtitles refuses both searching and downloading without a key
("You cannot consume this service"; only cached searches answer). From the owner's network about
85% of connections to it are reset, on IPv4 and IPv6, while other sites work. SubDL's API
answered every time, with "Not Authorized" as there was no key.

Plan: a `SubtitleProvider` interface in `ports.py`, one class per service, and a
"Find online…" entry in the subtitle list. A download becomes a normal external subtitle
file, so playback needs no changes. Searching sends the film's name to the service.

## Later

- [ ] Enter a TV's IP address by hand
- [ ] Image subtitles (PGS, VobSub), using ffmpeg's `overlay` filter
- [ ] Graphics-chip encoding: VAAPI failed to start with the bundled ffmpeg, cause unknown
- [ ] HDR video with subtitles or black bars: colours will be wrong without tone mapping
- [ ] An address for problem reports: the app only saves a file, the user sends it

## Known limits

- Converting a full film with subtitles can take a few GB in `~/.cache/tvcast`, deleted when
  playback stops (`~/Library/Caches/tvcast` on macOS, `%LOCALAPPDATA%\tvcast\cache` on
  Windows). About 2 GB per hour must be free to begin.
- Windows: the TV downloads from this computer, so the firewall must allow TV Cast and the
  network must be private. The app says so when the TV doesn't ask for the video.
- Windows can't pause a conversion that is being replaced, so it is stopped instead and redone
  if needed.
- Duration comes from ffmpeg. If a subtitle track outlasts the video, the seek bar is too long.
- Sharing: anyone on the network can browse and play the shared playlist, as with any
  media server. Only one converted video is kept at a time; another one replaces it, and it is
  deleted after 20 minutes unused. When the TV jumps in a converted video it waits silently
  while that part is converted, which may freeze the Toshiba (unlike jumps from the app,
  which pause it first). It uses UDP port 1900 and TCP port 8200 (or any free port).
- Waking needs the TV's own setting, and works only on the same network. A TV that is fully
  off (not standby) can't be woken.
- The bundled ffmpeg is a GPL build. Sharing the app means following the GPL.

## Decisions

| Decision | Why |
|---|---|
| DLNA, not AirPlay | The TV returns 404 for the AirPlay video command pyatv uses. AirPlay 2 video needs Apple's encryption, which open-source senders don't do reliably |
| Sharing as a media server too, beside sending | Some TVs play what they fetch themselves more reliably than what they are sent |
| Wake-on-LAN, not VIDAA's remote-control protocol | Standard, needs no pairing or credentials taken from an app |
| Python and PySide6 | Reuses the proof of concept; same code for Ubuntu and macOS |
| Parse `ffmpeg -i` | The bundled ffmpeg comes without ffprobe |
| Draw subtitles into the picture | The TV ignored separate and embedded subtitles |
| Fixed-size slot for every 2 s of film | Any time is at a known byte, so the TV can jump anywhere in one file |
| GPL-3.0-or-later | The bundled ffmpeg is GPL |
| `.deb` contains its own Python, Qt and ffmpeg | Same versions everywhere, Ubuntu 22.04 and newer |
| Cache in `~/.cache`, not `/tmp` | `/tmp` is in memory on Ubuntu |

## Finding problems

The app logs commands to the TV, jumps, downloads and conversions to `~/.cache/tvcast/`
(`~/Library/Caches/tvcast/` on macOS, `%LOCALAPPDATA%\tvcast\cache\` on Windows):
`tvcast.log`, older hours as `tvcast.log.<date>`, and `crash.log`. Files are deleted a day after
their last line. "Report a problem…" saves them as one text file, without film names, folders
and links (`report.py`).

Fixed on 2026-12-16, found by running the tests on Windows: a jump during a conversion could
end it with "The process cannot access the file", because a cancelled run deleted a segment
still being read (`finish_in_thread` in `segments.py`). Reports and logs are read and written
as UTF-8, which Windows doesn't do by default.

Fixed on 2026-12-15: pressing Play while a failed playback was still being cleaned up left its
conversion running until the app closed, at about half the speed for everything else. Cleaning
up can't be interrupted any more (`undisturbed` in `controller.py`).

## Proof of concept

`airplay.py` and `dlna.py` are the original scripts. The app doesn't use them. They need
`pyatv==0.18.0` and `srptools<2`, which are no longer in `requirements.txt`.
