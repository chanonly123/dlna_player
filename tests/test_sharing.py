"""Waking TVs, and the media library TVs browse, with real ffmpeg and real HTTP."""
import asyncio
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

import aiohttp

from tvcast.container import build_engine
from tvcast.dlna.description import mac_in_description, parse_description
from tvcast.dlna.soap import SoapClient, SoapError, parse_values
from tvcast.engine.inhibitor import SharedInhibitor
from tvcast.media.ffmpeg import Ffmpeg, find_ffmpeg
from tvcast.models import Device, TrackChoice
from tvcast.sharing import documents as doc
from tvcast.sharing.library import SharedVideo
from tvcast.sharing.ssdp import SsdpAdvertiser, search_target
from tvcast.wake import TvWaker, arp_line, magic_packet, parse_mac

SRT = "1\n00:00:00,000 --> 00:00:20,000\nHELLO\n"
UDN = "uuid:12345678-1234-1234-1234-123456789abc"


class Counting:
    def __init__(self):
        self.calls = []

    async def acquire(self):
        self.calls.append("acquire")

    async def release(self):
        self.calls.append("release")


class WakeUnits(unittest.IsolatedAsyncioTestCase):
    def test_addresses(self):
        windows = ("Interface: 192.168.31.112 --- 0xe\n"
                   "  192.168.31.1          98-87-4c-de-d6-83     dynamic\n"
                   "  192.168.31.10         d4-0a-dc-47-40-60     dynamic\n")
        self.assertEqual(parse_mac(arp_line(windows, "192.168.31.1")), "98:87:4c:de:d6:83")
        self.assertIsNone(parse_mac(arp_line(windows, "192.168.31.106")))
        mac = "? (10.0.0.5) at a:b:c:d:e:f on en0 ifscope [ethernet]"
        self.assertEqual(parse_mac(arp_line(mac, "10.0.0.5")), "0a:0b:0c:0d:0e:0f")
        linux = ("IP address  HW type  Flags  HW address  Mask  Device\n"
                 "10.0.0.50  0x1  0x0  00:00:00:00:00:00  *  wlan0\n"
                 "10.0.0.5  0x1  0x2  aa:bb:cc:00:11:22  *  wlan0\n")
        self.assertIsNone(parse_mac(arp_line(linux, "10.0.0.50")))  # not known
        self.assertEqual(parse_mac(arp_line(linux, "10.0.0.5")), "aa:bb:cc:00:11:22")
        packet = magic_packet("aa:bb:cc:00:11:22")
        self.assertEqual(packet, b"\xff" * 6 + bytes.fromhex("aabbcc001122") * 16)

    def test_address_in_vidaa_description(self):
        text = "#CAP#\nmac=cc12288ea310\nmacWifi=d40adc474060\nmacEthernet=cc12288ea310\n"
        self.assertEqual(mac_in_description(text), "d4:0a:dc:47:40:60")
        self.assertEqual(mac_in_description("mac=cc12288ea310"), "cc:12:28:8e:a3:10")
        self.assertIsNone(mac_in_description("A TV"))
        xml = ('<root xmlns="urn:schemas-upnp-org:device-1-0"><device><friendlyName>hood'
               f"</friendlyName><modelDescription>{text}</modelDescription><serviceList><service>"
               "<serviceType>urn:schemas-upnp-org:service:AVTransport:1</serviceType>"
               "<controlURL>/upnp/control/mingusavtr</controlURL></service></serviceList>"
               "</device></root>")
        tv = parse_description(xml, "http://10.0.0.5:18400/MediaServer/rendererdevicedesc.xml")
        self.assertEqual((tv.name, tv.mac), ("hood", "d4:0a:dc:47:40:60"))

    def test_networks_to_search(self):
        from tvcast.network import is_usable, lan_addresses
        self.assertTrue(is_usable("192.168.31.112"))
        for address in ("127.0.0.1", "169.254.139.123", "0.0.0.0", "239.255.255.250", "x"):
            self.assertFalse(is_usable(address), address)
        self.assertTrue(all(map(is_usable, lan_addresses())))

    def test_device_is_the_same_whatever_is_known_about_it(self):
        self.assertEqual(Device("TV", "1.2.3.4", "http://a", mac="aa:bb:cc:dd:ee:ff"),
                         Device("TV", "1.2.3.4", "http://a"))

    async def test_waker(self):
        tv = Device("TV", "10.0.0.5", "http://10.0.0.5:38400/avt", mac="aa:bb:cc:dd:ee:ff")
        sent, answers = [], [False, False, True]

        async def reachable(device):
            return answers.pop(0) if answers else True
        waker = TvWaker(patience=10, resend=0.5, settle=0,
                        send=lambda mac, host: sent.append(mac), reachable=reachable)
        self.assertTrue(await waker.wake(tv))
        self.assertGreaterEqual(len(sent), 1)
        sent.clear()
        self.assertTrue(await waker.wake(tv))  # already on
        self.assertEqual(sent, [])

        async def never(device):
            return False
        waker = TvWaker(patience=0.1, send=lambda mac, host: sent.append(mac), reachable=never)
        self.assertFalse(await waker.wake(Device("TV", "10.0.0.5", "http://10.0.0.5:1/avt")))
        self.assertEqual(sent, [])  # no address to wake it with
        self.assertFalse(await waker.wake(tv))
        self.assertEqual(sent, ["aa:bb:cc:dd:ee:ff"])

    async def test_shared_inhibitor(self):
        inner = Counting()
        shared = SharedInhibitor(inner)
        a, b = shared.holder(), shared.holder()
        await a.acquire()
        await b.acquire()
        await a.acquire()
        await a.release()
        self.assertEqual(inner.calls, ["acquire"])  # b still needs it
        await b.release()
        await b.release()
        self.assertEqual(inner.calls, ["acquire", "release"])


class SsdpUnits(unittest.TestCase):
    def test_answers_searches(self):
        ssdp = SsdpAdvertiser(UDN, doc.DEVICE_TYPE, [doc.CONTENT_DIRECTORY],
                              lambda address: f"http://{address}:8200/description.xml")
        search = (b'M-SEARCH * HTTP/1.1\r\nHOST: 239.255.255.250:1900\r\nMAN: "ssdp:discover"'
                  b"\r\nMX: 2\r\nST: urn:schemas-upnp-org:device:MediaServer:1\r\n\r\n")
        self.assertEqual(search_target(search), (doc.DEVICE_TYPE, 2.0))
        self.assertIsNone(search_target(b"NOTIFY * HTTP/1.1\r\n\r\n"))
        self.assertEqual(len(ssdp.answers("ssdp:all")), 4)
        self.assertEqual(ssdp.answers("urn:schemas-upnp-org:device:MediaRenderer:1"), [])
        reply = ssdp.response(doc.DEVICE_TYPE, "10.0.0.2").decode()
        self.assertIn("LOCATION: http://10.0.0.2:8200/description.xml\r\n", reply)
        self.assertIn(f"USN: {UDN}::{doc.DEVICE_TYPE}\r\n", reply)
        self.assertIn(f"USN: {UDN}\r\n", ssdp.notify(UDN, "10.0.0.2").decode())
        self.assertIn("NTS: ssdp:byebye", ssdp.notify(UDN, "10.0.0.2", alive=False).decode())


def didl_items(result: str) -> list[ET.Element]:
    return [e for e in ET.fromstring(result) if e.tag.endswith("item")]


class Library(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.folder.cleanup)
        root = Path(cls.folder.name)
        (root / "s.srt").write_text(SRT)
        cls.clip = root / "Plain film.mp4"
        asyncio.run(Ffmpeg(find_ffmpeg()).run([
            "-f", "lavfi", "-i", "color=black:s=320x180:r=24:d=20",
            "-f", "lavfi", "-i", "sine=440:d=20", "-c:v", "libx264", "-preset", "ultrafast",
            "-c:a", "aac", str(cls.clip)]))

    async def asyncSetUp(self):
        self.engine = await build_engine(Path(self.folder.name) / "cache")
        self.addAsyncCleanup(self.engine.close)
        self.library = self.engine.library
        self.library._announce = False  # no network announcements from tests
        self.library._wanted_port = 0
        self.events = []
        self.library.on_event = self.events.append
        await self.library.start(UDN)
        self.base = f"http://127.0.0.1:{self.library.port}"
        self.http = aiohttp.ClientSession()
        self.addAsyncCleanup(self.http.close)
        self.soap = SoapClient(self.http)
        self.plain = SharedVideo("a1", self.clip)
        self.subtitled = SharedVideo("b2", self.clip,
                                     TrackChoice(subtitle_file=Path(self.folder.name) / "s.srt"))
        await self.library.set_videos([self.plain, self.subtitled])

    async def browse(self, object_id="0", flag="BrowseDirectChildren"):
        return await self.soap.call(f"{self.base}/ContentDirectory/control",
                                    doc.CONTENT_DIRECTORY, "Browse", ObjectID=object_id,
                                    BrowseFlag=flag, Filter="*", StartingIndex=0,
                                    RequestedCount=0, SortCriteria="")

    async def test_description(self):
        async with self.http.get(f"{self.base}/description.xml") as resp:
            text = await resp.text()
        self.assertIn(doc.DEVICE_TYPE, text)
        self.assertIn(f"<UDN>{UDN}</UDN>", text)
        for path in ("/ContentDirectory.xml", "/ConnectionManager.xml"):
            async with self.http.get(self.base + path) as resp:
                ET.fromstring(await resp.text())
        info = await self.soap.call(f"{self.base}/ConnectionManager/control",
                                    doc.CONNECTION_MANAGER, "GetProtocolInfo")
        self.assertIn("http-get:*:video/mp4:", info["Source"])

    async def test_browse_and_fetch(self):
        root = await self.browse(flag="BrowseMetadata")
        self.assertIn('childCount="2"', root["Result"])
        answer = await self.browse()
        self.assertEqual((answer["NumberReturned"], answer["TotalMatches"]), ("2", "2"))
        plain, subtitled = didl_items(answer["Result"])
        res = next(e for e in plain if e.tag.endswith("res"))
        self.assertEqual(res.get("size"), str(self.clip.stat().st_size))
        self.assertIn("video/mp4", res.get("protocolInfo"))
        self.assertTrue(res.get("duration").startswith("0:00:20"))
        converted = next(e for e in subtitled if e.tag.endswith("res"))
        self.assertIn("video/mpeg", converted.get("protocolInfo"))
        self.assertIsNone(converted.get("size"))  # not converted yet
        one = await self.browse("b2", "BrowseMetadata")
        self.assertEqual(len(didl_items(one["Result"])), 1)
        with self.assertRaises(SoapError):
            await self.browse("nothing")

        async with self.http.get(res.text, headers={"Range": "bytes=10-109"}) as resp:
            self.assertEqual(resp.status, 206)
            self.assertEqual(await resp.read(), self.clip.read_bytes()[10:110])
        async with self.http.get(converted.text, headers={"Range": "bytes=0-187"}) as resp:
            self.assertEqual(resp.status, 206)
            self.assertEqual((await resp.read())[0], 0x47)  # an MPEG-TS packet
        self.assertTrue(any("ready" in e for e in self.events), self.events)
        answer = await self.browse()
        converted = next(e for e in didl_items(answer["Result"])[1] if e.tag.endswith("res"))
        self.assertIsNotNone(converted.get("size"))  # now known

    async def test_list_changes(self):
        before = (await self.soap.call(f"{self.base}/ContentDirectory/control",
                                       doc.CONTENT_DIRECTORY, "GetSystemUpdateID"))["Id"]
        await self.library.set_videos([self.plain])
        after = (await self.soap.call(f"{self.base}/ContentDirectory/control",
                                      doc.CONTENT_DIRECTORY, "GetSystemUpdateID"))["Id"]
        self.assertGreater(int(after), int(before))
        self.assertEqual((await self.browse())["TotalMatches"], "1")
        async with self.http.get(f"{self.base}/media/b2/video.ts") as resp:
            self.assertEqual(resp.status, 404)  # no longer shared

    async def test_subscriptions(self):
        got = asyncio.Event()

        async def listener(request):
            self.assertIn("SystemUpdateID", await request.text())
            got.set()
            return aiohttp.web.Response()
        app = aiohttp.web.Application()
        app.router.add_route("NOTIFY", "/event", listener)
        runner = aiohttp.web.AppRunner(app)
        await runner.setup()
        self.addAsyncCleanup(runner.cleanup)
        site = aiohttp.web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        callback = f"<http://127.0.0.1:{runner.addresses[0][1]}/event>"
        async with self.http.request("SUBSCRIBE", f"{self.base}/ContentDirectory/events",
                                     headers={"CALLBACK": callback, "NT": "upnp:event"}) as resp:
            self.assertEqual(resp.status, 200)
            self.assertTrue(resp.headers["SID"].startswith("uuid:"))
        async with asyncio.timeout(5):
            await got.wait()

    async def test_stopping(self):
        await self.library.close()
        self.assertFalse(self.library.running)
        with self.assertRaises(aiohttp.ClientError):
            async with self.http.get(f"{self.base}/description.xml"):
                pass


class Values(unittest.TestCase):
    def test_soap_response_reads_back(self):
        text = doc.soap_response(doc.CONTENT_DIRECTORY, "Browse",
                                 {"Result": doc.didl([]), "NumberReturned": 0})
        self.assertEqual(parse_values(text)["NumberReturned"], "0")
        self.assertEqual(doc.duration_text(3725.5), "1:02:05.500")
