"""Connects the window to the engine. No widgets or layout are created here."""
import sys
import time
from dataclasses import replace
from datetime import date
from pathlib import Path

from ..container import Engine
from ..log import LogFolder
from ..models import Device, MediaInfo, Phase, PlaybackStatus, PlayRequest, TrackChoice
from ..playlist import Playlist, PlaylistItem
from ..report import build_report
from ..settings import Settings, SettingsStore
from ..sharing.library import SharedVideo
from .bridge import AsyncBridge
from .debounce import Debounce
from .formatting import clock
from .main_window import MainWindow

SAVE_EVERY = 5.0  # seconds, while playing: what a crash or power cut can lose
NO_TV = "No TV found. Is it on and on the same network?"
if sys.platform == "darwin":
    # Without this permission macOS blocks the search without an error
    NO_TV += (" Also allow TV Cast in System Settings › Privacy & Security › Local Network, "
              "then press Find TVs.")
elif sys.platform == "win32":
    NO_TV += (" If Windows asked whether to allow TV Cast on networks, allow it on private "
              "networks, and make sure this network is private, then press Find TVs.")


class Presenter:
    def __init__(self, window: MainWindow, engine: Engine, bridge: AsyncBridge,
                 store: SettingsStore, logs: LogFolder | None = None):
        self._window, self._engine, self._bridge, self._store = window, engine, bridge, store
        self._logs = logs
        self._saved_at = 0.0
        self._controller = engine.controller
        self._status = PlaybackStatus()
        self._media: MediaInfo | None = None
        self._ticket = 0  # increases per opened video, to ignore late results
        self._volume = Debounce(200, self._change_volume)
        self._jump_target = Debounce(500, self._seek)
        self._preview = Debounce(150, self._make_preview)
        self._preview_at: float | None = None  # wanted next
        self._preview_busy = False
        self._hovered: float | None = None
        settings = store.load()
        self._device = settings.device
        self._keep_shape = settings.keep_shape
        self._sharing = settings.sharing
        self._library_id = settings.library_id
        window.player.tracks.show_keep_shape(self._keep_shape)
        window.devices.show_sharing(self._sharing)
        engine.library.on_event = lambda text: bridge.post(lambda: window.show_notice(text))
        self._playlist = Playlist(settings.items)
        if self._playlist.get(settings.current_id):
            self._playlist.current_id = settings.current_id
        self._connect()
        self._window.playlist.show_playlist(self._playlist)

    def start(self) -> None:
        if self._device:
            self._window.devices.set_devices([self._device], self._device)
            self._choose_device(self._device)
        self._find_devices()
        if self._sharing:
            self._start_sharing()
        if (item := self._playlist.current) and item.path.exists():
            self._load(item, play=False)

    def _connect(self) -> None:
        window, player = self._window, self._window.player
        window.files_dropped.connect(self._add)
        window.closing.connect(self._save)
        window.devices.report_requested.connect(self._report)
        window.devices.selected.connect(self._choose_device)
        window.devices.refresh_requested.connect(self._find_devices)
        window.devices.wake_requested.connect(self._wake)
        window.devices.sharing_changed.connect(self._set_sharing)
        window.playlist.files_added.connect(self._add)
        window.playlist.play_requested.connect(self._open)
        window.playlist.remove_requested.connect(self._remove)
        window.playlist.order_changed.connect(self._reorder)
        player.play_pause.connect(self._play_pause)
        player.stop.connect(self._stop)
        player.next.connect(lambda: self._step(1))
        player.previous.connect(lambda: self._step(-1))
        player.seek_bar.seek_requested.connect(self._seek)
        player.seek_bar.preview_requested.connect(self._hover)
        player.seek_bar.preview_ended.connect(self._stop_hovering)
        player.volume_changed.connect(self._volume.set)
        window.shortcuts.volume_step.connect(player.step_volume)
        window.shortcuts.jump.connect(self._jump)
        player.tracks.changed.connect(self._change_tracks)
        player.tracks.keep_shape_changed.connect(self._change_keep_shape)
        self._controller.on_status = (
            lambda status: self._bridge.post(lambda: self._show_status(status)))

    def _do(self, work, done=lambda result: None) -> None:
        self._bridge.submit(work, done, self._show_error)

    def _command(self, work) -> None:
        """Something small that can fail without ending the playback."""
        self._bridge.submit(work, failed=lambda error: self._window.show_notice(str(error)))

    def _show_error(self, error: Exception) -> None:
        self._show_status(PlaybackStatus(Phase.FAILED, message=str(error)))

    # --- TVs ------------------------------------------------------------
    def _find_devices(self) -> None:
        self._window.devices.set_searching(True)
        self._bridge.submit(self._engine.discovery.find(), self._devices_found,
                            lambda error: self._devices_found([]))

    def _devices_found(self, found: list[Device]) -> None:
        if self._device:
            # The same TV, perhaps at a new address: its network card tells
            same = next((d for d in found if d == self._device), None) or next(
                (d for d in found if d.mac and d.mac == self._device.mac), None)
            if same and (same != self._device or same.mac != self._device.mac):
                self._choose_device(replace(same, mac=same.mac or self._device.mac))
        known = found
        if self._device is not None and self._device not in found:
            if (not found or self._device.mac
                    or self._controller.status.phase.is_active):
                # The search may have failed; it can be woken; or it's playing
                known = [self._device, *found]
            else:
                self._forget_device()
        self._window.devices.set_devices(known, self._device)
        self._window.devices.set_searching(
            False, "" if known else NO_TV)
        if self._device is None and len(found) == 1:
            self._choose_device(found[0])
            self._window.devices.set_devices(found, self._device)

    def _choose_device(self, device: Device) -> None:
        self._device = device
        self._save()
        # A TV that is switched off shouldn't show an error until it's used
        self._bridge.submit(self._controller.select_device(device),
                            self._window.player.show_volume,
                            lambda error: self._window.player.show_volume(None))

    def _forget_device(self) -> None:
        """The chosen TV wasn't found and can't be woken: stop offering it."""
        self._device = None
        self._save()
        self._bridge.submit(self._controller.forget_device(),
                            failed=lambda error: None)

    def _wake(self) -> None:
        device = self._device
        if not device:
            self._window.show_notice("Choose a TV first")
            return
        if not device.mac:
            self._window.show_notice(
                "TV Cast can wake this TV once it has seen it switched on. Turn it on with its "
                "remote once, then press Find TVs")
            return

        def done(awake: bool) -> None:
            if awake:
                self._window.show_notice("The TV is on")
                self._find_devices()  # it may have a new address
            else:
                self._window.show_notice(
                    "The TV didn't wake. Turn on Wake on LAN or Wake on Wi-Fi in its network "
                    "settings, or turn it on with its remote")
        self._window.show_notice("Waking the TV…")
        self._bridge.submit(self._engine.waker.wake(device), done,
                            lambda error: done(False))

    def _change_volume(self, level: int) -> None:
        def checked(applied: bool) -> None:
            if not applied:
                self._window.show_notice("Volume unchanged. Check your TV: it may be asking "
                                         "you to allow this device")
        self._bridge.submit(self._controller.set_volume(level), checked,
                            lambda error: self._window.show_notice(str(error)))

    # --- playlist -------------------------------------------------------
    def _add(self, paths: list[Path]) -> None:
        added = self._playlist.add(paths)
        if not added:
            self._window.show_notice("No supported videos found there")
        for item in added:
            self._bridge.submit(self._engine.prober.probe(item.path),
                                lambda media, item=item: self._set_duration(item, media))
        self._playlist_changed()

    def _set_duration(self, item: PlaylistItem, media: MediaInfo) -> None:
        item.duration = media.duration
        self._playlist_changed()

    def _remove(self, ids: list[str]) -> None:
        if self._playlist.current_id in ids:
            self._ticket += 1
            self._stop()
            self._media = None
            self._window.player.tracks.show_tracks(None, TrackChoice())
            self._window.player.picture.show_image(None)
            self._window.player.show_title("")
        for item_id in ids:
            self._playlist.remove(item_id)
        self._playlist_changed()

    def _reorder(self, ids: list[str]) -> None:
        self._playlist.reorder(ids)
        self._playlist_changed()

    # --- sharing ---------------------------------------------------------
    def _set_sharing(self, on: bool) -> None:
        self._sharing = on
        self._save()
        if on:
            self._start_sharing()
        else:
            self._bridge.submit(self._engine.library.close())
            self._window.show_notice("Videos are no longer shared")

    def _start_sharing(self) -> None:
        library = self._engine.library

        async def start():
            await library.set_videos(self._shared_videos())
            await library.start(self._library_id)

        def started(_):
            text = f"Shared as “{library.name}”. Open it on the TV, in its media or USB app"
            if sys.platform == "win32":
                text += ". If Windows asks, allow TV Cast on private networks"
            self._window.show_notice(text)

        def failed(error: Exception) -> None:
            self._sharing = False
            self._window.devices.show_sharing(False)
            self._save()
            self._window.show_notice(str(error))
        self._bridge.submit(start(), started, failed)

    def _shared_videos(self) -> list[SharedVideo]:
        return [SharedVideo(i.id, i.path, i.tracks, self._keep_shape)
                for i in self._playlist.items]

    def _playlist_changed(self) -> None:
        self._window.playlist.show_playlist(self._playlist)
        self._save()

    # --- playback -------------------------------------------------------
    def _open(self, item_id: str) -> None:
        if item := self._playlist.get(item_id):
            self._load(item, play=True)

    def _load(self, item: PlaylistItem, play: bool) -> None:
        """Show a video, and play it from where it was left."""
        self._cancel_jump()
        self._ticket += 1
        ticket = self._ticket
        self._playlist.current_id = item.id
        self._media = None
        self._window.player.show_title(item.path.stem)
        self._window.player.picture.show_image(None)
        self._window.player.tracks.show_tracks(None, TrackChoice())
        self._playlist_changed()
        if item.tracks.subtitle_file and not item.tracks.subtitle_file.exists():
            self._window.show_notice(f"{item.tracks.subtitle_file.name} is gone, "
                                     "so subtitles are off")
            item.tracks = TrackChoice(item.tracks.audio)
        start = item.resume_at

        async def open_and_play():
            media = await self._engine.prober.probe(item.path)
            if play:
                await self._controller.play(PlayRequest(
                    media, item.tracks, start, self._keep_shape))
            await self._engine.previews.start(media)
            return media

        def opened(media):
            if ticket != self._ticket:
                return
            self._media = media
            self._set_duration(item, media)
            self._window.player.tracks.show_tracks(media, item.tracks)
            if not play:
                self._show_resume()
            elif start:
                self._window.show_notice(f"Continuing from {clock(start)}")
            self._bridge.submit(self._engine.thumbnailer.make(media),
                                lambda image: ticket == self._ticket
                                and self._window.player.picture.show_image(image))
        if play:
            self._do(open_and_play(), opened)
        else:
            self._bridge.submit(open_and_play(), opened)

    def _show_resume(self) -> None:
        item = self._playlist.current
        if item and self._media and not self._status.phase.is_active:
            self._window.player.show_resume(item.resume_at, item.duration)

    def _play_pause(self) -> None:
        if self._status.phase is Phase.PLAYING:
            self._command(self._controller.pause())
        elif self._status.phase is Phase.PAUSED:
            self._command(self._controller.resume())
        else:
            first = self._playlist.items[0].id if self._playlist.items else None
            item_id = (self._window.playlist.selected_id or self._playlist.current_id or first)
            if item_id:
                self._open(item_id)

    def _stop(self) -> None:
        self._cancel_jump()
        self._command(self._controller.stop())

    def _seek(self, position: float) -> None:
        self._preview.cancel()
        self._preview_at = None
        self._cancel_jump()
        if self._media:  # not while another video is being opened
            self._command(self._controller.seek(position))

    def _jump(self, seconds: int) -> None:
        """Add up quick presses, then seek once."""
        if not self._status.phase.is_active or not self._status.duration:
            return
        waiting = self._jump_target.value
        start = self._status.position if waiting is None else waiting
        # Stop short of the end, so a jump never skips to the next video
        target = max(0.0, min(start + seconds, max(start, self._status.duration - 5)))
        self._window.player.seek_bar.hold(target)
        self._jump_target.set(target)

    def _hover(self, position: float) -> None:
        """Show the nearest picture that is ready, then the right one once the mouse rests."""
        if not self._media:
            return
        self._hovered = position

        def show(picture: bytes | None) -> None:
            if self._hovered == position:
                self._window.player.seek_bar.show_preview(picture)
        self._bridge.submit(self._engine.previews.nearest(self._media, position), show)
        self._preview.set(position)

    def _stop_hovering(self) -> None:
        self._preview.cancel()
        self._hovered = self._preview_at = None

    def _make_preview(self, position: float) -> None:
        """Make one picture at a time, and none while the TV is waiting for video."""
        status = self._status
        if status.message or status.phase not in {Phase.PLAYING, Phase.PAUSED}:
            return
        self._preview_at = position
        if self._preview_busy or not self._media:
            return
        self._preview_busy, self._preview_at = True, None
        ticket = self._ticket

        def done(picture: bytes | None) -> None:
            self._preview_busy = False
            bar = self._window.player.seek_bar
            if ticket == self._ticket and position == self._hovered and picture:
                bar.show_preview(picture)
            if self._preview_at is not None and bar.is_previewing:
                self._make_preview(self._preview_at)
        self._bridge.submit(self._engine.previews.at(self._media, position), done,
                            lambda error: done(None))

    def _cancel_jump(self) -> None:
        self._jump_target.cancel()
        self._window.player.seek_bar.hold(None)

    def _step(self, step: int) -> None:
        if item := self._playlist.neighbour(step):
            self._open(item.id)

    def _change_tracks(self, choice: TrackChoice) -> None:
        item = self._playlist.current
        if not item or not self._media:
            return
        self._cancel_jump()
        item.tracks = choice
        self._save()
        self._replay(item)

    def _change_keep_shape(self, on: bool) -> None:
        self._keep_shape = on
        self._save()
        item = self._playlist.current
        # Subtitles always come with bars, so then nothing changes
        if (item and self._media and not self._media.fits_screen
                and not item.tracks.wants_subtitles):
            self._cancel_jump()
            self._replay(item)

    def _replay(self, item: PlaylistItem) -> None:
        """Apply a changed choice, continuing from the same place."""
        if self._status.phase.is_active:
            self._do(self._controller.play(PlayRequest(
                self._media, item.tracks, self._status.position, self._keep_shape)))

    def _show_status(self, status: PlaybackStatus) -> None:
        self._status = status
        self._window.player.show_status(status)
        self._remember(status)
        if not status.phase.is_active and status.phase is not Phase.FAILED:
            self._show_resume()
        if status.phase is Phase.FINISHED:
            self._step(1)

    def _remember(self, status: PlaybackStatus) -> None:
        """Keep where this video is, to continue there another time."""
        item = self._playlist.current
        if not item or item.path != status.path:
            return  # a late message about another video
        if status.phase is Phase.FINISHED:
            item.position = 0.0
        elif status.phase in {Phase.PLAYING, Phase.PAUSED}:
            item.position = status.position
            if (status.phase is Phase.PLAYING
                    and time.monotonic() - self._saved_at < SAVE_EVERY):
                return
        elif status.phase is Phase.PREPARING:
            return
        self._save()

    def _save(self) -> None:
        self._saved_at = time.monotonic()
        if self._sharing:  # unchanged lists are ignored
            self._bridge.submit(self._engine.library.set_videos(self._shared_videos()))
        try:
            self._store.save(Settings(self._device, self._playlist.items,
                                      self._playlist.current_id, self._keep_shape,
                                      self._sharing, self._library_id))
        except OSError as ex:
            self._window.show_notice(f"Can't save settings: {ex.strerror}")

    # --- problems -------------------------------------------------------
    def _report(self) -> None:
        path = self._window.ask_where_to_save(f"tvcast-report-{date.today()}.txt")
        if path and self._write_report(path):
            self._window.show_report_saved(path)

    def _write_report(self, path: Path) -> bool:
        films = [item.path for item in self._playlist.items]
        films += [item.tracks.subtitle_file for item in self._playlist.items
                  if item.tracks.subtitle_file]
        try:
            path.write_text(build_report(self._logs.text() if self._logs else "", films,
                                         Path.home()), encoding="utf-8")
            return True
        except OSError as ex:
            self._window.show_notice(f"Can't save the report: {ex.strerror}")
            return False
