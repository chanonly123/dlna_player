# Architecture

Small components that receive what they need through their constructor.
`ports.py` defines the interfaces, and `container.py` is the only place that creates
and connects the engine's components. `__main__.py` does the same for the window.

```
ui/ (Qt thread)                engine (asyncio thread)
MainWindow ─ Presenter ─ AsyncBridge ─ PlaybackController
                                        ├─ Renderer ........ dlna/ ────────► TV
                                        ├─ DeliveryPlanner . delivery/, media/
                                        ├─ MediaServer ..... serving/ ◄───── TV downloads
                                        ├─ Waker ........... wake.py ──────► TV (Wake-on-LAN)
                                        └─ SleepInhibitor ┐ shared (SharedInhibitor)
                               MediaLibrary ─────────────┘ sharing/ ◄───── TV browses, downloads
                                 └─ DeliveryPlanner (the same strategies)
```

| Folder | Responsibility |
|---|---|
| `models.py`, `ports.py` | Shared data and interfaces. No I/O |
| `dlna/` | Finding and controlling TVs |
| `media/` | Running ffmpeg, reading tracks, subtitles, buffer policy |
| `delivery/` | Turning a request into something the TV can download |
| `serving/` | HTTP server and the files it sends (`send` answers byte ranges for both servers) |
| `sharing/` | DLNA media server: SSDP announcements, description, ContentDirectory, events |
| `wake.py` | Wake-on-LAN, and reading a TV's network card address from the ARP table |
| `engine/` | One playback from start to end, and its status |
| `ui/` | Widgets with no logic; `Presenter` connects them to the engine |

## Delivery strategies

The planner uses the first strategy that accepts the request, cheapest first.

| Strategy | When | Cost |
|---|---|---|
| `DirectStrategy` | Default audio, no subtitles, 16:9 | None |
| `RemuxStrategy` | Another audio track, 16:9 | Copies the file first |
| `BurnInStrategy` | Any subtitles, or black bars | Re-encodes while playing |

"Prevent stretching" off (`PlayRequest.keep_shape`) sends other shapes untouched too.

To support something new, add a strategy and list it in `container.py`.

## Playing while converting

The TV needs a fixed file size, looks at the end to find the length, and finds a time by
reading around the byte where it expects it. So `SlotSource` presents the whole film as one
file, with a slot of equal size for every 2 seconds:

```
slot 0                    slot 1                    ...   last slot
[ video | null packets ]  [ video | null packets ]        [ video | null packets ]
```

- `SegmentConverter` runs one ffmpeg at a time and moves it to where video is needed. Finished
  segments stay on disk, so nothing is converted twice. It fills gaps afterwards.
- `SlotSource` waits for a segment that doesn't exist yet. Null packets are made while sending.
- `media/mpegts.py` makes any two segments join without a break.
- Segment times are film times, so the TV's position is the film's position.
- Before a jump, `prepare_seek` gets a few seconds ready, then the TV is told to jump.
- Playback always begins at 0:00. To start later, the first slots hold a still picture of the
  wanted moment (the cover) until the TV has jumped. **Never let the server go silent there:**
  the TV then ignores commands.
- The TV is paused while a jump is prepared, so that it can't run out of video.
- A jump the TV ignores is repeated once, then the playback is restarted at the target. The seek
  bar shows the target until the TV arrives.

`BufferPolicy` decides when to start. At conversion speed `s` (with a 10% safety margin)
and duration `D`, it waits for `max(10 s, D × (1 − s))` of video. Below 1.2× speed,
`BurnInStrategy` first moves to a lower quality profile.

## Replacing what is on the TV

Sending `Stop` makes the TV leave its player. So when something is already on the TV,
`PlaybackController` pauses it, suspends its conversion, prepares the replacement, and loads
that directly. If the TV doesn't request the new video in time, it falls back to stopping first.

## Talking to the TV

`CarefulRenderer` wraps the plain `DlnaRenderer`. Requests go out one at a time, with a rest
after each command. It waits while the TV is changing state, never jumps on a stopped TV, and
never pauses twice. `PlaybackController` adds the rest: the newest of several jumps wins, jumps end
5 s before the end, and one bad answer ("stopped", position 0, no reply) is not believed until
it's repeated.

## Previews

`FramePreviews` makes 400 to 800 small pictures per long film, coarse to fine, as soon as a video is
opened. It runs at low priority and waits while the TV needs video. Hovering shows the nearest
picture that is ready, then the exact one.

## Rules

- Engine objects are used only from the asyncio thread, through `AsyncBridge`.
- Raise `TvCastError` for problems the user should read; its text is shown as is.
- Anything that starts a process or creates a folder must clean up when cancelled, and the
  cleaning itself must run inside `undisturbed`.
