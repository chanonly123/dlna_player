"""Minimal UPnP SOAP client."""
import xml.etree.ElementTree as ET
from xml.sax.saxutils import escape

import aiohttp

from ..models import TvCastError

ENVELOPE = (
    '<?xml version="1.0" encoding="utf-8"?>'
    '<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
    's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/"><s:Body>'
    '<u:{action} xmlns:u="{service}">{args}</u:{action}></s:Body></s:Envelope>'
)


class SoapError(TvCastError):
    pass


def local_name(element: ET.Element) -> str:
    return element.tag.rpartition("}")[2]


def parse_values(xml: str) -> dict[str, str]:
    """Flatten a response into {tag: text}."""
    try:
        return {local_name(e): (e.text or "").strip() for e in ET.fromstring(xml).iter()}
    except ET.ParseError:
        return {}


class SoapClient:
    def __init__(self, http: aiohttp.ClientSession):
        self._http = http

    async def call(self, url: str, service: str, action: str, **args) -> dict[str, str]:
        fields = {"InstanceID": 0} | args
        body = ENVELOPE.format(
            action=action, service=service,
            args="".join(f"<{k}>{escape(str(v))}</{k}>" for k, v in fields.items()))
        headers = {"Content-Type": 'text/xml; charset="utf-8"',
                   "SOAPAction": f'"{service}#{action}"'}
        try:
            async with self._http.post(url, data=body.encode(), headers=headers) as resp:
                values = parse_values(await resp.text(errors="replace"))
                if resp.status != 200:
                    detail = values.get("errorDescription") or f"HTTP {resp.status}"
                    raise SoapError(f"The TV rejected {action}: {detail}")
                return values
        except (aiohttp.ClientConnectorError, aiohttp.ConnectionTimeoutError) as ex:
            raise SoapError("Can't reach the TV. Is it on and on the same network?") from ex
        except (aiohttp.ClientError, TimeoutError) as ex:
            # Connected, but no reply: some TVs wait while they show a question on screen
            raise SoapError("The TV doesn't answer. "
                            "If it shows a question, answer it, then try again.") from ex
