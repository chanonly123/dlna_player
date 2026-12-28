"""A DLNA media server: TVs browse the playlist and fetch videos themselves.

Videos the TV can play as they are are sent untouched. Others (subtitles, black bars,
another audio track) are converted when the TV first asks for them, the same way as when
the app plays them itself. One converted video is kept at a time.
"""
import asyncio
import logging
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import aiohttp
from aiohttp import web

from ..delivery.planner import DeliveryPlanner
from ..dlna.soap import parse_values
from ..models import MediaInfo, PlayRequest, TrackChoice, TvCastError
from ..network import local_address_for
from ..ports import Delivery, Prober, SleepInhibitor
from ..serving.server import send
from . import documents as doc
from .ssdp import SsdpAdvertiser

log = logging.getLogger(__name__)

PREFERRED_PORT = 8200  # the same each time, for TVs that remember where a server was
SUBSCRIPTION = 1800  # seconds


@dataclass(frozen=True)
class SharedVideo:
    id: str
    path: Path
    tracks: TrackChoice = field(default_factory=TrackChoice)
    keep_shape: bool = True

    @property
    def title(self) -> str:
        return self.path.stem


@dataclass(eq=False)
class _Prepared:
    key: SharedVideo
    delivery: Delivery
    downloads: int = 0
    used: float = 0.0


@dataclass(eq=False)
class _Subscriber:
    service: str
    callback: str
    expires: float
    seq: int = 0


class MediaLibrary:
    def __init__(self, name: str, prober: Prober, planner: DeliveryPlanner,
                 inhibitor: SleepInhibitor, http: aiohttp.ClientSession,
                 on_event: Callable[[str], None] = lambda text: None,
                 keep_converted: float = 1200.0, awake_for: float = 120.0,
                 clock: Callable[[], float] = time.monotonic, port: int = PREFERRED_PORT,
                 announce: bool = True):
        self.name, self._udn = name, ""
        self._prober, self._planner = prober, planner
        self._inhibitor, self._http = inhibitor, http
        self.on_event = on_event
        self._keep_converted, self._awake_for = keep_converted, awake_for
        self._clock = clock
        self._wanted_port = port
        self._announce = announce
        self._videos: list[SharedVideo] = []
        self._update_id = 1
        self._media: dict[tuple[Path, float], MediaInfo] = {}
        self._probing = asyncio.Semaphore(2)
        self._converted: _Prepared | None = None
        self._preparing: tuple[SharedVideo, asyncio.Task] | None = None
        self._downloads = 0
        self._active_until = 0.0
        self._awake = False
        self._last_played: str | None = None
        self._subscribers: dict[str, _Subscriber] = {}
        self._runner: web.AppRunner | None = None
        self._ssdp: SsdpAdvertiser | None = None
        self._watch: asyncio.Task | None = None
        self.port = 0

    @property
    def running(self) -> bool:
        return self._runner is not None

    # --- starting and stopping ------------------------------------------
    async def start(self, udn: str) -> None:
        """`udn`: who we are, kept between runs so TVs recognise us."""
        if self._runner:
            return
        self._udn = udn
        app = web.Application()
        app.router.add_get("/description.xml", self._describe)
        app.router.add_get("/ContentDirectory.xml", self._xml(doc.CONTENT_DIRECTORY_SCPD))
        app.router.add_get("/ConnectionManager.xml", self._xml(doc.CONNECTION_MANAGER_SCPD))
        app.router.add_post("/{service}/control", self._control)
        for method in ("SUBSCRIBE", "UNSUBSCRIBE"):
            app.router.add_route(method, "/{service}/events", self._subscribe)
        app.router.add_get("/media/{id}/{name}", self._media_request)  # also answers HEAD
        runner = web.AppRunner(app, access_log=None, shutdown_timeout=1,
                               handler_cancellation=True)
        await runner.setup()
        try:
            await web.TCPSite(runner, "0.0.0.0", self._wanted_port).start()
        except OSError:  # taken, e.g. by another media server
            await web.TCPSite(runner, "0.0.0.0", 0).start()
        self._runner = runner
        self.port = runner.addresses[0][1]
        if self._announce:
            self._ssdp = SsdpAdvertiser(
                self._udn, doc.DEVICE_TYPE, [doc.CONTENT_DIRECTORY, doc.CONNECTION_MANAGER],
                lambda address: f"http://{address}:{self.port}/description.xml")
            try:
                await self._ssdp.start()
            except OSError as ex:
                await self.close()
                raise TvCastError(f"Can't share on the network: {ex.strerror or ex}") from ex
        self._watch = asyncio.create_task(self._watch_activity())
        log.info("Sharing as %s on port %d", self.name, self.port)

    async def close(self) -> None:
        if self._watch:
            self._watch.cancel()
            await asyncio.gather(self._watch, return_exceptions=True)
            self._watch = None
        if self._ssdp:
            await self._ssdp.close()
            self._ssdp = None
        if self._runner:
            runner, self._runner = self._runner, None
            await runner.cleanup()
        if self._preparing:
            task = self._preparing[1]
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        await self._drop_converted()
        if self._awake:
            self._awake = False
            await self._inhibitor.release()
        self._subscribers.clear()

    # --- what is shared ---------------------------------------------------
    async def set_videos(self, videos: list[SharedVideo]) -> None:
        if videos == self._videos:
            return
        self._videos = list(videos)
        self._update_id += 1
        if self._converted and self._converted.key not in self._videos:
            if not self._converted.downloads:
                await self._drop_converted()
        if self.running:
            await self._send_events("ContentDirectory", {"SystemUpdateID": self._update_id})

    async def _media_info(self, path: Path) -> MediaInfo | None:
        try:
            key = (path, path.stat().st_mtime)
        except OSError:
            return None
        if key not in self._media:
            async with self._probing:
                try:
                    self._media.setdefault(key, await self._prober.probe(path))
                except TvCastError as ex:
                    log.warning("Can't share %s: %s", path.name, ex)
                    return None
        return self._media[key]

    async def _request_for(self, video: SharedVideo) -> PlayRequest | None:
        media = await self._media_info(video.path)
        return PlayRequest(media, video.tracks, 0.0, video.keep_shape) if media else None

    async def entries(self, client: str) -> list[doc.Entry]:
        """The shared videos as `client` should see them."""
        requests = await asyncio.gather(*map(self._request_for, self._videos))
        address = local_address_for(client)
        found = []
        for video, request in zip(self._videos, requests):
            if not request:
                continue
            try:
                suffix, mime, converts = self._planner.kind(request)
            except TvCastError:
                continue
            if converts:
                prepared = self._converted
                size = (prepared.delivery.source.size
                        if prepared and prepared.key == video else None)
            else:
                size = video.path.stat().st_size
            found.append(doc.Entry(video.id, video.title,
                                   f"http://{address}:{self.port}/media/{video.id}/video{suffix}",
                                   mime, size, request.media.duration))
        return found

    # --- web: description and control -----------------------------------
    async def _describe(self, request: web.Request) -> web.Response:
        log.info("%s read the description", request.remote)
        return web.Response(text=doc.description(self.name, self._udn),
                            content_type="text/xml", charset="utf-8")

    @staticmethod
    def _xml(text: str):
        async def handler(request: web.Request) -> web.Response:
            return web.Response(text=text, content_type="text/xml", charset="utf-8")
        return handler

    async def _control(self, request: web.Request) -> web.Response:
        service = request.match_info["service"]
        action = request.headers.get("SOAPACTION", "").strip().strip('"').rpartition("#")[2]
        args = parse_values(await request.text())
        kind = {"ContentDirectory": doc.CONTENT_DIRECTORY,
                "ConnectionManager": doc.CONNECTION_MANAGER}.get(service)
        try:
            if kind == doc.CONTENT_DIRECTORY:
                values = await self._content_directory(action, args, request.remote or "")
            elif kind == doc.CONNECTION_MANAGER:
                values = self._connection_manager(action)
            else:
                raise _Fault(401, "Invalid Action")
        except _Fault as fault:
            return web.Response(status=500, text=doc.soap_fault(fault.code, fault.text),
                                content_type="text/xml", charset="utf-8")
        return web.Response(text=doc.soap_response(kind, action, values),
                            content_type="text/xml", charset="utf-8")

    async def _content_directory(self, action: str, args: dict[str, str],
                                 client: str) -> dict[str, object]:
        if action == "Browse":
            return await self._browse(args, client)
        if action == "GetSystemUpdateID":
            return {"Id": self._update_id}
        if action == "GetSearchCapabilities":
            return {"SearchCaps": ""}
        if action == "GetSortCapabilities":
            return {"SortCaps": ""}
        raise _Fault(401, "Invalid Action")

    async def _browse(self, args: dict[str, str], client: str) -> dict[str, object]:
        object_id = args.get("ObjectID", doc.ROOT)
        flag = args.get("BrowseFlag", "BrowseDirectChildren")
        try:
            first = max(0, int(args.get("StartingIndex") or 0))
            count = max(0, int(args.get("RequestedCount") or 0))
        except ValueError:
            raise _Fault(402, "Invalid Args") from None
        entries = await self.entries(client)
        if object_id == doc.ROOT:
            if flag == "BrowseMetadata":
                parts, total = [doc.root_container(self.name, len(entries))], 1
            else:
                chosen = entries[first:first + count] if count else entries[first:]
                parts, total = [doc.item(e) for e in chosen], len(entries)
        elif entry := next((e for e in entries if e.id == object_id), None):
            parts, total = ([doc.item(entry)], 1) if flag == "BrowseMetadata" else ([], 0)
        else:
            raise _Fault(701, "No such object")
        log.info("%s browsed %s: %d of %d", client, object_id, len(parts), total)
        return {"Result": doc.didl(parts), "NumberReturned": len(parts),
                "TotalMatches": total, "UpdateID": self._update_id}

    @staticmethod
    def _connection_manager(action: str) -> dict[str, object]:
        if action == "GetProtocolInfo":
            return {"Source": ",".join(doc.protocol_info(m) for m in doc.SOURCE_TYPES),
                    "Sink": ""}
        if action == "GetCurrentConnectionIDs":
            return {"ConnectionIDs": "0"}
        if action == "GetCurrentConnectionInfo":
            return {"RcsID": -1, "AVTransportID": -1, "ProtocolInfo": "",
                    "PeerConnectionManager": "", "PeerConnectionID": -1,
                    "Direction": "Output", "Status": "OK"}
        raise _Fault(401, "Invalid Action")

    # --- web: events --------------------------------------------------------
    async def _subscribe(self, request: web.Request) -> web.Response:
        """Some TVs won't list a server that refuses subscriptions. One event is sent at once,
        and another whenever the list changes."""
        service = request.match_info["service"]
        if request.method == "UNSUBSCRIBE":
            self._subscribers.pop(request.headers.get("SID", ""), None)
            return web.Response()
        sid = request.headers.get("SID")
        if sid:  # renewal
            if sid not in self._subscribers:
                return web.Response(status=412)
            self._subscribers[sid].expires = self._clock() + SUBSCRIPTION
        else:
            callback = request.headers.get("CALLBACK", "").strip().lstrip("<").split(">")[0]
            if not callback.startswith("http://"):
                return web.Response(status=412)
            sid = f"uuid:{uuid.uuid4()}"
            self._subscribers[sid] = _Subscriber(service, callback,
                                                 self._clock() + SUBSCRIPTION)
            asyncio.get_running_loop().call_later(
                0.2, lambda: asyncio.ensure_future(
                    self._send_event(sid, self._state_of(service))))
        return web.Response(headers={"SID": sid, "TIMEOUT": f"Second-{SUBSCRIPTION}",
                                     "SERVER": "TVCast/1.0 UPnP/1.0"})

    def _state_of(self, service: str) -> dict[str, object]:
        if service == "ConnectionManager":
            return {"SourceProtocolInfo": ",".join(map(doc.protocol_info, doc.SOURCE_TYPES)),
                    "SinkProtocolInfo": "", "CurrentConnectionIDs": "0"}
        return {"SystemUpdateID": self._update_id, "ContainerUpdateIDs": ""}

    async def _send_events(self, service: str, values: dict[str, object]) -> None:
        now = self._clock()
        for sid, subscriber in list(self._subscribers.items()):
            if subscriber.expires < now:
                del self._subscribers[sid]
            elif subscriber.service == service:
                asyncio.ensure_future(self._send_event(sid, values))

    async def _send_event(self, sid: str, values: dict[str, object]) -> None:
        if not (subscriber := self._subscribers.get(sid)):
            return
        headers = {"NT": "upnp:event", "NTS": "upnp:propchange", "SID": sid,
                   "SEQ": str(subscriber.seq), "Content-Type": 'text/xml; charset="utf-8"'}
        subscriber.seq += 1
        try:
            async with self._http.request("NOTIFY", subscriber.callback, headers=headers,
                                          data=doc.event(values).encode(),
                                          timeout=aiohttp.ClientTimeout(total=5)):
                pass
        except (aiohttp.ClientError, TimeoutError, ValueError):
            pass  # the TV can still browse without it

    # --- web: video ---------------------------------------------------------
    async def _media_request(self, request: web.Request) -> web.StreamResponse:
        video = next((v for v in self._videos if v.id == request.match_info["id"]), None)
        if not video or not (play := await self._request_for(video)):
            raise web.HTTPNotFound()
        if video.id != self._last_played:
            self._last_played = video.id
            self.on_event(f"Your TV opened “{video.title}” from the shared videos")
        try:
            prepared = await self._prepared_for(video, play)
        except TvCastError as ex:
            self.on_event(f"Can't share “{video.title}”: {ex}")
            raise web.HTTPInternalServerError() from ex
        self._downloads += 1
        if prepared:
            prepared.downloads += 1
        if not self._awake:
            self._awake = True
            await self._inhibitor.acquire()
        try:
            if prepared:
                source = prepared.delivery.source
                return await send(request, source, video.title,
                                  lambda: self._converted is prepared)
            delivery = await self._planner.prepare(play, lambda text: None)
            try:
                return await send(request, delivery.source, video.title, lambda: self.running)
            finally:
                await delivery.close()
        finally:
            self._downloads -= 1
            self._active_until = self._clock() + self._awake_for
            if prepared:
                prepared.downloads -= 1
                prepared.used = self._clock()

    async def _prepared_for(self, video: SharedVideo, play: PlayRequest) -> _Prepared | None:
        """The converted video, prepared once. None if it is sent as it is."""
        if not self._planner.kind(play)[2]:
            return None
        if self._converted and self._converted.key == video:
            return self._converted
        if self._preparing and self._preparing[0] == video:
            task = self._preparing[1]
        else:
            if self._preparing:
                self._preparing[1].cancel()
            await self._drop_converted()
            self.on_event(f"Preparing “{video.title}” for the TV. If the TV gives up, "
                          "press play on the TV again in a moment")
            task = asyncio.create_task(self._prepare(video, play))
            self._preparing = (video, task)
        return await asyncio.shield(task)

    async def _prepare(self, video: SharedVideo, play: PlayRequest) -> _Prepared:
        try:
            delivery = await self._planner.prepare(play, lambda text: None)
            delivery.landed()  # nothing on the TV is waiting for a jump
            self._converted = _Prepared(video, delivery, used=self._clock())
            self.on_event(f"“{video.title}” is ready for the TV")
            return self._converted
        finally:
            if self._preparing and self._preparing[0] == video:
                self._preparing = None

    async def _drop_converted(self) -> None:
        prepared, self._converted = self._converted, None
        if prepared:
            await prepared.delivery.close()

    async def _watch_activity(self) -> None:
        """Let the computer sleep, and delete converted video, once the TV is done."""
        while True:
            await asyncio.sleep(5)
            now = self._clock()
            if self._awake and not self._downloads and now > self._active_until:
                self._awake = False
                await self._inhibitor.release()
            prepared = self._converted
            if (prepared and not prepared.downloads
                    and now - prepared.used > self._keep_converted):
                log.info("Deleting the converted %s: unused", prepared.key.title)
                await self._drop_converted()


class _Fault(Exception):
    def __init__(self, code: int, text: str):
        super().__init__(text)
        self.code, self.text = code, text


def library_name(host: str) -> str:
    return f"TV Cast ({host})"
