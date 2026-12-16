"""Bodies the media server can send."""
import asyncio
from collections.abc import AsyncIterator
from pathlib import Path

CHUNK = 256 * 1024


class FileSource:
    def __init__(self, path: Path, mime: str):
        self._path = path
        self.mime = mime
        self.size = path.stat().st_size

    async def chunks(self, start: int, end: int) -> AsyncIterator[bytes]:
        with open(self._path, "rb") as file:
            file.seek(start)
            left = end - start + 1
            while left > 0 and (data := await asyncio.to_thread(file.read, min(CHUNK, left))):
                left -= len(data)
                yield data
