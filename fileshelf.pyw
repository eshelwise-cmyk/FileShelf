"""FileShelf: a system-tray shelf for dropping, keeping and converting files.

Run with:  pythonw fileshelf.pyw
"""

from __future__ import annotations

import json
import sys
import traceback
import zlib
from pathlib import Path

from PySide6.QtCore import QTimer
from PySide6.QtGui import QCursor
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication, QMenu, QMessageBox, QSystemTrayIcon

import converters
import selftest
import storage
import system
from make_icon import make_icon
from shelf_window import ShelfWindow

# One running copy per data folder, so two people signed in to one PC don't collide.
SERVER_NAME = f"FileShelf-{zlib.crc32(str(storage.DATA_DIR).lower().encode()):08x}"
LOG_FILE = storage.DATA_DIR / "fileshelf.log"


def _log_exception(exc_type, exc, tb) -> None:
    # There's no console, so crashes go to a log file instead of vanishing.
    with open(LOG_FILE, "a", encoding="utf-8") as f:
        f.write("".join(traceback.format_exception(exc_type, exc, tb)) + "\n")


def install_converters(report: Path) -> int:
    """Same as the "Set up converters" button, without the window."""
    result = {}
    for tool in converters.missing_tools():
        try:
            converters.install_tool(tool)
            result[tool.name] = "installed"
        except converters.ConversionError as e:
            result[tool.name] = str(e)
    report.write_text(json.dumps(result, indent=2), encoding="utf-8")
    return 1 if converters.missing_tools() else 0


def main() -> int:
    storage.ensure_shelf()
    sys.excepthook = _log_exception
    system.isolate_child_programs()
    if len(sys.argv) == 3 and sys.argv[1] == "--self-test":
        return selftest.run(Path(sys.argv[2]))
    if len(sys.argv) == 3 and sys.argv[1] == "--install-converters":
        return install_converters(Path(sys.argv[2]))

    app = QApplication(sys.argv)
    app.setApplicationName("FileShelf")
    app.setQuitOnLastWindowClosed(False)

    # Already running? Ask that copy to show its shelf, then exit.
    probe = QLocalSocket()
    probe.connectToServer(SERVER_NAME)
    if probe.waitForConnected(300):
        probe.write(b"show")
        probe.flush()
        probe.waitForBytesWritten(300)
        return 0
    QLocalServer.removeServer(SERVER_NAME)
    server = QLocalServer()
    server.listen(SERVER_NAME)

    if not QSystemTrayIcon.isSystemTrayAvailable():
        QMessageBox.critical(None, "FileShelf", "No system tray is available.")
        return 1

    icon = make_icon()
    app.setWindowIcon(icon)
    tray = QSystemTrayIcon(icon)
    window = ShelfWindow(tray.geometry)

    def on_connection() -> None:
        conn = server.nextPendingConnection()
        if conn is not None:
            conn.disconnectFromServer()
        window.open_shelf()

    server.newConnection.connect(on_connection)

    menu = QMenu()
    menu.addAction("Open shelf", window.open_shelf)
    menu.addAction("Open shelf folder", window.open_folder)
    menu.addAction("Move shelf to another drive…", window.choose_location)
    menu.addAction("Set up converters…", window.set_up_converters)
    menu.addSeparator()
    menu.addAction("Quit", app.quit)

    tray.setToolTip("FileShelf: drop files to keep or convert")
    if not system.IS_MAC:
        tray.setContextMenu(menu)  # on a Mac this would replace the normal click

    def on_click(reason) -> None:
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            window.toggle()
        elif system.IS_MAC and reason == QSystemTrayIcon.ActivationReason.Context:
            menu.popup(QCursor.pos())

    tray.activated.connect(on_click)
    tray.show()
    QTimer.singleShot(300, window.open_shelf)  # once Windows has placed the icon
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
