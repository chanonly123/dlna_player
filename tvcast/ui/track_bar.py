from pathlib import Path

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFileDialog, QHBoxLayout, QLabel,
                               QWidget)

from ..models import MediaInfo, TrackChoice
from .formatting import track_label

OPEN_FILE = "open-file"


class TrackBar(QWidget):
    """Audio and subtitle choices for the current video."""
    changed = Signal(object)  # TrackChoice
    keep_shape_changed = Signal(bool)

    def __init__(self):
        super().__init__()
        self._audio = QComboBox(minimumWidth=180)
        self._subtitles = QComboBox(minimumWidth=220)
        self._choice = TrackChoice()
        self._media: MediaInfo | None = None
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        for text, box in (("Audio:", self._audio), ("Subtitles:", self._subtitles)):
            row.addWidget(QLabel(text))
            row.addWidget(box)
        row.addStretch()
        self._keep_shape = QCheckBox("Prevent stretching", checked=True)
        self._keep_shape.setToolTip(
            "Adds black bars to films that don't have the shape of the screen, for TVs that "
            "stretch them.\nThe video is converted while it plays. Turn this off if your TV "
            "shows such films correctly.")
        self._keep_shape.clicked.connect(self.keep_shape_changed)
        row.addWidget(self._keep_shape)
        self._audio.activated.connect(self._pick_audio)
        self._subtitles.activated.connect(self._pick_subtitles)
        self.show_tracks(None, TrackChoice())

    def show_keep_shape(self, on: bool) -> None:
        self._keep_shape.setChecked(on)

    def show_tracks(self, media: MediaInfo | None, choice: TrackChoice) -> None:
        self._media, self._choice = media, choice
        self._audio.clear()
        self._subtitles.clear()
        self.setEnabled(media is not None)
        if not media:
            return
        for track in media.audio:
            self._audio.addItem(track_label(track), track.index)
        self._audio.setCurrentIndex(
            media.default_audio if choice.audio is None else choice.audio)
        self._audio.setEnabled(len(media.audio) > 1)

        self._subtitles.addItem("Off", None)
        for track in media.subtitles:
            self._subtitles.addItem(track_label(track), track.index)
            if not track.is_text:
                last = self._subtitles.count() - 1
                self._subtitles.setItemText(last, f"{track_label(track)} (not supported)")
                self._subtitles.model().item(last).setEnabled(False)
        for path in media.subtitle_files:
            ending = path.name.removeprefix(f"{media.path.stem}.")
            self._subtitles.addItem(f"{ending} (next to the video)", path)
        if choice.subtitle_file and choice.subtitle_file not in media.subtitle_files:
            self._subtitles.addItem(choice.subtitle_file.name, choice.subtitle_file)
        self._subtitles.addItem("Open file…", OPEN_FILE)
        wanted = choice.subtitle_file or choice.subtitle
        self._subtitles.setCurrentIndex(next(
            (i for i in range(self._subtitles.count())
             if self._subtitles.itemData(i) == wanted), 0))

    def _pick_audio(self, index: int) -> None:
        picked = self._audio.itemData(index)
        self._apply(TrackChoice(None if picked == self._media.default_audio else picked,
                                self._choice.subtitle, self._choice.subtitle_file))

    def _pick_subtitles(self, index: int) -> None:
        picked = self._subtitles.itemData(index)
        if picked == OPEN_FILE:
            name, _ = QFileDialog.getOpenFileName(
                self, "Open subtitles", str(self._media.path.parent),
                "Subtitles (*.srt *.ass *.ssa *.vtt)")
            if not name:
                self.show_tracks(self._media, self._choice)
                return
            picked = Path(name)
        is_file = isinstance(picked, Path)
        self._apply(TrackChoice(self._choice.audio, None if is_file else picked,
                                picked if is_file else None))

    def _apply(self, choice: TrackChoice) -> None:
        if choice != self._choice:
            self.show_tracks(self._media, choice)
            self.changed.emit(choice)
