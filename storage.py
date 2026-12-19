"""What's on the shelf, and where it's kept.

Small files are copied into the shelf folder. Big ones are *linked*: the shelf remembers
where the original is and uses it from there, so footage doesn't fill the disk twice.
FileShelf never moves, changes or deletes a linked original.

A file dragged out with a *copy* (e.g. into a browser or chat app) is hidden at once but
only deleted a few minutes later, because the receiving app may still be reading it.
"""

from __future__ import annotations

import errno
import json
import os
import shutil
import tempfile
import time
from pathlib import Path

from converters import DATA_DIR, WORK_PREFIX, unique_path

DEFAULT_SHELF = DATA_DIR / "shelf"
SHELF_DIR = DEFAULT_SHELF
PENDING_FILE = DATA_DIR / "pending_delete.json"
LINKS_FILE = DATA_DIR / "links.json"
CONFIG_FILE = DATA_DIR / "config.json"
DELETE_DELAY_S = 10 * 60
LINK_FROM_BYTES = 100 * 1024 * 1024
SPARE_BYTES = 500 * 1024 * 1024  # never fill a disk to the last byte


def _read(file: Path) -> dict:
    try:
        data = json.loads(file.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write(file: Path, data: dict) -> None:
    file.parent.mkdir(parents=True, exist_ok=True)
    temp = file.with_suffix(".tmp")
    temp.write_text(json.dumps(data, indent=1), encoding="utf-8")
    os.replace(temp, file)


def ensure_shelf() -> None:
    SHELF_DIR.mkdir(parents=True, exist_ok=True)


def clean_leftovers() -> None:
    """Remove half-done conversions from a crash or power cut."""
    for p in SHELF_DIR.glob(WORK_PREFIX + "*"):
        shutil.rmtree(p, ignore_errors=True)


def size_of(p: Path, stop_at: int | None = None) -> int:
    if not p.is_dir():
        return p.stat().st_size
    total = 0
    for root, _, files in os.walk(p):
        for name in files:
            try:
                total += os.stat(os.path.join(root, name)).st_size
            except OSError:
                continue
        if stop_at is not None and total >= stop_at:
            break
    return total


def _inside(p: Path, folder: Path) -> bool:
    try:
        return p.resolve().is_relative_to(folder.resolve())
    except OSError:
        return False


# ---------------------------------------------------------------- links


def is_link(p: Path) -> bool:
    return str(p) in _read(LINKS_FILE)


def links() -> dict[Path, float]:
    return {Path(k): float(v) for k, v in _read(LINKS_FILE).items()}


def remove_link(p: Path) -> None:
    """Take a linked file off the shelf. The original is not touched."""
    data = _read(LINKS_FILE)
    if data.pop(str(p), None) is not None:
        _write(LINKS_FILE, data)


def _should_link(src: Path) -> bool:
    if _inside(src, Path(tempfile.gettempdir())):
        return False  # may vanish at any moment, so it has to be copied
    return size_of(src, LINK_FROM_BYTES) >= LINK_FROM_BYTES


def add_to_shelf(src: Path) -> Path:
    """Put a file or folder on the shelf; returns where the shelf will use it from."""
    if _should_link(src):
        data = _read(LINKS_FILE)
        data[str(src)] = time.time()
        _write(LINKS_FILE, data)
        return src

    size = size_of(src)
    if size + SPARE_BYTES > shutil.disk_usage(SHELF_DIR).free:
        raise OSError(errno.ENOSPC, "not enough free space on the shelf's disk")
    dest = unique_path(SHELF_DIR, src.name)
    try:
        if src.is_dir():
            shutil.copytree(src, dest)
        else:
            shutil.copy2(src, dest)
    except OSError:
        # Never leave half a file on the shelf.
        if dest.is_dir():
            shutil.rmtree(dest, ignore_errors=True)
        else:
            dest.unlink(missing_ok=True)
        raise
    return dest


# ---------------------------------------------------------------- deleting after use


class PendingDeletes:
    def __init__(self) -> None:
        self._items = {k: float(v) for k, v in _read(PENDING_FILE).items()}

    def __contains__(self, p: Path) -> bool:
        return str(p) in self._items

    def add(self, p: Path) -> None:
        if p.parent != SHELF_DIR or is_link(p):
            raise ValueError(f"refusing to delete something outside the shelf: {p}")
        self._items[str(p)] = time.time()
        _write(PENDING_FILE, self._items)

    def purge(self, max_age_s: float = DELETE_DELAY_S) -> None:
        now = time.time()
        changed = False
        for key, when in list(self._items.items()):
            if now - when < max_age_s:
                continue
            p = Path(key)
            if p.parent == SHELF_DIR:  # anything else is not ours to delete
                try:
                    if p.is_dir():
                        shutil.rmtree(p)
                    elif p.exists():
                        p.unlink()
                except OSError:
                    continue  # still in use; try again next time
            del self._items[key]
            changed = True
        if changed:
            _write(PENDING_FILE, self._items)


def _added_time(p: Path) -> float:
    try:
        st = p.stat()
    except OSError:
        return 0.0
    return getattr(st, "st_birthtime", st.st_ctime)


def list_items(pending: PendingDeletes) -> list[Path]:
    """Everything on the shelf, newest first. Linked items are listed by their own path."""
    items = {
        p: _added_time(p)
        for p in SHELF_DIR.iterdir()
        if not p.name.startswith(".") and p not in pending
    }
    items.update(links())
    return sorted(items, key=items.__getitem__, reverse=True)


# ---------------------------------------------------------------- where the shelf lives


def _load_location() -> None:
    global SHELF_DIR
    saved = _read(CONFIG_FILE).get("shelf_dir")
    if saved and Path(saved).is_dir():  # e.g. an unplugged drive: use the usual folder for now
        SHELF_DIR = Path(saved)


def move_shelf(parent: Path, pending: PendingDeletes) -> list[str]:
    """Keep the shelf in parent/FileShelf from now on, taking its files along."""
    global SHELF_DIR
    old = SHELF_DIR
    new = parent / "FileShelf"
    if new == old:
        return []
    if _inside(new, old):
        raise OSError("the new folder can't be inside the current shelf")
    pending.purge(0)
    new.mkdir(parents=True, exist_ok=True)
    if size_of(old) + SPARE_BYTES > shutil.disk_usage(new).free and old.drive != new.drive:
        raise OSError(errno.ENOSPC, "not enough free space there")
    _write(CONFIG_FILE, {**_read(CONFIG_FILE), "shelf_dir": str(new)})
    SHELF_DIR = new
    errors = []
    for p in list(old.iterdir()):
        if p.name.startswith("."):
            continue
        try:
            shutil.move(str(p), str(unique_path(new, p.name)))
        except OSError as e:
            errors.append(f"{p.name} is still in {old}: {e}")
    return errors


_load_location()
