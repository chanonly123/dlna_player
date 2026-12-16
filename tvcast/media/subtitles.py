"""Puts the chosen subtitles in the working folder under a fixed, safe name."""
import asyncio
from pathlib import Path

from ..models import PlayRequest, TvCastError
from .ffmpeg import Ffmpeg

EXTERNAL_TYPES = {".srt", ".ass", ".ssa", ".vtt"}



def files_beside(video: Path) -> tuple[Path, ...]:
    """Subtitle files named after the video, such as Film.srt and Film.en.srt."""
    try:
        return tuple(sorted(
            path for path in video.parent.iterdir()
            if path.suffix.lower() in EXTERNAL_TYPES
            and (path.stem == video.stem or path.stem.startswith(f"{video.stem}."))))
    except OSError:
        return ()


def decode(data: bytes) -> str:
    for encoding in ("utf-8-sig", "utf-16"):
        if encoding == "utf-16" and not data.startswith((b"\xff\xfe", b"\xfe\xff")):
            continue
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            pass
    return data.decode("cp1252", errors="replace")


class SubtitleExtractor:
    def __init__(self, ffmpeg: Ffmpeg):
        self._ffmpeg = ffmpeg
        self._read: dict[tuple[Path, int, int], bytes] = {}  # reading a big film takes seconds

    async def extract(self, request: PlayRequest, folder: Path) -> str:
        """Return the file name created inside `folder`."""
        if external := request.tracks.subtitle_file:
            return await asyncio.to_thread(self._copy_external, external, folder)
        track = request.media.subtitles[request.tracks.subtitle]
        if not track.is_text:
            raise TvCastError("This subtitle track is made of images, "
                              "which isn't supported yet. Choose another.")
        name = "subs.ass" if track.codec in {"ass", "ssa"} else "subs.srt"
        path = request.media.path
        key = (path, path.stat().st_mtime_ns, track.index)
        if key not in self._read:
            await self._ffmpeg.run(["-i", str(path), "-map", f"0:s:{track.index}", name],
                                   cwd=folder)
            self._read[key] = (folder / name).read_bytes()
        (folder / name).write_bytes(self._read[key])
        return name

    @staticmethod
    def _copy_external(path: Path, folder: Path) -> str:
        suffix = path.suffix.lower()
        if suffix not in EXTERNAL_TYPES:
            raise TvCastError(f"{path.name} isn't a supported subtitle file")
        try:
            text = decode(path.read_bytes())
        except OSError as ex:
            raise TvCastError(f"Can't read {path.name}") from ex
        name = f"subs{suffix}"
        (folder / name).write_text(text, encoding="utf-8")
        return name
