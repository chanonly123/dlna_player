"""Plain data shared by every component. No I/O here."""
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path


SCREEN = 16 / 9


class TvCastError(Exception):
    """An error whose message is fit to show to the user."""


@dataclass(frozen=True)
class Device:
    name: str
    host: str
    av_transport_url: str
    rendering_control_url: str | None = None
    # Its network card, to wake it. Not part of what makes a TV the same: it's learned later
    mac: str | None = field(default=None, compare=False)


@dataclass(frozen=True)
class AudioTrack:
    index: int  # position among the file's audio tracks
    codec: str
    language: str = ""
    title: str = ""
    layout: str = ""
    bitrate_kbps: int | None = None
    is_default: bool = False


@dataclass(frozen=True)
class SubtitleTrack:
    index: int  # position among the file's subtitle tracks
    codec: str
    language: str = ""
    title: str = ""

    @property
    def is_text(self) -> bool:
        return self.codec in {"subrip", "srt", "ass", "ssa", "mov_text", "webvtt", "text"}


@dataclass(frozen=True)
class MediaInfo:
    path: Path
    duration: float  # seconds, 0 if unknown
    video_codec: str = ""
    width: int = 0
    height: int = 0
    pixel_aspect: float = 1.0  # pixels aren't always square
    audio: tuple[AudioTrack, ...] = ()
    subtitles: tuple[SubtitleTrack, ...] = ()
    subtitle_files: tuple[Path, ...] = ()  # found next to the video

    @property
    def default_audio(self) -> int:
        return next((t.index for t in self.audio if t.is_default), 0)

    @property
    def fits_screen(self) -> bool:
        """Close enough to 16:9 that stretching it can't be seen."""
        if not self.width or not self.height:
            return True  # unknown
        shape = self.width * self.pixel_aspect / self.height
        return abs(shape / SCREEN - 1) < 0.02


@dataclass(frozen=True)
class TrackChoice:
    """What the user picked. None means the default audio / no subtitles."""
    audio: int | None = None
    subtitle: int | None = None
    subtitle_file: Path | None = None

    @property
    def wants_subtitles(self) -> bool:
        return self.subtitle is not None or self.subtitle_file is not None


class TvState(Enum):
    PLAYING = "PLAYING"
    PAUSED = "PAUSED_PLAYBACK"
    STOPPED = "STOPPED"
    TRANSITIONING = "TRANSITIONING"
    EMPTY = "NO_MEDIA_PRESENT"
    UNKNOWN = "UNKNOWN"


class Phase(Enum):
    IDLE = "idle"
    PREPARING = "preparing"
    WAITING_FOR_TV = "waiting for TV"
    PLAYING = "playing"
    PAUSED = "paused"
    FINISHED = "finished"  # reached the end by itself
    FAILED = "failed"

    @property
    def is_active(self) -> bool:
        return self in {Phase.PREPARING, Phase.WAITING_FOR_TV, Phase.PLAYING, Phase.PAUSED}


@dataclass(frozen=True)
class PlaybackStatus:
    phase: Phase = Phase.IDLE
    position: float = 0.0
    duration: float = 0.0
    message: str = ""
    path: Path | None = None  # the video this is about


@dataclass(frozen=True)
class PlayRequest:
    media: MediaInfo
    tracks: TrackChoice = field(default_factory=TrackChoice)
    start: float = 0.0
    keep_shape: bool = True  # add black bars, for TVs that stretch everything to 16:9

    @property
    def needs_bars(self) -> bool:
        # Converting needs a known length
        return self.keep_shape and not self.media.fits_screen and self.media.duration > 0
