"""Locates and runs ffmpeg."""
import asyncio
import os
import shutil
import signal
import subprocess
import sys
import time
from collections import deque
from pathlib import Path

from ..models import TvCastError

# A window without a console, as when installed, would open one for every ffmpeg
HIDDEN = {"creationflags": subprocess.CREATE_NO_WINDOW} if sys.platform == "win32" else {}


def find_ffmpeg() -> str:
    """Order: TVCAST_FFMPEG, the bundled copy, then the system one."""
    if override := os.environ.get("TVCAST_FFMPEG"):
        return override
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except (ImportError, RuntimeError):
        pass
    if system := shutil.which("ffmpeg"):
        return system
    install = {"darwin": "brew install ffmpeg", "win32": "winget install ffmpeg"}
    raise TvCastError("ffmpeg was not found. Install it with: "
                      + install.get(sys.platform, "sudo apt install ffmpeg"))


class FfmpegJob:
    """One running ffmpeg process, with progress."""

    def __init__(self, process: asyncio.subprocess.Process, clock=time.monotonic):
        self._process = process
        self._clock = clock
        self._started = clock()
        self._errors: deque[str] = deque(maxlen=20)
        self.encoded = 0.0  # seconds of video written
        self._readers = asyncio.gather(self._read_progress(), self._read_errors())

    @property
    def running(self) -> bool:
        return self._process.returncode is None

    @property
    def elapsed(self) -> float:
        return self._clock() - self._started

    @property
    def speed(self) -> float:
        """Seconds of video converted per second, averaged since the start."""
        return self.encoded / self.elapsed if self.elapsed > 0 else 0.0

    @property
    def failed(self) -> bool:
        return self._process.returncode not in (None, 0)

    @property
    def error(self) -> str:
        return self._errors[-1] if self._errors else "unknown error"

    async def _read_progress(self):
        async for line in self._process.stdout:
            key, _, value = line.decode(errors="replace").strip().partition("=")
            if key == "out_time_us" and value.isdigit():
                self.encoded = int(value) / 1e6

    async def _read_errors(self):
        async for line in self._process.stderr:
            self._errors.append(line.decode(errors="replace").strip())

    async def wait(self) -> None:
        await self._process.wait()
        await self._readers

    def lower_priority(self) -> None:
        """Let conversions, which can't wait, go first."""
        if sys.platform == "win32":
            _lower_windows_priority(self._process.pid)
            return
        try:
            os.setpriority(os.PRIO_PROCESS, self._process.pid, 19)
        except OSError:
            pass  # already finished

    def suspend(self) -> None:
        """Stop using the CPU. It is never resumed, so where it can't be paused, end it."""
        if self.running:
            if sys.platform == "win32":
                self._process.kill()
            else:
                self._process.send_signal(signal.SIGSTOP)

    async def stop(self) -> None:
        if self.running:
            self._process.kill()
        await self.wait()


def _lower_windows_priority(pid: int) -> None:
    import ctypes
    kernel = ctypes.WinDLL("kernel32")
    kernel.OpenProcess.restype = ctypes.c_void_p
    kernel.SetPriorityClass.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
    kernel.CloseHandle.argtypes = [ctypes.c_void_p]
    if handle := kernel.OpenProcess(0x0200, False, pid):  # SET_INFORMATION
        kernel.SetPriorityClass(handle, 0x40)  # IDLE_PRIORITY_CLASS, like nice 19
        kernel.CloseHandle(handle)


class Ffmpeg:
    def __init__(self, executable: str):
        self._executable = executable

    async def start(self, args: list[str], cwd: Path | None = None) -> FfmpegJob:
        process = await asyncio.create_subprocess_exec(
            self._executable, "-hide_banner", "-v", "error", "-nostats",
            "-progress", "pipe:1", "-y", *args, cwd=cwd,
            stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE, **HIDDEN)
        return FfmpegJob(process)

    async def run(self, args: list[str], cwd: Path | None = None, background=False) -> None:
        """Run to completion; kill it if we're cancelled."""
        job = await self.start(args, cwd)
        if background:
            job.lower_priority()
        try:
            await job.wait()
        finally:
            await job.stop()
        if job.failed:
            raise TvCastError(f"ffmpeg failed: {job.error}")

    async def inspect(self, path: Path) -> str:
        """ffmpeg's human-readable description of a file."""
        process = await asyncio.create_subprocess_exec(
            self._executable, "-hide_banner", "-i", str(path),
            stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.PIPE, **HIDDEN)
        _, err = await process.communicate()
        return err.decode(errors="replace")
