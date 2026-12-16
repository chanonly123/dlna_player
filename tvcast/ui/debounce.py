from collections.abc import Callable

from PySide6.QtCore import QTimer


class Debounce:
    """Calls `action` once, with the latest value, when changes pause."""

    def __init__(self, milliseconds: int, action: Callable):
        self._action = action
        self._timer = QTimer(singleShot=True, interval=milliseconds)
        self._timer.timeout.connect(self._fire)
        self.value = None  # the value waiting to be sent

    def set(self, value) -> None:
        self.value = value
        self._timer.start()

    def cancel(self) -> None:
        self._timer.stop()
        self.value = None

    def _fire(self) -> None:
        value, self.value = self.value, None
        self._action(value)
