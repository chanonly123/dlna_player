"""HTTP server the TV downloads from. URLs contain an unguessable token."""
import logging
import secrets
from collections.abc import Callable
from dataclasses import dataclass

from aiohttp import web

from ..network import local_address_for
from ..models import TvCastError
from ..ports import ByteSource
from .ranges import UnsatisfiableRange, parse_range


log = logging.getLogger(__name__)


@dataclass(eq=False)
class Published:
    url: str
    token: str
    source: ByteSource
    hits: int = 0


class HttpMediaServer:
    def __init__(self, address_for: Callable[[str], str] = local_address_for):
        self._address_for = address_for
        self._published: dict[str, Published] = {}
        self._runner: web.AppRunner | None = None
        self._port = 0

    async def start(self) -> None:
        app = web.Application()
        app.router.add_get("/{token}/{name}", self._handle)  # also answers HEAD
        self._runner = web.AppRunner(
            app, access_log=None, shutdown_timeout=1,
            handler_cancellation=True)  # stop waiting for video nobody wants any more
        await self._runner.setup()
        await web.TCPSite(self._runner, "0.0.0.0", 0).start()
        self._port = self._runner.addresses[0][1]

    async def close(self) -> None:
        if self._runner:
            await self._runner.cleanup()

    def publish(self, source: ByteSource, suffix: str, client_host: str) -> Published:
        token = secrets.token_urlsafe(12)
        url = f"http://{self._address_for(client_host)}:{self._port}/{token}/video{suffix}"
        self._published[token] = Published(url, token, source)
        return self._published[token]

    def withdraw(self, publication: Published) -> None:
        self._published.pop(publication.token, None)

    async def _handle(self, request: web.Request) -> web.StreamResponse:
        item = self._published.get(request.match_info["token"])
        if not item:
            raise web.HTTPNotFound()
        item.hits += 1
        return await send(request, item.source, item.url,
                          lambda: item.token in self._published)


async def send(request: web.Request, source: ByteSource, name: str,
               wanted_still: Callable[[], bool] = lambda: True) -> web.StreamResponse:
    """Answer a GET or HEAD, with byte ranges. Stops when `wanted_still` turns False."""
    size = source.size
    try:
        wanted = parse_range(request.headers.get("Range"), size)
    except UnsatisfiableRange:
        return web.Response(status=416, headers={"Content-Range": f"bytes */{size}"})
    start, end = wanted or (0, size - 1)
    headers = {"Content-Type": source.mime, "Accept-Ranges": "bytes",
               "Content-Length": str(end - start + 1),
               "transferMode.dlna.org": "Streaming"}
    if wanted:
        headers["Content-Range"] = f"bytes {start}-{end}/{size}"
    response = web.StreamResponse(status=206 if wanted else 200, headers=headers)
    await response.prepare(request)
    if request.method == "HEAD":
        return response
    sent = 0
    try:
        async for chunk in source.chunks(start, end):
            if not wanted_still():
                request.transport and request.transport.close()
                break
            await response.write(chunk)
            sent += len(chunk)
    except ConnectionError:
        pass  # TVs drop connections all the time while probing and seeking
    except TvCastError as ex:
        log.warning("Can't send %s: %s", name, ex)
        request.transport and request.transport.close()
    finally:
        log.info("%s %s: sent %d from %.1f%% of the file", request.method,
                 request.headers.get("Range", "all"), sent, 100 * start / max(1, size))
    return response
