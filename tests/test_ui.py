"""The real window and engine against a fake TV, without a display."""
import os
os.environ["QT_QPA_PLATFORM"] = "offscreen"
import asyncio
import tempfile
import time
import unittest
import unittest.mock
from pathlib import Path

from PySide6.QtCore import QEvent, QMimeData, QPoint, QPointF, Qt, QUrl
from PySide6.QtGui import QDragEnterEvent, QDragMoveEvent, QDropEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from tvcast.container import build_engine
from tvcast.dlna.description import DescriptionLoader
from tvcast.engine.controller import Timing
from tvcast.media.ffmpeg import Ffmpeg, find_ffmpeg
from tvcast.models import Phase, TrackChoice
from tvcast.playlist import PlaylistItem
from tvcast.log import LogFolder
from tvcast.settings import Settings, SettingsStore
from tvcast.ui.bridge import AsyncBridge
from tvcast.ui.drops import dropped_files
from tvcast.ui.device_bar import DeviceBar
from tvcast.ui.main_window import MainWindow
from tvcast.ui.player_panel import PlayerPanel
from tvcast.ui.playlist_panel import PlaylistPanel
from tvcast.ui.presenter import Presenter
from tests.fake_tv import FakeTv


class StubDiscovery:
    def __init__(self, devices):
        self.devices = devices

    async def find(self):
        return self.devices


class Window(unittest.TestCase):
    def setUp(self):
        self.app = QApplication.instance() or QApplication([])
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.bridge = AsyncBridge()
        self.addCleanup(self.bridge.close)
        self.tv = FakeTv(length=20)
        self.bridge.run(self.tv.start())
        self.addCleanup(lambda: self.bridge.run(self.tv.close()))
        self.engine = self.bridge.run(build_engine(self.root / "cache"))
        self.addCleanup(lambda: self.bridge.run(self.engine.close()))
        self.engine.controller._timing = Timing(poll=0.05, refusal_grace=0.2)
        device = self.bridge.run(DescriptionLoader(self.engine._http).load(self.tv.location))
        self.engine.discovery = StubDiscovery([device])
        self.store = SettingsStore(self.root / "settings.json")
        self.window = MainWindow(DeviceBar(), PlayerPanel(), PlaylistPanel())
        self.presenter = Presenter(self.window, self.engine, self.bridge, self.store)
        self.window.show()
        self.addCleanup(self.window.close)
        self.presenter.start()
        self.clips = [self.root / "first.mp4", self.root / "second.mp4"]
        for clip in self.clips:
            self.bridge.run(Ffmpeg(find_ffmpeg()).run([
                "-f", "lavfi", "-i", "testsrc=s=320x180:d=20", "-f", "lavfi",
                "-i", "sine=d=20", "-preset", "ultrafast", str(clip)]))

    def until(self, condition, timeout=15):
        deadline = time.monotonic() + timeout
        while not condition():
            self.assertLess(time.monotonic(), deadline, "timed out")
            self.app.processEvents()
            time.sleep(0.01)

    def test_plays_through_the_playlist(self):
        self.until(lambda: self.window.player._volume.isEnabled())
        self.assertEqual(self.window.player._volume.value(), 11)
        self.window.files_dropped.emit(self.clips)
        items = self.presenter._playlist.items
        self.until(lambda: all(i.duration for i in items))
        self.window.playlist.play_requested.emit(items[0].id)
        self.until(lambda: self.presenter._status.phase is Phase.PLAYING)
        self.until(lambda: self.presenter._playlist.current is items[1])  # moves on by itself
        self.until(lambda: self.presenter._status.phase is Phase.PLAYING)
        self.window.player.stop.emit()
        self.until(lambda: self.presenter._status.phase is Phase.IDLE)
        saved = self.store.load()
        self.assertEqual([i.path for i in saved.items], self.clips)
        self.assertEqual(saved.device.name, "Fake TV")
        self.window.playlist.remove_requested.emit([i.id for i in items])
        self.assertEqual(self.presenter._playlist.items, [])

    def test_search_drops_tvs_that_are_gone(self):
        from dataclasses import replace
        tv = self.engine.discovery.devices[0]
        self.until(lambda: self.presenter._device == tv)
        gone = replace(tv, name="Old TV", av_transport_url="http://192.0.2.9:1/av")
        sleeping = replace(gone, name="Asleep", mac="aa:bb:cc:dd:ee:ff")
        box = self.window.devices._box
        names = lambda: [box.itemText(i) for i in range(box.count())]

        other = replace(tv, name="Other TV", av_transport_url="http://192.0.2.8:1/av")
        self.engine.discovery.devices = [tv, other]  # two, so neither is chosen for us

        self.presenter._choose_device(gone)
        self.window.devices.refresh_requested.emit()
        self.until(lambda: self.presenter._device is None)
        self.assertEqual(names(), [f"Fake TV ({tv.host})", f"Other TV ({tv.host})"])
        self.assertIsNone(self.store.load().device)

        self.presenter._choose_device(sleeping)  # can be woken, so it stays
        self.window.devices.refresh_requested.emit()
        self.until(lambda: box.count() == 3)
        self.assertEqual(self.presenter._device, sleeping)

        self.engine.discovery.devices = []  # nothing answered: keep the choice
        self.window.devices.refresh_requested.emit()
        self.until(lambda: box.count() == 1)
        self.assertEqual(self.presenter._device, sleeping)

    def test_arrow_keys(self):
        self.tv.length, self.tv.rate = 600, 0.1  # nearly still
        self.until(lambda: self.window.player._volume.isEnabled())
        self.window.files_dropped.emit(self.clips[:1])
        item, = self.presenter._playlist.items
        self.window.playlist.play_requested.emit(item.id)
        # Positions are whole seconds, so let it start, then slow down
        self.tv.rate = 20
        self.until(lambda: self.presenter._status.phase is Phase.PLAYING)
        self.tv._move_to(1, True)
        self.tv.rate = 0.1
        self.until(lambda: self.presenter._status.position == 1)
        self.window.activateWindow()
        self.window.playlist._rows.setFocus()  # the list must not swallow the keys
        seeks = self.tv.actions.count("Seek")
        for key in (Qt.Key.Key_Right, Qt.Key.Key_Right, Qt.Key.Key_Left):
            QTest.keyClick(self.window.playlist._rows, key)
        self.until(lambda: self.tv.actions.count("Seek") > seeks)
        # 1 + 10, limited to 15 (5 s before the end of a 20 s clip), - 10
        self.assertEqual(int(self.tv.position), 5)
        QTest.keyClick(self.window, Qt.Key.Key_Left)
        self.until(lambda: int(self.tv.position) == 0)
        self.assertEqual(self.tv.actions.count("Seek"), seeks + 2)
        for key in (Qt.Key.Key_Up, Qt.Key.Key_Up, Qt.Key.Key_Up, Qt.Key.Key_Down):
            QTest.keyClick(self.window, key)
        self.until(lambda: self.tv.volume == 15)
        self.assertEqual(self.tv.actions.count("SetVolume"), 1)

    def drop(self, widget, paths):
        """Send what the desktop sends. Return whether each step was accepted."""
        data = QMimeData()
        data.setUrls([QUrl.fromLocalFile(str(p)) for p in paths])
        point = widget.mapTo(self.window, widget.rect().center())
        rest = (Qt.DropAction.CopyAction | Qt.DropAction.MoveAction, data,
                Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        accepted = []
        for event in (QDragEnterEvent(point, *rest), QDragMoveEvent(point, *rest),
                      QDropEvent(QPointF(point), *rest)):
            event.ignore()
            self.app.sendEvent(self.window.windowHandle(), event)
            accepted.append(event.isAccepted())
        return accepted

    def test_preview_while_hovering(self):
        self.tv.rate = 1.0  # don't reach the end while hovering
        self.window.files_dropped.emit(self.clips[:1])
        self.presenter._play_pause()
        bar = self.window.player.seek_bar
        self.until(lambda: self.presenter._status.phase is Phase.PLAYING and self.presenter._media)
        slider = bar._slider
        for x in (30, 60, slider.width() // 2):
            QTest.mouseMove(slider, QPoint(x, 5))
        self.until(lambda: bar.is_previewing and bar._bubble._picture.isVisible()
                   and not self.presenter._preview_busy)
        self.assertEqual(bar._bubble._time.text(), "0:10")
        self.assertEqual(bar._bubble._picture.pixmap().width(), 240)
        bubble = bar._bubble.geometry()
        self.assertTrue(self.window.rect().contains(bubble))
        self.assertLess(bubble.bottom(), slider.mapTo(self.window, QPoint(0, 0)).y())
        if folder := os.environ.get("TVCAST_SCREENSHOTS"):
            self.window.grab().save(f"{folder}/preview.png")
        self.app.sendEvent(slider, QEvent(QEvent.Type.Leave))
        self.assertFalse(bar.is_previewing)

    def test_continues_where_it_was_left(self):
        self.window.files_dropped.emit(self.clips[:1])
        item, = self.presenter._playlist.items
        self.until(lambda: item.duration)
        item.duration = 0  # else the last 30 s count as credits, which is all of this clip
        self.window.close()
        item.position, item.tracks = 12.0, TrackChoice()
        self.store.save(Settings(None, [item], item.id))

        # A new window, as after restarting the app
        self.window = MainWindow(DeviceBar(), PlayerPanel(), PlaylistPanel())
        self.addCleanup(self.window.close)
        self.presenter = Presenter(self.window, self.engine, self.bridge, self.store,
                                   LogFolder(self.root / "logs"))
        item, = self.presenter._playlist.items
        self.assertEqual(self.presenter._playlist.current, item)
        self.window.show()
        self.tv.rate = 1.0
        self.presenter.start()
        self.until(lambda: self.window.player.tracks.isEnabled()
                   and self.window.player._volume.isEnabled())
        self.assertEqual(self.tv.actions.count("Play"), 0)  # only shown, not started
        with unittest.mock.patch.object(PlaylistItem, "resume_at", 12.0):
            self.presenter._show_resume()
            self.assertEqual(self.window.player._message.text(), "Play continues from 0:12")
            if folder := os.environ.get("TVCAST_SCREENSHOTS"):
                self.window.grab().save(f"{folder}/resume.png")
            self.window.player.play_pause.emit()
            self.until(lambda: self.presenter._status.phase is Phase.PLAYING)
        self.assertGreaterEqual(self.tv.position, 12)
        self.until(lambda: item.position >= 13)
        self.window.player.stop.emit()
        self.until(lambda: self.presenter._status.phase is Phase.IDLE)
        self.assertGreaterEqual(self.store.load().items[0].position, 13)
        self.assertEqual(self.store.load().current_id, item.id)
        report = self.root / "report.txt"
        self.assertTrue(self.presenter._write_report(report))
        self.assertIn("TV Cast", report.read_text())

    def test_drop_paths_as_text(self):
        data = QMimeData()
        data.setText(f"{self.clips[0]}\n{QUrl.fromLocalFile(str(self.clips[1])).toString()}\nhello")
        self.assertEqual(dropped_files(data), self.clips)
        data.setText("just words " * 1000)
        self.assertEqual(dropped_files(data), [])

    def test_drop_files_anywhere(self):
        (self.root / "notes.txt").write_text("x")
        targets = [self.window.player.picture, self.window.playlist._rows.viewport(),
                   self.window.devices]
        for count, widget in enumerate(targets, 1):
            self.assertEqual(self.drop(widget, [self.clips[0]]), [True] * 3)
            self.assertEqual(len(self.presenter._playlist.items), count)
        self.drop(targets[0], [self.root])  # a folder with two videos
        self.assertEqual([i.path for i in self.presenter._playlist.items[3:]], self.clips)
        self.drop(targets[0], [self.root / "notes.txt"])
        self.assertEqual(len(self.presenter._playlist.items), 5)
        self.assertIn("No supported videos", self.window.statusBar().currentMessage())
        self.until(lambda: all(i.duration for i in self.presenter._playlist.items))
