from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QIcon, QPainter, QPalette, QPixmap
from PySide6.QtWidgets import (QHBoxLayout, QLabel, QSizePolicy, QSlider, QStyle, QToolButton,
                               QVBoxLayout, QWidget)

from ..models import Phase, PlaybackStatus
from .formatting import clock
from .seek_bar import SeekBar
from .track_bar import TrackBar

Icon = QStyle.StandardPixmap


def themed_icon(widget: QWidget, icon: Icon) -> QIcon:
    """Qt's media icons are black; recolour them to match the text."""
    result = QIcon()
    for mode, group in ((QIcon.Mode.Normal, QPalette.ColorGroup.Active),
                        (QIcon.Mode.Disabled, QPalette.ColorGroup.Disabled)):
        pixmap = widget.style().standardIcon(icon).pixmap(64, 64)
        painter = QPainter(pixmap)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)
        painter.fillRect(pixmap.rect(), widget.palette().color(group, QPalette.ColorRole.Text))
        painter.end()
        result.addPixmap(pixmap, mode)
    return result


class Picture(QLabel):
    """A still image that keeps its shape when resized."""

    def __init__(self):
        super().__init__(alignment=Qt.AlignmentFlag.AlignCenter)
        self.setMinimumHeight(200)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        self.setStyleSheet("background: #111; color: #aaa; border-radius: 6px;")
        self._original = QPixmap()
        self.show_image(None)

    def show_image(self, data: bytes | None) -> None:
        self._original = QPixmap()
        if data:
            self._original.loadFromData(data)
        self._redraw()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._redraw()

    def _redraw(self) -> None:
        if self._original.isNull():
            self.setText("Add a video, then double-click it to play")
        else:
            self.setPixmap(self._original.scaled(
                self.size(), Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation))


class PlayerPanel(QWidget):
    play_pause = Signal()
    stop = Signal()
    previous = Signal()
    next = Signal()
    volume_changed = Signal(int)

    def __init__(self):
        super().__init__()
        self.picture = Picture()
        self.seek_bar = SeekBar()
        self.tracks = TrackBar()
        self._title = QLabel()
        self._message = QLabel(wordWrap=True)
        self._play = self._button(Icon.SP_MediaPlay, "Play", self.play_pause)
        self._stop = self._button(Icon.SP_MediaStop, "Stop", self.stop)
        self._volume = QSlider(Qt.Orientation.Horizontal, maximum=100, maximumWidth=140)
        self._volume.setAccessibleName("Volume")
        self._volume.setEnabled(False)
        # Send once when released, not for every step while dragging
        self._volume.setTracking(False)
        self._volume.valueChanged.connect(self.volume_changed)

        buttons = QHBoxLayout()
        buttons.addWidget(self._button(Icon.SP_MediaSkipBackward, "Previous", self.previous))
        buttons.addWidget(self._play)
        buttons.addWidget(self._stop)
        buttons.addWidget(self._button(Icon.SP_MediaSkipForward, "Next", self.next))
        buttons.addWidget(self._message, 1)
        buttons.addWidget(QLabel("Volume:"))
        buttons.addWidget(self._volume)

        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.addWidget(self.picture, 1)
        column.addWidget(self._title)
        column.addWidget(self.seek_bar)
        column.addLayout(buttons)
        column.addWidget(self.tracks)
        self.show_status(PlaybackStatus())

    def _button(self, icon: Icon, text: str, signal) -> QToolButton:
        button = QToolButton(toolTip=text, autoRaise=True)
        button.setAccessibleName(text)
        button.setIcon(themed_icon(self, icon))
        button.setIconSize(QSize(28, 28))
        button.clicked.connect(lambda: signal.emit())
        return button

    def show_title(self, text: str) -> None:
        self._title.setText(f"<b>{text.replace('&', '&amp;').replace('<', '&lt;')}</b>")

    def step_volume(self, step: int) -> None:
        if self._volume.isEnabled():
            self._volume.setValue(self._volume.value() + step)

    def show_volume(self, level: int | None) -> None:
        self._volume.setEnabled(level is not None)
        if level is not None:
            self._volume.blockSignals(True)
            self._volume.setValue(level)
            self._volume.blockSignals(False)

    def show_resume(self, position: float, duration: float) -> None:
        """While nothing plays: where pressing Play will continue."""
        self.seek_bar.update_position(position, duration)
        if position:
            self._message.setText(f"Play continues from {clock(position)}")

    def show_status(self, status: PlaybackStatus) -> None:
        playing = status.phase is Phase.PLAYING
        text = "Pause" if playing else "Play"
        self._play.setIcon(themed_icon(
            self, Icon.SP_MediaPause if playing else Icon.SP_MediaPlay))
        self._play.setToolTip(text)
        self._play.setAccessibleName(text)
        self._play.setEnabled(status.phase not in {Phase.PREPARING, Phase.WAITING_FOR_TV})
        self._stop.setEnabled(status.phase.is_active)
        self.seek_bar.setEnabled(status.phase.is_active and status.duration > 0)
        if status.phase.is_active:
            self.seek_bar.update_position(status.position, status.duration)
        elif status.phase is not Phase.FAILED:
            self.seek_bar.update_position(0, 0)
        default = {Phase.PLAYING: "Playing on TV", Phase.PAUSED: "Paused"}
        self._message.setText(status.message or default.get(status.phase, ""))
        self._message.setStyleSheet(
            "color: #d33;" if status.phase is Phase.FAILED else "")
