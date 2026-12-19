"""Checks the whole backend on this computer: storage plus a real conversion with every tool.

Run with:  FileShelf.exe --self-test report.json
"""

from __future__ import annotations

import base64
import json
import math
import platform
import struct
import tempfile
import time
import wave
from pathlib import Path

import converters
import storage


# A two-frame red square, so the video check doesn't depend on any other step.
_CLIP = base64.b64decode(
    "R0lGODlhIAAgAPf/Mf0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0A"
    "AP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0A"
    "AP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0A"
    "AP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0A"
    "AP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0A"
    "AP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0A"
    "AP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0A"
    "AP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0A"
    "AP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0A"
    "AP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0A"
    "AP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0A"
    "AP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAP0AAAD/ACH/C05FVFNDQVBF"
    "Mi4wAwEAAAAh+QQEFAAfACwAAAAAIAAgAAAINQABCBxIsKDBgwgTKlzIsKHDhxAjSpxIsaLFixgzatzIsaPHjyBD"
    "ihxJsqTJkyhTqlzJUmRAACH5BAUUAP8ALB8AHwABAAEAAAgEAP8FBAA7"
)


def _samples(d: Path) -> list[tuple[Path, str]]:
    svg = d / "pictüre.svg"
    svg.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" width="64" height="64">'
        '<circle cx="32" cy="32" r="28" fill="red"/></svg>',
        encoding="utf-8",
    )
    sound = d / "söund.wav"
    with wave.open(str(sound), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(22050)
        w.writeframes(
            b"".join(struct.pack("<h", int(9000 * math.sin(i / 8))) for i in range(11025))
        )
    text = d / "nötes.md"
    text.write_text("# Héllo\n\nSome *text*.\n", encoding="utf-8")
    clip = d / "clïp.gif"
    clip.write_bytes(_CLIP)
    sheet = d / "shëet.csv"
    sheet.write_text("a,b\n1,2\n", encoding="utf-8")
    return [
        (svg, "png"),
        (svg, "gif"),
        (clip, "mp4"),
        (sound, "mp3"),
        (text, "docx"),
        (text, "pdf"),
        (sheet, "xlsx"),
    ]


def _check_storage(d: Path) -> None:
    f = d / "shelf check.txt"
    f.write_text("x", encoding="utf-8")
    storage.ensure_shelf()
    kept = storage.add_to_shelf(f)
    try:
        if kept not in storage.list_items(storage.PendingDeletes()):
            raise OSError("a stored file did not show up on the shelf")
    finally:
        kept.unlink(missing_ok=True)


def run(report: Path) -> int:
    results = []

    def step(name: str, fn) -> None:
        start = time.time()
        try:
            fn()
            error = None
        except Exception as e:  # noqa: BLE001 - every failure belongs in the report
            error = f"{type(e).__name__}: {e}"
        results.append({"step": name, "seconds": round(time.time() - start, 1), "error": error})

    with tempfile.TemporaryDirectory(prefix="fileshelf-test-") as tmp:
        d = Path(tmp)
        step("storage", lambda: _check_storage(d))
        for src, target in _samples(d):
            step(
                f"{src.suffix[1:]} -> {target}",
                lambda src=src, target=target: converters.convert(src, target, d),
            )
    ok = all(r["error"] is None for r in results)
    data = {
        "ok": ok,
        "system": f"{platform.platform()} {platform.machine()}",
        "data_folder": str(storage.DATA_DIR),
        "missing_tools": [t.name for t in converters.missing_tools()],
        "results": results,
    }
    report.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    return 0 if ok else 1
