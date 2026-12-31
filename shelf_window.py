"""The shelf window: drop files in, drag them out, right-click to convert."""

from __future__ import annotations

from pathlib import Path
from typing import Callable

from PySide6.QtCore import (
    QFile,
    QFileInfo,
    QFileSystemWatcher,
    QMimeData,
    QObject,
    QPoint,
    QRect,
    QRectF,
    QRunnable,
    QSize,
    Qt,
    QThreadPool,
    QSettings,
    QTimer,
    QUrl,
    Signal,
)
from PySide6.QtGui import QColor, QDrag, QGuiApplication, QIcon, QKeySequence, QPainter, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFileIconProvider,
    QFileDialog,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QSlider,
    QMessageBox,
    QPushButton,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

import converters
import sequences
import storage
import system
from settings_window import SettingsWindow
from animation import TrayAnimator
from system import animations_enabled

PATH_ROLE = Qt.ItemDataRole.UserRole
THUMB_EXT = {"png", "jpg", "gif", "bmp", "webp", "ico"}

STYLE = """
#Title { color: #e8eaed; font-weight: 600; font-size: 11pt; }
#Status { color: #9aa0a6; font-size: 9pt; }
QToolButton { color: #c8ccd2; background: transparent; border: none; padding: 2px 6px; font-size: 11pt; }
QToolButton:hover { background: #2f343c; border-radius: 4px; }
QPushButton { color: white; background: #3b82f6; border: none; border-radius: 6px; padding: 7px; }
QPushButton:hover { background: #5b98f8; }
QPushButton:disabled { background: #3a404a; color: #9aa0a6; }
QListWidget { background: #171a1f; color: #e8eaed; border: 1px solid #2c3139; border-radius: 6px; outline: 0; }
QListWidget::item { padding: 4px; border-radius: 4px; }
QListWidget::item:selected { background: #2b4c7e; }
QListWidget::item:hover:!selected { background: #252a31; }
"""


def human_size(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return ""


# ---------------------------------------------------------------- background jobs


class _JobSignals(QObject):
    finished = Signal(object, list)  # job, errors


class Job(QRunnable):
    def __init__(self, work: Callable[[list[str]], None]) -> None:
        super().__init__()
        self.setAutoDelete(False)
        self.work = work
        self.signals = _JobSignals()

    def run(self) -> None:
        errors: list[str] = []
        try:
            self.work(errors)
        except Exception as e:  # noqa: BLE001 - shown to the user, not swallowed
            errors.append(str(e))
        self.signals.finished.emit(self, errors)


# ---------------------------------------------------------------- list


class ShelfList(QListWidget):
    files_dropped = Signal(list)  # list[Path]
    dragged_out = Signal(list, object)  # list[Path], Qt.DropAction

    def __init__(self) -> None:
        super().__init__()
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        self.setDragDropMode(QAbstractItemView.DragDropMode.DragDrop)
        self.setIconSize(QSize(40, 40))
        self.setUniformItemSizes(True)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)

    # Drops from outside the app add files. Our own drags passing over are ignored.
    def _external(self, e) -> bool:
        return e.source() is None and e.mimeData().hasUrls()

    def dragEnterEvent(self, e) -> None:
        if self._external(e):
            e.setDropAction(Qt.DropAction.CopyAction)
            e.accept()
        else:
            e.ignore()

    def dragMoveEvent(self, e) -> None:
        self.dragEnterEvent(e)

    def dropEvent(self, e) -> None:
        if not self._external(e):
            e.ignore()
            return
        paths = [Path(u.toLocalFile()) for u in e.mimeData().urls() if u.isLocalFile()]
        e.setDropAction(Qt.DropAction.CopyAction)
        e.accept()
        if paths:
            self.files_dropped.emit(paths)

    def startDrag(self, supported_actions) -> None:
        items = self.selectedItems()
        if not items:
            return
        paths = [Path(i.data(PATH_ROLE)) for i in items]
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(p)) for p in paths])
        drag = QDrag(self)
        drag.setMimeData(mime)
        drag.setPixmap(items[0].icon().pixmap(48, 48))
        if any(storage.is_link(p) for p in paths):
            # These are the user's own originals: only ever let them be copied.
            result = drag.exec(Qt.DropAction.CopyAction)
        else:
            result = drag.exec(
                Qt.DropAction.MoveAction | Qt.DropAction.CopyAction, Qt.DropAction.MoveAction
            )
        self.dragged_out.emit(paths, result)

    def paintEvent(self, e) -> None:
        super().paintEvent(e)
        if self.count() == 0:
            p = QPainter(self.viewport())
            p.setPen(QColor("#6b717a"))
            p.drawText(
                self.viewport().rect(),
                Qt.AlignmentFlag.AlignCenter,
                "Drop files here\n\nRight-click a file to convert it.\nDrag it out to use it.",
            )


# ---------------------------------------------------------------- window


class ShelfWindow(QWidget):
    def __init__(self, icon_geometry: Callable[[], QRect] = QRect) -> None:
        super().__init__(
            None,
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint,
        )
        storage.ensure_shelf()
        storage.clean_leftovers()
        self.pending = storage.PendingDeletes()
        self.pending.purge(0)  # anything dragged out before the last quit
        self.pool = QThreadPool.globalInstance()
        self.jobs: set[Job] = set()
        self.icons = QFileIconProvider()
        self._thumbs: dict[tuple[str, float], QIcon] = {}
        self._drag_origin: QPoint | None = None
        self._icon_geometry = icon_geometry
        self._animator = TrayAnimator(self)
        self._open = False
        self._installing = False
        self._settings_window = None

        self.setWindowTitle("FileShelf")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)  # round corners
        # A Mac would otherwise hide the shelf as soon as you click in Finder to grab a file.
        self.setAttribute(Qt.WidgetAttribute.WA_MacAlwaysShowToolWindow, True)
        self.setStyleSheet(STYLE)
        self._glass_settings = QSettings('FileShelf', 'Appearance')
        self._glass = max(0, min(100, self._glass_settings.value('glass', 35, type=int))) if system.IS_MAC else 0
        self.resize(340, 460)

        title = QLabel("FileShelf")
        title.setObjectName("Title")
        folder_btn = QToolButton(text="📂")
        folder_btn.setToolTip("Open shelf folder")
        folder_btn.clicked.connect(self.open_folder)
        settings_btn = QToolButton(text="⚙")
        settings_btn.setToolTip("Settings")
        settings_btn.setAccessibleName("Settings")
        settings_btn.clicked.connect(self.open_settings)
        close_btn = QToolButton(text="✕")
        close_btn.setToolTip("Hide (Esc)")
        close_btn.clicked.connect(self.close_shelf)
        header = QHBoxLayout()
        header.addWidget(title)
        header.addStretch()
        header.addWidget(folder_btn)
        header.addWidget(settings_btn)
        header.addWidget(close_btn)

        self.list = ShelfList()
        self.list.files_dropped.connect(self.add_files)
        self.list.dragged_out.connect(self._on_dragged_out)
        self.list.customContextMenuRequested.connect(self._context_menu)
        self.list.itemDoubleClicked.connect(lambda it: system.open_path(Path(it.data(PATH_ROLE))))

        self.setup_btn = QPushButton("Set up converters")
        self.setup_btn.clicked.connect(self.set_up_converters)

        self.status = QLabel("")
        self.status.setObjectName("Status")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.addLayout(header)
        layout.addWidget(self.list, 1)
        layout.addWidget(self.setup_btn)
        if system.IS_MAC:
            self._set_glass(self._glass)
        layout.addWidget(self.status)

        QShortcut(QKeySequence(Qt.Key.Key_Escape), self).activated.connect(self.close_shelf)
        for key in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):  # Macs call Backspace "delete"
            QShortcut(QKeySequence(key), self).activated.connect(
                lambda: self.delete(self._selected())
            )

        # The list mirrors the shelf folder, so conversions and outside edits just show up.
        self.watcher = QFileSystemWatcher([str(storage.SHELF_DIR)])
        self._refresh_timer = QTimer(self, singleShot=True, interval=150)
        self._refresh_timer.timeout.connect(self.refresh)
        self.watcher.directoryChanged.connect(lambda _: self._refresh_timer.start())

        self._purge_timer = QTimer(self, interval=60_000)
        self._purge_timer.timeout.connect(self.pending.purge)
        self._purge_timer.start()

        self._busy_timer = QTimer(self, interval=400)
        self._busy_timer.timeout.connect(self._tick_busy)
        self._busy_text = ""
        self._busy_dots = 0

        self._update_setup_button()
        self.refresh()

    def open_settings(self) -> None:
        if self._settings_window is None:
            self._settings_window = SettingsWindow(self)
        self._settings_window.refresh()
        self._settings_window.show()
        self._settings_window.raise_()
        self._settings_window.activateWindow()

    def show_shelf_on_launch(self) -> bool:
        return self._glass_settings.value("show_on_launch", True, type=bool)

    def set_show_shelf_on_launch(self, value: bool) -> None:
        self._glass_settings.setValue("show_on_launch", value)

    # ---------------------------------------------------------- showing

    def _icon_rect(self) -> QRect:
        rect = self._icon_geometry()
        if rect.isValid() and QGuiApplication.screenAt(rect.center()):
            return rect
        # The system didn't say where the icon is: use the corner the clock is normally in.
        screen = QGuiApplication.primaryScreen().geometry()
        if system.IS_MAC:
            return QRect(screen.right() - 160, screen.top(), 24, 24)
        corner = screen.bottomRight()
        return QRect(corner.x() - 36, corner.y() - 36, 24, 24)

    def _target_rect(self, icon: QRect) -> QRect:
        """As close to the icon as fits on its screen, whichever side the taskbar is on."""
        screen = QGuiApplication.screenAt(icon.center()) or QGuiApplication.primaryScreen()
        area = screen.availableGeometry().adjusted(12, 12, -12, -12)
        rect = QRect(QPoint(0, 0), self.size())
        rect.moveCenter(icon.center())
        rect.moveRight(min(rect.right(), area.right()))
        rect.moveBottom(min(rect.bottom(), area.bottom()))
        rect.moveLeft(max(rect.left(), area.left()))
        rect.moveTop(max(rect.top(), area.top()))
        return rect

    def open_shelf(self) -> None:
        if self._open:
            if self.isVisible():
                self._present()
            return
        self._open = True
        if self.setup_btn.isVisibleTo(self):  # they may have been installed since
            self._update_setup_button()
        icon = self._icon_rect()
        if not self._animator.running:
            self.move(self._target_rect(icon).topLeft())
        if not animations_enabled():
            self._present()
            return
        self._animator.play(True, self.grab(), icon, self.geometry(), self._present)

    def close_shelf(self) -> None:
        if not self._open:
            return
        self._open = False
        if not animations_enabled():
            self.hide()
            return
        picture = self.grab() if self.isVisible() else None
        self._animator.play(False, picture, self._icon_rect(), self.geometry(), lambda: None)
        self.hide()

    def _present(self) -> None:
        self.show()
        self.raise_()
        self.activateWindow()

    def toggle(self) -> None:
        if self._open:
            self.close_shelf()
        else:
            self.open_shelf()

    def closeEvent(self, e) -> None:  # Alt+F4 puts the shelf away like the X does
        e.ignore()
        self.close_shelf()

    # ---------------------------------------------------------- converter setup

    def _update_setup_button(self) -> None:
        self.setup_btn.setEnabled(not self._installing)
        self.setup_btn.setText(
            "Setting up converters…" if self._installing else "Set up converters"
        )
        self.setup_btn.setVisible(self._installing or bool(converters.missing_tools()))
        if self._settings_window is not None:
            self._settings_window.refresh()

    def set_up_converters(self) -> None:
        if self._installing:
            return
        missing = converters.missing_tools()
        if not missing:
            QMessageBox.information(self, "FileShelf", "All the converters are installed.")
            return
        names = "\n".join(f"  •  {t.name}" for t in missing)
        answer = QMessageBox.question(
            self,
            "Set up converters",
            f"FileShelf uses these free programs to convert files:\n\n{names}\n\n"
            "Download and install them now? This can take several minutes, and you may be "
            "asked for permission. Installing accepts each program's licence.",
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        self._installing = True
        self._update_setup_button()

        def work(errors: list[str]) -> None:
            try:
                for tool in missing:
                    try:
                        converters.install_tool(tool)
                    except converters.ConversionError as e:
                        errors.append(str(e))
            finally:
                self._installing = False

        self._start("Installing converters", work)

    def open_folder(self) -> None:
        system.open_path(storage.SHELF_DIR)

    def choose_location(self) -> None:
        if self.jobs:
            QMessageBox.information(self, "FileShelf", "Wait for the current job to finish first.")
            return
        picked = QFileDialog.getExistingDirectory(
            self, "Where should FileShelf keep its files?", str(storage.SHELF_DIR.parent)
        )
        if picked:
            self.move_to(Path(picked))

    def move_to(self, parent: Path) -> None:
        def work(errors: list[str]) -> None:
            errors += storage.move_shelf(parent, self.pending)

        self._start("Moving the shelf", work)

    def _set_glass(self, value: int) -> None:
        self._glass = value
        self._glass_settings.setValue('glass', value)
        alpha = 255 - round(value * 0.85)
        self.setStyleSheet(STYLE.replace('background: #171a1f;', f'background: rgba(23, 26, 31, {alpha});'))
        self.update()

    def paintEvent(self, e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(QColor("#3a404a"))
        p.setBrush(QColor(31, 35, 41, 255 - round(self._glass * 1.35)))
        radius = 16 if system.IS_MAC else 10
        p.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), radius, radius)

    # Drag the frameless window by its empty areas.
    def mousePressEvent(self, e) -> None:
        if e.button() == Qt.MouseButton.LeftButton:
            self._drag_origin = e.globalPosition().toPoint() - self.frameGeometry().topLeft()

    def mouseMoveEvent(self, e) -> None:
        if self._drag_origin is not None and e.buttons() & Qt.MouseButton.LeftButton:
            self.move(e.globalPosition().toPoint() - self._drag_origin)

    def mouseReleaseEvent(self, e) -> None:
        self._drag_origin = None

    # ---------------------------------------------------------- list contents

    def _icon_for(self, p: Path) -> QIcon:
        if p.is_file() and converters.ext_of(p) in THUMB_EXT:
            try:
                key = (str(p), p.stat().st_mtime)
            except OSError:
                key = None
            if key is not None:
                if key not in self._thumbs:
                    pix = QPixmap(str(p))
                    self._thumbs[key] = (
                        QIcon(pix.scaled(80, 80, Qt.AspectRatioMode.KeepAspectRatio,
                                         Qt.TransformationMode.SmoothTransformation))
                        if not pix.isNull()
                        else self.icons.icon(QFileInfo(str(p)))
                    )
                return self._thumbs[key]
        return self.icons.icon(QFileInfo(str(p)))

    def refresh(self) -> None:
        selected = {str(p) for p in self._selected()}
        self.list.clear()
        linked = storage.links()
        for p in storage.list_items(self.pending):
            link = p in linked
            item = QListWidgetItem(self._icon_for(p), f"{p.name}  ↗" if link else p.name)
            item.setData(PATH_ROLE, str(p))
            try:
                size = "folder" if p.is_dir() else human_size(p.stat().st_size)
            except OSError:
                size = "The original can't be found. Is its drive connected?"
                item.setForeground(QColor("#6b717a"))
            note = f"\nUsed from {p.parent}, so it takes no extra space" if link else ""
            item.setToolTip(f"{p.name}\n{size}{note}")
            self.list.addItem(item)
            if str(p) in selected:
                item.setSelected(True)
        self.list.viewport().update()

    def _selected(self) -> list[Path]:
        return [Path(i.data(PATH_ROLE)) for i in self.list.selectedItems()]

    # ---------------------------------------------------------- actions

    def _start(self, label: str, work: Callable[[list[str]], None]) -> None:
        job = Job(work)
        job.signals.finished.connect(self._job_done)
        self.jobs.add(job)
        self._busy_text = label
        self._busy_dots = 0
        self._tick_busy()
        self._busy_timer.start()
        self.pool.start(job)

    def _tick_busy(self) -> None:
        self._busy_dots = (self._busy_dots + 1) % 4
        self.status.setText(self._busy_text + "." * self._busy_dots)

    def _job_done(self, job: Job, errors: list[str]) -> None:
        self.jobs.discard(job)
        if self.watcher.directories() != [str(storage.SHELF_DIR)]:  # the shelf was moved
            self.watcher.removePaths(self.watcher.directories())
            self.watcher.addPath(str(storage.SHELF_DIR))
        self._update_setup_button()
        if not self.jobs:
            self._busy_timer.stop()
            self.status.setText("Done" if not errors else "Finished with problems")
            QTimer.singleShot(4000, lambda: self.jobs or self.status.setText(""))
        self.refresh()
        if errors:
            QMessageBox.warning(self, "FileShelf", "\n\n".join(errors))

    def add_files(self, paths: list[Path]) -> None:
        shelf = storage.SHELF_DIR.resolve()
        paths = [p for p in paths if p.exists() and p.resolve().parent != shelf]

        def work(errors: list[str]) -> None:
            for p in paths:
                try:
                    storage.add_to_shelf(p)
                except OSError as e:
                    errors.append(f"{p.name}: {e.strerror or e}")

        if paths:
            self._start(f"Adding {len(paths)} item(s)", work)

    def _ask_rate(self, paths: list[Path]) -> str | None:
        """Frames don't say how fast they play, so ask once for the whole batch."""
        folders = [p for p in paths if p.is_dir()]
        if not folders:
            return "24"
        rates = list(sequences.RATES)
        known = sequences.rate_in_name(folders[0]) or "24"
        rate, ok = QInputDialog.getItem(
            self, "Frame rate", "Frames per second:", rates, rates.index(known), False
        )
        return rate if ok else None

    def convert(self, paths: list[Path], target: str) -> None:
        rate = self._ask_rate(paths)
        if rate is None:
            return

        def work(errors: list[str]) -> None:
            for p in paths:
                try:
                    converters.convert(p, target, storage.SHELF_DIR, rate)
                except (converters.ConversionError, OSError) as e:
                    errors.append(f"{p.name}:\n{e}")

        self._start(f"Converting {len(paths)} file(s) to {converters.label(target)}", work)

    def delete(self, paths: list[Path]) -> None:
        failed = []
        for p in paths:
            if storage.is_link(p):
                storage.remove_link(p)  # the original stays where it is
                continue
            result = QFile.moveToTrash(str(p))
            ok = result[0] if isinstance(result, tuple) else bool(result)
            if not ok:
                failed.append(p.name)
        self.refresh()
        if failed:
            QMessageBox.warning(
                self, "FileShelf", f"Couldn't move to the {system.BIN_NAME}:\n" + "\n".join(failed)
            )

    def _on_dragged_out(self, paths: list[Path], action) -> None:
        if action == Qt.DropAction.IgnoreAction:
            return  # cancelled: keep everything
        kept = 0
        for p in paths:
            if storage.is_link(p):
                storage.remove_link(p)  # off the shelf; the original stays where it is
            elif not p.exists():
                continue  # moved away already
            elif converters.is_media(p):
                # Editing programs use clips from where they are. Deleting this one would
                # break the project it was just dropped into.
                kept += 1
            else:
                # Copied somewhere: hide now, delete once the other app has had time to read it.
                self.pending.add(p)
        self.refresh()
        if kept and not self.jobs:
            self.status.setText("Kept here in case an editor is using it")
            self.status.setToolTip("Delete it from the shelf when you've finished with it.")

    def _context_menu(self, pos) -> None:
        paths = self._selected()
        if not paths:
            return
        common = converters.targets_for(paths[0])
        for p in paths[1:]:
            allowed = set(converters.targets_for(p))
            common = [t for t in common if t in allowed]

        menu = QMenu(self)
        conv = menu.addMenu("Convert to")
        if common:
            for t in common:
                conv.addAction(converters.label(t, paths[0]), lambda t=t: self.convert(paths, t))
        else:
            conv.setEnabled(False)
        reason = converters.hint(paths[0])
        if reason:
            menu.addAction(reason).setEnabled(False)
        menu.addSeparator()
        if len(paths) == 1:
            menu.addAction("Open", lambda: system.open_path(paths[0]))
            menu.addAction("Show in folder", lambda: system.reveal(paths[0]))
        only_links = all(storage.is_link(p) for p in paths)
        menu.addAction(
            "Remove from shelf" if only_links else "Delete", lambda: self.delete(paths)
        )
        menu.exec(self.list.viewport().mapToGlobal(pos))
