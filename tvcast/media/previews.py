"""Small pictures from all over a video, for hovering over the seek bar."""
import asyncio
import hashlib
import logging
import os
import shutil
import time
from collections.abc import Callable, Iterator
from pathlib import Path

from ..models import MediaInfo, TvCastError
from .ffmpeg import Ffmpeg

log = logging.getLogger(__name__)

WIDTH = 240
PICTURES = 400         # per video: about one for every few pixels of the bar
NEAR = 60              # seconds: a picture further off would mislead
KEEP = 30 * 24 * 3600  # seconds that an unused video's pictures stay on disk


def coarse_to_fine(count: int) -> Iterator[int]:
    """0..count-1 in an order that covers the whole range early."""
    stride = 32
    yield from range(0, count, stride)
    while stride > 1:
        yield from range(stride // 2, count, stride)
        stride //= 2


class FramePreviews:
    """Shows the key picture before a time: quick to make, at most a few seconds off.

    Pictures are made in the background from the moment a video is opened, and kept on disk.
    """

    def __init__(self, ffmpeg: Ffmpeg, root: Path, is_busy: Callable[[], bool] = lambda: False):
        self._ffmpeg = ffmpeg
        self._root = root
        self._is_busy = is_busy  # then converting video for the TV goes first
        self._one_at_a_time = asyncio.Lock()
        self._failed: set[Path] = set()
        self._task: asyncio.Task | None = None

    # --- making all of them -------------------------------------------------
    async def start(self, media: MediaInfo) -> None:
        """Begin making every picture of this video, instead of the previous one's."""
        await self.stop()
        self._task = asyncio.create_task(self._fill(media))

    async def stop(self) -> None:
        task, self._task = self._task, None
        if task:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def _fill(self, media: MediaInfo) -> None:
        began, made = time.monotonic(), 0
        step = self.step(media.duration)
        try:
            self._forget_unused()
            folder = self._folder(media)
            os.utime(folder)
            for number in coarse_to_fine(int(media.duration // step) + 1):
                path = folder / f"{number * step}.jpg"
                if path.exists():
                    continue
                while self._is_busy():
                    await asyncio.sleep(0.5)
                await self._make(media, number * step, path)
                made += 1
            log.info("Made %d previews in %.0f s", made, time.monotonic() - began)
        except (OSError, TvCastError) as ex:
            log.warning("No previews: %s", ex)

    def _forget_unused(self) -> None:
        for folder in self._root.glob("*"):
            if folder.stat().st_mtime < time.time() - KEEP:
                shutil.rmtree(folder, ignore_errors=True)

    # --- getting one --------------------------------------------------------
    async def nearest(self, media: MediaInfo, position: float) -> bytes | None:
        """The closest picture that is ready. Immediate."""
        step = self.step(media.duration)
        wanted = int(position // step)
        folder = self._folder(media)
        for away in range(NEAR // step + 1):
            for number in {wanted - away, wanted + away}:
                if number >= 0 and (data := self._read(folder / f"{number * step}.jpg")):
                    return data
        return None

    async def at(self, media: MediaInfo, position: float) -> bytes | None:
        """The right picture, made now if needed."""
        step = self.step(media.duration)
        second = int(position // step) * step
        path = self._folder(media) / f"{second}.jpg"
        await self._make(media, second, path)
        return self._read(path)

    @staticmethod
    def step(duration: float) -> int:
        """Seconds between pictures."""
        return max(1, int(duration // PICTURES))

    def _folder(self, media: MediaInfo) -> Path:
        try:
            about = media.path.stat()  # a changed file gets new pictures
            name = hashlib.sha256(
                f"{media.path}|{about.st_size}|{about.st_mtime_ns}".encode(errors="replace"))
            folder = self._root / name.hexdigest()[:32]
            folder.mkdir(parents=True, exist_ok=True)
            return folder
        except OSError as ex:  # the video is gone, or the disk is full
            raise TvCastError(f"No preview: {ex}") from ex

    @staticmethod
    def _read(path: Path) -> bytes | None:
        try:
            return path.read_bytes()
        except OSError:
            return None

    async def _make(self, media: MediaInfo, second: int, path: Path) -> None:
        async with self._one_at_a_time:
            if path in self._failed or path.exists():
                return
            # Scale by the shown width, so films with non-square pixels look right
            shape = "scale=trunc(iw*sar/2)*2:ih,setsar=1," if media.pixel_aspect != 1 else ""
            unfinished = path.with_name(f"part-{os.getpid()}.jpg")
            try:
                await self._ffmpeg.run(
                    ["-threads", "1", "-noaccurate_seek", "-skip_frame", "nokey",
                     "-ss", str(second), "-i", str(media.path), "-map", "0:V:0", "-frames:v", "1",
                     "-vf", f"{shape}scale={WIDTH}:-2", "-q:v", "4", unfinished.name],
                    cwd=path.parent, background=True)
                unfinished.replace(path)
            except (TvCastError, OSError):
                self._failed.add(path)  # e.g. no picture so close to the end
            finally:
                unfinished.unlink(missing_ok=True)
