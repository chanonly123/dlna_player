import logging
import sys
from pathlib import Path

from PySide6.QtCore import QStandardPaths, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QFileDialog, QMainWindow, QMessageBox, QSplitter, QVBoxLayout,
                               QWidget)

from .device_bar import DeviceBar
from .drops import dropped_files, may_have_files
from .player_panel import PlayerPanel
from .playlist_panel import PlaylistPanel
from .shortcuts import PlayerShortcuts


log = logging.getLogger(__name__)
FILE_MANAGER = {"darwin": "Finder", "win32": "File Explorer"}.get(sys.platform, "the Files app")


class MainWindow(QMainWindow):
    """Layout only. Behaviour lives in Presenter."""
    files_dropped = Signal(list)
    closing = Signal()

    def __init__(self, devices: DeviceBar, player: PlayerPanel, playlist: PlaylistPanel):
        super().__init__()
        self.devices, self.player, self.playlist = devices, player, playlist
        self.shortcuts = PlayerShortcuts(self)
        self.setWindowTitle("TV Cast")
        self.resize(820, 760)
        self.setAcceptDrops(True)
        splitter = QSplitter(Qt.Orientation.Vertical, childrenCollapsible=False)
        splitter.addWidget(player)
        splitter.addWidget(playlist)
        splitter.setSizes([500, 220])
        body = QWidget()
        column = QVBoxLayout(body)
        column.addWidget(devices)
        column.addWidget(splitter, 1)
        self.setCentralWidget(body)

    def show_notice(self, text: str) -> None:
        self.statusBar().showMessage(text, 6000)

    def ask_where_to_save(self, name: str) -> Path | None:
        folder = QStandardPaths.writableLocation(
            QStandardPaths.StandardLocation.DownloadLocation)
        path, _ = QFileDialog.getSaveFileName(
            self, "Save problem report", str(Path(folder) / name), "Text (*.txt)")
        return Path(path) if path else None

    def show_report_saved(self, path: Path) -> None:
        box = QMessageBox(
            QMessageBox.Icon.Information, "Problem report saved",
            f"Saved as {path.name}.\n\nNothing has been sent. Attach this file to your message, "
            "and say what happened and when.\n\nIt covers the last day. Film names and folders "
            "are left out, but you can open it to check.",
            QMessageBox.StandardButton.Close, self)
        show = box.addButton("Show in folder", QMessageBox.ButtonRole.ActionRole)
        box.exec()
        if box.clickedButton() is show:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.parent)))

    def dragEnterEvent(self, event):
        self._accept_files(event)

    def dragMoveEvent(self, event):
        # Must be accepted too, or the desktop refuses the drop
        self._accept_files(event)

    def dropEvent(self, event):
        paths = dropped_files(event.mimeData())
        self._accept_files(event)
        if paths:
            self.files_dropped.emit(paths)
        else:
            log.warning("Drop without files: %s", event.mimeData().formats())
            self.show_notice("Those aren't files on this computer. "
                             f"Try dragging from {FILE_MANAGER}, or use “Add videos…”")

    @staticmethod
    def _accept_files(event) -> None:
        if may_have_files(event.mimeData()):
            event.setDropAction(Qt.DropAction.CopyAction)  # never move the user's files
            event.accept()

    def closeEvent(self, event):
        self.closing.emit()
        super().closeEvent(event)
