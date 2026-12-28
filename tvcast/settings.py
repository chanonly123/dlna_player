"""Saves the TV, the playlist, and where each video was left, as JSON."""
import json
import os
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .models import Device, TrackChoice
from .playlist import PlaylistItem


@dataclass
class Settings:
    device: Device | None = None
    items: list[PlaylistItem] = field(default_factory=list)
    current_id: str | None = None
    keep_shape: bool = True  # see PlayRequest
    sharing: bool = False  # TVs may browse the playlist
    library_id: str = field(default_factory=lambda: f"uuid:{uuid.uuid4()}")  # who TVs see


class SettingsStore:
    def __init__(self, path: Path):
        self._path = path

    def load(self) -> Settings:
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
            device = Device(**data["device"]) if data.get("device") else None
            settings = Settings(device, [self._item(i) for i in data.get("items", [])],
                                data.get("current_id"), data.get("keep_shape", True),
                                bool(data.get("sharing", False)))
            if str(data.get("library_id", "")).startswith("uuid:"):
                settings.library_id = data["library_id"]
            return settings
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            return Settings()  # missing or damaged: start fresh

    def save(self, settings: Settings) -> None:
        data = {"device": asdict(settings.device) if settings.device else None,
                "items": [asdict(i) for i in settings.items],
                "current_id": settings.current_id,
                "keep_shape": settings.keep_shape,
                "sharing": settings.sharing,
                "library_id": settings.library_id}
        self._path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self._path.with_suffix(".tmp")
        temporary.write_text(json.dumps(data, indent=2, default=str), encoding="utf-8")
        os.replace(temporary, self._path)

    @staticmethod
    def _item(data: dict) -> PlaylistItem:
        tracks = data["tracks"]
        external = tracks.get("subtitle_file")
        return PlaylistItem(
            Path(data["path"]), data["duration"],
            TrackChoice(tracks["audio"], tracks["subtitle"], Path(external) if external else None),
            data["id"], float(data.get("position", 0)))
