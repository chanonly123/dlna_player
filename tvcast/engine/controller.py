"""Runs one playback at a time and reports its status."""
import asyncio
import logging
import sys
import time
from collections.abc import Callable, Coroutine
from dataclasses import dataclass, replace

from ..delivery.planner import DeliveryPlanner
from ..models import (Device, Phase, PlaybackStatus, PlayRequest, TvCastError, TvState)
from ..ports import Delivery, MediaServer, Publication, Renderer, SleepInhibitor, Waker

log = logging.getLogger(__name__)

STOPPED = {TvState.STOPPED, TvState.EMPTY}
BEFORE_END = 5.0  # seconds: jumping to the very end can stop or confuse a TV
NOT_ASKED = ("Check your TV: it may be asking you to allow this device. "
             "If it isn't, unplug it for a minute and try again")
if sys.platform == "win32":  # the TV downloads from us, which the firewall can block
    NOT_ASKED += (". Windows must allow TV Cast on this network, and the network must be set "
                  "to private")


async def undisturbed(work: Coroutine) -> None:
    """Finish `work` even if we're cancelled. For cleaning up, which must never be left half
    done: a forgotten conversion would use the computer until the app is closed."""
    task = asyncio.create_task(work)
    try:
        await asyncio.shield(task)
    except asyncio.CancelledError:
        await asyncio.wait({task})
        raise


@dataclass(frozen=True)
class Timing:
    poll: float = 1.0
    approve_hint: float = 4.0    # then suggest checking the TV for a prompt
    start_timeout: float = 120.0
    hung_hint: float = 12.0      # a TV that worked before, but now doesn't fetch anything
    refusal_grace: float = 5.0   # "stopped" sooner than this may be stale
    lost_after: int = 5          # consecutive failed polls
    stopped_after: int = 2       # consecutive "stopped" answers; one can be a hiccup
    between_jumps: float = 1.0   # rest for the TV; meanwhile a newer jump replaces this one
    switch_timeout: float = 6.0  # to start a replacement video without stopping first
    volume_check: float = 1.5    # time for the TV to apply a new volume
    landing: float = 5.0         # time for the TV to reach a jump's target
    recover_every: float = 30.0  # restart a stuck TV at most this often


@dataclass
class _Jump:
    """A jump the TV was told to make, until it reports that it is there."""
    target: float
    since: float
    pause_after: bool = False
    retried: bool = False

    def reached(self, position: float, now: float) -> bool:
        # TVs land on the key picture before the target
        return -12 <= position - self.target <= 3 + now - self.since


@dataclass(eq=False)
class _Session:
    """One video as published to the TV."""
    delivery: Delivery
    publication: Publication


class PlaybackController:
    def __init__(self, make_renderer: Callable[[Device], Renderer], planner: DeliveryPlanner,
                 server: MediaServer, inhibitor: SleepInhibitor,
                 on_status: Callable[[PlaybackStatus], None] = lambda status: None,
                 timing: Timing = Timing(), clock: Callable[[], float] = time.monotonic,
                 waker: Waker | None = None):
        self._make_renderer = make_renderer
        self._waker = waker
        self._planner = planner
        self._server = server
        self._inhibitor = inhibitor
        self._timing = timing
        self._clock = clock
        self.on_status = on_status
        self.status = PlaybackStatus()
        self._device: Device | None = None
        self._renderer: Renderer | None = None
        self._request: PlayRequest | None = None
        self._on_tv: _Session | None = None
        self._has_played = False  # this TV, since the app started
        self._task: asyncio.Task | None = None
        self._jump: _Jump | None = None
        self._jumps = 0  # counts requests, so only the latest is carried out
        self._jump_sent = float("-inf")
        self._sending_jump = asyncio.Lock()
        self._recovery: asyncio.Task | None = None
        self._recovered = float("-inf")
        self._wanted_volume: int | None = None
        self._lock = asyncio.Lock()

    @property
    def is_busy(self) -> bool:
        """The TV is waiting for video, so other work should wait."""
        return self.status.phase is Phase.PREPARING or (
            self.status.phase.is_active and self._jump is not None)

    # --- commands -------------------------------------------------------
    async def select_device(self, device: Device) -> int | None:
        """Switch TV and return its volume, if it reports one."""
        if device != self._device:
            await self.stop()
            self._has_played = False
            self._device, self._renderer = device, self._make_renderer(device)
        self._device = device  # the same TV, maybe with more known about it
        return await self._renderer.volume()

    async def forget_device(self) -> None:
        """No TV chosen any more."""
        if self._device is not None:
            await self.stop()
            self._device = self._renderer = None
            self._has_played = False

    async def play(self, request: PlayRequest) -> None:
        if not self._renderer:
            raise TvCastError("Choose a TV first")
        async with self._lock:
            await self._cancel()
            self._request = request
            self._task = asyncio.create_task(self._run(request, self._renderer))

    async def pause(self) -> None:
        if self.status.phase is Phase.PLAYING:
            if self._jump:  # the TV must play to jump, so pause when it gets there
                self._jump.pause_after = True
                self._update(phase=Phase.PAUSED)
                return
            await self._renderer.pause()
            self._update(phase=Phase.PAUSED)

    async def resume(self) -> None:
        if self.status.phase is Phase.PAUSED:
            if self._jump:
                self._jump.pause_after = False
                self._update(phase=Phase.PLAYING)
                return
            await self._renderer.play()
            self._update(phase=Phase.PLAYING)

    async def stop(self) -> None:
        async with self._lock:
            await self._cancel()
            await self._clear_tv()
            self._set(PlaybackStatus(path=self.status.path))

    async def seek(self, position: float) -> None:
        if not self.status.phase.is_active:
            return
        if duration := self._request.media.duration:
            position = min(position, duration - BEFORE_END)
        position = max(0.0, position)
        log.info("Jump to %.1f requested at %.1f", position, self.status.position)
        session = self._on_tv
        if not session or self.status.phase not in {Phase.PLAYING, Phase.PAUSED}:
            # Still preparing: carry on, and begin there instead
            self._request = replace(self._request, start=position)
            self._update(position=position)
            return
        self._jumps += 1
        ticket = self._jumps
        # Keep showing the target until the TV gets there
        self._jump = _Jump(position, float("inf"), self.status.phase is Phase.PAUSED)
        self._update(position=position)
        try:
            if session.delivery.converts:
                # Preparing takes the converter away from what the TV is playing. A TV that
                # runs out of video gets stuck and ignores jumps, so stop it using any.
                await self._pause_quietly(self._renderer)
            await session.delivery.prepare_seek(position, self._report_if(ticket))
            async with self._sending_jump:
                rest = self._jump_sent + self._timing.between_jumps - self._clock()
                await asyncio.sleep(max(0.0, rest))
                if ticket == self._jumps and session is self._on_tv:
                    if session.delivery.converts or self.status.phase is Phase.PAUSED:
                        await self._renderer.play()
                    if ticket == self._jumps:
                        await self._send_jump(self._renderer, position, self._jump.pause_after)
        except TvCastError:
            if ticket == self._jumps:
                self._jump = None
                raise
        finally:
            if ticket == self._jumps:
                self._update(message="")

    def _report_if(self, ticket: int) -> Callable[[str], None]:
        return lambda text: ticket == self._jumps and self._update(message=text)

    async def _pause_quietly(self, renderer: Renderer) -> None:
        try:
            await renderer.pause()
        except TvCastError:
            pass  # already paused, or not started yet

    async def _send_jump(self, renderer: Renderer, position: float,
                         pause_after: bool = False) -> None:
        self._jump = _Jump(position, self._clock(), pause_after)
        try:
            await renderer.seek(position)
        finally:
            self._jump_sent = self._clock()

    async def set_volume(self, level: int) -> bool:
        """Return False if the TV didn't apply it, e.g. it is asking for permission."""
        if not self._renderer:
            return True
        self._wanted_volume = level
        await self._renderer.set_volume(level)
        await asyncio.sleep(self._timing.volume_check)
        if self._wanted_volume != level:
            return True  # replaced by a newer change, which does its own check
        return await self._renderer.volume() in (level, None)

    # --- one playback ---------------------------------------------------
    async def _run(self, request: PlayRequest, renderer: Renderer) -> None:
        session = None
        self._set(PlaybackStatus(Phase.PREPARING, request.start, request.media.duration,
                                 "Preparing…", request.media.path))
        wake = None
        if self._waker:  # meanwhile, in case the TV is asleep
            wake = asyncio.create_task(self._waker.wake(self._device))
        try:
            await self._inhibitor.acquire()
            await self._freeze(renderer)
            delivery = await self._planner.prepare(
                request, lambda text: self._update(message=text))
            # At once, so that the delivery is closed whatever happens next
            session = _Session(delivery, self._server.publish(
                delivery.source, delivery.suffix, self._device.host))
            if self._request.start != request.start:
                await delivery.prepare_seek(
                    self._request.start, lambda text: self._update(message=text))
            if wake and not wake.done():
                self._update(message="Waking the TV…")
            if wake:
                await wake  # if it didn't wake, loading says it can't be reached
            await self._show(session, renderer, request.media.path.stem)
            here = 0.0
            while abs(self._request.start - here) > 1:  # it can change while we wait
                here = self._request.start
                self._update(message="")
                await delivery.prepare_seek(here, lambda text: self._update(message=text))
                try:
                    await self._send_jump(renderer, here)
                except TvCastError:
                    pass  # it's repeated if the TV doesn't get there
                await self._wait_for_landing(renderer)
            delivery.landed()
            self._update(phase=Phase.PLAYING, message="")
            finished = await self._follow(renderer, request.media.duration)
            outcome = PlaybackStatus(Phase.FINISHED if finished else Phase.IDLE,
                                     path=request.media.path)
        except asyncio.CancelledError:
            if wake:
                wake.cancel()
            # Leave what is on the TV alone: the next playback replaces it, or
            # stop() clears it
            if session and session is not self._on_tv:
                await undisturbed(self._release(session))
            raise
        except Exception as ex:
            if wake:
                wake.cancel()
            known = isinstance(ex, TvCastError)
            text = str(ex) if known else f"Unexpected error: {ex}"
            log.warning("Playback failed: %s", ex, exc_info=not known)
            outcome = PlaybackStatus(Phase.FAILED, self.status.position,
                                     request.media.duration, text, request.media.path)
            if session and session is not self._on_tv:
                await undisturbed(self._release(session))
        await undisturbed(self._clear_tv())
        self._set(outcome)

    async def _freeze(self, renderer: Renderer) -> None:
        """Hold the current picture while the next video is prepared.

        Stopping would make the TV leave the player and show another screen.
        """
        if self._on_tv:
            await self._pause_quietly(renderer)
            self._on_tv.delivery.suspend()

    async def _show(self, session: "_Session", renderer: Renderer, title: str) -> None:
        """Put a session on the TV, replacing the current one without a stop."""
        previous, self._on_tv = self._on_tv, session

        async def start() -> None:
            await renderer.load(session.publication.url, session.delivery.source.mime, title)
            await renderer.play()

        try:
            self._update(phase=Phase.WAITING_FOR_TV, message="Waiting for the TV…")
            replaced = False
            if previous:
                try:
                    await start()
                    replaced = await self._was_requested(session.publication)
                except TvCastError:
                    pass
            if not replaced:
                if previous:  # this TV can't switch directly
                    try:
                        await renderer.stop()
                    except TvCastError:
                        pass
                await start()
            await self._wait_for_start(renderer, session.publication)
        finally:
            if previous:
                await undisturbed(self._release(previous))

    async def _was_requested(self, publication: Publication) -> bool:
        deadline = self._clock() + self._timing.switch_timeout
        while not publication.hits and self._clock() < deadline:
            await asyncio.sleep(min(0.1, self._timing.poll))
        return publication.hits > 0

    async def _release(self, session: "_Session") -> None:
        self._server.withdraw(session.publication)
        await session.delivery.close()

    async def _clear_tv(self) -> None:
        """Stop the TV and free everything. Safe to call at any time."""
        session, self._on_tv = self._on_tv, None
        self._jumps += 1
        self._jump = None
        try:
            if session:
                await self._renderer.stop()
        except TvCastError:
            pass  # already stopped or gone
        finally:
            if session:
                await self._release(session)
            await self._inhibitor.release()

    async def _wait_for_start(self, renderer: Renderer, publication: Publication) -> None:
        """The TV says PLAYING even while its permission prompt is open, and may
        report the previous video's position, so wait for a download and movement."""
        began = self._clock()
        previous, failures = None, 0
        while True:
            waited = self._clock() - began
            try:
                state = await renderer.state()
                position = await renderer.position() if publication.hits else 0.0
                failures = 0
            except TvCastError:
                failures += 1
                if failures >= self._timing.lost_after:
                    raise
                await asyncio.sleep(self._timing.poll)
                continue
            if publication.hits:
                if state in STOPPED and waited > self._timing.refusal_grace:
                    raise TvCastError("The TV couldn't play this video")
                if (state is TvState.PLAYING and previous is not None
                        and 0 < position != previous):
                    self._has_played = True
                    return
                previous = position
                self._update(message="The TV is loading the video…")
            elif self._has_played and waited > self._timing.hung_hint:
                raise TvCastError("The TV has stopped responding. Unplug it for a minute, "
                                  "then press Play to continue from here")
            elif not self._has_played and waited > self._timing.approve_hint:
                self._update(message=NOT_ASKED)
            if waited > self._timing.start_timeout:
                raise TvCastError("The TV didn't start playing")
            await asyncio.sleep(self._timing.poll)

    async def _follow(self, renderer: Renderer, duration: float) -> bool:
        """Track playback. True if it reached the end, False if stopped on the TV."""
        failures = stopped = 0
        fell = False
        while True:
            await asyncio.sleep(self._timing.poll)
            try:
                # Position first: at the end it resets to 0, and then the state
                # read after it is already STOPPED, so the 0 is discarded.
                position = await renderer.position()
                state = await renderer.state()
                if state in STOPPED:
                    stopped += 1
                    if stopped < self._timing.stopped_after:
                        continue
                    left = duration - self.status.position
                    return not duration or left <= max(5.0, duration * 0.02)
                failures = stopped = 0
            except TvCastError:
                failures += 1
                if failures >= self._timing.lost_after:
                    raise TvCastError("Lost the connection to the TV")
                continue
            phase = {TvState.PLAYING: Phase.PLAYING,
                     TvState.PAUSED: Phase.PAUSED}.get(state, self.status.phase)
            if self._jump:
                phase = self.status.phase  # the TV is paused and resumed around a jump
                position = await self._check_jump(renderer, position)
            elif position < self.status.position - 5:
                if not fell:  # can be one unreadable answer, so ask again before believing it
                    fell = True
                    continue
                log.warning("The TV went from %.1f to %.1f by itself",
                            self.status.position, position)
            fell = False
            self._update(phase=phase, position=position)

    async def _wait_for_landing(self, renderer: Renderer) -> None:
        failures = 0
        while self._jump:
            await asyncio.sleep(self._timing.poll / 2)
            try:
                position = await renderer.position()
                failures = 0
            except TvCastError:
                failures += 1
                if failures >= self._timing.lost_after:
                    raise
                continue
            await self._check_jump(renderer, position)

    async def _check_jump(self, renderer: Renderer, position: float) -> float:
        """Return the position to show. If the TV ignores a jump, repeat it, then restart."""
        jump, now = self._jump, self._clock()
        if jump.reached(position, now):
            log.info("Jump to %.1f landed at %.1f", jump.target, position)
            self._jump = None
            if self._on_tv:
                self._on_tv.delivery.landed()
            if jump.pause_after:
                await self._pause_quietly(renderer)
            return position
        if now - jump.since > self._timing.landing:
            log.warning("Jump to %.1f ended up at %.1f", jump.target, position)
            if jump.retried:
                self._jump = None
                if self._on_tv:
                    self._on_tv.delivery.landed()
                if now - self._recovered > self._timing.recover_every:
                    self._recovered = now
                    self._recovery = asyncio.create_task(self._recover(renderer, jump.target))
                    return jump.target
                return position
            self._jump = _Jump(jump.target, now, jump.pause_after, retried=True)
            try:
                await renderer.seek(jump.target)
            except TvCastError:
                pass  # logged; if the TV doesn't get there, it's restarted next
        return jump.target

    async def _recover(self, renderer: Renderer, position: float) -> None:
        """Start over on a TV that is stuck. Runs apart, because play() ends the playback."""
        log.warning("The TV is stuck. Starting again at %.1f", position)
        async with self._lock:
            if not self.status.phase.is_active:
                return  # stopped in the meantime
            # First, or our own stop would look like the user's, made on the TV
            await self._cancel()
            try:
                await renderer.stop()
            except TvCastError:
                pass
            self._request = replace(self._request, start=position)
            self._task = asyncio.create_task(self._run(self._request, renderer))

    async def _cancel(self) -> None:
        self._jumps += 1
        self._jump = None
        task, self._task = self._task, None
        if task and not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    def _update(self, **changes) -> None:
        self._set(replace(self.status, **changes))

    def _set(self, status: PlaybackStatus) -> None:
        if status != self.status:
            self.status = status
            self.on_status(status)
