"""Finds the files in a drag. Apps describe them in different ways."""
from pathlib import Path

from PySide6.QtCore import QMimeData, QUrl


def may_have_files(data: QMimeData) -> bool:
    """Cheap check while dragging: says yes to any text, as it may be a path."""
    return data.hasUrls() or data.hasText()


def dropped_files(data: QMimeData) -> list[Path]:
    """File managers send URLs; editors such as VS Code send paths as plain text."""
    paths = [Path(u.toLocalFile()) for u in data.urls() if u.isLocalFile()]
    if not paths and data.hasText():
        for line in data.text().splitlines():
            line = line.strip()
            path = Path(QUrl(line).toLocalFile() if line.startswith("file:") else line)
            try:
                if path.is_absolute() and path.exists():
                    paths.append(path)
            except OSError:
                pass  # text too long to be a path
    return paths
