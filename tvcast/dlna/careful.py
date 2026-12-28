"""Sends commands to a TV in a way that doesn't upset it."""
import asyncio
import logging
import time
from collections.abc import Awaitable, Callable

from ..models import TvCastError, TvState
from ..ports import Renderer

log = logging.getLogger(__name__)


class CarefulRenderer:
    """Wraps a Renderer. TVs handle overlapping or badly timed commands poorly, so:

    - one request at a time, with a short rest after every command
    - no jump or pause while the TV is busy changing state, or has nothing to play
    - every command is logged
    """

    def __init__(self, renderer: Renderer, rest: float = 0.2, patience: float = 3.0,
                 stop_timeout: float = 5.0, clock: Callable[[], float] = time.monotonic):
        self._tv = renderer
        self._rest = rest
        self._patience = patience
        self._stop_timeout = stop_timeout
        self._clock = clock
        self._lock = asyncio.Lock()
        self._rested = 0.0  # when the next command may be sent

    # --- commands ---------------------------------------------------------
    async def load(self, url: str, mime: str, title: str) -> None:
        await self._command("load", lambda: self._tv.load(url, mime, title))

    async def play(self) -> None:
        await self._command("play", self._tv.play)

    async def pause(self) -> None:
        async with self._lock:
            # Some TVs treat a second pause as "resume"
            if await self._settled() in {TvState.PLAYING, TvState.UNKNOWN, TvState.TRANSITIONING}:
                await self._send("pause", self._tv.pause)

    async def seek(self, seconds: float) -> None:
        async with self._lock:
            if await self._settled() in {TvState.STOPPED, TvState.EMPTY}:
                raise TvCastError("The TV isn't playing, so it can't jump")
            await self._send(f"seek {seconds:.0f}", lambda: self._tv.seek(seconds))

    async def stop(self) -> None:
        async def stop():
            try:
                async with asyncio.timeout(self._stop_timeout):  # don't hold up closing the app
                    await self._tv.stop()
            except TimeoutError as ex:
                raise TvCastError("The TV doesn't answer") from ex
        await self._command("stop", stop)

    async def set_volume(self, level: int) -> None:
        level = max(0, min(100, int(level)))
        await self._command(f"volume {level}", lambda: self._tv.set_volume(level))

    # --- questions --------------------------------------------------------
    async def state(self) -> TvState:
        async with self._lock:
            return await self._tv.state()

    async def position(self) -> float:
        async with self._lock:
            return await self._tv.position()

    async def volume(self) -> int | None:
        async with self._lock:
            return await self._tv.volume()

    # --- how --------------------------------------------------------------
    async def _command(self, name: str, send: Callable[[], Awaitable[None]]) -> None:
        async with self._lock:
            await self._send(name, send)

    async def _send(self, name: str, send: Callable[[], Awaitable[None]]) -> None:
        await asyncio.sleep(max(0.0, self._rested - self._clock()))
        began = self._clock()
        try:
            await send()
            log.info("%s: accepted in %.2f s", name, self._clock() - began)
        except TvCastError as ex:
            cause = f" [{ex.__cause__!r}]" if ex.__cause__ else ""
            log.warning("%s: %s (%.2f s)%s", name, ex, self._clock() - began, cause)
            raise
        finally:
            self._rested = self._clock() + self._rest

    async def _settled(self) -> TvState:
        """The TV's state, after waiting for it to finish a change."""
        await asyncio.sleep(max(0.0, self._rested - self._clock()))
        deadline = self._clock() + self._patience
        while (state := await self._tv.state()) is not TvState.PLAYING:
            if state is not TvState.TRANSITIONING or self._clock() > deadline:
                break
            await asyncio.sleep(0.2)
        return state
