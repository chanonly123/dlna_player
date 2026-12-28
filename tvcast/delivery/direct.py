"""Sends the original file untouched."""
import mimetypes
from pathlib import Path

from ..models import PlayRequest
from ..ports import Report
from ..serving.sources import FileSource

MIME = {".mkv": "video/x-matroska", ".ts": "video/mpeg", ".m2ts": "video/m2ts",
        ".avi": "video/avi", ".m4v": "video/mp4"}


def media_type(path: Path) -> str:
    return (MIME.get(path.suffix.lower()) or mimetypes.guess_type(path.name)[0]
            or "video/mp4")


class FileDelivery:
    converts = False

    def __init__(self, path: Path, cleanup=lambda: None):
        self.source = FileSource(path, media_type(path))
        self.suffix = path.suffix.lower()
        self._cleanup = cleanup

    async def prepare_seek(self, position: float, report: Report) -> None:
        pass  # everything is there already

    def landed(self) -> None:
        pass

    def suspend(self) -> None:
        pass  # nothing is running

    async def close(self) -> None:
        self._cleanup()


class DirectStrategy:
    def accepts(self, request: PlayRequest) -> bool:
        audio = request.tracks.audio
        return (not request.tracks.wants_subtitles and not request.needs_bars
                and audio in (None, request.media.default_audio))

    def kind(self, request: PlayRequest) -> tuple[str, str]:
        path = request.media.path
        return path.suffix.lower(), media_type(path)

    async def prepare(self, request: PlayRequest, report: Report) -> FileDelivery:
        return FileDelivery(request.media.path)
