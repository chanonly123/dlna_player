"""Runs the asyncio engine in its own thread and returns results to Qt."""
import asyncio
import logging
import threading
from collections.abc import Callable, Coroutine

from PySide6.QtCore import QObject, Qt, Signal

from ..models import TvCastError

log = logging.getLogger(__name__)


class AsyncBridge(QObject):
    _deliver = Signal(object)  # a function to run on the UI thread

    def __init__(self):
        super().__init__()
        self._deliver.connect(lambda call: call(), Qt.ConnectionType.QueuedConnection)
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._loop.run_forever, daemon=True)
        self._thread.start()

    def post(self, call: Callable[[], None]) -> None:
        """Run `call` on the UI thread. Safe from any thread."""
        self._deliver.emit(call)

    def submit(self, work: Coroutine, done: Callable = lambda result: None,
               failed: Callable[[Exception], None] = lambda error: None) -> None:
        """Run a coroutine in the engine; call back on the UI thread."""
        async def runner():
            try:
                result = await work
            except Exception as ex:
                if not isinstance(ex, TvCastError):
                    log.error("Unexpected error", exc_info=ex)
                self.post(lambda ex=ex: failed(ex))
            else:
                self.post(lambda: done(result))
        asyncio.run_coroutine_threadsafe(runner(), self._loop)

    def run(self, work: Coroutine, timeout: float = 15):
        """Block for a result. Only for startup and shutdown."""
        return asyncio.run_coroutine_threadsafe(work, self._loop).result(timeout)

    def close(self) -> None:
        self._loop.call_soon_threadsafe(self._loop.stop)
        self._thread.join(5)
