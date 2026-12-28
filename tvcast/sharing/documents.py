"""The XML a TV reads from a media server. No I/O here."""
from dataclasses import dataclass
from xml.sax.saxutils import escape, quoteattr

from ..dlna.renderer import clean_title

DEVICE_TYPE = "urn:schemas-upnp-org:device:MediaServer:1"
CONTENT_DIRECTORY = "urn:schemas-upnp-org:service:ContentDirectory:1"
CONNECTION_MANAGER = "urn:schemas-upnp-org:service:ConnectionManager:1"
ROOT = "0"
# Byte ranges may be asked for; it's a stream (not to be saved), played as it arrives
DLNA_FEATURES = "DLNA.ORG_OP=01;DLNA.ORG_CI=0;DLNA.ORG_FLAGS=01700000000000000000000000000000"


@dataclass(frozen=True)
class Entry:
    """One video as the TV sees it."""
    id: str
    title: str
    url: str
    mime: str
    size: int | None  # unknown until a conversion is prepared
    duration: float


def description(name: str, udn: str) -> str:
    services = "".join(
        f"<service><serviceType>{kind}</serviceType><serviceId>urn:upnp-org:serviceId:{short}"
        f"</serviceId><SCPDURL>/{short}.xml</SCPDURL><controlURL>/{short}/control</controlURL>"
        f"<eventSubURL>/{short}/events</eventSubURL></service>"
        for kind, short in ((CONTENT_DIRECTORY, "ContentDirectory"),
                            (CONNECTION_MANAGER, "ConnectionManager")))
    return ('<?xml version="1.0" encoding="utf-8"?>'
            '<root xmlns="urn:schemas-upnp-org:device-1-0" xmlns:dlna="urn:schemas-dlna-org:device-1-0">'
            "<specVersion><major>1</major><minor>0</minor></specVersion><device>"
            f"<deviceType>{DEVICE_TYPE}</deviceType>"
            f"<friendlyName>{escape(clean_title(name))}</friendlyName>"
            "<manufacturer>TV Cast</manufacturer><modelName>TV Cast</modelName>"
            "<modelDescription>Videos from this computer</modelDescription>"
            '<dlna:X_DLNADOC xmlns:dlna="urn:schemas-dlna-org:device-1-0">DMS-1.50</dlna:X_DLNADOC>'
            f"<UDN>{udn}</UDN><serviceList>{services}</serviceList></device></root>")


def _scpd(actions: dict[str, list[tuple[str, str, str]]], variables: dict[str, str]) -> str:
    """actions: name -> [(argument, in/out, variable)]; variables: name -> type."""
    action_xml = "".join(
        f"<action><name>{name}</name><argumentList>" + "".join(
            f"<argument><name>{arg}</name><direction>{way}</direction>"
            f"<relatedStateVariable>{var}</relatedStateVariable></argument>"
            for arg, way, var in args) + "</argumentList></action>"
        for name, args in actions.items())
    variable_xml = "".join(
        f'<stateVariable sendEvents="{"yes" if name.endswith("UpdateID") or name in SENT else "no"}">'
        f"<name>{name}</name><dataType>{kind}</dataType></stateVariable>"
        for name, kind in variables.items())
    return ('<?xml version="1.0" encoding="utf-8"?><scpd xmlns="urn:schemas-upnp-org:service-1-0">'
            "<specVersion><major>1</major><minor>0</minor></specVersion>"
            f"<actionList>{action_xml}</actionList>"
            f"<serviceStateTable>{variable_xml}</serviceStateTable></scpd>")


SENT = {"SourceProtocolInfo", "SinkProtocolInfo", "CurrentConnectionIDs"}

CONTENT_DIRECTORY_SCPD = _scpd({
    "Browse": [("ObjectID", "in", "A_ARG_TYPE_ObjectID"),
               ("BrowseFlag", "in", "A_ARG_TYPE_BrowseFlag"),
               ("Filter", "in", "A_ARG_TYPE_Filter"),
               ("StartingIndex", "in", "A_ARG_TYPE_Index"),
               ("RequestedCount", "in", "A_ARG_TYPE_Count"),
               ("SortCriteria", "in", "A_ARG_TYPE_SortCriteria"),
               ("Result", "out", "A_ARG_TYPE_Result"),
               ("NumberReturned", "out", "A_ARG_TYPE_Count"),
               ("TotalMatches", "out", "A_ARG_TYPE_Count"),
               ("UpdateID", "out", "A_ARG_TYPE_UpdateID")],
    "GetSearchCapabilities": [("SearchCaps", "out", "SearchCapabilities")],
    "GetSortCapabilities": [("SortCaps", "out", "SortCapabilities")],
    "GetSystemUpdateID": [("Id", "out", "SystemUpdateID")],
}, {"A_ARG_TYPE_ObjectID": "string", "A_ARG_TYPE_BrowseFlag": "string",
    "A_ARG_TYPE_Filter": "string", "A_ARG_TYPE_Index": "ui4", "A_ARG_TYPE_Count": "ui4",
    "A_ARG_TYPE_SortCriteria": "string", "A_ARG_TYPE_Result": "string",
    "A_ARG_TYPE_UpdateID": "ui4", "SearchCapabilities": "string",
    "SortCapabilities": "string", "SystemUpdateID": "ui4"})

CONNECTION_MANAGER_SCPD = _scpd({
    "GetProtocolInfo": [("Source", "out", "SourceProtocolInfo"),
                        ("Sink", "out", "SinkProtocolInfo")],
    "GetCurrentConnectionIDs": [("ConnectionIDs", "out", "CurrentConnectionIDs")],
    "GetCurrentConnectionInfo": [
        ("ConnectionID", "in", "A_ARG_TYPE_ConnectionID"),
        ("RcsID", "out", "A_ARG_TYPE_RcsID"), ("AVTransportID", "out", "A_ARG_TYPE_AVTransportID"),
        ("ProtocolInfo", "out", "A_ARG_TYPE_ProtocolInfo"),
        ("PeerConnectionManager", "out", "A_ARG_TYPE_ConnectionManager"),
        ("PeerConnectionID", "out", "A_ARG_TYPE_ConnectionID"),
        ("Direction", "out", "A_ARG_TYPE_Direction"),
        ("Status", "out", "A_ARG_TYPE_ConnectionStatus")],
}, {"SourceProtocolInfo": "string", "SinkProtocolInfo": "string",
    "CurrentConnectionIDs": "string", "A_ARG_TYPE_ConnectionID": "i4",
    "A_ARG_TYPE_RcsID": "i4", "A_ARG_TYPE_AVTransportID": "i4",
    "A_ARG_TYPE_ProtocolInfo": "string", "A_ARG_TYPE_ConnectionManager": "string",
    "A_ARG_TYPE_Direction": "string", "A_ARG_TYPE_ConnectionStatus": "string"})

SOURCE_TYPES = ["video/mp4", "video/x-matroska", "video/mpeg", "video/m2ts", "video/avi",
                "video/quicktime", "video/webm", "video/x-ms-wmv", "video/x-flv", "video/3gpp"]


def protocol_info(mime: str) -> str:
    return f"http-get:*:{mime}:{DLNA_FEATURES}"


def duration_text(seconds: float) -> str:
    whole = int(seconds)
    return f"{whole // 3600}:{whole // 60 % 60:02d}:{whole % 60:02d}.{int(seconds % 1 * 1000):03d}"


DIDL_OPEN = ('<DIDL-Lite xmlns="urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/" '
             'xmlns:dc="http://purl.org/dc/elements/1.1/" '
             'xmlns:upnp="urn:schemas-upnp-org:metadata-1-0/upnp/" '
             'xmlns:dlna="urn:schemas-dlna-org:metadata-1-0/">')


def root_container(name: str, children: int) -> str:
    return (f'<container id="{ROOT}" parentID="-1" restricted="1" searchable="0" '
            f'childCount="{children}"><dc:title>{escape(clean_title(name))}</dc:title>'
            "<upnp:class>object.container.storageFolder</upnp:class></container>")


def item(entry: Entry) -> str:
    size = f' size="{entry.size}"' if entry.size is not None else ""
    duration = f' duration="{duration_text(entry.duration)}"' if entry.duration > 0 else ""
    return (f"<item id={quoteattr(entry.id)} parentID=\"{ROOT}\" restricted=\"1\">"
            f"<dc:title>{escape(clean_title(entry.title))}</dc:title>"
            "<upnp:class>object.item.videoItem</upnp:class>"
            f'<res protocolInfo="{protocol_info(entry.mime)}"{size}{duration}>'
            f"{escape(entry.url)}</res></item>")


def didl(parts: list[str]) -> str:
    return DIDL_OPEN + "".join(parts) + "</DIDL-Lite>"


def soap_response(service: str, action: str, values: dict[str, object]) -> str:
    body = "".join(f"<{k}>{escape(str(v))}</{k}>" for k, v in values.items())
    return ('<?xml version="1.0" encoding="utf-8"?>'
            '<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
            's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/"><s:Body>'
            f'<u:{action}Response xmlns:u="{service}">{body}</u:{action}Response>'
            "</s:Body></s:Envelope>")


def soap_fault(code: int, text: str) -> str:
    return ('<?xml version="1.0" encoding="utf-8"?>'
            '<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
            's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/"><s:Body><s:Fault>'
            "<faultcode>s:Client</faultcode><faultstring>UPnPError</faultstring><detail>"
            '<UPnPError xmlns="urn:schemas-upnp-org:control-1-0">'
            f"<errorCode>{code}</errorCode><errorDescription>{escape(text)}</errorDescription>"
            "</UPnPError></detail></s:Fault></s:Body></s:Envelope>")


def event(variables: dict[str, object]) -> str:
    props = "".join(f"<e:property><{k}>{escape(str(v))}</{k}></e:property>"
                    for k, v in variables.items())
    return ('<?xml version="1.0" encoding="utf-8"?>'
            f'<e:propertyset xmlns:e="urn:schemas-upnp-org:event-1-0">{props}</e:propertyset>')
