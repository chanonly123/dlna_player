"""Turns a UPnP description document into a Device."""
import re
import xml.etree.ElementTree as ET

import aiohttp
from yarl import URL

from ..models import Device
from .renderer import AV_TRANSPORT, RENDERING_CONTROL
from .soap import local_name


def parse_description(xml: str, location: str) -> Device | None:
    """Return a Device, or None if this isn't something that plays media."""
    try:
        root = ET.fromstring(xml)
    except ET.ParseError:
        return None
    base = URL(location)
    name, controls, mac = "", {}, None
    for element in root.iter():
        if local_name(element) == "friendlyName" and not name:
            name = (element.text or "").strip()
        elif local_name(element) == "modelDescription":
            mac = mac_in_description(element.text or "")
        elif local_name(element) == "service":
            service = {local_name(c): (c.text or "").strip() for c in element}
            if service.get("controlURL"):
                controls[service.get("serviceType")] = str(
                    base.join(URL(service["controlURL"])))
    if AV_TRANSPORT not in controls:
        return None
    return Device(name or base.host, base.host, controls[AV_TRANSPORT],
                  controls.get(RENDERING_CONTROL), mac)


def mac_in_description(text: str) -> str | None:
    """VIDAA TVs list their network cards there, e.g. macWifi=d40adc474060.

    The one in use is found later in the ARP table; until then, prefer Wi-Fi, which is
    how a TV that isn't wired is woken."""
    for key in ("macWifi", "mac", "macEthernet"):
        if match := re.search(rf"(?m)^\s*{key}=([0-9a-fA-F]{{12}})\s*$", text):
            return ":".join(match[1][i:i + 2] for i in range(0, 12, 2)).lower()
    return None


class DescriptionLoader:
    def __init__(self, http: aiohttp.ClientSession):
        self._http = http

    async def load(self, location: str) -> Device | None:
        try:
            async with self._http.get(
                    location, timeout=aiohttp.ClientTimeout(total=5)) as resp:
                return parse_description(await resp.text(), location) if resp.ok else None
        except (aiohttp.ClientError, TimeoutError, ValueError):
            return None
