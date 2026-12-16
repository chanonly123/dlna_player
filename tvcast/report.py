"""Builds the text a user can send when something went wrong."""
import platform
import re
from pathlib import Path

from . import __version__

APP = Path(__file__).resolve().parent


def hide_private(text: str, films: list[Path], home: Path) -> str:
    """Remove film names, folders and the links the TV used."""
    names = {name for film in films for name in (str(film), film.name, film.stem)}
    for name in sorted(filter(None, names), key=len, reverse=True):
        text = text.replace(name, "[film]")
    text = text.replace(str(APP), "<app>")
    # Films no longer in the playlist: anything else in a folder of the user's
    text = re.sub(re.escape(str(home)) + r'[/\\][^\n"]*', "[file]", text)
    text = re.sub(r'(?<![\w>])(/run/media|/media|/mnt|/Volumes)/[^\n"]*', "[file]", text)
    text = re.sub(r'\b[A-Za-z]:[/\\](?!/)[^\n"]*', "[file]", text)  # Windows
    text = text.replace(str(home), "~")
    return re.sub(r"(https?://[^/\s]+)/[\w-]{16}/", r"\1/…/", text)


def build_report(log: str, films: list[Path], home: Path) -> str:
    return (f"TV Cast {__version__}\n"
            f"System: {platform.platform()}\n"
            f"Python: {platform.python_version()}\n\n"
            f"{hide_private(log, films, home) or 'The log is empty.'}\n")
