"""FileShelf preferences, kept separate from the file shelf."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QFormLayout, QGroupBox, QHBoxLayout, QLabel, QMessageBox,
    QPushButton, QSlider, QVBoxLayout,
)

import converters
import startup
import storage
import system


class SettingsWindow(QDialog):
    def __init__(self, shelf):
        super().__init__(shelf)
        self.shelf = shelf
        self.setWindowTitle("FileShelf Settings")
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
        self.setMinimumWidth(390)
        # Use the operating system's standard dialog palette, not the shelf's glass stylesheet.
        self.setStyleSheet("QDialog { background: palette(window); } QLabel { color: palette(window-text); }")
        layout = QVBoxLayout(self)
        layout.setSpacing(14)

        appearance = QGroupBox("Appearance")
        form = QFormLayout(appearance)
        if system.IS_MAC:
            self.glass = QSlider(Qt.Orientation.Horizontal)
            self.glass.setRange(0, 100)
            self.glass.setValue(shelf._glass)
            self.glass.setAccessibleName("Glass transparency")
            self.glass_value = QLabel(f"{shelf._glass}%")
            row = QHBoxLayout()
            row.addWidget(self.glass, 1)
            row.addWidget(self.glass_value)
            self.glass.valueChanged.connect(self._glass_changed)
            form.addRow("Glass transparency", row)
            reset = QPushButton("Reset to default")
            reset.clicked.connect(lambda: self.glass.setValue(35))
            form.addRow("", reset)
            layout.addWidget(appearance)

        general = QGroupBox("Startup & behavior")
        general_layout = QVBoxLayout(general)
        self.show_shelf = QCheckBox("Show shelf when FileShelf launches")
        self.show_shelf.setChecked(shelf.show_shelf_on_launch())
        self.show_shelf.toggled.connect(shelf.set_show_shelf_on_launch)
        general_layout.addWidget(self.show_shelf)
        if system.IS_MAC:
            self.login = QCheckBox("Open FileShelf at login")
            self.login.setEnabled(startup.available())
            self.login.toggled.connect(self._login_changed)
            general_layout.addWidget(self.login)
            self.login_status = QLabel()
            self.login_status.setWordWrap(True)
            general_layout.addWidget(self.login_status)
        layout.addWidget(general)

        storage_box = QGroupBox("Storage")
        storage_layout = QVBoxLayout(storage_box)
        self.path_label = QLabel()
        self.path_label.setWordWrap(True)
        self.path_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        storage_layout.addWidget(self.path_label)
        buttons = QHBoxLayout()
        for label, fn in [("Open folder", shelf.open_folder), ("Change location…", shelf.choose_location)]:
            button = QPushButton(label)
            button.clicked.connect(fn)
            buttons.addWidget(button)
        storage_layout.addLayout(buttons)
        layout.addWidget(storage_box)

        tools = QGroupBox("Converters")
        tools_layout = QFormLayout(tools)
        self.tool_labels = {}
        for key, tool in converters.TOOLS.items():
            label = QLabel()
            self.tool_labels[key] = label
            tools_layout.addRow(tool.name, label)
        self.install = QPushButton("Install missing converters")
        self.install.clicked.connect(shelf.set_up_converters)
        tools_layout.addRow(self.install)
        layout.addWidget(tools)
        done = QPushButton("Done")
        done.clicked.connect(self.close)
        layout.addWidget(done)
        self.refresh()

    def _glass_changed(self, value):
        self.shelf._set_glass(value)
        self.glass_value.setText(f"{value}%")

    def _login_changed(self, checked):
        try:
            startup.set_enabled(checked)
        except Exception as exc:
            QMessageBox.warning(self, "Open at login", str(exc))
        self.refresh()

    def refresh(self):
        self.path_label.setText(str(storage.SHELF_DIR))
        missing = converters.missing_tools()
        for key, label in self.tool_labels.items():
            label.setText("Not installed" if converters.TOOLS[key] in missing else "Ready")
        self.install.setEnabled(bool(missing) and not self.shelf._installing)
        self.install.setText("Installing…" if self.shelf._installing else "Install missing converters")
        if system.IS_MAC:
            checked, detail = startup.status()
            self.login.blockSignals(True)
            self.login.setChecked(checked)
            self.login.blockSignals(False)
            self.login_status.setText(detail)
