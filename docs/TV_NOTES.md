# TV notes: Toshiba 43C450ME (VIDAA)

Observed on 2026-12-15 at 192.168.31.105. The address may change.

**DLNA**
- Description: `http://<ip>:38400/MediaServer/rendererdevicedesc.xml`
- Didn't answer SSDP in an early search, so `VidaaFinder` also checks port 38400.
- The first play shows a permission prompt on the TV. While it is open the TV already
  reports `PLAYING`. Playback is only real once it downloads and the position moves.
- `GetPositionInfo` can return the previous video's position just after loading, and
  always reports a duration of zero.
- Pause and `REL_TIME` seek work.
- With equal-size slots, the TV asks for almost exactly the right byte, then reads 1 MB before it.
- It reads about 30 MB ahead. **If it runs out of video it gets stuck:** the position freezes and
  it ignores every later jump (app log, 17:43: stuck at 708 s while a jump took 11 s to
  prepare). So the app pauses it before moving the converter, and resumes just before the jump.
- After several of these, the TV accepted new videos but never fetched them. It played again
  later the same day, probably after a restart.
- **It freezes when a download it waits for stays silent for about 5 s.** In every recorded jump,
  silences of 6 s and 11 s froze it, up to 4 s was fine, and jumps where it had enough video were
  fine even after 8 s. It happens when a jump comes soon after another. `SlotSource` now sends null
  packets to a download that the conversion has left (not yet tried on the TV).
- After a freeze it returns to its home screen, then accepts videos but never fetches them. Stop and
  loading again don't help; a restart does. DLNA has no reset command. Port 36669 is the VIDAA app's
  remote control (needs pairing); no restart command is known.
- **It gives up on a video that is nearly all null packets** ("couldn't play", seen twice on
  2026-12-15): the still picture at 0:00 used 5% of each slot. With the stream filled to 2.5 Mbit/s
  it started mid-film 3 times out of 3. See `STILL_RATE`.
- **Failed jump, 2026-12-16 on the Mac:** told to jump to 1783 s, it fetched 1.9% of the file instead
  of 30%, twice, though its position said 1783. The stream began with the film's own black opening
  (97% null packets in the first slot) and went on with the still picture, because a fast computer
  had already converted the beginning. Now the still picture always hides it. The owner
  confirmed the film plays since then. A film with a black opening played from 0:00 still begins nearly empty.
- Loading a new video while the old one is paused works, without sending Stop.
- Volume has its own permission prompt. Until it is approved, `SetVolume` is accepted but
  `GetVolume` keeps returning the old value. The app then shows a hint to check the TV.

**Formats**
- Played: MP4; MKV with HEVC 1080p and AAC 5.1; MPEG-TS with H.264 and AAC 5.1.
- HLS: reads the playlist, then stops.
- Streams without a Content-Length: closed at once.
- Subtitles embedded in MKV weren't shown. Separate .srt files were never requested.

- Stretches pictures that aren't 16:9 to fill the screen (seen with a 1920x800 film).
  Converted video therefore always gets a 16:9 frame with black bars. The TV also
  stretches originals sent directly (1904x784 MP4, 2026-12-16), so those are converted too.

**Hisense 40A4QE (VIDAA, AirPlay source version 377.40), 2026-12-28.** Four on the network,
e.g. "hood" at 192.168.31.123 (was 192.168.31.106 earlier that day).
- The DLNA renderer is on port **18400**, not 38400, with the same paths (`/MediaServer/rendererdevicedesc.xml`,
  `/upnp/control/mingusavtr`). Other open ports: 3366, 3367, 7000 (AirPlay), 11669, 11679, 36669.
- They do answer SSDP. On the Windows computer, nothing was found at first because Windows
  sent multicast through a Wi-Fi Direct adapter ("Local Area Connection*", 169.254.x.x,
  metric 25 against Wi-Fi's 45), and the port scan used that route to pick the network
  (it scanned 127.0.0.x). Both now use the computer's real addresses (`lan_addresses`).
- Their description's `modelDescription` lists `mac=`, `macWifi=` and `macEthernet=`.
- They browsed the app's shared library by themselves (read its description).
- AirPlay `/info` gives the name and model; features lack bit 0 (the older video command), so
  AirPlay can't play video on them with open-source tools either.

**AirPlay**
- Pairing works, but `/play` returns 404. Only Apple's newer method seems supported.

Also on the network: a Jio Set Top Box that offers a DLNA renderer. Not tested.
