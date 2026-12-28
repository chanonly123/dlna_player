"""Tells TVs on the network that the library exists (SSDP), and answers their searches."""
import asyncio
import email.utils
import logging
import random
import re
import socket
from collections.abc import Callable

from ..network import local_address_for

log = logging.getLogger(__name__)

GROUP, PORT = "239.255.255.250", 1900
MAX_AGE = 1800
REPEAT = 600.0  # seconds between announcements, well inside MAX_AGE
SERVER = "TVCast/1.0 UPnP/1.0 DLNADOC/1.50"


def search_target(message: bytes) -> tuple[str, float] | None:
    """What an M-SEARCH looks for, and how long it lets us take to answer."""
    text = message.decode("utf-8", "replace")
    if not text.startswith("M-SEARCH"):
        return None
    headers = dict((k.strip().upper(), v.strip()) for k, _, v in
                   (line.partition(":") for line in text.split("\r\n")[1:]) if k)
    if headers.get("MAN", "").strip('"') != "ssdp:discover" or "ST" not in headers:
        return None
    mx = headers.get("MX", "1")
    return headers["ST"], min(3.0, float(mx)) if re.fullmatch(r"\d+", mx) else 1.0


class SsdpAdvertiser:
    """`location(address)` gives the description URL as seen from that address."""

    def __init__(self, udn: str, device_type: str, services: list[str],
                 location: Callable[[str], str]):
        self._udn = udn
        self._types = ["upnp:rootdevice", udn, device_type, *services]
        self._location = location
        self._transport: asyncio.DatagramTransport | None = None
        self._repeat: asyncio.Task | None = None

    def usn(self, target: str) -> str:
        return self._udn if target == self._udn else f"{self._udn}::{target}"

    def answers(self, target: str) -> list[str]:
        """The types to answer a search for `target` with."""
        if target == "ssdp:all":
            return self._types
        return [target] if target in self._types else []

    def response(self, target: str, address: str) -> bytes:
        return ("HTTP/1.1 200 OK\r\n"
                f"CACHE-CONTROL: max-age={MAX_AGE}\r\n"
                f"DATE: {email.utils.formatdate(usegmt=True)}\r\n"
                "EXT:\r\n"
                f"LOCATION: {self._location(address)}\r\n"
                f"SERVER: {SERVER}\r\n"
                f"ST: {target}\r\n"
                f"USN: {self.usn(target)}\r\n\r\n").encode()

    def notify(self, target: str, address: str, alive: bool = True) -> bytes:
        lines = ["NOTIFY * HTTP/1.1", f"HOST: {GROUP}:{PORT}", f"NT: {target}",
                 f"NTS: ssdp:{'alive' if alive else 'byebye'}", f"USN: {self.usn(target)}"]
        if alive:
            lines += [f"CACHE-CONTROL: max-age={MAX_AGE}", f"LOCATION: {self._location(address)}",
                      f"SERVER: {SERVER}"]
        return ("\r\n".join(lines) + "\r\n\r\n").encode()

    # --- network ----------------------------------------------------------
    async def start(self) -> None:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)  # Windows' own SSDP uses it
        if hasattr(socket, "SO_REUSEPORT"):
            try:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
            except OSError:
                pass
        sock.bind(("", PORT))
        for interface in self._interfaces():
            try:
                sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP,
                                socket.inet_aton(GROUP) + socket.inet_aton(interface))
            except OSError:
                pass  # already joined there, or no multicast on it
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 2)
        sock.setblocking(False)
        self._transport, _ = await asyncio.get_running_loop().create_datagram_endpoint(
            lambda: _Protocol(self), sock=sock)
        self._repeat = asyncio.create_task(self._announce_now_and_then())

    async def close(self) -> None:
        if self._repeat:
            self._repeat.cancel()
            await asyncio.gather(self._repeat, return_exceptions=True)
        if self._transport:
            self._announce(alive=False)
            self._transport.close()
            self._transport = None

    @staticmethod
    def _interfaces() -> list[str]:
        found = {"0.0.0.0"}
        try:
            found.add(local_address_for(GROUP))
            found |= {info[4][0] for info in socket.getaddrinfo(
                socket.gethostname(), None, socket.AF_INET)}
        except OSError:
            pass
        return sorted(a for a in found if not a.startswith("127."))

    async def _announce_now_and_then(self) -> None:
        while True:
            for _ in range(2):  # UDP can be lost
                self._announce()
                await asyncio.sleep(1)
            await asyncio.sleep(REPEAT)

    def _announce(self, alive: bool = True) -> None:
        sock = self._transport and self._transport.get_extra_info("socket")
        if not sock:
            return
        for interface in self._interfaces():
            if interface == "0.0.0.0":
                continue
            try:
                sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF,
                                socket.inet_aton(interface))
                for target in self._types:
                    self._transport.sendto(self.notify(target, interface, alive), (GROUP, PORT))
            except OSError as ex:
                log.debug("Can't announce on %s: %s", interface, ex)

    def _received(self, data: bytes, sender: tuple[str, int]) -> None:
        if not (search := search_target(data)):
            return
        target, wait = search
        if answers := self.answers(target):
            try:
                address = local_address_for(sender[0])
            except OSError:
                return
            # Spread answers out, as the standard asks
            asyncio.get_running_loop().call_later(
                random.uniform(0, wait * 0.5), self._reply, answers, address, sender)

    def _reply(self, targets: list[str], address: str, sender: tuple[str, int]) -> None:
        if self._transport:
            for target in targets:
                self._transport.sendto(self.response(target, address), sender)


class _Protocol(asyncio.DatagramProtocol):
    def __init__(self, owner: SsdpAdvertiser):
        self._owner = owner

    def datagram_received(self, data, addr):
        self._owner._received(data, addr)

    def error_received(self, exc):
        pass  # e.g. a TV that left; Windows reports those here

