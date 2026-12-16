from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QFrame, QLabel, QVBoxLayout, QWidget

from .formatting import clock


class PreviewBubble(QFrame):
    """A small picture with its time, floating above the seek bar."""

    def __init__(self, window: QWidget):
        super().__init__(window)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setStyleSheet("PreviewBubble { background: #111; border: 1px solid #666;"
                           " border-radius: 4px; } QLabel { color: #eee; }")
        self._picture = QLabel(alignment=Qt.AlignmentFlag.AlignCenter)
        self._time = QLabel(alignment=Qt.AlignmentFlag.AlignCenter)
        column = QVBoxLayout(self)
        column.setContentsMargins(4, 4, 4, 2)
        column.setSpacing(2)
        column.addWidget(self._picture)
        column.addWidget(self._time)
        self._tip = QPoint()
        self._picture.hide()
        self.hide()

    def point_at(self, tip: QPoint, seconds: float) -> None:
        """Show the time just above `tip`, in the window's coordinates."""
        self._tip = tip
        self._time.setText(clock(seconds))
        self._place()
        self.show()
        self.raise_()

    def show_picture(self, data: bytes | None) -> None:
        pixmap = QPixmap()
        if data:
            pixmap.loadFromData(data)
        self._picture.setVisible(not pixmap.isNull())
        self._picture.setPixmap(pixmap)
        self._place()

    def _place(self) -> None:
        self.layout().activate()
        self.adjustSize()
        left = self._tip.x() - self.width() // 2
        right_edge = self.parentWidget().width() - self.width()
        self.move(max(0, min(left, right_edge)), max(0, self._tip.y() - self.height() - 6))
