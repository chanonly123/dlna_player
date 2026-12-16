"""The whole engine with real ffmpeg and real HTTP, against a fake TV."""
import asyncio
import tempfile
import unittest
from pathlib import Path

from tvcast.container import build_engine
from tvcast.dlna.description import DescriptionLoader
from tvcast.engine.controller import Timing
from tvcast.media.buffering import BufferPolicy
from tvcast.media.ffmpeg import Ffmpeg, find_ffmpeg
from tvcast.models import Phase, PlayRequest, TrackChoice
from tests.fake_tv import FakeTv

FAST = Timing(poll=0.05, approve_hint=0.2, start_timeout=3.0, refusal_grace=0.2, volume_check=0.05,
              switch_timeout=0.5, landing=0.5, hung_hint=0.5)
SRT = "1\n00:00:00,000 --> 00:00:40,000\nHELLO SUBTITLE\n"


class Playback(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.folder.cleanup)
        root = Path(cls.folder.name)
        (root / "s.srt").write_text(SRT)
        cls.clip = root / "it's a [test], 50%.mkv"  # awkward on purpose

        async def make():
            await Ffmpeg(find_ffmpeg()).run([
                "-f", "lavfi", "-i", "color=black:s=320x180:r=24:d=40",
                "-f", "lavfi", "-i", "sine=440:d=40", "-f", "lavfi", "-i", "sine=880:d=40",
                "-i", str(root / "s.srt"), "-map", "0", "-map", "1", "-map", "2", "-map", "3",
                "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", "-c:s", "srt",
                "-metadata:s:a:0", "language=eng", "-metadata:s:a:1", "language=hin",
                "-disposition:a:0", "default", str(cls.clip)])
        asyncio.run(make())

    async def start(self, **tv_options):
        self.tv = FakeTv(**tv_options)
        await self.tv.start()
        self.addAsyncCleanup(self.tv.close)
        self.cache = Path(self.folder.name) / "cache"
        self.engine = await build_engine(self.cache)
        self.addAsyncCleanup(self.engine.close)
        self.controller = self.engine.controller
        self.controller._timing = FAST
        self.history = []
        self.controller.on_status = self.history.append
        device = await DescriptionLoader(self.engine._http).load(self.tv.location)
        self.assertEqual(await self.controller.select_device(device), 11)
        self.media = await self.engine.prober.probe(self.clip)
        self.assertAlmostEqual(self.media.duration, 40, delta=0.2)

    async def until(self, phase, timeout=30):
        async with asyncio.timeout(timeout):
            while self.controller.status.phase is not phase:
                await asyncio.sleep(0.02)

    async def play(self, tracks=TrackChoice(), start=0.0):
        await self.controller.play(PlayRequest(self.media, tracks, start))

    async def test_direct_controls(self):
        await self.start()
        self.assertEqual(len(self.media.audio), 2)
        await self.play()
        await self.until(Phase.PLAYING)
        self.assertEqual(self.tv.body, self.clip.read_bytes()[:100000])
        await self.controller.pause()
        await asyncio.sleep(0.15)
        self.assertIs(self.controller.status.phase, Phase.PAUSED)
        await self.controller.resume()
        await self.controller.seek(30)
        self.assertGreaterEqual(self.tv.position, 30)
        self.assertTrue(await self.controller.set_volume(20))
        self.assertEqual(self.tv.volume, 20)
        await self.controller.stop()
        self.assertIs(self.controller.status.phase, Phase.IDLE)
        self.assertEqual(self.tv.state, "STOPPED")

    async def test_wide_film_gets_bars_without_subtitles(self):
        await self.start()
        wide = Path(self.folder.name) / "wide.mp4"
        await Ffmpeg(find_ffmpeg()).run([
            "-f", "lavfi", "-i", "color=white:s=476x196:r=24:d=20",
            "-f", "lavfi", "-i", "sine=d=20", "-preset", "ultrafast", str(wide)])
        self.media = await self.engine.prober.probe(wide)
        await self.play(start=10)
        await self.until(Phase.PLAYING)
        saved = Path(self.folder.name) / "bars.ts"
        source = self.controller._on_tv.delivery.source
        saved.write_bytes(b"".join([c async for c in source.chunks(0, source.size - 1)]))
        info = await self.engine.prober.probe(saved)
        self.assertTrue(info.fits_screen)
        self.assertEqual(info.width, 476)
        # Not wanted: the original
        await self.controller.stop()
        await self.controller.play(PlayRequest(self.media, keep_shape=False))
        await self.until(Phase.PLAYING)
        self.assertFalse(self.controller._on_tv.delivery.converts)

    async def test_reaches_the_end(self):
        await self.start(length=40)
        await self.play()
        await self.until(Phase.FINISHED)

    async def test_stopped_on_the_tv(self):
        await self.start()
        await self.play()
        await self.until(Phase.PLAYING)
        self.tv.state = "STOPPED"
        await self.until(Phase.IDLE)

    async def test_refused_video(self):
        await self.start(refuses=True)
        await self.play()
        await self.until(Phase.FAILED)
        self.assertIn("couldn't play", self.controller.status.message)

    async def test_permission_prompt(self):
        await self.start(asks_permission=True)
        self.assertFalse(await self.controller.set_volume(20))
        await self.play()
        await self.until(Phase.FAILED)
        self.assertTrue(any("allow this device" in s.message for s in self.history))
        self.assertFalse(any(s.phase is Phase.PLAYING for s in self.history))

    async def test_other_audio_track(self):
        await self.start()
        await self.play(TrackChoice(audio=1), start=12)
        await self.until(Phase.PLAYING)
        self.assertIn("Seek", self.tv.actions)
        copy, = self.cache.glob("work-*/*/video.mkv")
        info = await self.engine.prober.probe(copy)
        self.assertEqual([a.language for a in info.audio], ["hin"])
        await self.controller.stop()
        self.assertFalse(list(self.cache.glob("work-*/*")))

    async def test_burned_subtitles_and_seek(self):
        await self.start()
        await self.play(TrackChoice(subtitle=0))
        await self.until(Phase.PLAYING)
        self.assertEqual(self.tv.body[0], 0x47)
        delivery = self.controller._on_tv.delivery
        # The complete stream must decode, last as long as the film, and show text
        saved = Path(self.folder.name) / "whole.ts"
        saved.write_bytes(b"".join(
            [c async for c in delivery.source.chunks(0, delivery.source.size - 1)]))
        self.assertEqual(saved.stat().st_size, delivery.source.size)
        info = await self.engine.prober.probe(saved)
        self.assertAlmostEqual(info.duration, 40, delta=0.5)
        self.assertTrue(await self.has_text(saved, 5))
        self.assertTrue(await self.has_text(saved, 38))  # inside the ending
        self.assertFalse(await self.has_text(self.clip, 5))

        await self.controller.seek(20)  # the TV jumps by itself, in the same file
        self.assertIs(self.controller._on_tv.delivery, delivery)
        self.assertIs(self.controller.status.phase, Phase.PLAYING)
        self.assertGreaterEqual(self.tv.position, 20)

        await self.play(TrackChoice(subtitle=0), start=20)
        await self.until(Phase.PREPARING)
        await self.until(Phase.PLAYING)
        self.assertGreaterEqual(self.controller.status.position, 18)
        # A real TV refused a still picture that was nearly all filler
        cover = self.controller._on_tv.delivery.source._cover
        self.assertGreater(min(cover.size(n) for n in range(1, 10)), 500_000)
        await self.controller.seek(5)  # earlier than where we started
        self.assertIs(self.controller.status.phase, Phase.PLAYING)
        self.assertLess(self.tv.position, 15)
        before = self.tv.actions.count("Seek")
        delivery = self.controller._on_tv.delivery
        for number in range(5, 18):
            delivery._converter._store.discard(number)
        await asyncio.gather(*(self.controller.seek(p) for p in (30, 12, 24)))
        self.assertEqual(self.tv.actions.count("Seek"), before + 1)  # only the last one
        self.assertGreaterEqual(self.tv.position, 24)
        await self.controller.stop()
        self.assertFalse(list(self.cache.glob("work-*/*")))

    async def test_jumps_while_preparing(self):
        await self.start()
        await self.play(TrackChoice(subtitle=0))
        await self.until(Phase.PREPARING)
        task = self.controller._task
        for position in (10, 25, 22):
            await self.controller.seek(position)
            await asyncio.sleep(0.05)
        await self.until(Phase.PLAYING)
        self.assertIs(self.controller._task, task)  # never started over
        self.assertGreaterEqual(self.controller.status.position, 20)
        self.assertEqual(self.tv.actions.count("Seek"), 1)

    async def test_lowers_quality_on_a_slow_computer(self):
        await self.start()
        strategy = self.controller._planner._strategies[-1]
        strategy._policy = BufferPolicy(comfortable_speed=1e6, measure_for=0)
        await self.play(TrackChoice(subtitle=0), start=20)
        await self.until(Phase.PLAYING)
        self.assertEqual(self.controller._on_tv.delivery._converter._store.name, "480p")
        self.assertTrue(any("too slow for 720p" in s.message for s in self.history))
        self.assertGreaterEqual(self.controller.status.position, 18)

    async def test_jump_the_tv_ignores_is_repeated(self):
        await self.start(rate=1.0)
        await self.play()
        await self.until(Phase.PLAYING)
        self.tv.ignore_seeks = 1
        await self.controller.seek(30)
        shown = set()
        for _ in range(60):
            shown.add(round(self.controller.status.position))
            await asyncio.sleep(0.02)
        self.assertGreaterEqual(min(shown), 30)  # never snaps back
        self.assertEqual(self.tv.actions.count("Seek"), 2)
        self.assertGreaterEqual(self.tv.position, 30)

    async def test_stuck_tv_is_restarted_where_the_user_wanted(self):
        await self.start(rate=1.0)
        await self.play(TrackChoice(subtitle=0))
        await self.until(Phase.PLAYING)
        self.tv.stuck = True
        await self.controller.seek(24)
        await self.until(Phase.PREPARING)
        await self.until(Phase.PLAYING)
        self.assertGreaterEqual(self.tv.position, 22)
        self.assertGreaterEqual(self.controller.status.position, 22)

    async def test_jump_while_paused_stays_paused(self):
        await self.start(rate=1.0)
        await self.play(TrackChoice(subtitle=0))
        await self.until(Phase.PLAYING)
        self.tv.actions.clear()
        await self.controller.seek(20)
        steps = [a for a in self.tv.actions if a in {"Pause", "Play", "Seek"}]
        self.assertEqual(steps, ["Pause", "Play", "Seek"])  # no running dry meanwhile
        await asyncio.sleep(0.3)
        await self.controller.pause()
        await self.controller.seek(10)
        await asyncio.sleep(0.3)
        self.assertEqual(self.tv.state, "PAUSED_PLAYBACK")
        self.assertIs(self.controller.status.phase, Phase.PAUSED)
        self.assertAlmostEqual(self.tv.position, 10, delta=2)

    async def test_changing_tracks_freezes_instead_of_stopping(self):
        await self.start()
        await self.play()
        await self.until(Phase.PLAYING)
        before = len(self.tv.actions)
        await self.play(TrackChoice(subtitle=0), start=10)
        await self.until(Phase.PREPARING)
        await asyncio.sleep(0.1)
        self.assertEqual(self.tv.state, "PAUSED_PLAYBACK")
        await self.until(Phase.PLAYING)
        # From subtitles to other subtitles: the first conversion must be cleaned up
        await self.play(TrackChoice(subtitle_file=Path(self.folder.name) / "s.srt"), start=12)
        await self.until(Phase.PREPARING)
        await self.until(Phase.PLAYING)
        self.assertNotIn("Stop", self.tv.actions[before:])
        self.assertEqual(len(list(self.cache.glob("work-*/*"))), 1)
        # Stopping while the picture is frozen must still stop the TV
        await self.play(TrackChoice(subtitle=0), start=10)
        await self.until(Phase.PREPARING)
        await asyncio.sleep(0.05)
        await self.controller.stop()
        self.assertEqual(self.tv.state, "STOPPED")
        self.assertFalse(list(self.cache.glob("work-*/*")))

    async def test_nothing_keeps_converting_after_a_failure(self):
        """Pressing Play while a failed playback was being cleaned up left it running."""
        await self.start(refuses=True)
        self.tv.slow_stop = 1.0
        await self.play(TrackChoice(subtitle=0))
        async with asyncio.timeout(20):
            while "Stop" not in self.tv.actions:
                await asyncio.sleep(0.01)
        self.tv.refuses = False
        await self.play()
        await self.until(Phase.PLAYING)
        self.assertFalse(list(self.cache.glob("work-*/*")))

    async def test_hung_tv_is_explained(self):
        await self.start()
        await self.play()
        await self.until(Phase.PLAYING)
        self.tv.hung = True
        await self.play(TrackChoice(subtitle=0), start=15)
        await self.until(Phase.FAILED)
        self.assertIn("Unplug", self.controller.status.message)
        self.assertEqual(self.controller.status.position, 15)

    async def test_short_network_trouble_is_survived(self):
        await self.start(rate=1.0)
        await self.play()
        await self.until(Phase.WAITING_FOR_TV)
        while not self.tv.body:
            await asyncio.sleep(0.01)
        self.tv.broken_answers = 2
        await self.until(Phase.PLAYING)
        self.tv.broken_answers = 3
        await asyncio.sleep(0.5)
        self.assertIs(self.controller.status.phase, Phase.PLAYING)
        self.assertEqual(self.tv.broken_answers, 0)

    async def test_many_jumps_at_once_send_few_commands(self):
        await self.start(rate=1.0)
        await self.play()
        await self.until(Phase.PLAYING)
        await asyncio.gather(*(self.controller.seek(p) for p in (5, 30, 8, 25, 12, 20)))
        await self.controller.seek(500)
        self.assertLessEqual(self.tv.actions.count("Seek"), 3)
        self.assertAlmostEqual(self.tv.position, 35, delta=1)  # not the very end
        self.assertFalse(self.tv.overlapped)

    async def test_previews_are_made_in_advance_and_kept(self):
        await self.start()
        previews = self.engine.previews
        self.assertIsNone(await previews.nearest(self.media, 20))
        await previews.start(self.media)
        await previews._task
        ready = len(list(self.cache.glob("previews/*/*.jpg")))
        self.assertGreaterEqual(ready, 32)  # none after the last key picture
        self.assertFalse(list(self.cache.glob("previews/*/part*")))
        picture = await previews.nearest(self.media, 20)
        self.assertEqual(picture[:2], b"\xff\xd8")
        previews._ffmpeg = None  # from disk from now on
        self.assertEqual(await previews.at(self.media, 20), picture)
        await previews.start(self.media)
        await previews._task

    async def test_tv_that_cannot_switch_directly(self):
        await self.start(needs_stop=True)
        await self.play()
        await self.until(Phase.PLAYING)
        await self.play(TrackChoice(subtitle=0), start=10)
        await self.until(Phase.PREPARING)
        await self.until(Phase.PLAYING)
        self.assertIn("Stop", self.tv.actions)

    async def test_wide_film_keeps_its_shape(self):
        await self.start()
        wide = Path(self.folder.name) / "wide.mkv"
        await Ffmpeg(find_ffmpeg()).run([
            "-f", "lavfi", "-i", "color=white:s=960x400:r=24:d=20", "-c:v", "libx264",
            "-preset", "ultrafast", str(wide)])
        self.media = await self.engine.prober.probe(wide)
        await self.play(TrackChoice(subtitle_file=Path(self.folder.name) / "s.srt"))
        await self.until(Phase.PLAYING)
        source = self.controller._on_tv.delivery.source
        saved = Path(self.folder.name) / "padded.ts"
        saved.write_bytes(b"".join([c async for c in source.chunks(0, source.size - 1)]))
        info = await self.engine.prober.probe(saved)
        self.assertEqual((info.width, info.height, info.pixel_aspect), (960, 540, 1))
        raw = Path(self.folder.name) / "wide.raw"
        await Ffmpeg(find_ffmpeg()).run(["-i", str(saved), "-frames:v", "1", "-pix_fmt", "gray",
                                         "-f", "rawvideo", str(raw)])
        column = raw.read_bytes()[10::960]  # near the left edge, away from the text
        bright = [y for y, value in enumerate(column) if value > 128]
        self.assertAlmostEqual(bright[0], 70, delta=2)
        self.assertAlmostEqual(bright[-1], 469, delta=2)

    async def has_text(self, path, second):
        raw = Path(self.folder.name) / "frame.raw"
        await Ffmpeg(find_ffmpeg()).run(["-i", str(path), "-ss", str(second), "-frames:v", "1",
                                         "-pix_fmt", "gray", "-f", "rawvideo", str(raw)])
        return max(raw.read_bytes()) > 150

    async def test_broken_file(self):
        await self.start()
        bad = Path(self.folder.name) / "bad.mp4"
        bad.write_bytes(b"junk")
        with self.assertRaises(Exception) as caught:
            await self.engine.prober.probe(bad)
        self.assertIn("isn't a video", str(caught.exception))
