import ipaddress
import socket

# Routed like the internet, so it leaves by the main network. Nothing is sent to it
OUTSIDE = "192.0.2.1"


def local_address_for(host: str) -> str:
    """The address of this computer as seen from `host`. Sends nothing."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.connect((host, 9))
        return sock.getsockname()[0]


def is_usable(address: str) -> bool:
    """Not loopback, and not the self-assigned address of an adapter without a network."""
    try:
        ip = ipaddress.IPv4Address(address)
    except ValueError:
        return False
    return not (ip.is_loopback or ip.is_link_local or ip.is_unspecified or ip.is_multicast)


def lan_addresses() -> list[str]:
    """This computer's addresses on real networks, the main one first.

    Not the route for multicast: Windows may send that through a Wi-Fi Direct adapter
    ("Local Area Connection*", 169.254.x.x), which has no TVs on it (2026-12-28).
    """
    found = []
    try:
        found.append(local_address_for(OUTSIDE))
    except OSError:
        pass  # no default route, e.g. a network without internet
    try:
        found += [info[4][0] for info in socket.getaddrinfo(
            socket.gethostname(), None, socket.AF_INET)]
    except OSError:
        pass
    return [a for a in dict.fromkeys(found) if is_usable(a)]
