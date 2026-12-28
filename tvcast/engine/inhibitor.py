"""Keeps the computer awake during playback."""
import asyncio
import os
import shutil
import sys


def inhibit_command(platform: str = sys.platform) -> list[str] | None:
    if platform == "darwin":
        return ["caffeinate", "-i", "-w", str(os.getpid())]
    if shutil.which("systemd-inhibit"):
        # `cat` ends when our pipe closes, so a crash can't keep the lock
        return ["systemd-inhibit", "--what=idle:sleep", "--who=TV Cast",
                "--why=Playing on TV", "cat"]
    return None


def sleep_inhibitor():
    if sys.platform == "win32":
        import ctypes
        set_state = ctypes.WinDLL("kernel32").SetThreadExecutionState
        set_state.argtypes, set_state.restype = [ctypes.c_uint32], ctypes.c_uint32
        return WindowsInhibitor(set_state)
    return CommandInhibitor(inhibit_command())


class WindowsInhibitor:
    """Windows keeps a request per thread, and forgets it when the thread ends.

    acquire and release run on the engine's thread, which lives as long as the app.
    """
    CONTINUOUS, SYSTEM_REQUIRED = 0x80000000, 0x00000001

    def __init__(self, set_state):
        self._set_state = set_state

    async def acquire(self) -> None:
        # The screen may still turn off: the film is on the TV
        self._set_state(self.CONTINUOUS | self.SYSTEM_REQUIRED)

    async def release(self) -> None:
        self._set_state(self.CONTINUOUS)


class CommandInhibitor:
    def __init__(self, command: list[str] | None):
        self._command = command
        self._process: asyncio.subprocess.Process | None = None

    async def acquire(self) -> None:
        if self._command and not self._process:
            try:
                self._process = await asyncio.create_subprocess_exec(
                    *self._command, stdin=asyncio.subprocess.PIPE,
                    stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
            except OSError:
                pass  # nice to have, never a reason not to play

    async def release(self) -> None:
        process, self._process = self._process, None
        if process and process.returncode is None:
            process.stdin.close()
            if self._command[0] == "caffeinate":
                process.terminate()
            await process.wait()


class SharedInhibitor:
    """Lets several users keep the computer awake: it may sleep once none of them needs it."""

    def __init__(self, inner):
        self._inner = inner
        self._holders: set[object] = set()
        self._lock = asyncio.Lock()

    def holder(self) -> "_Hold":
        return _Hold(self)

    async def _change(self, holder: object, wanted: bool) -> None:
        async with self._lock:
            before = bool(self._holders)
            (self._holders.add if wanted else self._holders.discard)(holder)
            if bool(self._holders) != before:
                await (self._inner.acquire() if self._holders else self._inner.release())


class _Hold:
    def __init__(self, shared: SharedInhibitor):
        self._shared = shared

    async def acquire(self) -> None:
        await self._shared._change(self, True)

    async def release(self) -> None:
        await self._shared._change(self, False)
