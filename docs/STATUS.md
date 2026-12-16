# Development status

Last updated: 2026-12-15. Update this file at the end of every session.

## Now

Version 0.1.0 runs from source and builds as a standalone `.deb`. Next: **install the
package and use it**, then decide how to publish it.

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
| Black bars so films aren't stretched (with subtitles) | Yes | **Not confirmed** |
| Playlist: add, remove, play next | Yes | **No** |
| Drop files or folders on the window | Yes | Not needed. Works from GNOME Files in a headless GNOME session |
| Reorder the playlist by dragging | No | Not needed; confirm on a real desktop |
| Window, settings saved between runs | Yes | Yes, used by hand |
| Freeze the picture while changing tracks | Yes | **Not confirmed** |
| Arrow keys: volume and 10-second jumps | Yes | **Not confirmed** |
| Standalone `.deb` | Tests pass inside it | Install only simulated |
| Keep computer awake | No | No |

## Next

1. [ ] Check on the TV that films with subtitles are no longer stretched
2. [ ] Check whether films **without** subtitles are stretched. If so, offer conversion
       for those too, or find the TV's picture-size setting
3. [ ] Check on the TV that changing subtitles freezes the picture instead of leaving the player
4. [ ] Online subtitle search (see below). Waiting for a decision and an API key
5. [ ] Install the `.deb` on Ubuntu 22.04, 24.04 and 26.04
6. [ ] Publish: choose a public contact, put the code on GitHub, attach the `.deb`
7. [ ] macOS: run the tests on a Mac, then `.app` and `.dmg` (must be built on a Mac)

### Online subtitle search

Proposed: OpenSubtitles.com. Its help page gives 5 downloads a day without an account and 20
with a free one. Other sources say the app also needs a free API key; check its terms before
shipping a shared key. SubDL is an alternative, also with a key; its limits weren't found.

Plan: a `SubtitleProvider` interface in `ports.py`, one class per service, and a
"Find online…" entry in the subtitle list. A download becomes a normal external subtitle
file, so playback needs no changes. Searching sends the film's name to the service.

## Later

- [ ] Enter a TV's IP address by hand
- [ ] Image subtitles (PGS, VobSub), using ffmpeg's `overlay` filter
- [ ] Graphics-chip encoding: VAAPI failed to start with the bundled ffmpeg, cause unknown
- [ ] HDR video with subtitles: colours will be wrong without tone mapping
- [ ] An address for problem reports: the app only saves a file, the user sends it

## Known limits

- Converting a full film with subtitles can take a few GB in `~/.cache/tvcast`, deleted when
  playback stops. About 2 GB per hour must be free to begin.
- Duration comes from ffmpeg. If a subtitle track outlasts the video, the seek bar is too long.
- The bundled ffmpeg is a GPL build. Sharing the app means following the GPL.

## Decisions

| Decision | Why |
|---|---|
| DLNA, not AirPlay | The TV returns 404 for the AirPlay video command pyatv uses |
| Python and PySide6 | Reuses the proof of concept; same code for Ubuntu and macOS |
| Parse `ffmpeg -i` | The bundled ffmpeg comes without ffprobe |
| Draw subtitles into the picture | The TV ignored separate and embedded subtitles |
| Fixed-size slot for every 2 s of film | Any time is at a known byte, so the TV can jump anywhere in one file |
| GPL-3.0-or-later | The bundled ffmpeg is GPL |
| `.deb` contains its own Python, Qt and ffmpeg | Same versions everywhere, Ubuntu 22.04 and newer |
| Cache in `~/.cache`, not `/tmp` | `/tmp` is in memory on Ubuntu |

## Finding problems

The app logs commands to the TV, jumps, downloads and conversions to `~/.cache/tvcast/`:
`tvcast.log`, older hours as `tvcast.log.<date>`, and `crash.log`. Files are deleted a day after
their last line. "Report a problem…" saves them as one text file, without film names, folders
and links (`report.py`).

Fixed on 2026-12-15: pressing Play while a failed playback was still being cleaned up left its
conversion running until the app closed, at about half the speed for everything else. Cleaning
up can't be interrupted any more (`undisturbed` in `controller.py`).

## Proof of concept

`airplay.py` and `dlna.py` are the original scripts. The app doesn't use them. They need
`pyatv==0.18.0` and `srptools<2`, which are no longer in `requirements.txt`.
