"""Finds TVs. Each finder yields description URLs; DeviceDiscovery merges them."""
import asyncio
import re
import socket
from collections.abc import Awaitable, Callable
from dataclasses import replace
from typing import Protocol

from ..models import Device
from ..network import lan_addresses
from .description import DescriptionLoader

SSDP = ("239.255.255.250", 1900)
VIDAA_PORTS = (38400, 18400)  # Toshiba 43C450ME; Hisense 40A4QE (2026-12-28)
VIDAA_PATH = "/MediaServer/rendererdevicedesc.xml"


class LocationFinder(Protocol):
    async def locations(self) -> set[str]: ...


class _SsdpProtocol(asyncio.DatagramProtocol):
    def __init__(self):
        self.found: set[str] = set()

    def datagram_received(self, data, addr):
        match = re.search(rb"(?im)^location:\s*(\S+)", data)
        if match:
            self.found.add(match[1].decode(errors="replace"))


class SsdpFinder:
    """The standard UPnP search."""

    def __init__(self, wait: float = 3.0):
        self._wait = wait

    async def locations(self) -> set[str]:
        message = ("M-SEARCH * HTTP/1.1\r\nHOST: 239.255.255.250:1900\r\n"
                   'MAN: "ssdp:discover"\r\nMX: 2\r\n'
                   "ST: urn:schemas-upnp-org:device:MediaRenderer:1\r\n\r\n").encode()
        # One socket per network: the default route for multicast can be the wrong one
        loop = asyncio.get_running_loop()
        transports, found = [], set()
        try:
            for address in lan_addresses() or ["0.0.0.0"]:
                try:
                    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                    sock.bind((address, 0))
                    sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF,
                                    socket.inet_aton(address))
                    sock.setblocking(False)
                    transport, protocol = await loop.create_datagram_endpoint(
                        _SsdpProtocol, sock=sock)
                    transports.append((transport, protocol))
                except OSError:
                    continue
            for _ in range(2):
                for transport, _protocol in transports:
                    try:
                        transport.sendto(message, SSDP)
                    except OSError:
                        pass
                await asyncio.sleep(self._wait / 2)
            for _transport, protocol in transports:
                found |= protocol.found
            return found
        finally:
            for transport, _protocol in transports:
                transport.close()


class VidaaFinder:
    """Hisense/Toshiba VIDAA TVs may ignore SSDP, so try their fixed ports."""

    def __init__(self, timeout: float = 1.0):
        self._timeout = timeout

    async def locations(self) -> set[str]:
        prefixes = dict.fromkeys(a.rpartition(".")[0] for a in lan_addresses()[:3])
        places = [(f"{prefix}.{n}", port) for prefix in prefixes
                  for n in range(1, 255) for port in VIDAA_PORTS]
        is_open = await asyncio.gather(*(self._is_open(*place) for place in places))
        return {f"http://{h}:{port}{VIDAA_PATH}" for (h, port), ok in zip(places, is_open) if ok}

    async def _is_open(self, host: str, port: int) -> bool:
        try:
            async with asyncio.timeout(self._timeout):
                _, writer = await asyncio.open_connection(host, port)
            writer.close()
            return True
        except (OSError, TimeoutError):
            return False


class DeviceDiscovery:
    def __init__(self, finders: list[LocationFinder], loader: DescriptionLoader,
                 hardware_address: Callable[[str], Awaitable[str | None]] | None = None):
        self._finders = finders
        self._loader = loader
        self._hardware_address = hardware_address  # to wake the TV later

    async def find(self) -> list[Device]:
        found = await asyncio.gather(*(f.locations() for f in self._finders))
        devices = await asyncio.gather(*map(self._loader.load, set().union(*found)))
        unique = list({d.av_transport_url: d for d in devices if d}.values())
        if self._hardware_address:  # known now, as we just talked to them
            macs = await asyncio.gather(*(self._hardware_address(d.host) for d in unique))
            unique = [replace(d, mac=mac or d.mac) for d, mac in zip(unique, macs)]
        return sorted(unique, key=lambda d: (d.name, d.host))
