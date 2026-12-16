#!/usr/bin/env python3
"""Play a local video on a Hisense/VIDAA-based TV over DLNA.

    dlna.py TV_IP FILE

The TV fetches the file from this process, so keep it running during playback.
"""
import asyncio
import re
import sys
from html import escape, unescape
from pathlib import Path

import aiohttp
from yarl import URL
from pyatv.support.net import get_local_address_reaching
from ipaddress import IPv4Address

from airplay import media_type, serve

# This TV doesn't answer DLNA discovery, so use its fixed description URL
DESCRIPTION = "http://{ip}:38400/MediaServer/rendererdevicedesc.xml"
AVT = "urn:schemas-upnp-org:service:AVTransport:1"


def tag(xml, name):
    m = re.search(rf"<{name}[^>]*>(.*?)</{name}>", xml, re.S)
    return unescape(m[1]).strip() if m else ""


async def find_control_url(http, ip):
    desc_url = URL(DESCRIPTION.format(ip=ip))
    async with http.get(desc_url) as resp:
        resp.raise_for_status()
        xml = await resp.text()
    for service in re.findall(r"<service>.*?</service>", xml, re.S):
        if tag(service, "serviceType") == AVT:
            return desc_url.join(URL(tag(service, "controlURL")))
    sys.exit("The TV has no DLNA AVTransport service")


async def call(http, control, action, args=""):
    body = (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
        's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/"><s:Body>'
        f'<u:{action} xmlns:u="{AVT}"><InstanceID>0</InstanceID>{args}</u:{action}>'
        "</s:Body></s:Envelope>"
    )
    headers = {"Content-Type": 'text/xml; charset="utf-8"',
               "SOAPAction": f'"{AVT}#{action}"'}
    async with http.post(control, data=body.encode(), headers=headers) as resp:
        text = await resp.text()
        if resp.status != 200:
            raise RuntimeError(f"{action} failed: HTTP {resp.status} "
                               f"{tag(text, 'errorCode')} {tag(text, 'errorDescription')}")
        return text


async def play(ip, file):
    path = Path(file).expanduser().resolve()
    if not path.is_file():
        sys.exit(f"No such file: {path}")
    timeout = aiohttp.ClientTimeout(total=15)
    async with aiohttp.ClientSession(timeout=timeout) as http:
        control = await find_control_url(http, ip)
        runner, url, _ = await serve(path, str(get_local_address_reaching(IPv4Address(ip))))
        started = False
        sent = False
        try:
            meta = (
                '<DIDL-Lite xmlns="urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/" '
                'xmlns:dc="http://purl.org/dc/elements/1.1/" '
                'xmlns:upnp="urn:schemas-upnp-org:metadata-1-0/upnp/">'
                '<item id="0" parentID="-1" restricted="1">'
                f"<dc:title>{escape(path.stem)}</dc:title>"
                "<upnp:class>object.item.videoItem.movie</upnp:class>"
                f'<res protocolInfo="http-get:*:{media_type(path)}:*">{url}</res>'
                "</item></DIDL-Lite>"
            )
            print(f"Sending {url} to {ip} (Ctrl+C stops)")
            sent = True
            await call(http, control, "SetAVTransportURI",
                       f"<CurrentURI>{url}</CurrentURI>"
                       f"<CurrentURIMetaData>{escape(meta)}</CurrentURIMetaData>")
            await call(http, control, "Play", "<Speed>1</Speed>")

            last = None
            for tick in range(10**9):
                info = await call(http, control, "GetTransportInfo")
                state = tag(info, "CurrentTransportState")
                if state != last:
                    print(f"TV: {state}")
                    last = state
                if state == "PLAYING":
                    started = True
                    pos = await call(http, control, "GetPositionInfo")
                    print(f"  {tag(pos, 'RelTime')} / {tag(pos, 'TrackDuration')}")
                elif state in ("STOPPED", "NO_MEDIA_PRESENT"):
                    if started:
                        print("Playback ended.")
                        return
                    if tick > 10:
                        sys.exit("The TV never started playing.")
                await asyncio.sleep(2)
        finally:
            if sent:
                try:
                    await call(http, control, "Stop")
                except Exception:
                    pass  # already stopped
            await runner.cleanup()


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    try:
        asyncio.run(play(*sys.argv[1:]))
    except KeyboardInterrupt:
        print("\nStopped.")
    except (aiohttp.ClientError, TimeoutError, RuntimeError) as ex:
        sys.exit(f"DLNA error: {ex!r}")
