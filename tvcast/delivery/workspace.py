"""Temporary folders for converted video."""
import shutil
import tempfile
from pathlib import Path

from ..models import TvCastError


class Workspace:
    """Uses the cache folder, not /tmp, which is often in memory."""

    def __init__(self, root: Path):
        self._root = root

    def clean(self) -> None:
        """Remove leftovers from a crash. Call once, at startup."""
        shutil.rmtree(self._root, ignore_errors=True)

    def create(self, needed_bytes: int = 0) -> Path:
        self._root.mkdir(parents=True, exist_ok=True)
        free = shutil.disk_usage(self._root).free
        if free < needed_bytes + 500_000_000:
            raise TvCastError(f"Not enough disk space: about {needed_bytes / 1e9:.1f} GB needed")
        return Path(tempfile.mkdtemp(dir=self._root))

    def remove(self, folder: Path) -> None:
        shutil.rmtree(folder, ignore_errors=True)
