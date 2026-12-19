"""Video and audio conversion that protects picture and sound quality.

1. If the new container can hold the existing streams, they are copied untouched.
2. Otherwise they're re-encoded at near-lossless settings, keeping bit depth, chroma
   detail, alpha, color tags, every audio track and timecode wherever the format can.
"""

from __future__ import annotations

import json
import re
import sys
from dataclasses import dataclass, replace
from functools import lru_cache
from pathlib import Path
from typing import Callable

from sequences import rate_name

# Menu entries that aren't just a file extension: name -> (file name suffix, extension)
EDIT_FORMATS = {"prores": ("_ProRes", "mov"), "dnxhr": ("_DNxHR", "mov")}
FRAME_FORMATS = {"dpx", "exr"}  # one file per frame, in a folder

_COPY_VIDEO = {
    "mp4": {"h264", "hevc", "av1"},
    "prores": {"prores"},
    "mov": {"h264", "hevc", "prores", "dnxhd", "mpeg4", "mjpeg", "mpeg2video"},
    "webm": {"vp8", "vp9", "av1"},
    "avi": {"mpeg4", "mjpeg"},
    # MKV accepts more than this, but not every player can read the rest back.
    "mkv": {"h264", "hevc", "av1", "vp8", "vp9", "prores", "mpeg4", "mpeg2video", "ffv1", "mjpeg"},
}
_COPY_AUDIO = {
    "mp4": {"aac", "ac3", "eac3", "alac", "mp3"},
    "mov": {"aac", "ac3", "eac3", "alac", "mp3"},
    "webm": {"opus", "vorbis"},
    "avi": {"mp3", "ac3", "pcm_s16le"},
    # audio-only files
    "mp3": {"mp3"},
    "m4a": {"aac", "alac"},
    "aac": {"aac"},
    "ogg": {"vorbis"},
    "opus": {"opus"},
    "flac": {"flac"},
}
_ENCODE_AUDIO = {
    "mp4": ["aac", "-b:a", "320k"],
    "webm": ["libopus", "-b:a", "256k"],
    "avi": ["pcm_s16le"],
    "mp3": ["libmp3lame", "-b:a", "320k"],
    "m4a": ["aac", "-b:a", "320k"],
    "aac": ["aac", "-b:a", "320k"],
    "ogg": ["libvorbis", "-q:a", "9"],
    "opus": ["libopus", "-b:a", "256k"],
    "flac": ["flac"],
}


class Unsuitable(Exception):
    """The target format can't hold this footage properly."""


AUDIO_TARGETS = {"mp3", "wav", "flac", "ogg", "m4a", "aac", "opus"}


@dataclass(frozen=True)
class Picture:
    codec: str
    pix_fmt: str
    depth: int
    chroma: str  # 420, 422 or 444
    rgb: bool
    alpha: bool
    full_range: bool
    interlaced: bool
    tags: dict[str, str]
    odd_size: bool
    fps: float
    height: int
    linear: bool = False  # scene-linear light, as in EXR files
    zscale: bool = True  # FFmpeg's accurate light converter, missing from some builds
    half_bits: bool = False  # 16-bit floats passed on as plain numbers, see half_feed


def probe(run: Callable[[list[str]], str], ffmpeg: str, src: Path) -> list[dict]:
    ffprobe = str(Path(ffmpeg).with_name("ffprobe" + Path(ffmpeg).suffix))
    return json.loads(run([ffprobe, "-v", "error", "-show_streams", "-of", "json", str(src)]))["streams"]


@lru_cache(maxsize=4)
def has_zscale(run: Callable[[list[str]], str], ffmpeg: str) -> bool:
    return " zscale " in run([ffmpeg, "-hide_banner", "-filters"])


# The light in a 16-bit float: sign, 5-bit exponent, 10-bit fraction.
_HALF = (
    "if(gte(V,32768),0,if(lt(V,1024),V/16777216,(1+mod(V,1024)/1024)*pow(2,floor(V/1024)-15)))"
)
_SRGB = "if(lte(L,0.0031308),12.92*L,1.055*pow(L,1/2.4)-0.055)"


def _unpack_half(curve: str, alpha: bool) -> str:
    planes = _geq(f"65535*min({curve},1)")
    if alpha:
        see = _HALF.replace("V", "alpha(X,Y)").replace(",", "\\,")
        planes += f":a=65535*min({see}\\,1)"
    return f"{planes},format=gbr{'a' if alpha else ''}p16le"


def exr_picture_to_png(stream: dict, half_bits: bool) -> str:
    """Filter for one EXR picture -> 16-bit sRGB."""
    alpha = describe(stream).alpha
    if half_bits:
        return _unpack_half(_SRGB.replace("L", _HALF), alpha)
    a = "a" if alpha else ""
    keep = ":a=alpha(X\\,Y)" if alpha else ""
    return f"format=gbr{a}pf32le," + _geq(_SRGB.replace("L", "max(V,0)")) + f"{keep},format=gbr{a}p16le"


def png_to_exr_picture(stream: dict) -> list[str]:
    """Arguments for a 16-bit sRGB picture -> linear EXR."""
    alpha = describe(stream).alpha
    a, keep = ("a", ":a=alpha(X\\,Y)") if alpha else ("", "")
    curve = _geq("if(lte(V,0.04045),V/12.92,pow((max(V,0)+0.055)/1.055,2.4))")
    return ["-vf", f"format=gbr{a}pf32le,{curve}{keep}", "-frames:v", "1",
            "-c:v", "exr", "-format", "half", "-compression", "zip16"]


def _from_linear(pic: Picture) -> str:
    """Linear light -> Rec.709 video.

    FFmpeg's "scale" isn't used: it crushes the shadows, and turns the 16-bit floats most
    EXR files have into coarse whole numbers even when it only changes the pixel format.
    """
    alpha = "a" if pic.alpha else ""
    if pic.half_bits:
        return _unpack_half(f"pow({_HALF},1/2.4)", pic.alpha)
    if pic.zscale:
        return (
            "setparams=color_trc=linear:color_primaries=bt709,"
            f"zscale=transferin=linear:transfer=bt709,format=gbr{alpha}pf32le"
        )
    keep = ":a=alpha(X\\,Y)" if pic.alpha else ""
    return f"format=gbr{alpha}pf32le," + _geq("pow(max(V,0),1/2.4)") + keep


def half_feed(stream: dict, inp: list[str], rate: str) -> tuple[list[str], list[str]] | None:
    """For FFmpeg without zscale: arguments for a first FFmpeg that only unpacks 16-bit
    float frames, and the input arguments for a second that reads them as plain numbers."""
    pix_fmt = stream.get("pix_fmt", "")
    if pix_fmt not in {"gbrpf16le", "gbrapf16le"}:
        return None
    size = f"{stream['width']}x{stream['height']}"
    unpack = [*inp, "-map", "0:v:0", "-f", "rawvideo", "-pix_fmt", pix_fmt, "-"]
    read = ["-f", "rawvideo", "-pixel_format", pix_fmt.replace("f16", "16"), "-video_size", size]
    return unpack, [*read, "-framerate", rate, "-i", "-"]


def _geq(formula: str) -> str:
    """One formula for each of red, green and blue; V is the pixel's value."""
    planes = (f"{p}=" + formula.replace("V", f"{p}(X,Y)") for p in "rgb")
    return "geq=" + ":".join(planes).replace(",", "\\,")


def _to_linear(pic: Picture) -> str:
    """Video -> linear light with Rec.709 primaries, which is what EXR readers assume.

    Needs float RGB. FFmpeg's "scale" isn't used: it clips HDR at SDR white and keeps only
    coarse steps in deep shadows. In HDR, 1.0 is 100 nits.
    """
    trc = pic.tags.get("color_transfer")
    if trc == "arib-std-b67":  # BT.2100 HLG on a 1000-nit display; zscale only approximates it
        steps = [
            _geq("if(lte(V,0.5),V*V/3,(exp((V-0.55991073)/0.17883277)+0.28466892)/12)"),
            _geq("10*V*pow(max(0.2627*r(X,Y)+0.678*g(X,Y)+0.0593*b(X,Y),0.000001),0.2)"),
        ]
    elif pic.zscale:
        curve = "smpte2084" if trc == "smpte2084" else "bt709"
        steps = [f"zscale=transferin={curve}:transfer=linear", "format=gbrapf32le" if pic.alpha else "format=gbrpf32le"]
    elif trc == "smpte2084":  # SMPTE ST 2084
        p = "pow(max(V,0),1/78.84375)"
        steps = [_geq(f"100*pow(max({p}-0.8359375,0)/(18.8515625-18.6875*{p}),1/0.1593017578125)")]
    else:
        steps = [_geq("pow(max(V,0),2.4)")]
    if pic.tags.get("color_primaries") == "bt2020":
        steps.append(
            "colorchannelmixer=rr=1.660491:rg=-0.587641:rb=-0.07285"
            ":gr=-0.12455:gg=1.1329:gb=-0.008349:br=-0.018151:bg=-0.100579:bb=1.11873"
        )
    return ",".join(steps)


def describe(s: dict) -> Picture:
    pf = s.get("pix_fmt", "yuv420p")
    rgb = bool(re.match(r"(gbr|rgb|bgr|argb|abgr|0rgb|0bgr|x2|pal8)", pf))
    m = re.search(r"(?:^p[024]|p|gray|x2rgb|x2bgr|y2)(9|10|12|14|16)(?:le|be)?$", pf)
    depth = int(m[1]) if m else 16 if re.search(r"(48|64|f16|f32)(le|be)?$", pf) else 8
    if rgb or "444" in pf or pf.startswith(("p4", "nv24")):
        chroma = "444"
    elif "422" in pf or pf.startswith(("p2", "nv16", "nv20", "y2")):
        chroma = "422"
    else:
        chroma = "420"
    fps = 25.0
    num, _, den = s.get("avg_frame_rate", "").partition("/")
    if num.isdigit() and den.isdigit() and int(num) and int(den):
        fps = int(num) / int(den)
    return Picture(
        codec=s.get("codec_name", ""),
        pix_fmt=pf,
        depth=depth,
        chroma=chroma,
        rgb=rgb,
        alpha=bool(re.match(r"(yuva|rgba|bgra|argb|abgr|gbrap|ya)", pf))
        or s.get("tags", {}).get("alpha_mode") == "1",
        full_range=not rgb and (s.get("color_range") == "pc" or pf.startswith("yuvj")),
        interlaced=s.get("field_order") in {"tt", "bb", "tb", "bt"},
        tags={
            k: s[k]
            for k in ("color_space", "color_primaries", "color_transfer")
            if s.get(k, "unknown") not in ("unknown", "reserved", "gbr")
        },
        odd_size=bool(s.get("width", 0) % 2 or s.get("height", 0) % 2),
        fps=fps,
        height=int(s.get("height", 0)),
    )


def _filters(pic: Picture, pix_fmt: str, limited: bool, even: bool, deinterlace: bool = False) -> list[str]:
    """Convert pixel format exactly once, with the color matrix and range spelled out."""
    if pic.linear:
        rgb_out = pix_fmt.startswith("gbr")
        out = "out_range=full" if rgb_out else "out_color_matrix=bt709:out_range=limited"
        return [
            "-vf",
            f"{_from_linear(pic)},setparams=color_trc=bt709:color_primaries=bt709,"
            f"scale=flags=lanczos+accurate_rnd+full_chroma_int:{out},"
            f"format={pix_fmt},setparams=color_trc=bt709:color_primaries=bt709"
            + ("" if rgb_out else ":colorspace=bt709"),
        ]
    to_full = pic.full_range and not limited
    same = pix_fmt == pic.pix_fmt and not (pic.full_range and limited)
    if same and not even and not (deinterlace and pic.interlaced):
        return []
    scale = ["flags=lanczos+accurate_rnd+full_chroma_int+full_chroma_inp", "interl=-1"]
    if even:
        scale += ["w=trunc(iw/2)*2", "h=trunc(ih/2)*2"]
    if pic.full_range:
        scale.append("in_range=full")
    scale.append(f"out_range={'full' if to_full else 'limited'}")
    chain = ["scale=" + ":".join(scale)]
    if pic.rgb:
        # FFmpeg would otherwise use the old SD matrix and shift every color.
        chain[0] += ":out_color_matrix=bt709"
    if pic.interlaced and deinterlace:
        chain.insert(0, "bwdif=mode=send_frame")
    chain.append(f"format={pix_fmt}")
    if pic.rgb:
        chain.append(
            "setparams=colorspace=bt709"
            f":color_primaries={pic.tags.get('color_primaries', 'bt709')}"
            f":color_trc={pic.tags.get('color_transfer', 'bt709')}"
        )
    return ["-vf", ",".join(chain)]


def _yuv(chroma: str, depth: int) -> str:
    return f"yuv{chroma}p" if depth == 8 else f"yuv{chroma}p{depth}le"


def _encode_video(pic: Picture, target: str) -> list[str]:
    """Near-lossless settings for each target."""
    rich = pic.chroma == "444" or pic.alpha
    if target in {"prores", "mov"}:
        fmt = "yuva444p10le" if pic.alpha else _yuv("444" if rich else "422", 10)
        args = ["-c:v", "prores_ks", "-profile:v", "4" if rich else "3", "-vendor", "apl0"]
        args += ["-bits_per_mb", "8000"]  # well above standard HQ: bigger, but cleaner
        if pic.alpha:
            args += ["-alpha_bits", "16"]
        if pic.interlaced:
            args += ["-flags", "+ildct"]
        return _filters(pic, fmt, True, False) + args
    if target == "dnxhr":
        if pic.interlaced:
            raise Unsuitable("DNxHR can't hold interlaced footage. Use ProRes instead.")
        fmt = _yuv("444" if rich else "422", 10)
        profile = "dnxhr_444" if rich else "dnxhr_hqx"
        return _filters(pic, fmt, True, False) + ["-c:v", "dnxhd", "-profile:v", profile]
    if target == "mkv":
        # FFV1 is mathematically lossless, in the source's own pixel format.
        pre = _filters(pic, "gbrp16le", False, False) if pic.linear else []
        return [*pre, "-c:v", "ffv1", "-level", "3", "-g", "1", "-slices", "16", "-slicecrc", "1"]
    if target == "mp4":
        chroma = "420" if pic.codec == "gif" else pic.chroma
        depth = 10 if pic.rgb and chroma == "444" else pic.depth  # RGB needs the extra room
        depth = 8 if depth == 8 else 10 if depth <= 10 else 12
        even = pic.odd_size and chroma != "444"
        if pic.interlaced or (depth == 8 and chroma == "420"):
            depth = min(depth, 10)
            args = ["-c:v", "libx264", "-preset", "slow", "-crf", "8"]
            if pic.interlaced:
                args += ["-flags", "+ildct+ilme"]
        else:
            args = ["-c:v", "libx265", "-preset", "medium", "-crf", "8", "-tag:v", "hvc1"]
            args += ["-x265-params", "log-level=error"]
        return _filters(pic, _yuv(chroma, depth), pic.rgb, even) + args
    if target == "webm":
        depth = 8 if pic.depth == 8 and not pic.rgb else 10 if pic.depth <= 10 else 12
        fmt = "yuva420p" if pic.alpha else _yuv(pic.chroma, depth)
        args = ["-c:v", "libvpx-vp9", "-crf", "10", "-b:v", "0", "-deadline", "good"]
        return _filters(pic, fmt, pic.rgb, False, True) + [*args, "-cpu-used", "2", "-row-mt", "1"]
    # avi: an old 8-bit format, kept for old software
    return _filters(pic, "yuv420p", True, pic.odd_size, True) + ["-c:v", "mpeg4", "-q:v", "1"]


def _mac_prores_12bit(pic: Picture) -> list[str]:
    """Apple's own encoder, on Macs only, is the one that takes more than 10 bits."""
    return [
        *_filters(pic, "ayuv64le", True, False),
        "-c:v", "prores_videotoolbox", "-profile:v", "xq",
    ]


def _frames(pic: Picture, inp: list[str], index: int, audio: list[dict], target: str, dst: Path,
            name: str) -> list[str]:
    """One DPX or EXR file per frame, with each sound track as a WAV beside them."""
    chain = []
    if pic.linear:
        if target == "dpx":
            chain = [_filters(pic, "gbrp12le", False, False)[1]]
    else:
        guess = "bt709" if pic.height >= 720 else "smpte170m"
        tags = {
            "colorspace": None if pic.rgb else pic.tags.get("color_space", guess),
            "color_primaries": pic.tags.get("color_primaries", "bt709"),
            "color_trc": pic.tags.get("color_transfer", "bt709"),
        }
        chain = ["setparams=" + ":".join(f"{k}={v}" for k, v in tags.items() if v)]
        scale = "scale=flags=lanczos+accurate_rnd+full_chroma_int+full_chroma_inp:interl=-1:out_range=full"
        if target == "exr":
            chain += [scale, "format=" + ("gbrapf32le" if pic.alpha else "gbrpf32le"), _to_linear(pic)]
        else:
            # DPX keeps the code values as they are, with at least the source's bits.
            bits = "gbrp10le" if pic.depth == 8 else "gbrp12le" if pic.depth <= 12 else "rgb48be"
            chain += [scale, f"format={bits}"]
    if target == "exr":
        chain.append("format=" + ("gbrapf32le" if pic.alpha else "gbrpf32le"))
        codec = ["-c:v", "exr", "-format", "half", "-compression", "zip16"]
    else:
        codec = ["-c:v", "dpx"]
    safe = str(dst / name).replace("%", "%%")
    args = [*inp, "-map", f"0:{index}", "-vf", ",".join(chain), *codec]
    args += ["-fps_mode", "passthrough", "-start_number", "1", f"{safe}.%06d.{target}"]
    for i, s in enumerate(audio):
        track = f"_{i + 1}" if len(audio) > 1 else ""
        args += ["-map", f"0:{s['index']}", *_encode_audio(s, "wav", 0), str(dst / f"{name}{track}.wav")]
    return args


def stamp_dnxhr(run: Callable[[list[str]], str], ffmpeg: str, file: Path, color_space: str | None) -> None:
    """FFmpeg labels every DNxHR frame Rec.709. Write the footage's real matrix instead,
    or HDR colors are decoded wrongly."""
    code = {"bt709": 0, "bt2020nc": 1, "bt2020c": 2}.get(color_space or "", 3)
    ffprobe = str(Path(ffmpeg).with_name("ffprobe" + Path(ffmpeg).suffix))
    packets = json.loads(
        run([ffprobe, "-v", "error", "-select_streams", "v:0", "-show_entries", "packet=pos",
             "-of", "json", str(file)])
    )["packets"]
    with open(file, "r+b") as f:
        for p in packets:
            start = int(p["pos"])
            f.seek(start)
            header = f.read(0x2D)
            if header[:4] != b"\x00\x00\x02\x80":
                raise Unsuitable("The DNxHR file came out in an unexpected form.")
            f.seek(start + 0x2C)
            f.write(bytes([(header[0x2C] & ~0x06) | (code << 1)]))


def frames_folder(name: str, target: str, fps: float) -> str:
    return f"{name}_{target.upper()}_{rate_name(fps)}fps"


def _encode_audio(s: dict, target: str, index: int) -> list[str]:
    codec, fmt = s.get("codec_name", ""), s.get("sample_fmt", "")
    container = EDIT_FORMATS[target][1] if target in EDIT_FORMATS else target
    if container == "mkv" or codec in _COPY_AUDIO.get(container, ()):
        choice = ["copy"]
    elif container in {"wav", "mov"}:
        # Uncompressed, never with fewer bits than the source.
        if codec.startswith("pcm_f") or (codec.startswith("pcm_") and fmt.startswith("s32")
                                         and s.get("bits_per_raw_sample", "24") == "32"):
            choice = ["pcm_f32le" if codec.startswith("pcm_f") else "pcm_s32le"]
        else:
            lossless_16 = fmt.startswith(("s16", "u8"))
            choice = ["pcm_s16le" if lossless_16 else "pcm_s24le"]
    else:
        choice = _ENCODE_AUDIO[container]
    out = [f"-c:a:{index}", choice[0]]
    for flag, value in zip(choice[1::2], choice[2::2]):
        out += [f"{flag}:{index}", value]
    return out


def commands(
    streams: list[dict],
    src: Path,
    target: str,
    dst: Path,
    inp: list[str] | None = None,
    linear: bool = False,
    zscale: bool = True,
    half_bits: bool = False,
) -> list[list[str]]:
    """FFmpeg arguments to try in order: an untouched copy first if possible, then an encode."""
    audio = [s for s in streams if s.get("codec_type") == "audio"]
    video = [
        s
        for s in streams
        if s.get("codec_type") == "video" and not s.get("disposition", {}).get("attached_pic")
    ]
    inp = inp or ["-i", str(src)]
    if target in AUDIO_TARGETS:
        if not audio:
            return []
        start = [*inp, "-map", "0:a:0", "-vn"]
        tries = [[*start, *_encode_audio(audio[0], target, 0), str(dst)]]
        if target == "ogg":  # Homebrew's FFmpeg has no Vorbis encoder; Ogg can hold Opus too
            tries.append([*start, "-c:a", "libopus", "-b:a", "256k", str(dst)])
        return tries

    if not video:
        return []
    pic = replace(describe(video[0]), linear=linear, zscale=zscale, half_bits=half_bits)
    if target == "gif":
        fps = min(25.0, pic.fps)
        graph = (
            f"{'bwdif=mode=send_frame,' if pic.interlaced else ''}fps={fps:.3f},split[a][b];[a]palettegen=stats_mode=full[p];"
            "[b][p]paletteuse=dither=sierra2_4a"
        )
        return [[*inp, "-map", f"0:{video[0]['index']}", "-vf", graph, "-loop", "0", str(dst)]]

    if pic.alpha and pic.codec in {"vp8", "vp9"}:  # FFmpeg's own decoder drops the alpha
        inp = ["-c:v", "libvpx-vp9" if pic.codec == "vp9" else "libvpx", *inp]
    if target in FRAME_FORMATS:
        return [_frames(pic, inp, video[0]["index"], audio, target, dst, src.stem)]
    maps = ["-map", f"0:{video[0]['index']}", "-map", "0:a?"]
    sound: list[str] = []
    for i, s in enumerate(audio):
        sound += _encode_audio(s, target, i)
    tail = ["-movflags", "+faststart"] if dst.suffix in {".mp4", ".mov"} else []

    tries = []
    if pic.codec in _COPY_VIDEO.get(target, ()):
        tag = ["-tag:v", "hvc1"] if pic.codec == "hevc" and target in {"mp4", "mov"} else []
        tries.append([*inp, *maps, "-c:v", "copy", *tag, *sound, *tail, str(dst)])
    if sys.platform == "darwin" and target in {"prores", "mov"} and pic.depth > 10 and not pic.interlaced:
        tries.append([*inp, *maps, *_mac_prores_12bit(pic), *sound, *tail, str(dst)])
    tries.append([*inp, *maps, *_encode_video(pic, target), *sound, *tail, str(dst)])
    return tries
