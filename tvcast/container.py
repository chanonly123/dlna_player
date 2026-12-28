"""The only place where concrete components are created and connected."""
import os
import socket
import sys
from dataclasses import dataclass
from pathlib import Path

import aiohttp

from .delivery.burn_in import BurnInStrategy
from .delivery.direct import DirectStrategy
from .delivery.planner import DeliveryPlanner
from .delivery.remux import RemuxStrategy
from .delivery.workspace import Workspace
from .dlna.careful import CarefulRenderer
from .dlna.description import DescriptionLoader
from .dlna.discovery import DeviceDiscovery, SsdpFinder, VidaaFinder
from .dlna.renderer import DlnaRenderer
from .dlna.soap import SoapClient
from .engine.controller import PlaybackController
from .engine.inhibitor import SharedInhibitor, sleep_inhibitor
from .media.buffering import BufferPolicy
from .media.ffmpeg import Ffmpeg, find_ffmpeg
from .media.previews import FramePreviews
from .media.probe import FfmpegProber
from .media.subtitles import SubtitleExtractor
from .media.thumbnail import Thumbnailer
from .ports import Discovery, Prober
from .serving.server import HttpMediaServer
from .sharing.library import MediaLibrary, library_name
from .wake import TvWaker, hardware_address

APP_ID = "tvcast"


def cache_dir() -> Path:
    if sys.platform == "darwin":
        return Path.home() / "Library/Caches" / APP_ID
    if sys.platform == "win32":  # not roaming: it holds gigabytes of converted video
        return _windows_folder("LOCALAPPDATA", "AppData/Local") / APP_ID / "cache"
    return Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / APP_ID


def settings_path() -> Path:
    if sys.platform == "darwin":
        return Path.home() / "Library/Application Support" / APP_ID / "settings.json"
    if sys.platform == "win32":
        return _windows_folder("APPDATA", "AppData/Roaming") / APP_ID / "settings.json"
    return (Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
            / APP_ID / "settings.json")


def _windows_folder(variable: str, fallback: str) -> Path:
    return Path(os.environ.get(variable) or Path.home() / fallback)


@dataclass
class Engine:
    """Everything the UI needs. Use only from the asyncio thread."""
    controller: PlaybackController
    discovery: Discovery
    prober: Prober
    thumbnailer: Thumbnailer
    previews: FramePreviews
    library: MediaLibrary
    waker: TvWaker
    _server: HttpMediaServer
    _http: aiohttp.ClientSession
    _workspace: Workspace

    async def close(self) -> None:
        await self.previews.stop()
        await self.library.close()
        await self.controller.stop()
        await self._server.close()
        await self._http.close()
        self._workspace.clean()


async def build_engine(cache: Path | None = None, ffmpeg_path: str | None = None) -> Engine:
    ffmpeg = Ffmpeg(ffmpeg_path or find_ffmpeg())
    # One folder per process, so a second window can't delete our files
    workspace = Workspace((cache or cache_dir()) / f"work-{os.getpid()}")
    remove_stale_workspaces(cache or cache_dir())
    http = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10, sock_connect=3))
    server = HttpMediaServer()
    await server.start()
    soap = SoapClient(http)
    planner = DeliveryPlanner([
        DirectStrategy(),
        RemuxStrategy(ffmpeg, workspace),
        BurnInStrategy(ffmpeg, SubtitleExtractor(ffmpeg), workspace, BufferPolicy()),
    ])
    awake = SharedInhibitor(sleep_inhibitor())
    waker = TvWaker()
    controller = PlaybackController(
        lambda device: CarefulRenderer(DlnaRenderer(device, soap)), planner, server,
        awake.holder(), waker=waker)
    discovery = DeviceDiscovery([SsdpFinder(), VidaaFinder()], DescriptionLoader(http),
                                hardware_address)
    prober = FfmpegProber(ffmpeg)
    library = MediaLibrary(library_name(socket.gethostname()), prober, planner,
                           awake.holder(), http)
    previews = FramePreviews(ffmpeg, (cache or cache_dir()) / "previews",
                             lambda: controller.is_busy)
    return Engine(controller, discovery, prober, Thumbnailer(ffmpeg),
                  previews, library, waker, server, http, workspace)


def remove_stale_workspaces(cache: Path) -> None:
    """Delete converted video left by a process that crashed."""
    for folder in cache.glob("work-*"):
        pid = folder.name.removeprefix("work-")
        try:
            if not pid_exists(int(pid)):
                Workspace(folder).clean()
        except ValueError:
            pass


def pid_exists(pid: int) -> bool:
    if sys.platform == "win32":  # os.kill(pid, 0) would send Ctrl+C there
        import ctypes
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.restype = ctypes.c_void_p
        kernel.CloseHandle.argtypes = [ctypes.c_void_p]
        kernel.GetExitCodeProcess.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong)]
        if handle := kernel.OpenProcess(0x1000, False, pid):  # QUERY_LIMITED_INFORMATION
            # A process that has ended can still be opened while anyone holds a handle to it
            code = ctypes.c_ulong()
            known = kernel.GetExitCodeProcess(handle, ctypes.byref(code))
            kernel.CloseHandle(handle)
            return not known or code.value == 259  # STILL_ACTIVE
        return ctypes.get_last_error() == 5  # ACCESS_DENIED: it exists
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass  # somebody else's
    return True
