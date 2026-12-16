"""A log of the last day, to find out what happened on somebody's TV."""
import faulthandler
import logging
import sys
import threading
import time
from logging.handlers import TimedRotatingFileHandler
from pathlib import Path

NAME = "tvcast.log"
CRASHES = "crash.log"  # written by Python itself when it can't continue
KEEP = 24 * 3600       # seconds

log = logging.getLogger("tvcast")


class LogFolder:
    """One file per hour. Files are deleted a day after their last line."""

    def __init__(self, folder: Path):
        self._folder = folder

    def files(self) -> list[Path]:
        """Oldest first."""
        found = [*self._folder.glob(f"{NAME}*"), *self._folder.glob(CRASHES)]
        return sorted(found, key=lambda path: path.stat().st_mtime)

    def delete_old(self) -> None:
        for path in self.files():
            if path.stat().st_mtime < time.time() - KEEP:
                try:
                    path.unlink(missing_ok=True)
                except PermissionError:
                    pass  # Windows: still open in another window of the app

    def text(self) -> str:
        self.delete_old()
        return "\n".join(f"--- {path.name}\n{path.read_text(encoding='utf-8', errors='replace')}"
                         for path in self.files() if path.stat().st_size)

    def start(self) -> None:
        try:
            self._folder.mkdir(parents=True, exist_ok=True)
            self.delete_old()
            handler = _HourlyFile(self)
            self._crashes = open(self._folder / CRASHES, "a", encoding="utf-8")
        except OSError:
            return  # the app works without a log
        handler.setFormatter(logging.Formatter("%(asctime)s.%(msecs)03d %(name)s: %(message)s",
                                               "%Y-%m-%d %H:%M:%S"))
        log.setLevel(logging.INFO)
        log.addHandler(handler)
        faulthandler.enable(self._crashes)
        sys.excepthook = _log_crash
        threading.excepthook = lambda args: _log_crash(
            args.exc_type, args.exc_value, args.exc_traceback)


class _HourlyFile(TimedRotatingFileHandler):
    def __init__(self, folder: LogFolder):
        self._folder = folder
        super().__init__(folder._folder / NAME, when="H", encoding="utf-8")

    def doRollover(self):
        super().doRollover()
        self._folder.delete_old()


def _log_crash(kind, error, trace) -> None:
    log.critical("Unexpected error", exc_info=(kind, error, trace))
    sys.__excepthook__(kind, error, trace)
