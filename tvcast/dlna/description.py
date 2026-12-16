"""Turns a UPnP description document into a Device."""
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
    name, controls = "", {}
    for element in root.iter():
        if local_name(element) == "friendlyName" and not name:
            name = (element.text or "").strip()
        elif local_name(element) == "service":
            service = {local_name(c): (c.text or "").strip() for c in element}
            if service.get("controlURL"):
                controls[service.get("serviceType")] = str(
                    base.join(URL(service["controlURL"])))
    if AV_TRANSPORT not in controls:
        return None
    return Device(name or base.host, base.host, controls[AV_TRANSPORT],
                  controls.get(RENDERING_CONTROL))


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
