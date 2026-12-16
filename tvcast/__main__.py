"""Start the app: python -m tvcast"""
import logging
import signal
import sys

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QMessageBox

from . import __version__
from .container import build_engine, cache_dir, settings_path
from .log import LogFolder
from .models import TvCastError
from .settings import SettingsStore
from .ui.bridge import AsyncBridge
from .ui.device_bar import DeviceBar
from .ui.main_window import MainWindow
from .ui.player_panel import PlayerPanel
from .ui.playlist_panel import PlaylistPanel
from .ui.presenter import Presenter


def main() -> int:
    logs = LogFolder(cache_dir())
    logs.start()
    logging.getLogger(__name__).info("TV Cast %s started", __version__)
    app = QApplication(sys.argv)
    app.setApplicationName("TV Cast")
    app.setDesktopFileName("tvcast")
    bridge = AsyncBridge()
    try:
        engine = bridge.run(build_engine())
    except TvCastError as ex:
        QMessageBox.critical(None, "TV Cast", str(ex))
        return 1
    window = MainWindow(DeviceBar(), PlayerPanel(), PlaylistPanel())
    presenter = Presenter(window, engine, bridge, SettingsStore(settings_path()), logs)
    window.show()
    presenter.start()

    # Let Ctrl+C, VS Code's stop button and logging out close the app properly, or the TV
    # is left with a dead link. The timer lets Python see the signal
    for number in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(number, lambda *_: window.close())
    timer = QTimer()
    timer.timeout.connect(lambda: None)
    timer.start(300)
    try:
        return app.exec()
    finally:
        bridge.run(engine.close())  # stops the TV and deletes converted video
        bridge.close()


if __name__ == "__main__":
    sys.exit(main())
