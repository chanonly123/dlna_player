from PySide6.QtCore import Signal
from PySide6.QtWidgets import (QCheckBox, QComboBox, QHBoxLayout, QLabel, QPushButton,
                               QWidget)

from ..models import Device


class DeviceBar(QWidget):
    selected = Signal(object)  # Device
    refresh_requested = Signal()
    report_requested = Signal()
    wake_requested = Signal()
    sharing_changed = Signal(bool)

    def __init__(self):
        super().__init__()
        self._box = QComboBox(minimumWidth=240, placeholderText="Choose a TV")
        self._refresh = QPushButton("Find TVs")
        self._note = QLabel(wordWrap=True)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(QLabel("TV:"))
        row.addWidget(self._box)
        row.addWidget(self._refresh)
        wake = QPushButton("Turn on TV")
        wake.setToolTip("Wakes the chosen TV over the network. The TV must allow it: look for "
                        "Wake on LAN or Wake on Wi-Fi in its network settings")
        wake.clicked.connect(self.wake_requested)
        row.addWidget(wake)
        row.addWidget(self._note, 1)
        self._sharing = QCheckBox("Share videos with TVs")
        self._sharing.setToolTip("TVs can then open the playlist themselves, in their own "
                                 "media or USB app, under “TV Cast”")
        self._sharing.toggled.connect(self.sharing_changed)
        row.addWidget(self._sharing)
        report = QPushButton("Report a problem…")
        report.clicked.connect(self.report_requested)
        row.addWidget(report)
        self._box.activated.connect(lambda i: self.selected.emit(self._box.itemData(i)))
        self._refresh.clicked.connect(self.refresh_requested)

    @property
    def device(self) -> Device | None:
        return self._box.currentData()

    def set_devices(self, devices: list[Device], current: Device | None) -> None:
        self._box.clear()
        for device in devices:
            self._box.addItem(f"{device.name} ({device.host})", device)
        self._box.setCurrentIndex(devices.index(current) if current in devices else -1)

    def show_sharing(self, on: bool) -> None:
        self._sharing.blockSignals(True)
        self._sharing.setChecked(on)
        self._sharing.blockSignals(False)

    def set_searching(self, searching: bool, note: str = "") -> None:
        self._refresh.setEnabled(not searching)
        self._note.setText("Searching…" if searching else note)
