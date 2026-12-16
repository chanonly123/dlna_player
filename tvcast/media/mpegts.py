"""Byte-level MPEG-TS helpers. No I/O here."""
PACKET = 188
NULL_PACKET = b"\x47\x1f\xff\x10" + b"\xff" * 184  # players skip these
NULL_PID = 0x1FFF
TABLE_PIDS = {0x0000, 0x0011, 0x1000}  # PAT, SDT and ffmpeg's PMT: safe to repeat


def filler(position: int, length: int) -> bytes:
    """Null packets, correctly aligned for any byte position."""
    shift = position % PACKET
    return (NULL_PACKET * (length // PACKET + 2))[shift:shift + length]


def _split(packet: bytes) -> tuple[bytes, bytes]:
    """Carry one full payload in two packets."""
    stuffing = bytes([91, 0]) + b"\xff" * 90
    first, second = packet[4:96], packet[96:]
    head = packet[:3] + bytes([packet[3] & 0xCF | 0x30])
    return head + stuffing + first, head + stuffing + second


def seamless(data: bytes) -> bytes:
    """Make a segment join up with any other segment treated the same way.

    Packets of each stream carry a counter from 0 to 15, and players may drop
    data when it skips. Padding every stream to a multiple of 16 packets lets
    each segment start at 0 and end at 15.
    """
    packets = [data[i:i + PACKET] for i in range(0, len(data) // PACKET * PACKET, PACKET)]
    pids = [(p[1] & 0x1F) << 8 | p[2] for p in packets]
    missing: dict[int, int] = {}
    tables: dict[int, bytes] = {}
    for packet, pid in zip(packets, pids):
        if packet[3] & 0x10:
            missing[pid] = missing.get(pid, 0) + 1
        if pid in TABLE_PIDS:
            tables.setdefault(pid, packet)
    missing = {pid: -count % 16 for pid, count in missing.items()}

    padded: list[tuple[int, bytes]] = []
    for packet, pid in zip(packets, pids):
        if pid == NULL_PID:
            continue
        plain = packet[3] & 0x30 == 0x10 and not packet[1] & 0x40
        if plain and pid not in TABLE_PIDS and missing.get(pid):
            missing[pid] -= 1
            padded += [(pid, part) for part in _split(packet)]
        else:
            padded.append((pid, packet))
    for pid, packet in tables.items():
        padded += [(pid, packet)] * missing[pid]

    counters: dict[int, int] = {}
    result = bytearray()
    for pid, packet in padded:
        if packet[3] & 0x10:
            counters[pid] = counters.get(pid, -1) + 1
        result += packet[:3]
        result.append(packet[3] & 0xF0 | counters.get(pid, -1) % 16)
        result += packet[4:]
    return bytes(result)
