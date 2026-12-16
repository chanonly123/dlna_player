"""Converts a film in segments, in whatever order they are needed."""
import asyncio
import itertools
import logging
import shutil
from collections.abc import Awaitable, Callable
from pathlib import Path

from ..media.ffmpeg import FfmpegJob
from ..media.mpegts import seamless
from ..models import TvCastError
from .encoding import SEGMENT

log = logging.getLogger(__name__)

# start(first, count, pattern) -> job writing files named by `pattern`
StartJob = Callable[[int, int, str], Awaitable[FfmpegJob]]


async def finish_in_thread(function, *args) -> None:
    """Run in a thread, which can't be stopped: when cancelled, wait until it is done.

    Otherwise its files are still open while the cancelled run deletes them, which
    Windows refuses.
    """
    work = asyncio.ensure_future(asyncio.to_thread(function, *args))
    try:
        await asyncio.shield(work)
    except asyncio.CancelledError:
        await asyncio.wait([work])
        raise


class SegmentStore:
    """Finished segments on disk."""

    def __init__(self, folder: Path, slot: int):
        self._folder = folder
        self.name = folder.name
        self._slot = slot
        self._sizes: dict[int, int] = {}
        folder.mkdir()

    def __contains__(self, number: int) -> bool:
        return number in self._sizes

    def put(self, number: int, raw: bytes) -> None:
        data = seamless(raw)
        if len(data) > self._slot:
            log.warning("Segment %d is %d bytes too long", number, len(data) - self._slot)
            data = data[:self._slot]
        (self._folder / f"{number}.ts").write_bytes(data)
        self._sizes[number] = len(data)

    def discard(self, number: int) -> None:
        self._sizes.pop(number, None)

    def size(self, number: int) -> int:
        return self._sizes[number]

    def read(self, number: int, offset: int, length: int) -> bytes:
        with open(self._folder / f"{number}.ts", "rb") as file:
            file.seek(offset)
            return file.read(length)


class SegmentConverter:
    """Runs one ffmpeg at a time and moves it to where playback needs it."""
    REACH = 10  # wait for the running conversion if it's at most this far behind
    POLL = 0.1

    def __init__(self, folder: Path, store: SegmentStore, total: int, start_job: StartJob):
        self._folder = folder
        self._store = store
        self.total = total
        self._start_job = start_job
        self._runs = itertools.count()
        self._job: FfmpegJob | None = None
        self._task: asyncio.Task | None = None
        self._next = 0      # the segment being written
        self._goal = 0      # converting continues from here to the end
        self._closed = False
        self._changed = asyncio.Condition()
        self._one_at_a_time = asyncio.Lock()
        self._error: Exception | None = None
        self.speed = 0.0    # film seconds per second, 0 until measured

    # --- for readers ------------------------------------------------------
    async def wait_for(self, number: int) -> None:
        """Return when a segment exists, moving the conversion there if needed."""
        if number in self._store or number >= self.total:
            return
        self.request(number)
        async with self._changed:
            await self._changed.wait_for(
                lambda: number in self._store or number >= self.total
                or self._error or self._closed)
        if number not in self._store and number < self.total:
            raise TvCastError(str(self._error or "The conversion was stopped"))

    async def wait_unless_left(self, number: int, may_move: bool = True) -> bool:
        """Like wait_for, but return False if the conversion is or goes elsewhere.

        `may_move`: first move the conversion here if needed.
        """
        if may_move:
            self.request(number)
        while number not in self._store and number < self.total:
            if self._error or self._closed:
                raise TvCastError(str(self._error or "The conversion was stopped"))
            if not self._next <= number <= self._next + self.REACH:
                return False
            await asyncio.sleep(self.POLL)
        return True

    def request(self, number: int) -> None:
        """Make sure a segment is converted soon."""
        if self._closed or number in self._store or number >= self.total:
            return
        if self._busy and self._next <= number <= self._next + self.REACH:
            return
        log.info("Converting from segment %d (was at %d)", number, self._next)
        self._goal = number
        self._error = None
        previous, self._task = self._task, None
        if previous:
            previous.cancel()
        self._next = number
        self._task = asyncio.create_task(self._run())

    def ready_from(self, number: int) -> int:
        """How many segments in a row are ready."""
        count = 0
        while number + count in self._store:
            count += 1
        return count

    @property
    def closed(self) -> bool:
        return self._closed

    @property
    def error(self) -> Exception | None:
        return self._error

    def drop_empty_end(self) -> bool:
        """Forget empty segments at the end. False if none of the ready ones has data."""
        while self.total and self.total - 1 in self._store:
            if self._store.size(self.total - 1):
                return True
            self._store.discard(self.total - 1)
            self.total -= 1
        return False

    @property
    def _busy(self) -> bool:
        return self._task is not None and not self._task.done()

    # --- conversion -------------------------------------------------------
    async def _run(self) -> None:
        try:
            async with self._one_at_a_time:  # the cancelled one is still cleaning up
                first = self._next_gap()
                while first is not None:
                    await self._convert(first, self._gap_length(first))
                    first = self._next_gap()
        except Exception as ex:
            log.warning("Conversion failed: %s", ex)
            self._error = ex
            await self._notify()

    def _gap_length(self, first: int) -> int:
        end = next((n for n in range(first, self.total) if n in self._store), self.total)
        return end - first

    def _next_gap(self) -> int | None:
        """The rest of the film first, then anything skipped earlier."""
        order = itertools.chain(range(self._goal, self.total), range(self._goal))
        return next((n for n in order if n not in self._store), None)

    async def _convert(self, first: int, count: int) -> None:
        folder = self._folder / f"{self._store.name}-run-{next(self._runs)}"
        folder.mkdir()
        self._next = first
        job = self._job = await self._start_job(first, count, f"{folder.name}/%d.ts")
        try:
            while True:
                finished = not job.running
                await self._collect(folder, finished, first + count)
                if not finished and self._next - first >= 2:
                    self.speed = (self._next - first) * SEGMENT / job.elapsed
                if finished:
                    break
                await asyncio.sleep(self.POLL)
            await job.wait()
            if job.failed:
                raise TvCastError(f"Couldn't convert the video: {job.error}")
            await self._ended(first, first + count)
        finally:
            await job.stop()
            # Something else may still have a file open on Windows, such as a virus scanner.
            # The workspace is deleted at the end anyway
            shutil.rmtree(folder, ignore_errors=True)

    async def _collect(self, folder: Path, finished: bool, end: int) -> None:
        """Take the files ffmpeg has finished: all but the newest."""
        while self._next < end:
            path = folder / f"{self._next}.ts"
            if not path.exists():
                return
            if not finished and not (folder / f"{self._next + 1}.ts").exists():
                return
            await finish_in_thread(self._take, path, self._next)
            self._next += 1
            await self._notify()

    def _take(self, path: Path, number: int) -> None:
        self._store.put(number, path.read_bytes())
        path.unlink()

    async def _ended(self, first: int, end: int) -> None:
        """Fill holes, where the film has no pictures, so nobody waits for them."""
        for number in range(self._next, end):
            self._store.put(number, b"")
        if self._next < end:
            log.info("Nothing to convert in segments %d to %d", self._next, end - 1)
            self._next = end
            await self._notify()

    async def _notify(self) -> None:
        async with self._changed:
            self._changed.notify_all()

    # --- ending -----------------------------------------------------------
    def suspend(self) -> None:
        if self._job and self._busy:
            self._job.suspend()

    async def close(self) -> None:
        self._closed = True
        if self._task:
            self._task.cancel()
        async with self._one_at_a_time:
            pass
        await self._notify()
