import socket


def local_address_for(host: str) -> str:
    """The address of this computer as seen from `host`. Sends nothing."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.connect((host, 9))
        return sock.getsockname()[0]
