"""Turns a file into another format by handing it to the right command-line tool.

Images -> ImageMagick, video/audio -> FFmpeg, office documents -> LibreOffice,
text/markup -> Pandoc. Each tool is looked up on PATH first, then in its usual
install folder, so a freshly installed tool works without restarting Windows.
"""

from __future__ import annotations

import glob
import hashlib
import json
import tarfile
import os
import platform
import re
import shutil
import subprocess
import tempfile
import threading
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Callable

import media
import raw
import sequences
import system

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


# Everything the app stores lives in the user's own folder, because the app itself may
# sit somewhere read-only. FILESHELF_HOME overrides it (used for testing).
DATA_DIR = Path(os.environ.get("FILESHELF_HOME") or Path.home() / ".fileshelf")
WORK_PREFIX = ".working-"  # hidden folders on the shelf where conversions are made


class ConversionError(Exception):
    pass


class ToolMissing(ConversionError):
    pass


# ---------------------------------------------------------------- tools

_LOCAL = os.environ.get("LOCALAPPDATA", "")
_PF = os.environ.get("ProgramFiles", r"C:\Program Files")
_PF86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")


@dataclass(frozen=True)
class Tool:
    name: str
    exe: str
    winget_id: str
    brew: tuple[str, ...]
    fallbacks: tuple[str, ...]


TOOLS: dict[str, Tool] = {
    "magick": Tool(
        "ImageMagick",
        "magick",
        "ImageMagick.ImageMagick",
        ("imagemagick",),
        (rf"{_PF}\ImageMagick-*\magick.exe",),
    ),
    "ffmpeg": Tool(
        "FFmpeg",
        "ffmpeg",
        "Gyan.FFmpeg",
        ("ffmpeg",),
        (
            rf"{_LOCAL}\Microsoft\WinGet\Links\ffmpeg.exe",
            rf"{_LOCAL}\Microsoft\WinGet\Packages\Gyan.FFmpeg*\*\bin\ffmpeg.exe",
            rf"{_PF}\ffmpeg\bin\ffmpeg.exe",
        ),
    ),
    "pandoc": Tool(
        "Pandoc",
        "pandoc",
        "JohnMacFarlane.Pandoc",
        ("pandoc",),
        (
            rf"{_LOCAL}\Pandoc\pandoc.exe",
            rf"{_PF}\Pandoc\pandoc.exe",
            str(DATA_DIR / "tools" / "pandoc*" / "bin" / "pandoc"),
        ),
    ),
    "soffice": Tool(
        "LibreOffice",
        "soffice",
        "TheDocumentFoundation.LibreOffice",
        ("--cask", "libreoffice"),
        (
            rf"{_PF}\LibreOffice\program\soffice.exe",
            rf"{_PF86}\LibreOffice\program\soffice.exe",
            "/Applications/LibreOffice.app/Contents/MacOS/soffice",
            str(Path.home() / "Applications/LibreOffice.app/Contents/MacOS/soffice"),
        ),
    ),
}


def find_tool(key: str) -> str:
    tool = TOOLS[key]
    if system.IS_MAC and key in {"magick", "ffmpeg"}:
        managed = DATA_DIR / "tools" / "media-env" / "bin" / tool.exe
        if managed.is_file() and os.access(managed, os.X_OK):
            if key != "ffmpeg" or (managed.parent / "ffprobe").is_file():
                return str(managed)
        if os.environ.get("FILESHELF_TEST_MANAGED_CONVERTERS") == "1":
            raise ToolMissing(f"{tool.name} is not installed in FileShelf's private environment.")
    found = shutil.which(tool.exe, path=system.tool_path())
    if found:
        return found
    for pattern in tool.fallbacks:
        matches = sorted(glob.glob(pattern))
        if matches:
            return matches[-1]
    raise ToolMissing(
        f"{tool.name} is not installed.\nClick \"Set up converters\" on the shelf to add it."
    )


def missing_tools() -> list[Tool]:
    out = []
    for key, tool in TOOLS.items():
        try:
            find_tool(key)
        except ToolMissing:
            out.append(tool)
    return out


def _install_command(tool: Tool) -> list[str]:
    if system.IS_MAC:
        brew = shutil.which("brew", path=system.tool_path())
        if not brew:
            raise ConversionError(
                "FileShelf uses Homebrew to install converters on a Mac.\n"
                "Follow the one-line install at brew.sh, then try again."
            )
        return [brew, "install", *tool.brew]
    winget = shutil.which("winget") or rf"{_LOCAL}\Microsoft\WindowsApps\winget.exe"
    if not os.path.lexists(winget):
        raise ConversionError(
            "Windows' package manager (winget) is missing.\n"
            'Get "App Installer" from the Microsoft Store, then try again.'
        )
    return [
        winget, "install", "--id", tool.winget_id, "-e", "--source", "winget",
        "--silent", "--disable-interactivity",
        "--accept-source-agreements", "--accept-package-agreements",
    ]


# Homebrew can't supply Pandoc on Intel Macs, so use Pandoc's own download there.
_PANDOC_URL = "https://github.com/jgm/pandoc/releases/download/3.15/pandoc-3.15-x86_64-macOS.zip"
_PANDOC_SHA256 = "90e0c66d00fb4dd2333c11d26498f57093548a68e58a1d0f5ffe874dd8624ca8"


def _install_pandoc_intel_mac() -> None:
    tools = DATA_DIR / "tools"
    tools.mkdir(parents=True, exist_ok=True)
    package = tools / "pandoc.zip"
    try:
        _run(["/usr/bin/curl", "--fail", "--silent", "--show-error", "--location",
              "--proto", "=https", "--output", str(package), _PANDOC_URL])
        if hashlib.sha256(package.read_bytes()).hexdigest() != _PANDOC_SHA256:
            raise ConversionError("The Pandoc download was damaged, so it wasn't used. Try again.")
        _run(["/usr/bin/ditto", "-x", "-k", str(package), str(tools)])
    finally:
        package.unlink(missing_ok=True)


# macOS media converters use conda-forge's prebuilt native packages rather than
# unsupported Homebrew source builds. Nothing is added to PATH or the user's shell.
_MAMBA_API = "https://api.anaconda.org/package/conda-forge/micromamba"
_CONDA_CHANNEL = "https://conda.anaconda.org/conda-forge"
_MEDIA_PACKAGES = {"magick": "imagemagick", "ffmpeg": "ffmpeg=*=gpl_*"}
_MEDIA_INSTALL_LOCK = threading.Lock()


def _curl_download(url: str, destination: Path) -> None:
    _run(["/usr/bin/curl", "--fail", "--silent", "--show-error", "--location",
          "--proto", "=https", "--proto-redir", "=https", "--retry", "2",
          "--connect-timeout", "30", "--output", str(destination), url])


def _micromamba(tools: Path) -> Path:
    executable = tools / "micromamba"
    if executable.is_file() and os.access(executable, os.X_OK):
        return executable
    arch = {"x86_64": "osx-64", "arm64": "osx-arm64"}.get(platform.machine())
    if not arch:
        raise ConversionError("This Mac architecture is not supported by the converter installer.")
    with tempfile.TemporaryDirectory(prefix="mamba-", dir=tools) as tmp:
        tmp = Path(tmp)
        metadata = tmp / "metadata.json"
        _curl_download(_MAMBA_API, metadata)
        records = json.loads(metadata.read_text()).get("files", [])
        candidates = [
            entry for entry in records
            if re.fullmatch(arch + r"/micromamba-[A-Za-z0-9_.-]+\.tar\.bz2", entry.get("basename", ""))
            and "main" in entry.get("labels", [])
            and re.fullmatch(r"[0-9a-fA-F]{64}", entry.get("sha256") or "")
        ]
        if not candidates:
            raise ConversionError("The official micromamba package or SHA-256 checksum is unavailable.")
        selected = max(candidates, key=lambda entry: entry.get("upload_time", ""))
        archive = tmp / "micromamba.tar.bz2"
        _curl_download(_CONDA_CHANNEL + "/" + selected["basename"], archive)
        with archive.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        if digest != selected["sha256"].lower():
            raise ConversionError("The micromamba download failed its checksum check.")
        # Extract just the regular binary, never unpack arbitrary archive paths.
        with tarfile.open(archive, "r:bz2") as package:
            member = package.getmember("bin/micromamba")
            if not member.isfile():
                raise ConversionError("Invalid micromamba package.")
            source = package.extractfile(member)
            with source, (tmp / "micromamba").open("wb") as dest:
                shutil.copyfileobj(source, dest)
        candidate = tmp / "micromamba"
        candidate.chmod(0o755)
        _run([str(candidate), "--version"])
        candidate.replace(executable)
    return executable


def _install_mac_media(tool: Tool) -> None:
    with _MEDIA_INSTALL_LOCK:
        tools = DATA_DIR / "tools"
        tools.mkdir(parents=True, exist_ok=True)
        mamba = _micromamba(tools)
        prefix = tools / "media-env"
        operation = "install" if (prefix / "conda-meta" / "history").is_file() else "create"
        # Install both missing media tools in one transaction to avoid repeated solves.
        keys = [key for key in _MEDIA_PACKAGES if TOOLS[key] in missing_tools()]
        if not keys:
            return
        _run([str(mamba), "--no-rc", "--root-prefix", str(tools / "mamba-root"),
              operation, "--yes", "--prefix", str(prefix), "--override-channels",
              "--channel", _CONDA_CHANNEL, *[_MEDIA_PACKAGES[key] for key in keys]])
        for key in keys:
            path = prefix / "bin" / TOOLS[key].exe
            _run([str(path), "-version"])
            if key == "ffmpeg":
                _run([str(path.with_name("ffprobe")), "-version"])


def install_tool(tool: Tool) -> None:
    """Install a missing converter from its supported package source."""
    if tool not in missing_tools():
        return
    error = ""
    try:
        if system.IS_MAC and tool.exe in _MEDIA_PACKAGES:
            _install_mac_media(tool)
        elif tool.exe == "pandoc" and system.IS_MAC and platform.machine() == "x86_64":
            _install_pandoc_intel_mac()
        else:
            command = _install_command(tool)
            error = _run(command).strip()[-300:]  # shown only if it can't be found afterwards
    except (ConversionError, OSError, ValueError, KeyError, tarfile.TarError) as e:
        error = str(e)
    if tool in missing_tools():  # "already installed" can be reported as a failure too
        raise ConversionError(f"{tool.name} could not be installed.\n{error}".strip())


def _run(
    args: list[str], extra_env: dict[str, str] | None = None, cwd: Path | None = None
) -> str:
    try:
        proc = subprocess.run(
            args,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=NO_WINDOW,
            env={**os.environ, "PATH": system.tool_path(), **(extra_env or {})},
            cwd=cwd,
        )
    except OSError as e:
        raise ConversionError(f"Could not start {Path(args[0]).name}: {e}") from e
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip().splitlines()
        tail = "\n".join(detail[-6:]) or f"exit code {proc.returncode}"
        raise ConversionError(f"{Path(args[0]).stem} failed:\n{tail}")
    return proc.stdout


# ---------------------------------------------------------------- formats

_ALIASES = {
    "jpeg": "jpg",
    "tif": "tiff",
    "htm": "html",
    "markdown": "md",
    "aif": "aiff",
    "mpeg": "mpg",
    "heif": "heic",
}


def ext_of(path: Path) -> str:
    e = path.suffix.lower().lstrip(".")
    return _ALIASES.get(e, e)


IMAGE_IN = {"png", "jpg", "webp", "gif", "bmp", "tiff", "ico", "heic", "avif", "svg", "psd", "tga", "exr", "dpx"}
IMAGE_OUT = ["png", "jpg", "webp", "gif", "bmp", "tiff", "ico", "avif", "pdf", "exr", "dpx"]

VIDEO_IN = {"mp4", "mkv", "mov", "webm", "avi", "wmv", "flv", "m4v", "mpg", "3gp", "ts", "mxf", "mts", "m2ts"}
VIDEO_OUT = ["prores", "dnxhr", "mp4", "mkv", "mov", "webm", "avi", "gif", "dpx", "exr", "mp3", "wav", "flac", "ogg", "m4a"]
SEQUENCE_OUT = ["prores", "dnxhr", "mp4", "mkv", "dpx", "exr"]
RAW_OUT = ["prores", "dnxhr", "mp4", "mkv", "dpx", "exr"]
ANIM_IN = {"gif"}
ANIM_OUT = ["mp4", "webm"]
AUDIO_IN = {"mp3", "wav", "flac", "ogg", "m4a", "aac", "wma", "opus", "aiff"}
AUDIO_OUT = ["mp3", "wav", "flac", "ogg", "m4a", "aac", "opus"]
WRITER_IN = {"doc", "docx", "odt", "rtf", "wpd"}
WRITER_OUT = ["pdf", "docx", "odt", "rtf", "txt", "html"]
CALC_IN = {"xls", "xlsx", "ods", "csv"}
CALC_OUT = ["xlsx", "ods", "csv", "pdf", "html"]
IMPRESS_IN = {"ppt", "pptx", "odp"}
IMPRESS_OUT = ["pdf", "pptx", "odp"]

PANDOC_READERS = {
    "md": "markdown",
    "html": "html",
    "txt": "markdown",
    "rst": "rst",
    "epub": "epub",
    "tex": "latex",
    "org": "org",
    "docx": "docx",
    "odt": "odt",
}
PANDOC_WRITERS = {
    "md": "gfm",
    "html": "html",
    "docx": "docx",
    "odt": "odt",
    "epub": "epub",
    "rst": "rst",
    "txt": "plain",
    "tex": "latex",
}
MARKUP_PDF_IN = {"md", "html", "txt", "rst", "epub", "tex", "org"}


# ---------------------------------------------------------------- converters
# Each takes (source file, target extension, empty output folder) and writes
# its result(s) into that folder.


@lru_cache(maxsize=4)
def _magick_has_exr(magick: str) -> bool:
    return re.search(r"^\s*EXR\*?\s+\S+\s+rw", _run([magick, "-list", "format"]), re.M) is not None


def _exr_picture(src: Path, target: str, out: Path) -> None:
    """EXR through FFmpeg, for ImageMagick builds without it, such as Homebrew's."""
    exe = find_tool("ffmpeg")
    step = out.parent / "step"
    step.mkdir()
    png = step / "picture.png"
    if ext_of(src) != "exr":
        _run([find_tool("magick"), _plain_source(src, target, out), "-colorspace", "sRGB",
              "-depth", "16", "PNG48:picture.png" if ext_of(src) == "jpg" else "PNG64:picture.png"], cwd=step)
        stream = media.probe(_run, exe, png)[0]
        _run_tries(exe, [["-i", str(png), *media.png_to_exr_picture(stream), "-update", "1",
                          str(step / "picture.exr")]])
        (step / "picture.exr").rename(out / f"{src.stem}.exr")
        return
    exr = shutil.copyfile(src, step / "picture.exr")
    stream = media.probe(_run, exe, exr)[0]
    fed = media.half_feed(stream, ["-i", str(exr)], "1")
    feeder, inp = fed or (None, ["-i", str(exr)])
    look = media.exr_picture_to_png(stream, fed is not None)
    _run_tries(exe, [[*inp, "-vf", look, "-frames:v", "1", "-update", "1", str(png)]], feeder)
    named = step / f"{src.stem}.png"
    png.rename(named)
    _magick(named, target, out)


def _plain_source(src: Path, target: str, out: Path) -> str:
    source = str(src)
    if "%" in source:  # ImageMagick can read "%d" as a frame number here too
        source = str(shutil.copyfile(src, out.parent / f"source{src.suffix}"))
        if "%" in source:
            source = os.path.relpath(source, out)
    if ext_of(src) in {"gif", "webp"} and target not in {"gif", "webp"}:
        source += "[0]"  # first frame only, not one file per frame
    return source


def _magick(src: Path, target: str, out: Path) -> None:
    if "exr" in {ext_of(src), target} and not _magick_has_exr(find_tool("magick")):
        _exr_picture(src, target, out)
        return
    source = _plain_source(src, target, out)
    opts: list[str] = []
    if ext_of(src) == "exr":  # linear light; everything else here is display-ready sRGB
        opts += ["-set", "colorspace", "RGB", "-colorspace", "sRGB"]
    elif target == "exr":
        opts += ["-colorspace", "RGB"]
    if target == "dpx":
        opts += ["-depth", "16"]
    elif target == "exr":
        opts += ["-compress", "Zip"]  # lossless
    if target in {"jpg", "bmp"}:
        opts += ["-background", "white", "-alpha", "remove", "-alpha", "off"]
    if target == "jpg":
        opts += ["-quality", "98", "-sampling-factor", "4:4:4"]
    elif target == "webp":
        opts += ["-define", "webp:lossless=true", "-define", "webp:exact=true"]
    elif target == "avif":
        opts += ["-quality", "95", "-define", "heic:chroma=444"]
    elif target in {"tiff", "pdf"}:
        opts += ["-compress", "Zip"]  # lossless
    elif target == "ico":
        opts += ["-resize", "256x256>", "-define", "icon:auto-resize=256,128,64,48,32,16"]
    # ImageMagick reads "%d" in an output path as a page number, so give it a plain name.
    _run([find_tool("magick"), source, *opts, f"result.{target}"], cwd=out)
    for p in out.glob("result*"):  # several, if a PDF had several pages
        p.rename(out / (src.stem + p.name.removeprefix("result")))


def _run_fed(feeder: list[str], args: list[str]) -> None:
    """Run two programs, the first one's output going straight into the second."""
    env = {**os.environ, "PATH": system.tool_path()}
    with subprocess.Popen(
        feeder, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
        creationflags=NO_WINDOW, env=env,
    ) as first:
        second = subprocess.run(
            args, stdin=first.stdout, capture_output=True, creationflags=NO_WINDOW, env=env
        )
        first.stdout.close()  # if the second stopped early, the first stops too
    if second.returncode or first.returncode:
        detail = second.stderr.decode("utf-8", "replace").strip().splitlines()[-6:]
        raise ConversionError("ffmpeg failed:\n" + ("\n".join(detail) or "couldn't read the frames"))


def _run_tries(exe: str, tries: list[list[str]], feeder: list[str] | None = None) -> None:
    start = [exe, "-hide_banner", "-loglevel", "error"]
    for i, args in enumerate(tries):
        try:
            if feeder:
                _run_fed([*start, *feeder], [*start, "-y", *args])
            else:
                _run([*start, "-y", *args])
            return
        except ConversionError:
            if i == len(tries) - 1:
                raise


def _ffmpeg(src: Path, target: str, out: Path) -> None:
    exe = find_tool("ffmpeg")
    streams = media.probe(_run, exe, src)
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    if ext_of(src) == "mxf" and video and video.get("codec_name", "unknown") == "unknown":
        _arri(src, target, out)  # ARRIRAW recorded inside an MXF file
        return
    _video(exe, streams, src, target, out, src.stem)


def _video(
    exe: str,
    streams: list[dict],
    src: Path,
    target: str,
    out: Path,
    name: str,
    inp: list[str] | None = None,
    linear: bool = False,
    fps: float | None = None,
) -> None:
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    if target in media.FRAME_FORMATS and video:
        dst = out / media.frames_folder(name, target, fps or media.describe(video).fps)
        dst.mkdir()
    else:
        suffix, ext = media.EDIT_FORMATS.get(target, ("", target))
        dst = out / f"{name}{suffix}.{ext}"
    inp = inp or ["-i", str(src)]
    zscale = media.has_zscale(_run, exe)
    feeder = None
    if linear and video and not zscale:
        rate = inp[inp.index("-framerate") + 1] if "-framerate" in inp else str(fps or 24)
        fed = media.half_feed(video, inp, rate)
        if fed:
            feeder, inp = fed
    try:
        tries = media.commands(streams, src.with_name(f"{name}.x"), target, dst, inp, linear,
                               zscale, feeder is not None)
    except media.Unsuitable as e:
        raise ConversionError(str(e)) from e
    if not tries:
        raise ConversionError(
            "This video has no sound to extract."
            if target in media.AUDIO_TARGETS
            else "This file has no video in it."
        )
    _run_tries(exe, tries, feeder)
    if target == "dnxhr":
        tags = media.describe(video).tags
        space = "bt709" if linear or media.describe(video).rgb else tags.get("color_space")
        try:
            media.stamp_dnxhr(_run, exe, dst, space)
        except media.Unsuitable as e:
            raise ConversionError(str(e)) from e


def _sequence(src: Path, target: str, out: Path, rate: str = "24", name: str | None = None) -> None:
    """A folder of numbered frames -> video, or frames of another kind."""
    seq = sequences.find(src)
    if seq is None:
        raise ConversionError("There are no numbered frames in this folder.")
    if seq.kind in {"ari", "arx"}:
        _arri(src, target, out)
        return
    if seq.missing:
        raise ConversionError(
            f"{seq.missing} frame(s) are missing between {seq.first} and {seq.last}. "
            "Add them or split the folder, so the timing stays right."
        )
    exe = find_tool("ffmpeg")
    exact = sequences.RATES.get(rate, rate)
    top, _, bottom = exact.partition("/")
    streams = media.probe(_run, exe, seq.frame(seq.first))
    inp = ["-framerate", exact, "-start_number", str(seq.first), "-i", seq.pattern]
    name = name or re.sub(r"_(DPX|EXR)_[\d.]+fps$", "", src.name)
    _video(exe, streams, src, target, out, name, inp, seq.kind == "exr", float(top) / float(bottom or 1))


def _raw_work(out: Path) -> tempfile.TemporaryDirectory:
    return tempfile.TemporaryDirectory(prefix=WORK_PREFIX, dir=out.parent)


def _red(src: Path, target: str, out: Path) -> None:
    try:
        with _raw_work(out) as tmp:
            fps = raw.red_rate(_run, src)
            if fps is None:
                raise ConversionError("Couldn't read this clip's frame rate, so it wasn't converted.")
            frames = raw.red_to_frames(_run, src, Path(tmp), "exr" if target == "exr" else "dpx")
            rate = sequences.rate_name(fps)
            if target in media.FRAME_FORMATS:
                shutil.move(str(frames), str(out / media.frames_folder(src.stem, target, fps)))
            else:
                _sequence(frames, target, out, rate, src.stem)
    except raw.RawToolMissing as e:
        raise ConversionError(str(e)) from e


def _arri(src: Path, target: str, out: Path) -> None:
    try:
        with _raw_work(out) as tmp:
            developed = raw.arri_to_prores(_run, src, Path(tmp))
            exe = find_tool("ffmpeg")
            _video(exe, media.probe(_run, exe, developed), developed, target, out, src.stem)
    except raw.RawToolMissing as e:
        raise ConversionError(str(e)) from e


_LO_FILTERS = {
    "txt": "txt:Text (encoded):UTF8",
    "csv": "csv:Text - txt - csv (StarCalc):44,34,76",
}
# By default LibreOffice squashes and shrinks the pictures in PDFs. Keep them as they are.
_PDF_OPTIONS = (
    '{"UseLosslessCompression":{"type":"boolean","value":"true"},'
    '"ReduceImageResolution":{"type":"boolean","value":"false"}}'
)


def _lo_filter(src: Path, target: str) -> str:
    if target != "pdf":
        return _LO_FILTERS.get(target, target)
    ext = ext_of(src)
    app = "calc" if ext in CALC_IN else "impress" if ext in IMPRESS_IN else "writer"
    return f"pdf:{app}_pdf_Export:{_PDF_OPTIONS}"


# FileShelf's own LibreOffice profile, so an open LibreOffice window doesn't clash.
# Only one conversion may use it at a time.
LO_PROFILE = DATA_DIR / "lo-profile"
_lo_lock = threading.Lock()
# LibreOffice asks the default printer for its details on every run, which stalls for
# about 50 seconds if that's a network printer that doesn't answer. Skip it.
_LO_ENV = {"SAL_DISABLE_PRINTERLIST": "1", "SAL_DISABLE_DEFAULTPRINTER": "1"}


def _run_soffice(args: list[str]) -> None:
    exe = find_tool("soffice")
    with _lo_lock:
        _run(
            [exe, f"-env:UserInstallation={LO_PROFILE.as_uri()}", "--headless", "--norestore", *args],
            _LO_ENV,
        )


def _soffice(src: Path, target: str, out: Path) -> None:
    _run_soffice(
        ["--convert-to", _lo_filter(src, target), "--outdir", str(out), str(src)]
    )


def _pandoc(src: Path, target: str, out: Path) -> None:
    _run(
        [
            find_tool("pandoc"),
            str(src),
            "-f",
            PANDOC_READERS[ext_of(src)],
            "-t",
            PANDOC_WRITERS[target],
            "--standalone",
            "--metadata",
            f"pagetitle={src.stem}",
            "-o",
            str(out / f"{src.stem}.{target}"),
        ]
    )


def _markup_to_pdf(src: Path, target: str, out: Path) -> None:
    # Pandoc alone needs LaTeX for PDF, so go via a .docx and let LibreOffice print it.
    with tempfile.TemporaryDirectory(prefix="fileshelf-mid-") as mid:
        mid_dir = Path(mid)
        _pandoc(src, "docx", mid_dir)
        _soffice(mid_dir / f"{src.stem}.docx", "pdf", out)


Converter = Callable[[Path, str, Path], None]

# Order matters: the first entry that offers a target wins it.
HANDLERS: list[tuple[set[str], list[str], Converter]] = [
    (IMAGE_IN, IMAGE_OUT, _magick),
    (ANIM_IN, ANIM_OUT, _ffmpeg),
    (VIDEO_IN, VIDEO_OUT, _ffmpeg),
    (AUDIO_IN, AUDIO_OUT, _ffmpeg),
    ({"r3d"}, RAW_OUT, _red),
    ({"ari", "arx"}, RAW_OUT, _arri),
    (WRITER_IN, WRITER_OUT, _soffice),
    (CALC_IN, CALC_OUT, _soffice),
    (IMPRESS_IN, IMPRESS_OUT, _soffice),
    (set(PANDOC_READERS), list(PANDOC_WRITERS), _pandoc),
    (MARKUP_PDF_IN, ["pdf"], _markup_to_pdf),
]


def _plan(src: Path) -> dict[str, Converter]:
    if src.is_dir():
        seq = sequences.find(src)
        return {t: _sequence for t in SEQUENCE_OUT if seq and t != seq.kind}
    if not src.is_file():
        return {}
    ext = ext_of(src)
    plan: dict[str, Converter] = {}
    for sources, targets, fn in HANDLERS:
        if ext in sources:
            for t in targets:
                if t != ext and t not in plan:
                    plan[t] = fn
    return plan


_LABELS = {
    "prores": "MOV: ProRes (editing and grading)",
    "dnxhr": "MOV: DNxHR (editing and grading)",
    "dpx": "DPX frames",
    "exr": "EXR frames (linear light)",
    "gif": "GIF (256 colors)",
}


def label(target: str, src: Path | None = None) -> str:
    if src is not None and ext_of(src) in IMAGE_IN and target in {"exr", "dpx"}:
        return target.upper()
    return _LABELS.get(target, target.upper())


def hint(src: Path) -> str | None:
    """Why a file can't be converted, when there's something useful to say."""
    return raw.BRAW_HINT if ext_of(src) == "braw" else None


def is_media(p: Path) -> bool:
    """Files an editing program may keep using from where they are."""
    return p.is_dir() or ext_of(p) in VIDEO_IN | AUDIO_IN | {"exr", "dpx", "r3d", "ari", "arx", "braw"}


def targets_for(src: Path) -> list[str]:
    return list(_plan(src))


def unique_path(directory: Path, name: str) -> Path:
    candidate = directory / name
    stem, suffix = Path(name).stem, Path(name).suffix
    n = 2
    while candidate.exists():
        candidate = directory / f"{stem} ({n}){suffix}"
        n += 1
    return candidate


def convert(src: Path, target: str, dest_dir: Path, rate: str = "24") -> list[Path]:
    """Convert src to target format; results are moved into dest_dir and returned.

    rate is the frame rate to use for a folder of frames.
    """
    fn = _plan(src).get(target)
    if fn is None:
        raise ConversionError(f"Can't convert .{ext_of(src)} to .{target}.")
    # Made on the destination's own disk, so big results are never copied across drives.
    with tempfile.TemporaryDirectory(prefix=WORK_PREFIX, dir=dest_dir, ignore_cleanup_errors=True) as tmp:
        out = Path(tmp) / "out"
        out.mkdir()
        if src.is_dir():
            _sequence(src, target, out, rate)
        else:
            fn(src, target, out)
        produced = sorted(p for p in out.iterdir())
        if not produced:
            raise ConversionError(f"No output was produced for {src.name}.")
        results = []
        for p in produced:
            final = unique_path(dest_dir, p.name)
            shutil.move(str(p), str(final))
            results.append(final)
        return results
