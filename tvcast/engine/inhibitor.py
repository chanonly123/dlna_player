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
