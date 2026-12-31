"""FileShelf: a system-tray shelf for dropping, keeping and converting files.

Run with:  pythonw fileshelf.pyw
"""

from __future__ import annotations

import datetime
import json
import sys
import traceback
import zlib
from pathlib import Path

from PySide6.QtCore import QSettings, QTimer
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


def _log(message: str) -> None:
    try:
        with LOG_FILE.open("a", encoding="utf-8") as f:
            f.write(f"{datetime.datetime.now().isoformat(timespec='seconds')} {message}\n")
    except OSError:
        pass


def _log_exception(exc_type, exc, tb) -> None:
    # There's no console, so crashes go to a log file instead of vanishing.
    _log("".join(traceback.format_exception(exc_type, exc, tb)))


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
    _log(f"Starting FileShelf on {sys.platform}")
    app.setApplicationName("FileShelf")
    app.setQuitOnLastWindowClosed(False)

    # Test the actual packaged menu bar item without touching a user's shelf.
    if len(sys.argv) == 3 and sys.argv[1] == "--tray-test":
        return tray_test(app, Path(sys.argv[2]))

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

    icon = make_icon()
    app.setWindowIcon(icon)
    native = None
    if system.IS_MAC:
        try:
            from mac_status import MacStatusItem
            native = MacStatusItem()
        except Exception as exc:
            _log(f"Native menu bar item failed; using Qt: {exc!r}")

    tray = None
    if native is None:
        if not QSystemTrayIcon.isSystemTrayAvailable():
            _log("System tray unavailable")
            QMessageBox.critical(None, "FileShelf", "No system tray is available.")
            return 1
        tray = QSystemTrayIcon(icon)
        tray.setToolTip("FileShelf: drop files to keep or convert")
        tray.show()

    window = ShelfWindow(native.geometry if native else tray.geometry)

    def on_connection() -> None:
        conn = server.nextPendingConnection()
        if conn is not None:
            conn.disconnectFromServer()
        window.open_shelf()

    server.newConnection.connect(on_connection)
    actions = [
        ("Open shelf", window.open_shelf),
        ("Settings…", window.open_settings),
        ("Open shelf folder", window.open_folder),
        ("Move shelf to another drive…", window.choose_location),
        ("Set up converters…", window.set_up_converters),
        (None, None),
        ("Quit", app.quit),
    ]
    if native is not None:
        native.configure(window.toggle, actions)
        app.aboutToQuit.connect(native.close)
        _log("Native AppKit menu bar item created")
        QTimer.singleShot(1500, lambda: _log(f"Native menu bar item visible: {native.is_visible()}"))
    else:
        menu = QMenu()
        for title, callback in actions:
            if title is None:
                menu.addSeparator()
            else:
                menu.addAction(title, callback)
        if not system.IS_MAC:
            tray.setContextMenu(menu)

        def on_click(reason) -> None:
            if reason == QSystemTrayIcon.ActivationReason.Trigger:
                window.toggle()
            elif system.IS_MAC and reason == QSystemTrayIcon.ActivationReason.Context:
                menu.popup(QCursor.pos())

        tray.activated.connect(on_click)
        _log("Qt system tray item created")

    if window.show_shelf_on_launch():
        QTimer.singleShot(300, window.open_shelf)
    return app.exec()


def tray_test(app, report: Path) -> int:
    """Exercise the actual AppKit status item from inside the frozen app."""
    result = {"ok": False, "backend": "AppKit" if system.IS_MAC else "Qt"}
    try:
        if system.IS_MAC:
            from mac_status import MacStatusItem
            status = MacStatusItem()
            # Keep UI-test preferences separate even when invoking this on a real Mac.
            QSettings.setDefaultFormat(QSettings.Format.IniFormat)
            QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope,
                              str(storage.DATA_DIR / "test-prefs"))
            shelf = ShelfWindow(status.geometry)
            shelf.open_settings()
            prefs = shelf._settings_window
            prefs.glass.setValue(66)
            prefs.show_shelf.setChecked(False)
            prefs_ok = (prefs.isVisible() and shelf._glass == 66
                        and not shelf.show_shelf_on_launch()
                        and shelf._glass_settings.value("glass", type=int) == 66)
            prefs.close()
            result["settings"] = prefs_ok
            calls = []
            status.configure(lambda: calls.append("toggle"), [("Open shelf", lambda: calls.append("open"))])
            status.target.clicked_(status.button)
            native_menu_item = status.menu.itemAtIndex_(0)
            status.target.chosen_(native_menu_item)
            def check():
                try:
                    visible = status.is_visible()
                    result.update(visible=visible, callbacks=calls,
                                  ok=visible and prefs_ok and calls == ["toggle", "open"])
                except Exception as exc:
                    result["error"] = repr(exc)
                finally:
                    status.close()
                    app.quit()
        else:
            tray = QSystemTrayIcon(make_icon())
            tray.show()
            def check():
                result.update(visible=tray.isVisible(), ok=tray.isVisible())
                tray.hide()
                app.quit()
        QTimer.singleShot(1500, check)
        app.exec()
    except Exception as exc:
        result["error"] = repr(exc)
    report.write_text(json.dumps(result, indent=2), encoding="utf-8")
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
