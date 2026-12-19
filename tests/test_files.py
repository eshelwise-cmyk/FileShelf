"""Linked originals, shelf location, frame sequences, EXR/DPX color, timecode and camera raw."""

import array
import importlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

tmp = Path(tempfile.mkdtemp(prefix="fs-files-")).resolve()
os.environ["FILESHELF_HOME"] = str(tmp / "home")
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
    try:
        fn()
    except Exception as e:
        check(f"{name} ran", False, f"{type(e).__name__}: {e}")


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

PIC = ("gradients=s=960x540:d=0.5:r=24000/1001:n=6:speed=0.02:seed=7,format=gbrp,noise=alls=5:allf=t,"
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
    folder = c.convert(yuv, "exr", out)[0]
    back = c.convert(folder, "mkv", out, "23.976")[0]
    q = psnr(yuv, back, "gbrp16le")
    check("video -> EXR -> video", q > 50, f"{q:.1f} dB")
    real = media.has_zscale
    media.has_zscale = lambda *a: False
    q = psnr(yuv, c.convert(folder, "mkv", out, "23.976")[0], "gbrp16le")
    media.has_zscale = real
    check("the same without zscale", q > 50, f"{q:.1f} dB")
    grey = out / "grey.mkv"
    run(ff, "-y", "-f", "lavfi", "-i", "color=gray:s=1280x720:d=0.1:r=24", "-vf", "format=gbrp12le,lutrgb=r=2048:g=2048:b=2048", "-c:v", "ffv1", grey)
    f = sequences.find(c.convert(grey, "exr", out)[0])

    def value(p):
        r = subprocess.run([ff, "-v", "error", "-i", str(p), "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "gbrpf32le", "-"], capture_output=True).stdout
        return array.array("f", r[:400])[50]

    check("EXR video frames hold linear light", abs(value(f.frame(f.first)) - 0.5**2.4) < 0.002, f"{value(f.frame(f.first)):.4f}, want {0.5**2.4:.4f}")
    hdr = out / "hdr.mov"  # a PQ value of about 1000 nits, ten times SDR white
    run(ff, "-y", "-f", "lavfi", "-i", "color=gray:s=1280x720:d=0.1:r=24", "-vf",
        "format=gbrp12le,lutrgb=r=3079:g=3079:b=3079,scale=out_color_matrix=bt2020nc:out_range=limited,format=yuv422p10le,"
        "setparams=colorspace=bt2020nc:color_primaries=bt2020:color_trc=smpte2084", "-c:v", "prores_ks", "-profile:v", "3", hdr)
    if media.has_zscale(c._run, ff):
        f = sequences.find(c.convert(hdr, "exr", out)[0])
        # Read with ImageMagick: FFmpeg clips 16-bit half files when it converts them.
        bright = tmp / "bright.exr"
        bright.write_bytes(f.frame(f.first).read_bytes())
        got = float(run(im, "identify", "-format", "%[fx:p{5,5}.r]", bright))
        check("HDR highlights aren't clipped", 9.7 < got < 10.3, f"{got:.2f}, want 10")
    else:
        try:
            c.convert(hdr, "exr", out)
            check("HDR to EXR is refused rather than clipped", False)
        except c.ConversionError as e:
            check("HDR to EXR is refused rather than clipped", "HDR" in str(e), str(e))
    plain = tmp / "still.png"
    run(im, "-size", "64x64", "xc:rgb(50%,25%,90%)", "-depth", "16", plain)
    png = out / "still.png"
    png.write_bytes(plain.read_bytes())
    gif = out / "still %d.gif"
    gif.write_bytes(c.convert(plain, "gif", tmp)[0].read_bytes())
    check("percent signs in names are kept", c.convert(gif, "png", out)[0].name == "still %d.png")
    exr = c.convert(png, "exr", out)[0]
    check("picture -> EXR is linear", abs(value(exr) - 0.0508) < 0.001, f"{value(exr):.4f}, want 0.0508 (25% green)")
    again = out / "again"
    again.mkdir()
    for kind in ("exr", "dpx"):
        s = c.convert(png, kind, again)[0]
        p = c.convert(s, "png", again)[0]
        m = subprocess.run([im, "compare", "-metric", "PSNR", str(png), str(p), "null:"], capture_output=True, text=True).stderr
        num = float(re.match(r"inf|[\d.]+", m)[0])
        check(f"picture -> {kind.upper()} -> picture", num > 60 or num == 0, m)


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
