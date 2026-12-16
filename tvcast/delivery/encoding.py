"""ffmpeg arguments and size estimates for drawing subtitles into the picture."""
from dataclasses import dataclass

from ..media.mpegts import PACKET
from ..models import AudioTrack, MediaInfo, PlayRequest

SCREEN = 16 / 9
COPYABLE_AUDIO = {"aac", "ac3", "eac3", "mp3"}
AAC_KBPS = 384
STILL_RATE = "2500k"  # fits in the slots of every profile


@dataclass(frozen=True)
class Profile:
    name: str
    max_height: int
    preset: str
    max_kbps: int


PROFILES = (
    Profile("1080p", 1080, "veryfast", 6000),
    Profile("720p", 720, "superfast", 4000),
    Profile("480p", 480, "ultrafast", 2500),
)
SEGMENT = 2  # seconds; also the distance between points the TV can jump to


def audio_kbps(track: AudioTrack | None) -> int:
    if track is None:
        return 0
    if track.codec in COPYABLE_AUDIO:
        return track.bitrate_kbps or 640
    return AAC_KBPS


def slot_bytes(profile: Profile, track: AudioTrack | None) -> int:
    """The most one segment can take, in whole TS packets.

    The video buffer lets a segment exceed the rate by `bufsize`; 10% is for
    container overhead.
    """
    kbits = profile.max_kbps * SEGMENT + buffer_kbits(profile) + audio_kbps(track) * SEGMENT * 1.5
    return int(kbits * 125 * 1.1) // PACKET * PACKET


def buffer_kbits(profile: Profile) -> int:
    return profile.max_kbps * 2 // 3


def even(value: float) -> int:
    return max(2, round(value / 2) * 2)


def screen_filters(media: MediaInfo, max_height: int) -> list[str]:
    """Fit the picture in a 16:9 frame with black bars.

    Some TVs stretch any video to fill the screen, so the frame itself must be 16:9.
    """
    if not media.width or not media.height:
        return []
    shown_width = media.width * media.pixel_aspect
    frame_height = even(min(max_height, max(media.height, shown_width / SCREEN)))
    frame_width = even(frame_height * SCREEN)
    scale = min(frame_width / shown_width, frame_height / media.height)
    width = min(frame_width, even(shown_width * scale))
    height = min(frame_height, even(media.height * scale))
    return [f"scale={width}:{height}", "setsar=1",
            f"pad={frame_width}:{frame_height}:(ow-iw)/2:(oh-ih)/2"]


def segment_args(request: PlayRequest, subtitle_name: str | None, profile: Profile,
                 first: int, count: int, pattern: str, still: bool = False,
                 shown_from: float | None = None) -> list[str]:
    """Convert `count` segments from number `first`, each to its own file.

    Timestamps are film times, so segments from different runs fit together.
    With `still`, the segments show the single picture at `shown_from`, silently.
    Run inside the subtitle's folder.
    """
    start = first * SEGMENT
    length = count * SEGMENT
    source = start if shown_from is None else shown_from
    track = chosen_audio(request)
    # Subtitles go on last, so they are sharp and can use the black bar
    filters = screen_filters(request.media, profile.max_height)
    if subtitle_name:
        filters += [f"setpts=PTS+{source:.3f}/TB", f"subtitles={subtitle_name}",
                    f"setpts=PTS-{source:.3f}/TB"]
    filters.append("format=yuv420p")
    if still:
        filters += ["loop=loop=-1:size=1:start=0", "fps=24", "setpts=N/24/TB",
                    f"trim=duration={length}"]
    args = ["-ss", f"{source:.3f}"]
    args += [] if still else ["-t", f"{length:.3f}"]
    args += ["-i", str(request.media.path)]
    if track and still:
        args += ["-f", "lavfi", "-t", str(length), "-i",
                 f"anullsrc=r=48000:cl={track.layout or 'stereo'}"]
    args += ["-map", "0:V:0"]
    if track:
        copy = track.codec in COPYABLE_AUDIO
        args += ["-map", "1:a:0" if still else f"0:a:{track.index}"]
        if not copy:
            args += ["-c:a", "aac", "-ac", "2", "-b:a", f"{AAC_KBPS}k"]
        elif still:
            args += ["-c:a", "libmp3lame" if track.codec == "mp3" else track.codec]
        else:
            # Without copypriorss, copied sound starts seconds before the picture
            args += ["-c:a", "copy", "-copypriorss:a", "0"]
    if still:
        # A still picture needs almost no data. But a TV that has to read megabytes to find
        # a few pictures gives up, so fill the stream to the rate of a normal film
        rate = ["-b:v", STILL_RATE, "-minrate", STILL_RATE, "-maxrate", STILL_RATE,
                "-bufsize", STILL_RATE, "-x264-params", "nal-hrd=cbr:force-cfr=1"]
    else:
        rate = ["-crf", "21", "-maxrate", f"{profile.max_kbps}k",
                "-bufsize", f"{buffer_kbits(profile)}k"]
    return args + [
        "-vf", ",".join(filters), "-c:v", "libx264", "-preset", profile.preset, *rate,
        # Key pictures exactly at segment starts, and nowhere else
        "-g", "1000", "-sc_threshold", "0",
        "-force_key_frames", f"expr:gte(t,n_forced*{SEGMENT})",
        "-output_ts_offset", f"{start}", "-avoid_negative_ts", "disabled",
        "-f", "segment", "-segment_time", "0.5", "-segment_start_number", str(first),
        "-segment_format", "mpegts", pattern]


def chosen_audio(request: PlayRequest) -> AudioTrack | None:
    if not request.media.audio:
        return None
    index = request.tracks.audio
    return request.media.audio[request.media.default_audio if index is None else index]
