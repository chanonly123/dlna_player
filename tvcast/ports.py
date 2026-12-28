"""Interfaces between components. Implementations are wired in container.py."""
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Protocol

from .models import Device, MediaInfo, PlayRequest, TvState

Report = Callable[[str], None]


class Renderer(Protocol):
    """Something that plays a URL (a TV)."""
    async def load(self, url: str, mime: str, title: str) -> None: ...
    async def play(self) -> None: ...
    async def pause(self) -> None: ...
    async def stop(self) -> None: ...
    async def seek(self, seconds: float) -> None: ...
    async def state(self) -> TvState: ...
    async def position(self) -> float: ...
    async def volume(self) -> int | None: ...
    async def set_volume(self, level: int) -> None: ...


class Discovery(Protocol):
    async def find(self) -> list[Device]: ...


class Prober(Protocol):
    async def probe(self, path: Path) -> MediaInfo: ...


class ByteSource(Protocol):
    """A byte range-addressable body for the HTTP server."""
    mime: str
    size: int
    def chunks(self, start: int, end: int) -> AsyncIterator[bytes]: ...


class Delivery(Protocol):
    """A prepared video, ready to publish to the TV. Its times are the film's times."""
    source: ByteSource
    suffix: str
    converts: bool  # still being made, so the TV can run out of video
    async def prepare_seek(self, position: float, report: Report) -> None: ...  # then jump
    def landed(self) -> None: ...  # the jump is over
    def suspend(self) -> None: ...  # stop using the CPU; only close() may follow
    async def close(self) -> None: ...


class DeliveryStrategy(Protocol):
    def accepts(self, request: PlayRequest) -> bool: ...
    def kind(self, request: PlayRequest) -> tuple[str, str]: ...  # suffix and MIME type
    async def prepare(self, request: PlayRequest, report: Report) -> Delivery: ...


class Publication(Protocol):
    url: str
    hits: int  # requests received so far


class MediaServer(Protocol):
    def publish(self, source: ByteSource, suffix: str, client_host: str) -> Publication: ...
    def withdraw(self, publication: Publication) -> None: ...


class Waker(Protocol):
    """Turns a TV on over the network. True once it answers."""
    async def wake(self, device: Device, report: Report = ...) -> bool: ...


class SleepInhibitor(Protocol):
    async def acquire(self) -> None: ...
    async def release(self) -> None: ...
