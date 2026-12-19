"""Camera raw, decoded by the camera makers' own free command-line tools.

Nobody else's software can decode these formats properly, and the makers don't allow
their decoders to be bundled, so the tools have to be installed separately.

  R3D       REDline, part of RED's REDCINE-X PRO
  ARRIRAW   art-cmd, ARRI's Reference Tool CMD
  BRAW      Blackmagic offers no command-line tool, only a developer kit
"""

from __future__ import annotations

import glob
import os
import re
import shutil
from pathlib import Path
from typing import Callable

import system

Run = Callable[[list[str]], str]


class RawToolMissing(Exception):
    pass


_PF = os.environ.get("ProgramFiles", r"C:\Program Files")
_PLACES = {
    "REDline": [
        rf"{_PF}\REDCINE-X*\REDline.exe",
        rf"{_PF}\REDCINE-X*\*\REDline.exe",
        "/Applications/REDCINE-X*/REDline",
        "/Applications/REDCINE-X*/Contents/MacOS/REDline",
        "/Applications/REDCINE-X*/*.app/Contents/MacOS/REDline",
    ],
    "art-cmd": [
        rf"{_PF}\ARRI\**\art-cmd.exe",
        rf"{_PF}\art-cmd*\**\art-cmd.exe",
        # Never search all of Applications: that takes minutes.
        "/Applications/art-cmd",
        "/Applications/art-cmd*/**/art-cmd",
        "/Applications/ARRI*/**/art-cmd",
        str(Path.home() / "Downloads" / "art-cmd*" / "**" / "art-cmd.exe"),
    ],
}
_GET = {
    "REDline": "R3D files need RED's free REDCINE-X PRO.\nInstall it from red.com/downloads, then try again.",
    "art-cmd": (
        "ARRIRAW files need ARRI's free Reference Tool CMD (art-cmd).\n"
        "Download it from arri.com and put it in "
        + ("Applications" if system.IS_MAC else r"C:\Program Files\ARRI")
        + ", then try again."
    ),
}
BRAW_HINT = "Blackmagic RAW: export it from DaVinci Resolve (free), then drop the result here"


def find(tool: str) -> str:
    found = shutil.which(tool, path=system.tool_path())
    if found:
        return found
    for pattern in _PLACES[tool]:
        if os.path.isabs(pattern):
            matches = sorted(filter(os.path.isfile, glob.glob(pattern, recursive=True)))
            if matches:
                return matches[-1]
    raise RawToolMissing(_GET[tool])


def red_to_frames(run: Run, src: Path, out: Path, kind: str) -> Path:
    """Decode an R3D clip at full quality into DPX or EXR frames; returns their folder."""
    number = {"dpx": "0", "exr": "2"}[kind]
    run([find("REDline"), "--i", str(src), "--outDir", str(out), "--o", "frames",
         "--format", number, "--res", "1"])
    first = next(iter(sorted(out.rglob(f"*.{kind}"))), None)
    if first is None:
        raise RawToolMissing("REDline finished but didn't produce any frames.")
    return first.parent


def red_rate(run: Run, src: Path) -> float | None:
    """Frame rate from the clip's own metadata."""
    info = run([find("REDline"), "--i", str(src), "--printMeta", "1"])
    m = re.search(r"(?im)^.*\b(?:fps|frame ?rate)\b[^0-9\n]*([\d.]+)", info)
    return float(m[1]) if m and float(m[1]) > 0 else None


def arri_to_prores(run: Run, src: Path, out: Path) -> Path:
    """Develop ARRIRAW to ProRes 4444 XQ in the camera's own LogC, ready for grading."""
    dst = out / f"{src.stem}.mxf"
    run([find("art-cmd"), "process", "--input", str(src), "--video-codec", "prores4444xq",
         "--output", str(dst)])
    if not dst.exists():
        raise RawToolMissing("art-cmd finished but didn't produce a file.")
    return dst
