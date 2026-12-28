"""Turns a TV on over the network (Wake-on-LAN), and learns the address that needs."""
import asyncio
import logging
import re
import socket
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path

from yarl import URL

from .models import Device
from .network import local_address_for

log = logging.getLogger(__name__)

MAC = re.compile(r"(?<![0-9a-f])([0-9a-f]{1,2}(?:[:-][0-9a-f]{1,2}){5})(?![0-9a-f])", re.I)
HIDDEN = {"creationflags": subprocess.CREATE_NO_WINDOW} if sys.platform == "win32" else {}


def parse_mac(text: str) -> str | None:
    """The first usable hardware address in `text`, as aa:bb:cc:dd:ee:ff."""
    for match in MAC.finditer(text):
        mac = ":".join(part.zfill(2) for part in re.split("[:-]", match[1])).lower()
        if mac not in {"ff:ff:ff:ff:ff:ff", "00:00:00:00:00:00"}:
            return mac
    return None


def arp_line(table: str, host: str) -> str:
    """The line of an address table about `host`."""
    pattern = re.compile(rf"(?<![\d.]){re.escape(host)}(?![\d.])")
    return next((line for line in table.splitlines() if pattern.search(line)), "")


async def hardware_address(host: str) -> str | None:
    """Look in this computer's table of recently seen devices. Sends nothing to `host`."""
    try:
        if sys.platform.startswith("linux") and Path("/proc/net/arp").exists():
            table = Path("/proc/net/arp").read_text()
        else:
            command = ["arp", "-a", host] if sys.platform == "win32" else ["arp", "-n", host]
            process = await asyncio.create_subprocess_exec(
                *command, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
                **HIDDEN)
            async with asyncio.timeout(5):
                table = (await process.communicate())[0].decode(errors="replace")
    except (OSError, TimeoutError):
        return None
    return parse_mac(arp_line(table, host))


def magic_packet(mac: str) -> bytes:
    return b"\xff" * 6 + bytes.fromhex(mac.replace(":", "")) * 16


def send_magic_packet(mac: str, host: str) -> None:
    """To everyone on the network: a TV that is off has no address any more."""
    packet = magic_packet(mac)
    try:
        local = local_address_for(host)
    except OSError:
        local = ""
    targets = {"255.255.255.255", host.rpartition(".")[0] + ".255", host}
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        try:
            sock.bind((local, 0))  # leave by the network the TV is on
        except OSError:
            pass
        for target in targets:
            for port in (9, 7):
                try:
                    sock.sendto(packet, (target, port))
                except OSError:
                    pass


async def is_reachable(device: Device, timeout: float = 1.0) -> bool:
    url = URL(device.av_transport_url)
    try:
        async with asyncio.timeout(timeout):
            _, writer = await asyncio.open_connection(url.host, url.port)
        writer.close()
        return True
    except (OSError, TimeoutError):
        return False


class TvWaker:
    def __init__(self, patience: float = 40.0, resend: float = 5.0, settle: float = 3.0,
                 send: Callable[[str, str], None] = send_magic_packet,
                 reachable=is_reachable, clock: Callable[[], float] = time.monotonic):
        self._patience = patience
        self._resend = resend
        self._settle = settle  # the TV answers a little before it accepts videos
        self._send = send
        self._reachable = reachable
        self._clock = clock

    async def wake(self, device: Device, report: Callable[[str], None] = lambda text: None
                   ) -> bool:
        """True once the TV answers. Returns at once if it already does."""
        if await self._reachable(device):
            return True
        if not device.mac:
            return False
        report("Waking the TV…")
        log.info("Waking %s (%s)", device.host, device.mac)
        began = sent = self._clock()
        self._send(device.mac, device.host)
        while self._clock() - began < self._patience:
            if await self._reachable(device):
                log.info("The TV woke after %.1f s", self._clock() - began)
                await asyncio.sleep(self._settle)
                return True
            await asyncio.sleep(1)
            if self._clock() - sent > self._resend:
                sent = self._clock()
                self._send(device.mac, device.host)
        log.warning("The TV didn't wake in %.0f s", self._patience)
        return False
