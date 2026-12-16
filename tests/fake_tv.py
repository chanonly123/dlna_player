"""A DLNA TV over real HTTP. Downloads what it is told to play."""
import asyncio
import time
import xml.etree.ElementTree as ET

import aiohttp
from aiohttp import web

from tvcast.dlna.soap import local_name
from tvcast.dlna.timecode import from_timecode, to_timecode

DESCRIPTION = """<?xml version="1.0"?><root xmlns="urn:schemas-upnp-org:device-1-0"><device>
<friendlyName>Fake TV</friendlyName><serviceList>
<service><serviceType>urn:schemas-upnp-org:service:AVTransport:1</serviceType><controlURL>/avt</controlURL></service>
<service><serviceType>urn:schemas-upnp-org:service:RenderingControl:1</serviceType><controlURL>/rc</controlURL></service>
</serviceList></device></root>"""


class FakeTv:
    def __init__(self, length=600.0, rate=20.0, refuses=False, asks_permission=False,
                 needs_stop=False):
        self.length, self.rate = length, rate  # rate: film seconds per real second
        self.refuses, self.asks_permission = refuses, asks_permission
        self.needs_stop = needs_stop  # ignores a new URL until stopped
        self._loaded = False
        self.hung = False  # accepts everything, fetches nothing, even after a stop
        self.ignore_seeks = 0
        self.stuck = False  # ignores jumps until it is stopped
        self.slow_stop = 0.0  # seconds to answer Stop
        self.broken_answers = 0  # this many requests fail
        self.overlapped = False  # two requests at once
        self._answering = 0
        self.state, self.url, self.volume = "NO_MEDIA_PRESENT", "", 11
        self.actions, self.body = [], b""
        self._position, self._since = 17.0, None  # stale position, like the real TV
        self._download = None

    async def start(self):
        app = web.Application()
        app.router.add_get("/desc.xml", self._describe)
        app.router.add_post("/{service}", self._soap)
        self._runner = web.AppRunner(app)
        await self._runner.setup()
        await web.TCPSite(self._runner, "127.0.0.1", 0).start()
        self.location = f"http://127.0.0.1:{self._runner.addresses[0][1]}/desc.xml"

    async def close(self):
        if self._download:
            self._download.cancel()
        await self._runner.cleanup()

    @property
    def position(self):
        moved = (time.monotonic() - self._since) * self.rate if self._since else 0
        return self._position + moved

    def _move_to(self, position, running):
        self._position, self._since = position, time.monotonic() if running else None

    async def _fetch(self):
        async with aiohttp.ClientSession() as http:
            async with http.get(self.url, headers={"Range": "bytes=0-99999"}) as resp:
                self.body = await resp.read()
        if self.refuses:
            self.state = "STOPPED"
        else:
            self._move_to(0.0, True)

    async def _describe(self, request):
        return web.Response(text=DESCRIPTION)

    async def _soap(self, request):
        self.overlapped |= self._answering > 0
        self._answering += 1
        try:
            if self.broken_answers:
                self.broken_answers -= 1
                return web.Response(status=500)
            return await self._answer(request)
        finally:
            self._answering -= 1

    async def _answer(self, request):
        action = request.headers["SOAPAction"].strip('"').partition("#")[2]
        args = {local_name(e): e.text or "" for e in ET.fromstring(await request.text()).iter()}
        self.actions.append(action)
        out = ""
        if self._since and self.position >= self.length:
            self._move_to(0.0, False)
            self.state = "STOPPED"
        if action == "SetAVTransportURI":
            if not (self.needs_stop and self.state in {"PLAYING", "PAUSED_PLAYBACK"}):
                self.url = args["CurrentURI"]
                self._loaded = True
        elif action == "Play":
            if self.state == "PAUSED_PLAYBACK" and not self._loaded:
                self._move_to(self._position, True)
            elif not self.asks_permission and not self.hung:
                self._loaded = False
                self._download = asyncio.create_task(self._fetch())
            self.state = "PLAYING"
        elif action == "Pause":
            self._move_to(self.position, False)
            self.state = "PAUSED_PLAYBACK"
        elif action == "Stop":
            await asyncio.sleep(self.slow_stop)
            self.stuck = False
            self._move_to(0.0, False)
            self.state = "STOPPED"
        elif action == "Seek":
            if self.stuck:
                pass
            elif self.ignore_seeks:
                self.ignore_seeks -= 1
            else:
                self._move_to(from_timecode(args["Target"]), self.state == "PLAYING")
        elif action == "GetTransportInfo":
            out = f"<CurrentTransportState>{self.state}</CurrentTransportState>"
        elif action == "GetPositionInfo":
            out = f"<RelTime>{to_timecode(self.position)}</RelTime>"
        elif action == "GetVolume":
            out = f"<CurrentVolume>{self.volume}</CurrentVolume>"
        elif action == "SetVolume":
            if not self.asks_permission:
                self.volume = int(args["DesiredVolume"])
        return web.Response(content_type="text/xml", text=f"<r>{out}</r>")
