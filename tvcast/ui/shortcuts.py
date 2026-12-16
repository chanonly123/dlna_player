from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import QWidget

VOLUME_STEP = 2
JUMP_SECONDS = 10


class PlayerShortcuts(QObject):
    """Arrow keys for the player, wherever the focus is in the window."""
    volume_step = Signal(int)
    jump = Signal(int)  # seconds

    def __init__(self, window: QWidget):
        super().__init__(window)
        for key, signal, amount in (
                (Qt.Key.Key_Up, self.volume_step, VOLUME_STEP),
                (Qt.Key.Key_Down, self.volume_step, -VOLUME_STEP),
                (Qt.Key.Key_Right, self.jump, JUMP_SECONDS),
                (Qt.Key.Key_Left, self.jump, -JUMP_SECONDS)):
            shortcut = QShortcut(QKeySequence(key), window)
            shortcut.activated.connect(lambda s=signal, a=amount: s.emit(a))
