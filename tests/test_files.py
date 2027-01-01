"""Linked originals, shelf location, frame sequences, EXR/DPX color, timecode and camera raw."""

import array
import importlib
import json
import math
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import traceback
from pathlib import Path

tmp = Path(tempfile.mkdtemp(prefix="fs-files-")).resolve()
os.environ["FILESHELF_HOME"] = str(tmp / "home")
# Keep test shelf data isolated while sharing the real, already-installed tools.
installed = Path.home() / ".fileshelf" / "tools"
if installed.is_dir() and sys.platform != "win32":
    (tmp / "home").mkdir()
    (tmp / "home" / "tools").symlink_to(installed)

(tmp / "system temp").mkdir()
tempfile.tempdir = str(tmp / "system temp")  # so the test's own files don't count as temporary
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

import converters as c
import media
import raw
import sequences
import shelf_window
import storage

app = QApplication([])
fails = []
ff, im = c.find_tool("ffmpeg"), c.find_tool("magick")


def check(name, ok, info=""):
    print("ok  " if ok else "FAIL", name, info, flush=True)
    if not ok:
        fails.append(name)


def run(*a):
    r = subprocess.run([str(x) for x in a], capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode:
        raise RuntimeError(r.stderr[-900:])
    return r.stdout + r.stderr


def wait(cond, secs=60):
    end = time.time() + secs
    while time.time() < end and not cond():
        app.processEvents()
        time.sleep(0.005)
    return cond()


def video(p):
    return next(s for s in media.probe(c._run, ff, p) if s["codec_type"] == "video")


def psnr(a, b, fmt):
    g = f"[0:v]settb=1/24,setpts=N,format={fmt}[a];[1:v]settb=1/24,setpts=N,format={fmt}[b];[a][b]psnr"
    return float(re.findall(r"average:(\S+)", run(ff, "-hide_banner", "-i", a, "-i", b, "-lavfi", g, "-f", "null", "-"))[-1])


def section(name, fn):
    print(f"\n== {name}", flush=True)
    began = time.time()
    try:
        fn()
    except Exception as e:
        where = traceback.extract_tb(e.__traceback__)[-1]
        check(f"{name} ran", False, f"{type(e).__name__} at line {where.lineno}: {e}".replace("\n", " | "))
    print(f"note: {name} took {time.time() - began:.0f}s", flush=True)


# ---------------------------------------------------------------- linked originals

footage = tmp / "my footage"
footage.mkdir()
big = footage / "big clip.mov"
with open(big, "wb") as f:
    f.write(b"original")
    f.truncate(101 * 1024 * 1024)
small = footage / "notes.txt"
small.write_text("hello")


def intact():
    return big.exists() and big.stat().st_size == 101 * 1024 * 1024 and big.read_bytes()[:8] == b"original"


class FakeDrag:
    offered = None
    answer = Qt.DropAction.CopyAction

    def __init__(self, parent): ...
    def setMimeData(self, m): ...
    def setPixmap(self, p): ...

    def exec(self, actions, default=None):
        FakeDrag.offered = actions
        return FakeDrag.answer


def linking():
    w = shelf_window.ShelfWindow()
    shelf_window.QDrag = FakeDrag
    names = lambda: [w.list.item(i).data(shelf_window.PATH_ROLE) for i in range(w.list.count())]

    def select(path):
        for i in range(w.list.count()):
            w.list.item(i).setSelected(w.list.item(i).data(shelf_window.PATH_ROLE) == str(path))

    w.add_files([big, small])
    wait(lambda: not w.jobs)
    check("big file is linked, small one copied", str(big) in names() and str(storage.SHELF_DIR / "notes.txt") in names())
    check("linking takes no disk space", storage.size_of(storage.SHELF_DIR) < 1000)
    w.add_files([big])
    wait(lambda: not w.jobs)
    check("linking twice lists it once", names().count(str(big)) == 1)

    select(big)
    w.list.startDrag(None)
    check("dragging an original only offers Copy, never Move", FakeDrag.offered == Qt.DropAction.CopyAction, FakeDrag.offered)
    check("it leaves the shelf after the drag", str(big) not in names() and intact())
    w.pending.purge(0)
    check("original survives the delayed delete", intact())

    w.add_files([big])
    wait(lambda: not w.jobs)
    FakeDrag.answer = Qt.DropAction.IgnoreAction
    select(big)
    w.list.startDrag(None)
    check("cancelled drag keeps it", str(big) in names() and intact())
    for i in range(w.list.count()):
        w.list.item(i).setSelected(True)
    FakeDrag.answer = Qt.DropAction.CopyAction
    w.list.startDrag(None)
    check("mixed selection only offers Copy", FakeDrag.offered == Qt.DropAction.CopyAction and intact())

    w.add_files([big])
    wait(lambda: not w.jobs)
    w.delete([big])
    check("Delete on a linked file only unlinks it", str(big) not in names() and intact())
    w.add_files([big])
    wait(lambda: not w.jobs)
    for bad in (big, small):
        try:
            w.pending.add(bad)
            check("refuses to schedule outside files for deletion", False)
        except ValueError:
            check("refuses to schedule outside files for deletion", True)
    storage.PENDING_FILE.write_text(json.dumps({str(big): 0, str(small): 0}))
    storage.PendingDeletes().purge(0)
    check("even a damaged to-delete list can't remove outside files", intact() and small.exists())

    # a converted clip dropped into an editor must not vanish from under the project
    clip, text = storage.SHELF_DIR / "made.mov", storage.SHELF_DIR / "made.txt"
    clip.write_text("x")
    text.write_text("x")
    w.refresh()
    w._on_dragged_out([clip, text], Qt.DropAction.CopyAction)
    check("media copied into an app stays; other files leave", clip.exists() and clip not in w.pending and text in w.pending)

    hidden = footage / "elsewhere.mov"
    big.rename(hidden)
    w.refresh()
    check("a disconnected original stays listed", str(big) in names())
    hidden.rename(big)

    # moving the shelf
    other = tmp / "other drive"
    other.mkdir()
    w.move_to(other)
    wait(lambda: not w.jobs)
    check("shelf moves with its files", storage.SHELF_DIR == other / "FileShelf" and (other / "FileShelf" / "made.mov").exists())
    check("originals don't move with it", intact() and str(big) in names())
    (storage.SHELF_DIR / "later.txt").write_text("x")
    check("new location is watched", wait(lambda: any("later.txt" in n for n in names()), 5))
    importlib.reload(storage)
    check("new location is remembered", storage.SHELF_DIR == other / "FileShelf")
    (other / "FileShelf").rename(other / "unplugged")
    importlib.reload(storage)
    check("unplugged drive falls back", storage.SHELF_DIR == storage.DEFAULT_SHELF)
    (other / "unplugged").rename(other / "FileShelf")
    importlib.reload(storage)
    w.close()


section("linked originals and shelf location", linking)

# ---------------------------------------------------------------- frames

# Fixed colors, from near black to near white. FFmpeg picks random ones otherwise.
PIC = ("gradients=s=960x540:d=0.5:r=24000/1001:n=6:speed=0.02:seed=7:c0=0x020203:c1=0x0c0807:c2=0x2a5a38:c3=0xb05a30:c4=0x4a62c0:c5=0xf0ece4,format=gbrp,noise=alls=5:allf=t,"
       "scale=1280:720:flags=bicubic,format=gbrp16le")
out = tmp / "out 100%d"  # a percent sign must not confuse the frame numbering
out.mkdir()
src12 = out / "shot.mov.mkv"


def frames():
    run(ff, "-y", "-f", "lavfi", "-i", PIC, "-f", "lavfi", "-i", "sine=d=0.5:r=48000", "-vf", "format=gbrp12le",
        "-c:v", "ffv1", "-c:a", "pcm_s24le", src12)
    folder = c.convert(src12, "dpx", out)[0]
    seq = sequences.find(folder)
    check("video -> DPX frames", seq and seq.count == 12 and "23.976fps" in folder.name, folder.name)
    check("sound saved beside them", any(p.suffix == ".wav" for p in folder.iterdir()))
    back = c.convert(folder, "mkv", out, sequences.rate_in_name(folder))[0]
    check("12-bit DPX is bit-for-bit exact", psnr(src12, back, "gbrp12le") == float("inf"), video(back)["pix_fmt"])
    check("exact frame rate kept", video(back)["r_frame_rate"] == "24000/1001", video(back)["r_frame_rate"])
    for t in ("prores", "dnxhr", "mp4"):
        d = c.convert(folder, t, out, "23.976")[0]
        q = psnr(src12, d, "gbrp16le")
        # MP4 is a delivery format: film grain costs it a little more than the others.
        check(f"DPX frames -> {t}", q > {"mp4": 42}.get(t, 48), f"{q:.1f} dB {video(d)['pix_fmt']}")
    gap = folder / "shot.mov.000005.dpx"
    gap.unlink()
    try:
        c.convert(folder, "mkv", out)
        check("missing frame is reported", False)
    except c.ConversionError as e:
        check("missing frame is reported", "1 frame(s) are missing" in str(e), str(e))


section("DPX frames", frames)


def linear():
    yuv = out / "graded.mov"
    run(ff, "-y", "-i", src12, "-vf", "scale=out_color_matrix=bt709:flags=accurate_rnd,format=yuv422p10le,setparams=colorspace=bt709:color_primaries=bt709:color_trc=bt709:range=tv",
        "-c:v", "prores_ks", "-profile:v", "3", "-an", yuv)
    real = media.has_zscale
    zscale = [False] + ([True] if real(c._run, ff) else [])
    tones = {  # the hard cases: deep shadows and pure colors
        "dark": "c0=0x000040:c1=0x000000:c2=0x300000:c3=0x002000:c4=0x100018:c5=0x060606",
        "vivid": "c0=0xff0000:c1=0x0000ff:c2=0x00ff00:c3=0xff00ff:c4=0x00ffff:c5=0xffff00",
        "graded": None,
    }
    for name, colors in tones.items():
        clip = yuv
        if colors:
            clip = out / f"{name}.mov"
            run(ff, "-y", "-f", "lavfi", "-i", f"gradients=s=1280x720:d=0.2:r=24000/1001:n=6:seed=3:{colors}",
                "-vf", "scale=out_color_matrix=bt709:flags=accurate_rnd,format=yuv422p10le,setparams=colorspace=bt709:color_primaries=bt709:color_trc=bt709:range=tv",
                "-c:v", "prores_ks", "-profile:v", "3", clip)
        for way in zscale:
            media.has_zscale = lambda *a, way=way: way
            folder = c.convert(clip, "exr", out)[0]
            q = psnr(clip, c.convert(folder, "mkv", out, "23.976")[0], "gbrp16le")
            check(f"video -> EXR -> video, {name}, zscale {way}", q > 60, f"{q:.1f} dB")
            # 32-bit float EXRs, and ones with transparency, take other routes
            if name == "graded":
                seq = sequences.find(folder)
                deep = out / f"deep_{way}"
                deep.mkdir()
                str_ = lambda p: str(p).replace("%", "%%")
                run(ff, "-y", "-i", clip, "-vf", "scale=flags=lanczos+accurate_rnd+full_chroma_int+full_chroma_inp:out_range=full,format=gbrpf32le,"
                    "geq=r=pow(max(r(X\\,Y)\\,0)\\,2.4):g=pow(max(g(X\\,Y)\\,0)\\,2.4):b=pow(max(b(X\\,Y)\\,0)\\,2.4)", "-c:v", "exr", "-format", "float", str_(deep) + "/f.%04d.exr")
                q = psnr(clip, c.convert(deep, "mkv", out, "23.976")[0], "gbrp16le")
                check(f"32-bit EXR -> video, zscale {way}", q > 60, f"{q:.1f} dB")
                clear = out / f"clear_{way}"
                clear.mkdir()
                run(ff, "-y", "-start_number", seq.first, "-i", seq.pattern, "-frames:v", "3", "-vf", "format=gbrapf32le,colorchannelmixer=aa=0.5", "-c:v", "exr", "-format", "half", str_(clear) + "/c.%04d.exr")
                mov = c.convert(clear, "prores", out, "24")[0]
                r = subprocess.run([ff, "-v", "error", "-i", str(mov), "-vf", "alphaextract,format=gray16le", "-frames:v", "1", "-f", "rawvideo", "-"], capture_output=True).stdout
                a = array.array("H", r[:400])[50] / 65535 if len(r) >= 400 else -1
                check(f"EXR transparency kept, zscale {way}", abs(a - 0.5) < 0.01, f"{a:.3f}, want 0.5")
    media.has_zscale = real
    grey = out / "grey.mkv"
    run(ff, "-y", "-f", "lavfi", "-i", "color=gray:s=1280x720:d=0.1:r=24", "-vf", "format=gbrp12le,lutrgb=r=2048:g=2048:b=2048", "-c:v", "ffv1", grey)
    f = sequences.find(c.convert(grey, "exr", out)[0])

    def pixel(p):
        """Red, green and blue exactly as stored, without any conversion by FFmpeg."""
        v = video(p)
        half = "f16" in v["pix_fmt"]
        r = subprocess.run([ff, "-v", "error", "-i", str(p), "-frames:v", "1", "-f", "rawvideo", "-"], capture_output=True)
        plane = v["width"] * v["height"]
        if len(r.stdout) < plane * 3 * (2 if half else 4):
            raise RuntimeError(f"FFmpeg can't read {Path(p).name}: {r.stderr.decode(errors='replace')[-600:]}")
        nums = struct.unpack_from(f"<{plane * 3}{'e' if half else 'f'}", r.stdout)
        return [nums[2 * plane + 50], nums[50], nums[plane + 50]]

    def value(p):
        return pixel(p)[1]

    check("EXR video frames hold linear light", abs(value(f.frame(f.first)) - 0.5**2.4) < 0.002, f"{value(f.frame(f.first)):.4f}, want {0.5**2.4:.4f}")
    hdr = out / "hdr.mov"  # a PQ value of about 1000 nits, ten times SDR white
    run(ff, "-y", "-f", "lavfi", "-i", "color=gray:s=1280x720:d=0.1:r=24", "-vf",
        "format=gbrp12le,lutrgb=r=3079:g=3079:b=3079,scale=out_color_matrix=bt2020nc:out_range=limited,format=yuv422p10le,"
        "setparams=colorspace=bt2020nc:color_primaries=bt2020:color_trc=smpte2084", "-c:v", "prores_ks", "-profile:v", "3", hdr)
    # Each HDR curve, through zscale (if this FFmpeg has it) and through the spelled-out formulas.
    hlg = out / "hlg.mov"
    run(ff, "-y", "-f", "lavfi", "-i", "color=gray:s=1280x720:d=0.1:r=24", "-vf",
        "format=gbrp12le,lutrgb=r=3500:g=2600:b=1200,scale=out_color_matrix=bt2020nc:out_range=limited,format=yuv422p10le,"
        "setparams=colorspace=bt2020nc:color_primaries=bt2020:color_trc=arib-std-b67", "-c:v", "prores_ks", "-profile:v", "3", hlg)
    ways = [False] + ([True] if real(c._run, ff) else [])
    print("note: zscale in this FFmpeg:", len(ways) == 2)
    got = {}
    pq = out / "pq.mov"  # the same colors as the HLG clip
    run(ff, "-y", "-i", hlg, "-vf", "setparams=color_trc=smpte2084", "-c:v", "prores_ks", "-profile:v", "3", "-color_trc", "smpte2084", pq)
    for clip in (hdr, pq, hlg):
        for way in ways:
            media.has_zscale = lambda *a, way=way: way
            f = sequences.find(c.convert(clip, "exr", out)[0])
            got[clip, way] = pixel(f.frame(f.first))
            shutil.rmtree(f.folder)
    media.has_zscale = real
    check("HDR highlights aren't clipped", all(9.7 < v < 10.3 for v in got[hdr, False]), f"{got[hdr, False]}, want 10")
    # BT.2100 worked out in Python, apart from the code being tested.
    codes = [3500 / 4095, 2600 / 4095, 1200 / 4095]
    scene = [v * v / 3 if v <= 0.5 else (math.exp((v - 0.55991073) / 0.17883277) + 0.28466892) / 12 for v in codes]
    bright_by = 10 * sum(k * v for k, v in zip((0.2627, 0.678, 0.0593), scene)) ** 0.2

    def pq_light(v):
        e = v ** (1 / 78.84375)
        return 100 * (max(e - 0.8359375, 0) / (18.8515625 - 18.6875 * e)) ** (1 / 0.1593017578125)

    matrix = ((1.6605, -0.5876, -0.0728), (-0.1246, 1.1329, -0.0083), (-0.0182, -0.1006, 1.1187))
    for clip, light in ((hlg, [bright_by * v for v in scene]), (pq, [pq_light(v) for v in codes])):
        want = [sum(k * v for k, v in zip(row, light)) for row in matrix]
        for way in ways:
            a = got[clip, way]
            check(f"HDR {clip.stem.upper()} colors follow the standard, zscale {way}",
                  all(abs(x - y) < 0.02 * max(want) for x, y in zip(a, want)), f"{a} want {[round(v, 3) for v in want]}")
    plain = tmp / "still.png"
    run(im, "-size", "64x64", "xc:rgb(50%,25%,90%)", "-depth", "16", plain)
    png = out / "still.png"
    png.write_bytes(plain.read_bytes())
    gif = out / "still %d.gif"
    gif.write_bytes(c.convert(plain, "gif", tmp)[0].read_bytes())
    check("percent signs in names are kept", c.convert(gif, "png", out)[0].name == "still %d.png")
    able = c._magick_has_exr(im)
    print("note: EXR in this ImageMagick:", able)
    has = c._magick_has_exr
    for way in [False] + ([True] if able else []):
        c._magick_has_exr = lambda exe, way=way: way
        who = "ImageMagick" if way else "FFmpeg"
        exr = c.convert(png, "exr", out)[0]
        want = [((v + 0.055) / 1.055) ** 2.4 for v in (0.5, 0.25, 0.9)]
        check(f"picture -> EXR is linear, {who}", all(abs(x - y) < 0.002 for x, y in zip(pixel(exr), want)), f"{pixel(exr)}, want {want}")
        again = out / f"again {who}"
        again.mkdir()
        for kind in ("exr", "dpx"):
            p = c.convert(c.convert(png, kind, again)[0], "png", again)[0]
            m = subprocess.run([im, "compare", "-metric", "PSNR", str(plain), str(p), "null:"], capture_output=True, text=True).stderr
            num = float(re.match(r"inf|[\d.]+", m)[0])
            check(f"picture -> {kind.upper()} -> picture, {who}", num > 60 or num == 0, m)
        jpg = c.convert(exr, "jpg", again)[0]
        check(f"EXR -> JPG, {who}", jpg.read_bytes()[:2] == b"\xff\xd8" and jpg.stem == exr.stem)
    c._magick_has_exr = has

section("EXR linear light", linear)


def timecode():
    tc = out / "tc.mov"
    run(ff, "-y", "-i", src12, "-c:v", "prores_ks", "-pix_fmt", "yuv422p10le", "-an", "-timecode", "10:20:30:05", tc)

    def read(p):
        info = run(Path(ff).with_name("ffprobe" + Path(ff).suffix), "-v", "error", "-show_entries", "stream_tags:format_tags", "-of", "json", p)
        return re.findall(r'(?i)"timecode":\s*"([^"]+)"', info)

    mkv = c.convert(tc, "mkv", out)[0]
    check("MKV keeps timecode", "10:20:30:05" in read(mkv), read(mkv))
    mov = c.convert(mkv, "mov", out)[0]
    streams = media.probe(c._run, ff, mov)
    check("and gives it back as a real timecode track", any(s.get("codec_tag_string") == "tmcd" for s in streams) and "10:20:30:05" in read(mov), read(mov))


section("timecode", timecode)

# ---------------------------------------------------------------- camera raw
# No camera files here: stand-ins for RED's and ARRI's programs check that they are called
# the way their manuals say, and that what they produce is carried through.


def camera_raw():
    calls = []
    real = c._run

    def fake(args, env=None):
        if args[0] == "REDline":
            calls.append(args)
            if "--printMeta" in args:
                return "Clip: A001\nFPS:\t23.976\n"
            kind = {"0": "dpx", "2": "exr"}[args[args.index("--format") + 1]]
            d = Path(args[args.index("--outDir") + 1]) / "A001.RDC"
            d.mkdir()
            run(ff, "-y", "-i", src12, "-frames:v", "4", "-pix_fmt", "gbrp10le" if kind == "dpx" else "gbrpf32le", str(d).replace("%", "%%") + f"/frames.%06d.{kind}")
            return ""
        if args[0] == "art-cmd":
            calls.append(args)
            run(ff, "-y", "-i", src12, "-an", "-c:v", "prores_ks", "-profile:v", "4", "-pix_fmt", "yuv444p10le", args[args.index("--output") + 1])
            return ""
        return real(args, env)

    r3d, ari, braw = out / "A001.R3D", out / "ari clip", out / "B.braw"
    r3d.write_bytes(b"x")
    braw.write_bytes(b"x")
    ari.mkdir()
    for i in (19130, 19131, 19132):
        (ari / f"D401.{i:07d}.ari").write_bytes(b"x")
    for tool in ("REDline", "art-cmd"):
        try:
            raw.find(tool)
            print("   note:", tool, "really is installed here")
        except raw.RawToolMissing as e:
            check(f"{tool} missing: says where to get it", "free" in str(e))
    raw_find, raw.find, c._run = raw.find, (lambda tool: tool), fake
    try:
        for t in c.targets_for(r3d):
            p = c.convert(r3d, t, out)[0]
            good = sequences.find(p) is not None if p.is_dir() else video(p)["r_frame_rate"] == "24000/1001"
            check(f"R3D -> {t}", good, p.name)
        check("REDline called at full resolution", all("--res" in a and a[a.index("--res") + 1] == "1" for a in calls if "--format" in a))
        calls.clear()
        for t in ("prores", "dnxhr", "mkv"):
            p = c.convert(ari, t, out)[0]
            check(f"ARRIRAW -> {t}", video(p)["codec_name"] in {"prores", "dnxhd"}, p.name)
        check("art-cmd called as in ARRI's manual", calls[0][1] == "process" and "prores4444xq" in calls[0], calls[0][1:5])
    finally:
        raw.find, c._run = raw_find, real
    check("BRAW explains itself", not c.targets_for(braw) and "DaVinci Resolve" in c.hint(braw))


section("camera raw (simulated)", camera_raw)
check("no half-done work left behind", not list(tmp.rglob(c.WORK_PREFIX + "*")))
print("FAILED: " + ", ".join(fails) if fails else "\nALL OK", flush=True)
os._exit(bool(fails))
