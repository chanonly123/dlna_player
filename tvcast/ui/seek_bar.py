from PySide6.QtCore import QEvent, QPoint, Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QSlider, QStyle, QStyleOptionSlider, QWidget

from .formatting import clock
from .preview_bubble import PreviewBubble


class JumpSlider(QSlider):
    """A slider that jumps to where it is clicked and tells where the mouse is."""
    hovered = Signal(int, int)  # value, x
    left = Signal()

    def __init__(self, orientation):
        super().__init__(orientation)
        self.setMouseTracking(True)

    def _handle(self):
        option = QStyleOptionSlider()
        self.initStyleOption(option)
        return self.style().subControlRect(
            QStyle.ComplexControl.CC_Slider, option, QStyle.SubControl.SC_SliderHandle, self)

    def _value_at(self, x: float) -> int:
        width = self._handle().width()
        return QStyle.sliderValueFromPosition(
            self.minimum(), self.maximum(), int(x - width / 2), max(1, self.width() - width))

    def mousePressEvent(self, event):
        if (event.button() == Qt.MouseButton.LeftButton
                and not self._handle().contains(event.position().toPoint())):
            self.setValue(self._value_at(event.position().x()))
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        super().mouseMoveEvent(event)
        x = max(0, min(int(event.position().x()), self.width()))
        # While dragging, the picture must match where the handle is
        self.hovered.emit(self.value() if self.isSliderDown() else self._value_at(x), x)

    def leaveEvent(self, event):
        super().leaveEvent(event)
        self.left.emit()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.EnabledChange and not self.isEnabled():
            self.left.emit()


class SeekBar(QWidget):
    seek_requested = Signal(float)
    preview_requested = Signal(float)
    preview_ended = Signal()

    def __init__(self):
        super().__init__()
        self._slider = JumpSlider(Qt.Orientation.Horizontal)
        self._slider.setAccessibleName("Position")
        self._held: float | None = None
        self._now, self._total = QLabel("0:00"), QLabel("0:00")
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(self._now)
        row.addWidget(self._slider, 1)
        row.addWidget(self._total)
        self._slider.valueChanged.connect(lambda v: self._now.setText(clock(v)))
        self._slider.sliderReleased.connect(
            lambda: self.seek_requested.emit(float(self._slider.value())))

        self._slider.hovered.connect(self._hover)
        self._slider.left.connect(self._leave)
        self._bubble: PreviewBubble | None = None

    @property
    def is_previewing(self) -> bool:
        return self._bubble is not None and self._bubble.isVisible()

    def show_preview(self, picture: bytes | None) -> None:
        if self.is_previewing:
            self._bubble.show_picture(picture)

    def _hover(self, value: int, x: int) -> None:
        if not self._slider.maximum():
            return
        if self._bubble is None:  # needs the window, which exists only now
            self._bubble = PreviewBubble(self.window())
        self._bubble.point_at(self._slider.mapTo(self.window(), QPoint(x, 0)), value)
        self.preview_requested.emit(float(value))

    def _leave(self) -> None:
        if self._bubble:
            self._bubble.hide()
            self._bubble.show_picture(None)
        self.preview_ended.emit()

    def hold(self, position: float | None) -> None:
        """Show a jump target until it is sent; None follows playback again."""
        self._held = position
        if position is not None:
            self._slider.setValue(int(position))

    def update_position(self, position: float, duration: float) -> None:
        self._total.setText(clock(duration))
        self._slider.setMaximum(int(duration))
        if self._held is None and not self._slider.isSliderDown():
            self._slider.setValue(int(position))
