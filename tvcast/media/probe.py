"""Reads duration and tracks by parsing `ffmpeg -i`.

The bundled ffmpeg has no ffprobe, so this parses the text output.
"""
import asyncio
import re
from dataclasses import replace
from pathlib import Path

from ..models import AudioTrack, MediaInfo, SubtitleTrack, TvCastError
from .ffmpeg import Ffmpeg
from .subtitles import files_beside

STREAM = re.compile(
    r"^  Stream #0:\d+(?:\[\w+\])?(?:\((?P<lang>[^)]*)\))?: "
    r"(?P<kind>Video|Audio|Subtitle): (?P<codec>\w+)(?P<rest>.*)$")
DURATION = re.compile(r"^  Duration: (\d+):(\d+):([\d.]+)")
TITLE = re.compile(r"^      title\s*: (.*)$")


def parse_info(path: Path, text: str) -> MediaInfo:
    duration, streams = 0.0, []
    for line in text.splitlines():
        if match := DURATION.match(line):
            duration = int(match[1]) * 3600 + int(match[2]) * 60 + float(match[3])
        elif match := STREAM.match(line):
            streams.append(match.groupdict() | {"title": ""})
        elif streams and (match := TITLE.match(line)):
            streams[-1]["title"] = match[1].strip()

    def of(kind):
        return enumerate(s for s in streams if s["kind"] == kind)

    def language(stream):
        return "" if stream["lang"] in (None, "und") else stream["lang"]

    video = next((s for _, s in of("Video") if "attached pic" not in s["rest"]), None)
    if not video:
        raise TvCastError(f"{path.name} isn't a video file that can be read")
    size = re.search(r"\b(\d{2,5})x(\d{2,5})\b(?: \[SAR (\d+):(\d+))?", video["rest"])
    audio = []
    for i, s in of("Audio"):
        rate = re.search(r"(\d+) kb/s", s["rest"])
        parts = [p.strip() for p in s["rest"].split(",")]
        audio.append(AudioTrack(i, s["codec"], language(s), s["title"],
                                parts[2] if len(parts) > 2 else "",
                                int(rate[1]) if rate else None, "(default)" in s["rest"]))
    subtitles = [SubtitleTrack(i, s["codec"], language(s), s["title"])
                 for i, s in of("Subtitle")]
    return MediaInfo(path, duration, video["codec"],
                     int(size[1]) if size else 0, int(size[2]) if size else 0,
                     int(size[3]) / int(size[4]) if size and size[3] and int(size[4]) else 1.0,
                     tuple(audio), tuple(subtitles))


class FfmpegProber:
    def __init__(self, ffmpeg: Ffmpeg):
        self._ffmpeg = ffmpeg

    async def probe(self, path: Path) -> MediaInfo:
        if not path.is_file():
            raise TvCastError(f"{path.name} no longer exists")
        media = parse_info(path, await self._ffmpeg.inspect(path))
        return replace(media, subtitle_files=await asyncio.to_thread(files_beside, path))
