"""Makes a still image for the player panel."""
import tempfile
from pathlib import Path

from ..models import MediaInfo, TvCastError
from .ffmpeg import Ffmpeg


class Thumbnailer:
    def __init__(self, ffmpeg: Ffmpeg):
        self._ffmpeg = ffmpeg

    async def make(self, media: MediaInfo) -> bytes | None:
        with tempfile.TemporaryDirectory() as folder:
            try:
                await self._ffmpeg.run(
                    ["-ss", f"{media.duration * 0.1:.2f}", "-i", str(media.path), "-map", "0:V:0",
                     "-frames:v", "1", "-vf", "scale=960:-2", "still.jpg"], cwd=Path(folder))
                return (Path(folder) / "still.jpg").read_bytes()
            except (TvCastError, OSError):
                return None
