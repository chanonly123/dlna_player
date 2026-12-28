"""Draws subtitles and black bars into the picture, streaming while still converting."""
import asyncio
import logging
import math
import time
from pathlib import Path

from ..media.buffering import BufferPolicy
from ..media.ffmpeg import Ffmpeg
from ..media.subtitles import SubtitleExtractor
from ..models import PlayRequest, TvCastError
from ..ports import Report
from .encoding import (PROFILES, SEGMENT, Profile, chosen_audio, segment_args, slot_bytes)
from .segments import SegmentConverter, SegmentStore
from .slots import SlotSource
from .workspace import Workspace

log = logging.getLogger(__name__)

ENDING = 3         # segments converted first: TVs read the end to learn the length
COVER = 20         # segments of still picture, shown until the TV has jumped. TVs read
                   # about 13 ahead, and stall if they reach the end of these
AFTER_JUMP = 8.0   # seconds ready before the TV is told to jump


class LiveDelivery:
    suffix = ".ts"
    converts = True

    def __init__(self, source: SlotSource, converter: SegmentConverter, policy: BufferPolicy,
                 cleanup):
        self.source = source
        self._converter = converter
        self._policy = policy
        self._cleanup = cleanup
        self._seeks = 0

    async def prepare_seek(self, position: float, report: Report) -> None:
        """Returns early if a newer call takes over."""
        self._seeks += 1
        seek = self._seeks
        converter = self._converter
        # One earlier, because TVs begin reading just before the target
        first = max(0, min(int(position // SEGMENT), converter.total - 1) - 1)
        self.source.begin_jump(first)
        remaining = (converter.total - first) * SEGMENT
        shortfall = 1 - converter.speed * self._policy.safety if converter.speed else 0
        needed = min(remaining, max(AFTER_JUMP, remaining * shortfall))
        while (ready := converter.ready_from(first)) * SEGMENT < needed:
            if converter.closed or seek != self._seeks:
                return
            converter.request(first + ready)
            if converter.error:
                raise TvCastError(str(converter.error))
            report("Preparing this part of the video…")
            await asyncio.sleep(0.1)
        converter.request(first + ready)  # carry on from here, not from an older place

    def landed(self) -> None:
        self.source.end_jump()

    def suspend(self) -> None:
        self._converter.suspend()

    async def close(self) -> None:
        self.source.end_jump()
        try:
            await self._converter.close()
        finally:
            self._cleanup()


class BurnInStrategy:
    def __init__(self, ffmpeg: Ffmpeg, subtitles: SubtitleExtractor, workspace: Workspace,
                 policy: BufferPolicy, profiles: tuple[Profile, ...] = PROFILES):
        self._ffmpeg = ffmpeg
        self._subtitles = subtitles
        self._workspace = workspace
        self._policy = policy
        self._profiles = profiles

    def accepts(self, request: PlayRequest) -> bool:
        return request.tracks.wants_subtitles or request.needs_bars

    def kind(self, request: PlayRequest) -> tuple[str, str]:
        return LiveDelivery.suffix, SlotSource.mime

    async def prepare(self, request: PlayRequest, report: Report) -> LiveDelivery:
        if request.media.duration <= 0:
            raise TvCastError("Can't add subtitles: the video's length is unknown")
        # The quality setting rarely needs more than 4 Mbit/s on average
        folder = self._workspace.create(int(request.media.duration * 4_500_000 / 8))
        cover = None
        try:
            if request.start > SEGMENT:
                cover = asyncio.create_task(self._make_cover(request, folder))
            name = None
            if request.tracks.wants_subtitles:
                report("Reading subtitles…")
                name = await self._subtitles.extract(request, folder)
            for profile in self._profiles:
                is_last = profile is self._profiles[-1]
                delivery = await self._try_profile(
                    request, folder, name, profile, cover, is_last, report)
                if delivery:
                    return delivery
                report(f"This computer is too slow for {profile.name}. Lowering quality…")
            raise AssertionError("the last profile always returns a delivery")
        except BaseException:
            if cover:
                cover.cancel()
                await asyncio.gather(cover, return_exceptions=True)
            self._workspace.remove(folder)
            raise

    async def _try_profile(self, request: PlayRequest, folder: Path, subtitle_name: str | None,
                           profile: Profile, cover: asyncio.Task | None, is_last: bool,
                           report: Report) -> LiveDelivery | None:
        """Return a buffered delivery, or None if a faster profile is needed."""
        report("Preparing subtitles…" if subtitle_name else "Adding black bars…")
        slot = slot_bytes(profile, chosen_audio(request))
        store = SegmentStore(folder / profile.name, slot)

        async def start_job(first: int, count: int, pattern: str):
            return await self._ffmpeg.start(
                segment_args(request, subtitle_name, profile, first, count, pattern), cwd=folder)

        converter = SegmentConverter(folder, store,
                                     math.ceil(request.media.duration / SEGMENT), start_job)
        try:
            await self._convert_ending(converter)
            stills = None
            if cover:  # must be done before the speed is measured
                stills = SegmentStore(folder / f"{profile.name}-cover", slot)
                for number, raw in enumerate(await asyncio.shield(cover)):
                    stills.put(number, raw)
            first = max(0, min(int(request.start // SEGMENT), converter.total - 1) - 1)
            if not await self._buffer(converter, first, is_last, report):
                await converter.close()
                return None
        except BaseException:
            await converter.close()
            raise
        source = SlotSource(store, converter, slot, stills, first)
        log.info("Prepared %s: %d segments of %d bytes, start %d, speed %.2f", profile.name,
                 converter.total, slot, first, converter.speed)
        return LiveDelivery(source, converter, self._policy,
                            lambda: self._workspace.remove(folder))

    async def _convert_ending(self, converter: SegmentConverter) -> None:
        """Also finds where the pictures really end, which can be before the sound."""
        count = ENDING
        while True:
            for number in range(max(0, converter.total - count), converter.total):
                await converter.wait_for(number)
            if converter.drop_empty_end():
                return
            if not converter.total:
                raise TvCastError("This file has no pictures to show")
            count *= 4

    async def _make_cover(self, request: PlayRequest, folder: Path) -> list[bytes]:
        """Playback always begins at 0:00, so show the wanted picture there, not the film's
        beginning, until the TV has jumped. Without subtitles, which aren't read yet."""
        work = folder / "still"
        work.mkdir()
        try:
            await self._ffmpeg.run(
                segment_args(request, None, self._profiles[0], 0, COVER, f"{work.name}/%d.ts",
                             still=True, shown_from=request.start), cwd=folder)
            paths = [work / f"{number}.ts" for number in range(COVER)]
            return [path.read_bytes() for path in paths if path.exists()]
        except TvCastError as ex:
            log.warning("No still picture: %s", ex)  # the film's beginning shows instead
            return []

    async def _buffer(self, converter: SegmentConverter, first: int, is_last: bool,
                      report: Report) -> bool:
        began = time.monotonic()
        length = (converter.total - first) * SEGMENT
        while True:
            ready = converter.ready_from(first)
            converter.request(first + ready)
            if converter.error:
                raise TvCastError(str(converter.error))
            encoded, elapsed = ready * SEGMENT, time.monotonic() - began
            speed = converter.speed
            if not is_last and encoded < length and self._policy.is_too_slow(elapsed, speed):
                return False
            if self._policy.is_ready(encoded, elapsed, speed, length):
                return True
            target = self._policy.target(speed, length) if elapsed > 2 else 0
            if target > encoded and speed > 0:
                wait = max(1, round((target - encoded) / speed))
                report(f"Buffering… about {wait} s left ({speed:.1f}× speed)")
            else:
                report("Buffering…")
            await asyncio.sleep(0.2)
