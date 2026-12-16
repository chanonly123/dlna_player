"""The list of videos and which one is current. No UI, no disk."""
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from .models import TrackChoice

VIDEO_TYPES = {".mp4", ".m4v", ".mkv", ".avi", ".mov", ".webm", ".ts", ".m2ts", ".mpg",
               ".mpeg", ".wmv", ".flv", ".3gp"}


def find_videos(paths: list[Path]) -> list[Path]:
    """Keep the videos, replacing each folder with the videos directly inside it."""
    found = []
    for path in paths:
        try:
            inside = sorted(path.iterdir()) if path.is_dir() else [path]
        except OSError:
            continue  # a folder we may not read
        found += [p for p in inside if p.suffix.lower() in VIDEO_TYPES and not p.is_dir()]
    return found


@dataclass
class PlaylistItem:
    path: Path
    duration: float = 0.0
    tracks: TrackChoice = field(default_factory=TrackChoice)
    id: str = field(default_factory=lambda: uuid.uuid4().hex)
    position: float = 0.0  # where watching stopped, in seconds

    @property
    def resume_at(self) -> float:
        """Where to continue. The beginning if it had barely begun, or only credits are left."""
        credits = max(30.0, self.duration * 0.03)
        if self.position < 10 or (self.duration and self.position > self.duration - credits):
            return 0.0
        return self.position


class Playlist:
    def __init__(self, items: list[PlaylistItem] | None = None):
        self.items = list(items or [])
        self.current_id: str | None = None

    def add(self, paths: list[Path]) -> list[PlaylistItem]:
        added = [PlaylistItem(p) for p in find_videos(paths)]
        self.items += added
        return added

    def remove(self, item_id: str) -> None:
        self.items = [i for i in self.items if i.id != item_id]
        if self.current_id == item_id:
            self.current_id = None

    def reorder(self, ids: list[str]) -> None:
        rank = {item_id: n for n, item_id in enumerate(ids)}
        self.items.sort(key=lambda i: rank.get(i.id, len(rank)))

    def get(self, item_id: str | None) -> PlaylistItem | None:
        return next((i for i in self.items if i.id == item_id), None)

    @property
    def current(self) -> PlaylistItem | None:
        return self.get(self.current_id)

    def neighbour(self, step: int) -> PlaylistItem | None:
        """The item `step` places from the current one."""
        ids = [i.id for i in self.items]
        if self.current_id not in ids:
            return None
        index = ids.index(self.current_id) + step
        return self.items[index] if 0 <= index < len(ids) else None
