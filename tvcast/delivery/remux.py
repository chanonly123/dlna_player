"""Copies the video with only the chosen audio track. No re-encoding."""
from ..media.ffmpeg import Ffmpeg
from ..models import PlayRequest
from ..ports import Report
from .direct import FileDelivery
from .workspace import Workspace


class RemuxStrategy:
    def __init__(self, ffmpeg: Ffmpeg, workspace: Workspace):
        self._ffmpeg = ffmpeg
        self._workspace = workspace

    def accepts(self, request: PlayRequest) -> bool:
        return (not request.tracks.wants_subtitles and not request.needs_bars
                and request.tracks.audio is not None)

    def kind(self, request: PlayRequest) -> tuple[str, str]:
        return ".mkv", "video/x-matroska"

    async def prepare(self, request: PlayRequest, report: Report) -> FileDelivery:
        report("Preparing the audio track…")
        folder = self._workspace.create(request.media.path.stat().st_size)
        try:
            await self._ffmpeg.run(
                ["-i", str(request.media.path), "-map", "0:V:0",
                 "-map", f"0:a:{request.tracks.audio}", "-c", "copy",
                 "-disposition:a:0", "default", "video.mkv"], cwd=folder)
            return FileDelivery(folder / "video.mkv", lambda: self._workspace.remove(folder))
        except BaseException:
            self._workspace.remove(folder)
            raise
