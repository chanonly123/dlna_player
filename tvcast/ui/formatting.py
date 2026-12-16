"""Text shown for times and tracks."""
from ..models import AudioTrack, SubtitleTrack

LANGUAGES = {
    "ara": "Arabic", "chi": "Chinese", "zho": "Chinese", "cze": "Czech", "ces": "Czech",
    "dan": "Danish", "dut": "Dutch", "nld": "Dutch", "eng": "English", "fin": "Finnish",
    "fre": "French", "fra": "French", "ger": "German", "deu": "German", "hin": "Hindi",
    "hun": "Hungarian", "ita": "Italian", "jpn": "Japanese", "kan": "Kannada",
    "kor": "Korean", "mal": "Malayalam", "nor": "Norwegian", "nob": "Norwegian",
    "pol": "Polish", "por": "Portuguese", "rum": "Romanian", "ron": "Romanian",
    "rus": "Russian", "spa": "Spanish", "swe": "Swedish", "tam": "Tamil", "tel": "Telugu",
    "tur": "Turkish", "ben": "Bengali", "mar": "Marathi",
}


def clock(seconds: float) -> str:
    total = max(0, int(seconds))
    hours, minutes, secs = total // 3600, total // 60 % 60, total % 60
    return f"{hours}:{minutes:02}:{secs:02}" if hours else f"{minutes}:{secs:02}"


def track_label(track: AudioTrack | SubtitleTrack) -> str:
    language = LANGUAGES.get(track.language, track.language)
    title = track.title
    if title and language and not title.lower().startswith(language.lower()):
        title = f"{language}: {title}"
    label = title or language or f"Track {track.index + 1}"
    if layout := getattr(track, "layout", ""):
        label += f" ({layout.partition('(')[0]})"
    return label
