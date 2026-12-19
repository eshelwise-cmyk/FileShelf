"""Finds numbered frames (shot.0001.dpx, shot.0002.dpx, ...) in a folder."""

from __future__ import annotations

import os
import re
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

FRAME_TYPES = ("exr", "dpx", "tif", "tiff", "png", "jpg", "jpeg", "ari", "arx")
_FRAME = re.compile(r"^(.*?)(\d+)\.(" + "|".join(FRAME_TYPES) + r")$", re.IGNORECASE)

# Broadcast rates aren't whole numbers; these are their exact values.
RATES = {
    "23.976": "24000/1001",
    "24": "24",
    "25": "25",
    "29.97": "30000/1001",
    "30": "30",
    "48": "48",
    "50": "50",
    "59.94": "60000/1001",
    "60": "60",
}


@dataclass(frozen=True)
class Sequence:
    folder: Path
    prefix: str
    digits: int
    ext: str  # as written in the file names
    first: int
    last: int
    count: int

    @property
    def kind(self) -> str:
        return self.ext.lower()

    @property
    def missing(self) -> int:
        return self.last - self.first + 1 - self.count

    def frame(self, number: int) -> Path:
        return self.folder / f"{self.prefix}{number:0{self.digits}d}.{self.ext}"

    @property
    def pattern(self) -> str:
        safe = str(self.folder / self.prefix).replace("%", "%%")
        return f"{safe}%0{self.digits}d.{self.ext}"


def find(folder: Path) -> Sequence | None:
    groups: dict[tuple[str, int, str], list[int]] = defaultdict(list)
    try:
        with os.scandir(folder) as entries:
            for e in entries:
                m = _FRAME.match(e.name)
                if m and not e.name.startswith("."):
                    groups[m[1], len(m[2]), m[3]].append(int(m[2]))
    except OSError:
        return None
    if not groups:
        return None
    (prefix, digits, ext), numbers = max(groups.items(), key=lambda g: len(g[1]))
    if len(numbers) < 2:
        return None
    return Sequence(folder, prefix, digits, ext, min(numbers), max(numbers), len(numbers))


def rate_name(fps: float) -> str:
    """The usual name for a frame rate: 23.976023 -> 23.976"""
    for name, exact in RATES.items():
        top, _, bottom = exact.partition("/")
        if abs(fps - int(top) / int(bottom or 1)) < 0.005:
            return name
    return f"{fps:.3f}".rstrip("0").rstrip(".")


def rate_in_name(folder: Path) -> str | None:
    """FileShelf puts the rate in the folder name when it exports frames."""
    m = re.search(r"_([\d.]+)fps", folder.name)
    return m[1] if m and m[1] in RATES else None
