"""A whole film as one file, although only parts of it exist yet."""
import asyncio
from collections.abc import AsyncIterator

from ..media.mpegts import filler
from .segments import SegmentConverter, SegmentStore

CHUNK = 256 * 1024
TRICKLE = 188 * 100
READ_AHEAD = 60  # segments


class SlotSource:
    """Every segment has a slot of the same size, so a time is always at the same byte.

    A TV can then find any time by itself. The unused end of a slot holds null packets,
    which are made while sending and take no disk space.
    """
    mime = "video/mpeg"

    def __init__(self, store: SegmentStore, converter: SegmentConverter, slot: int,
                 cover: SegmentStore | None = None, film_from: int = 0):
        self._store = store
        self._converter = converter
        self._slot = slot
        self._cover = cover
        self._uncovered = cover is None
        self._film_from = film_from  # where the TV will jump to: never covered
        self._jumps = 0
        self._jumping = False
        self.size = converter.total * slot

    def begin_jump(self, target: int) -> None:
        """Until the jump ends, downloads that began before it may not move the conversion."""
        self._film_from = target
        self._jumps += 1
        self._jumping = True

    def end_jump(self) -> None:
        self._jumping = False
        self._uncovered = True

    async def chunks(self, start: int, end: int) -> AsyncIterator[bytes]:
        position = start
        jumps = self._jumps
        while position <= end:
            number, offset = divmod(position, self._slot)
            if self._past_cover(number):
                data = self._trickle(offset, end - position + 1)
                position += len(data)
                yield data
                await asyncio.sleep(0.1)
                continue
            if not self._is_ready(number) and not await self._converter.wait_unless_left(
                    number, may_move=not self._jumping or jumps == self._jumps):
                # The conversion went to where the user jumps, but the TV still waits here, and
                # isn't told to jump until that part is ready. Keep it alive to the slot's end
                while offset < self._slot and position <= end:
                    data = self._trickle(offset, end - position + 1)
                    offset += len(data)
                    position += len(data)
                    yield data
                    await asyncio.sleep(0.1)
                continue
            store = self._store_for(number)
            slot_end = min(self._slot, offset + end - position + 1)
            size = store.size(number)
            while offset < slot_end:
                want = min(CHUNK, slot_end - offset)
                if offset < size:
                    data = await asyncio.to_thread(
                        store.read, number, offset, min(want, size - offset))
                else:
                    data = filler(offset, want)
                offset += len(data)
                position += len(data)
                yield data

    def _trickle(self, offset: int, wanted: int) -> bytes:
        """A TV that gets nothing for about 5 seconds freezes, and then ignores every jump."""
        return filler(offset, min(TRICKLE, self._slot - offset, wanted))

    def _past_cover(self, number: int) -> bool:
        """Reading ahead in the cover: there is nothing more to show before the jump."""
        return (not self._uncovered and number < READ_AHEAD
                and number not in self._store and number not in self._cover)

    def _is_ready(self, number: int) -> bool:
        return number in self._store or self._is_covered(number)

    def _is_covered(self, number: int) -> bool:
        """The cover also hides the film's beginning if that happens to be converted already.
        A film can begin nearly black, and the TV gives up on a stream with so little data."""
        return (not self._uncovered and number in self._cover
                and (number < self._film_from or number not in self._store))

    def _store_for(self, number: int) -> SegmentStore:
        return self._cover if self._is_covered(number) else self._store
