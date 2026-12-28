import asyncio
import os
import subprocess
import sys
import time
import tempfile
import unittest
from pathlib import Path, PurePosixPath

from tvcast.container import cache_dir, remove_stale_workspaces, settings_path
from tvcast.dlna.description import parse_description
from tvcast.dlna.careful import CarefulRenderer
from tvcast.dlna.renderer import didl
from tvcast.dlna.timecode import from_timecode, to_timecode
from tvcast.engine.inhibitor import WindowsInhibitor
from tvcast.media.buffering import BufferPolicy
from tvcast.media.probe import parse_info
from tvcast.media.subtitles import decode, files_beside
from tvcast.delivery.segments import SegmentConverter, SegmentStore
from tvcast.delivery.slots import SlotSource
from tvcast.delivery.encoding import screen_filters
from tvcast.log import LogFolder
from tvcast.media.previews import coarse_to_fine
from tvcast.models import Device, MediaInfo, PlayRequest, TrackChoice, TvCastError, TvState
from tvcast.playlist import Playlist, PlaylistItem
from tvcast.report import build_report
from tvcast.serving.ranges import UnsatisfiableRange, parse_range
from tvcast.media.mpegts import NULL_PACKET, filler, seamless
from tvcast.settings import Settings, SettingsStore
from tests.fake_tv import DESCRIPTION

PROBE = """Input #0, matroska,webm, from 'x.mkv':
  Metadata:
    title           : Whole film
  Duration: 02:05:48.10, start: 0.000000, bitrate: 2100 kb/s
  Stream #0:0: Video: hevc (Main 10), yuv420p10le(tv), 1920x1040 [SAR 1:1 DAR 24:13], 24 fps (default)
  Stream #0:1(eng): Audio: aac (LC), 48000 Hz, 5.1, fltp, 384 kb/s
    Metadata:
      title           : Commentary
  Stream #0:2[0x2](hin): Audio: ac3, 48000 Hz, stereo, fltp (default)
  Stream #0:3(tam): Subtitle: subrip (srt)
    Metadata:
      title           : Tamil (India)
  Stream #0:4: Subtitle: hdmv_pgs_subtitle
"""


class Units(unittest.TestCase):
    def test_timecode(self):
        self.assertEqual(to_timecode(3725.9), "01:02:05")
        self.assertEqual(from_timecode("01:02:05"), 3725)
        self.assertEqual(from_timecode("NOT_IMPLEMENTED"), 0)

    def test_probe(self):
        info = parse_info(Path("x.mkv"), PROBE)
        self.assertAlmostEqual(info.duration, 7548.1)
        self.assertEqual((info.video_codec, info.width, info.height), ("hevc", 1920, 1040))
        self.assertEqual([(a.language, a.title, a.layout, a.bitrate_kbps) for a in info.audio],
                         [("eng", "Commentary", "5.1", 384), ("hin", "", "stereo", None)])
        self.assertEqual(info.default_audio, 1)
        self.assertEqual([(s.language, s.title, s.is_text) for s in info.subtitles],
                         [("tam", "Tamil (India)", True), ("", "", False)])
        with self.assertRaises(TvCastError):
            parse_info(Path("x.mp3"), "nothing")

    def test_frame_is_always_16_by_9(self):
        def frame(width, height, aspect=1.0, limit=1080):
            media = MediaInfo(Path("x"), 1, width=width, height=height, pixel_aspect=aspect)
            return screen_filters(media, limit)
        self.assertEqual(frame(1920, 800)[0], "scale=1920:800")
        self.assertIn("pad=1920:1080:", frame(1920, 800)[2])
        self.assertEqual(frame(1920, 800, limit=720)[0], "scale=1280:534")
        self.assertEqual(frame(640, 480)[0], "scale=640:480")  # old TV shape: bars at the sides
        self.assertIn("pad=854:480:", frame(640, 480)[2])
        self.assertEqual(frame(720, 576, 64 / 45)[0], "scale=1024:576")  # widescreen DVD
        self.assertEqual(frame(1080, 1920)[0], "scale=608:1080")  # phone video

    def test_which_films_get_bars(self):
        def needs(width, height, aspect=1.0, duration=60, keep=True):
            media = MediaInfo(Path("x"), duration, width=width, height=height,
                              pixel_aspect=aspect)
            return PlayRequest(media, keep_shape=keep).needs_bars
        for size in ((1904, 784), (1920, 800), (640, 480), (1920, 1040)):
            self.assertTrue(needs(*size), size)
        for size in ((1920, 1080), (1920, 1072), (1280, 720), (854, 480), (0, 0)):
            self.assertFalse(needs(*size), size)
        self.assertFalse(needs(1440, 1080, aspect=4 / 3))  # 16:9 with wide pixels
        self.assertFalse(needs(1904, 784, duration=0))
        self.assertFalse(needs(1904, 784, keep=False))

    def test_subtitle_files_beside_a_video(self):
        with tempfile.TemporaryDirectory() as folder:
            video = Path(folder) / "Film [x].2018.mp4"
            names = ["Film [x].2018.en.srt", "Film [x].2018.srt", "Film [x].20189.srt",
                     "Other.srt", "Film [x].2018.txt"]
            for name in names:
                (Path(folder) / name).touch()
            self.assertEqual([p.name for p in files_beside(video)], names[:2])
            self.assertEqual(files_beside(Path(folder) / "gone/x.mp4"), ())

    def test_buffer_policy(self):
        policy = BufferPolicy()
        self.assertEqual(policy.target(1.9, 7500), 10)
        self.assertAlmostEqual(policy.target(0.8, 7500), 7500 * 0.28)
        self.assertFalse(policy.is_ready(9, 20, 1.9, 7500))
        self.assertTrue(policy.is_ready(12, 7, 1.7, 7500))
        self.assertFalse(policy.is_ready(100, 125, 0.8, 7500))
        self.assertTrue(policy.is_too_slow(7, 0.9))
        # Simulate: with the promised head start, playback never catches up
        speed, length = 0.8, 600
        head_start = policy.target(speed, length)
        self.assertTrue(all(min(length, head_start + speed * t) >= t for t in range(length)))

    def test_ranges(self):
        self.assertEqual(parse_range("bytes=5-", 10), (5, 9))
        self.assertEqual(parse_range("bytes=2-99", 10), (2, 9))
        self.assertEqual(parse_range("bytes=-3", 10), (7, 9))
        self.assertIsNone(parse_range(None, 10))
        with self.assertRaises(UnsatisfiableRange):
            parse_range("bytes=10-", 10)

    def test_filler_alignment(self):
        whole = NULL_PACKET * 3
        self.assertEqual(filler(188 * 7 + 50, 300), whole[50:350])

    def test_description(self):
        tv = parse_description(DESCRIPTION, "http://10.0.0.5:38400/a/desc.xml")
        self.assertEqual(tv, Device("Fake TV", "10.0.0.5", "http://10.0.0.5:38400/avt",
                                    "http://10.0.0.5:38400/rc"))
        self.assertIsNone(parse_description("<root/>", "http://x/"))
        self.assertIsNone(parse_description("not xml", "http://x/"))

    def test_playlist(self):
        playlist = Playlist()
        a, b, c = playlist.add([Path("a.mp4"), Path("b.mkv"), Path("notes.txt"), Path("c.avi")])
        playlist.current_id = a.id
        self.assertIs(playlist.neighbour(1), b)
        self.assertIsNone(playlist.neighbour(-1))
        playlist.reorder([c.id, a.id, b.id])
        self.assertIs(playlist.neighbour(-1), c)
        playlist.remove(a.id)
        self.assertIsNone(playlist.current)

    def test_settings(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "sub/settings.json"
            store = SettingsStore(path)
            fresh = store.load()
            self.assertEqual(fresh, Settings(library_id=fresh.library_id))
            self.assertTrue(fresh.library_id.startswith("uuid:"))
            playlist = Playlist()
            item, = playlist.add([Path("/a b.mkv")])
            item.tracks = TrackChoice(1, None, Path("/x.srt"))
            item.position = 754.0
            saved = Settings(Device("TV", "1.2.3.4", "http://a", None, "aa:bb:cc:dd:ee:ff"),
                             [item], item.id, sharing=True)
            store.save(saved)
            self.assertEqual(store.load(), saved)
            self.assertEqual(store.load().device.mac, "aa:bb:cc:dd:ee:ff")
            # A file from before positions were kept
            path.write_text('{"items": [{"path": "/b", "duration": 9, "id": "x", "tracks": '
                            '{"audio": null, "subtitle": null, "subtitle_file": null}}]}')
            self.assertEqual(store.load().items[0].position, 0)
            path.write_text("[broken")
            broken = store.load()
            self.assertEqual(broken, Settings(library_id=broken.library_id))

    def test_where_to_continue(self):
        def resume(position, duration=7200):
            return PlaylistItem(Path("a"), duration, position=position).resume_at
        self.assertEqual(resume(3000), 3000)
        self.assertEqual(resume(5), 0)
        self.assertEqual(resume(7100), 0)  # credits
        self.assertEqual(resume(3000, 0), 3000)  # length not known yet

    def test_previews_cover_the_film_early(self):
        order = list(coarse_to_fine(400))
        self.assertEqual(sorted(order), list(range(400)))
        self.assertGreater(max(order[:13]), 380)
        self.assertEqual(sorted(coarse_to_fine(1)), [0])

    def test_titles_the_tv_can_read(self):
        text = didl("http://a/?x&y", "video/mp4", "a\x01b\udcff <&> " + "x" * 500)
        self.assertIn("<dc:title>a b? &lt;&amp;&gt; x", text)
        self.assertLess(len(text), 900)
        text.encode()

    def test_logs_are_kept_for_a_day(self):
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            for name, hours in (("tvcast.log.2026-01-01_10", 25), ("tvcast.log.2026-01-02_09", 2),
                                ("tvcast.log", 0)):
                (folder / name).write_text(f"{hours} hours ago")
                os.utime(folder / name, (time.time() - hours * 3600,) * 2)
            (folder / "settings.json").write_text("x")
            text = LogFolder(folder).text()
            self.assertNotIn("25 hours", text)
            self.assertLess(text.index("2 hours"), text.index("0 hours"))
            self.assertEqual(len(list(folder.iterdir())), 3)

    def test_report_hides_private_things(self):
        log = ("ffmpeg failed: /home/me/Films/It's: secret (2020).mkv: Invalid data\n"
               "/home/me/Old one.mkv: gone\n/media/me/USB/Other film.mkv: gone\n"
               "Can't send http://192.168.1.2:4/abcdefghijklmn_-/video.ts\njump to 5\n")
        home = PurePosixPath("/home/me")  # as on Linux, also when testing elsewhere
        text = build_report(log, [home / "Films/It's: secret (2020).mkv"], home)
        for word in ("secret", "Old one", "Other film", "/me", "abcdefgh"):
            self.assertNotIn(word, text)
        self.assertIn("jump to 5", text)
        self.assertIn("TV Cast 0", text)

    def test_report_hides_windows_paths(self):
        log = ("failed: C:\\Users\\me\\secret.mkv: gone\nfailed: D:\\Old one.mkv\n"
               "Can't send http://192.168.1.2:4/x\n")
        text = build_report(log, [], Path("/home/me"))
        for word in ("secret", "Old one"):
            self.assertNotIn(word, text)
        self.assertIn("http://192.168.1.2:4/x", text)

    def test_leftovers_of_a_crash_are_deleted(self):
        ended = subprocess.Popen([sys.executable, "-c", ""])
        ended.wait()
        with tempfile.TemporaryDirectory() as folder:
            for pid in (ended.pid, os.getpid()):
                (Path(folder) / f"work-{pid}").mkdir()
            remove_stale_workspaces(Path(folder))
            self.assertEqual([p.name for p in Path(folder).iterdir()], [f"work-{os.getpid()}"])

    def test_windows_inhibitor_asks_and_releases(self):
        calls = []
        inhibitor = WindowsInhibitor(calls.append)
        asyncio.run(inhibitor.acquire())
        asyncio.run(inhibitor.release())
        self.assertEqual(calls, [0x80000001, 0x80000000])

    @unittest.skipUnless(sys.platform == "win32", "Windows only")
    def test_windows_folders_are_local_and_roaming(self):
        self.assertIn("Local", str(cache_dir()))
        self.assertIn("Roaming", str(settings_path()))

    def test_subtitle_encodings(self):
        self.assertEqual(decode("தமிழ்".encode()), "தமிழ்")
        self.assertEqual(decode("é".encode("cp1252")), "é")
        self.assertEqual(decode("é".encode("utf-16")), "é")


def packet(pid, start=False, payload=b"x" * 184):
    return bytes([0x47, 0x40 * start | pid >> 8, pid & 255, 0x10]) + payload


class FakeJob:
    """Writes a segment every few milliseconds."""
    started = []

    def __init__(self, folder, first, count, pattern):
        self.running, self.failed, self.elapsed = True, False, 1.0
        FakeJob.started.append(first)
        self._task = asyncio.create_task(self._write(folder, first, count, pattern))

    async def _write(self, folder, first, count, pattern):
        for number in range(first, first + count):
            await asyncio.sleep(0.02)
            (folder / (pattern % number)).write_bytes(packet(256, True, bytes([number]) * 184))
        self.running = False

    async def wait(self):
        pass

    async def stop(self):
        self._task.cancel()
        await asyncio.gather(self._task, return_exceptions=True)
        self.running = False


class Segments(unittest.IsolatedAsyncioTestCase):
    SLOT = 188 * 40

    async def asyncSetUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name)
        self.store = SegmentStore(self.folder / "store", self.SLOT)
        FakeJob.started = []

        async def start(first, count, pattern):
            return FakeJob(self.folder, first, count, pattern)
        self.converter = SegmentConverter(self.folder, self.store, 60, start)
        self.converter.POLL = 0.01
        self.addAsyncCleanup(self.converter.close)

    async def read(self, source, start, end):
        return b"".join([c async for c in source.chunks(start, end)])

    async def test_any_part_can_be_read_first(self):
        source = SlotSource(self.store, self.converter, self.SLOT)
        self.assertEqual(source.size, 60 * self.SLOT)
        for number in (40, 5, 41):
            data = await self.read(source, number * self.SLOT, (number + 1) * self.SLOT - 1)
            self.assertEqual(len(data), self.SLOT)
            self.assertEqual(data[4:188], bytes([number]) * 184)
            self.assertTrue(data.endswith(NULL_PACKET))
        # 41 was nearly ready, or is converted again; nothing else may start over
        self.assertEqual(FakeJob.started[:2], [40, 5])
        async with asyncio.timeout(10):  # the rest follows by itself, each part once
            while self.converter.ready_from(0) < 60:
                await asyncio.sleep(0.01)
        crossing = await self.read(source, self.SLOT - 100, self.SLOT + 99)
        self.assertEqual(crossing, NULL_PACKET[-100:] + packet(256, True, bytes([1]) * 184)[:100])

    async def test_reader_left_behind_by_a_jump_still_gets_data(self):
        """A TV that heard nothing for 6 s while a jump was prepared froze for good."""
        source = SlotSource(self.store, self.converter, self.SLOT)
        reader = source.chunks(5 * self.SLOT, 60 * self.SLOT - 1)
        async with asyncio.timeout(2):
            data = await anext(reader)
            while len(data) < self.SLOT:
                data += await anext(reader)
            source.begin_jump(40)
            self.converter.request(40)
            received = bytearray()
            while len(received) < 3 * self.SLOT:
                received += await anext(reader)
        self.assertEqual(len(received) % 188, 0)
        self.assertEqual(set(received[::188]), {0x47})  # still a valid stream
        self.assertEqual(FakeJob.started, [5, 40])  # didn't pull the conversion back
        # Once the jump is over, a download may need a part that was skipped
        source.end_jump()
        async with asyncio.timeout(5):
            while bytes([12]) * 184 not in received:
                received += await anext(reader)
        await reader.aclose()

    async def test_close_releases_a_waiting_reader(self):
        waiting = asyncio.create_task(self.converter.wait_for(59))
        await asyncio.sleep(0.01)
        await self.converter.close()
        with self.assertRaises(TvCastError):
            await waiting

    async def test_cover_until_the_jump(self):
        cover = SegmentStore(self.folder / "cover", self.SLOT)
        cover.put(0, packet(256, True, b"C" * 184))
        source = SlotSource(self.store, self.converter, self.SLOT, cover)
        self.assertEqual((await self.read(source, 0, 187))[4:8], b"CCCC")
        # Reading ahead gets filler, and must not move the conversion
        self.assertEqual(await self.read(source, self.SLOT, self.SLOT + 187), NULL_PACKET)
        self.assertEqual(FakeJob.started, [])
        source.end_jump()
        self.assertEqual((await self.read(source, self.SLOT, self.SLOT + 187))[4], 1)

    async def test_cover_hides_a_beginning_that_is_converted(self):
        cover = SegmentStore(self.folder / "cover", self.SLOT)
        for number in range(8):
            cover.put(number, packet(256, True, b"C" * 184))
            self.store.put(number, packet(256, True, b"F" * 184))
        source = SlotSource(self.store, self.converter, self.SLOT, cover, film_from=5)

        async def shown():
            return b"".join([(await self.read(source, n * self.SLOT, n * self.SLOT + 187))[4:5]
                             for n in range(8)])
        self.assertEqual(await shown(), b"CCCCCFFF")
        source.begin_jump(2)  # the user chose another time before the TV got there
        self.assertEqual(await shown(), b"CCFFFFFF")
        source.end_jump()
        self.assertEqual(await shown(), b"FFFFFFFF")

    def test_counters_join_up(self):
        raw = (packet(0, True) + packet(0x1000, True) + packet(256, True)
               + packet(256) * 20 + packet(257, True) + packet(257) * 15)
        result = seamless(raw)
        packets = [result[i:i + 188] for i in range(0, len(result), 188)]
        for pid in (0, 0x1000, 256, 257):
            counters = [p[3] & 15 for p in packets if (p[1] & 31) << 8 | p[2] == pid]
            self.assertEqual(counters, [n % 16 for n in range(len(counters))])
            self.assertEqual(counters[-1], 15)
        payload = b"".join(p[4:] if p[3] & 0x30 == 0x10 else p[5 + p[4]:]
                           for p in packets if p[1] & 1 and p[2] == 0)
        self.assertEqual(payload, b"x" * 184 * 21)



class StateTv:
    """Answers with the given states, then repeats the last."""

    def __init__(self, *states):
        self.states, self.sent = list(states), []

    async def state(self):
        return self.states.pop(0) if len(self.states) > 1 else self.states[0]

    async def seek(self, seconds):
        self.sent.append(seconds)

    async def pause(self):
        self.sent.append("pause")

    async def set_volume(self, level):
        self.sent.append(level)

    async def stop(self):
        await asyncio.sleep(60)


class Careful(unittest.IsolatedAsyncioTestCase):
    def tv(self, *states):
        self.fake = StateTv(*states)
        return CarefulRenderer(self.fake, rest=0.01, patience=0.5, stop_timeout=0.05)

    async def test_waits_while_the_tv_changes_state(self):
        await self.tv(TvState.TRANSITIONING, TvState.TRANSITIONING, TvState.PLAYING).seek(5)
        self.assertEqual((self.fake.sent, len(self.fake.states)), ([5], 1))

    async def test_no_jump_or_pause_without_a_video(self):
        tv = self.tv(TvState.STOPPED)
        with self.assertRaises(TvCastError):
            await tv.seek(5)
        await tv.pause()
        self.assertEqual(self.fake.sent, [])

    async def test_never_pauses_twice(self):
        await self.tv(TvState.PAUSED).pause()
        self.assertEqual(self.fake.sent, [])

    async def test_volume_stays_in_range(self):
        tv = self.tv(TvState.PLAYING)
        await tv.set_volume(140)
        await tv.set_volume(-3)
        self.assertEqual(self.fake.sent, [100, 0])

    async def test_a_silent_tv_does_not_hold_up_stopping(self):
        async with asyncio.timeout(1):
            with self.assertRaises(TvCastError):
                await self.tv(TvState.PLAYING).stop()
