"""Controls a DLNA TV."""
from xml.sax.saxutils import escape

from ..models import Device, TvState
from .soap import SoapClient
from .timecode import from_timecode, to_timecode

AV_TRANSPORT = "urn:schemas-upnp-org:service:AVTransport:1"
RENDERING_CONTROL = "urn:schemas-upnp-org:service:RenderingControl:1"


def clean_title(title: str) -> str:
    """Only what XML allows, and not too long: some TVs reject the whole command otherwise."""
    title = title.encode("utf-8", "replace").decode()  # file names can hold invalid text
    return "".join(c if c.isprintable() else " " for c in title)[:120].strip() or "Video"


def didl(url: str, mime: str, title: str) -> str:
    return (
        '<DIDL-Lite xmlns="urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/" '
        'xmlns:dc="http://purl.org/dc/elements/1.1/" '
        'xmlns:upnp="urn:schemas-upnp-org:metadata-1-0/upnp/">'
        '<item id="0" parentID="-1" restricted="1">'
        f"<dc:title>{escape(clean_title(title))}</dc:title>"
        "<upnp:class>object.item.videoItem.movie</upnp:class>"
        f'<res protocolInfo="http-get:*:{mime}:*">{escape(url)}</res>'
        "</item></DIDL-Lite>"
    )


class DlnaRenderer:
    def __init__(self, device: Device, soap: SoapClient):
        self._device = device
        self._soap = soap

    async def _transport(self, action: str, **args) -> dict[str, str]:
        return await self._soap.call(
            self._device.av_transport_url, AV_TRANSPORT, action, **args)

    async def load(self, url: str, mime: str, title: str) -> None:
        await self._transport("SetAVTransportURI", CurrentURI=url,
                              CurrentURIMetaData=didl(url, mime, title))

    async def play(self) -> None:
        await self._transport("Play", Speed=1)

    async def pause(self) -> None:
        await self._transport("Pause")

    async def stop(self) -> None:
        await self._transport("Stop")

    async def seek(self, seconds: float) -> None:
        await self._transport("Seek", Unit="REL_TIME", Target=to_timecode(seconds))

    async def state(self) -> TvState:
        info = await self._transport("GetTransportInfo")
        try:
            return TvState(info.get("CurrentTransportState"))
        except ValueError:
            return TvState.UNKNOWN

    async def position(self) -> float:
        return from_timecode((await self._transport("GetPositionInfo")).get("RelTime", ""))

    async def volume(self) -> int | None:
        if not self._device.rendering_control_url:
            return None
        info = await self._soap.call(self._device.rendering_control_url, RENDERING_CONTROL,
                                     "GetVolume", Channel="Master")
        value = info.get("CurrentVolume", "")
        return int(value) if value.isdigit() else None

    async def set_volume(self, level: int) -> None:
        if self._device.rendering_control_url:
            await self._soap.call(self._device.rendering_control_url, RENDERING_CONTROL,
                                  "SetVolume", Channel="Master",
                                  DesiredVolume=max(0, min(100, level)))
