from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (QAbstractItemView, QFileDialog, QHBoxLayout, QLabel, QPushButton,
                               QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

from ..playlist import VIDEO_TYPES, Playlist
from .formatting import clock

ID = Qt.ItemDataRole.UserRole


class _Rows(QTreeWidget):
    reordered = Signal()

    def __init__(self):
        super().__init__(rootIsDecorated=False, columnCount=2)
        self.setHeaderLabels(["Video", "Length"])
        self.header().setStretchLastSection(False)
        self.header().setSectionResizeMode(0, self.header().ResizeMode.Stretch)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)

    def dragEnterEvent(self, event):
        # Leave everything but our own rows to the main window
        super().dragEnterEvent(event) if event.source() is self else event.ignore()

    def dragMoveEvent(self, event):
        super().dragMoveEvent(event) if event.source() is self else event.ignore()

    def dropEvent(self, event):
        super().dropEvent(event)
        self.reordered.emit()


class PlaylistPanel(QWidget):
    files_added = Signal(list)  # [Path]
    play_requested = Signal(str)
    remove_requested = Signal(list)
    order_changed = Signal(list)

    def __init__(self):
        super().__init__()
        self._rows = _Rows()
        add, remove = QPushButton("Add videos…"), QPushButton("Remove")
        top = QHBoxLayout()
        top.addWidget(QLabel("<b>Playlist</b>"), 1)
        top.addWidget(add)
        top.addWidget(remove)
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.addLayout(top)
        column.addWidget(self._rows)
        add.clicked.connect(self._choose_files)
        remove.clicked.connect(self._remove)
        QShortcut(QKeySequence.StandardKey.Delete, self._rows, self._remove,
                  context=Qt.ShortcutContext.WidgetShortcut)
        self._rows.itemActivated.connect(lambda row: self.play_requested.emit(row.data(0, ID)))
        self._rows.reordered.connect(lambda: self.order_changed.emit(self._ids()))

    @property
    def selected_id(self) -> str | None:
        row = self._rows.currentItem()
        return row.data(0, ID) if row else None

    def show_playlist(self, playlist: Playlist) -> None:
        selected = self.selected_id or playlist.current_id
        self._rows.clear()
        for item in playlist.items:
            row = QTreeWidgetItem([item.path.name, clock(item.duration) if item.duration else ""])
            row.setData(0, ID, item.id)
            row.setToolTip(0, str(item.path))
            # Without this, dropping a row onto another would nest it
            row.setFlags(row.flags() & ~Qt.ItemFlag.ItemIsDropEnabled)
            if item.id == playlist.current_id:
                row.setText(0, f"▶ {item.path.name}")
                font = row.font(0)
                font.setBold(True)
                row.setFont(0, font)
            self._rows.addTopLevelItem(row)
            if item.id == selected:
                self._rows.setCurrentItem(row)

    def _ids(self) -> list[str]:
        return [self._rows.topLevelItem(i).data(0, ID)
                for i in range(self._rows.topLevelItemCount())]

    def _remove(self) -> None:
        self.remove_requested.emit([r.data(0, ID) for r in self._rows.selectedItems()])

    def _choose_files(self) -> None:
        types = " ".join(f"*{t}" for t in sorted(VIDEO_TYPES))
        names, _ = QFileDialog.getOpenFileNames(
            self, "Add videos", str(Path.home()), f"Videos ({types})")
        if names:
            self.files_added.emit([Path(n) for n in names])
