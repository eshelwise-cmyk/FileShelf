"""Measures what conversions do to color, bit depth, tags, sound and timecode."""
import hashlib, json, os, re, subprocess, sys, tempfile, time
from pathlib import Path
tmp = Path(tempfile.mkdtemp(prefix="fs-q-")); os.environ["FILESHELF_HOME"] = str(tmp / "home")
# Keep test shelf data isolated while sharing the real, already-installed tools.
installed = Path.home() / ".fileshelf" / "tools"
if installed.is_dir() and sys.platform != "win32":
    (tmp / "home").mkdir()
    (tmp / "home" / "tools").symlink_to(installed)

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import converters as c, media, storage
ff, im = c.find_tool("ffmpeg"), c.find_tool("magick")
fails = []
def run(*a):
    r = subprocess.run([str(x) for x in a], capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode: raise RuntimeError(r.stderr[-900:])
    return r.stdout + r.stderr
def v(p): return next(s for s in media.probe(c._run, ff, p) if s["codec_type"] == "video")
def psnr(a, b, interlaced=False):
    if interlaced:  # RGB conversion would mix the two fields' color
        m = re.findall(r'average:(\S+)', run(ff, '-hide_banner', '-i', a, '-i', b, '-lavfi', '[0:v]settb=1/50,setpts=N,format=yuv422p10le[a];[1:v]settb=1/50,setpts=N,format=yuv422p10le[b];[a][b]psnr', '-f', 'null', '-')); return float(m[-1])
    # Compare what a color-managed player shows: both decoded to 16-bit RGB using their own tags.
    g = "[0:v]settb=1/24,setpts=N,scale=flags=accurate_rnd+full_chroma_int+full_chroma_inp,format=gbrp16le[a];[1:v]settb=1/24,setpts=N,scale=flags=accurate_rnd+full_chroma_int+full_chroma_inp,format=gbrp16le[b];[a][b]psnr"
    m = re.findall(r"average:(\S+)", run(ff, "-hide_banner", "-i", a, "-i", b, "-lavfi", g, "-f", "null", "-"))
    return float(m[-1])
def md5(p): return re.search(r"MD5=(\w+)", run(ff, "-v", "error", "-i", p, "-map", "0:v:0", "-f", "md5", "-"))[1]
def check(n, ok, info=""):
    print("ok  " if ok else "FAIL", n, info)
    if not ok: fails.append(n)
# 8-bit grain, then enlarged in 16-bit: soft film-like grain with real in-between shades.
pic = "gradients=s=960x540:d=1:r=24:n=6:speed=0.02:seed=7,format=gbrp,noise=alls=5:allf=t,scale=1920:1080:flags=bicubic,format=gbrp16le"
two = ["-f", "lavfi", "-i", "sine=d=1:r=48000", "-f", "lavfi", "-i", "sine=f=900:d=1:r=48000"]
def make(name, fmt, enc, extra="", tags="", audio=("pcm_s24le",)):
    p = tmp / name
    run(ff, "-y", "-f", "lavfi", "-i", pic, *two, "-map", 0, "-map", 1, "-map", 2, "-vf",
        f"scale=out_color_matrix=bt709{extra},format={fmt}" + (f",setparams={tags}" if tags else ""), *enc, "-c:a", *audio, "-timecode", "01:02:03:04", p)
    return p
hdr = "colorspace=bt2020nc:color_primaries=bt2020:color_trc=smpte2084:range=tv"
S = {
 "10-bit HDR 4:2:2": make("hdr.mov", "yuv422p10le", ["-c:v", "prores_ks", "-profile:v", "3"], "", hdr),
 "phone HDR HEVC": make("phone.mp4", "yuv420p10le", ["-c:v", "libx265", "-crf", "8", "-tag:v", "hvc1", "-x265-params", "log-level=error:hdr10=1:master-display=G(13250,34500)B(7500,3000)R(34000,16000)WP(15635,16450)L(10000000,1):max-cll=1000,400"], "", hdr, ("aac",)),
 "camera full-range 8-bit": make("cam.mov", "yuv420p", ["-c:v", "libx264", "-crf", "4"], ":out_range=full", "colorspace=bt709:color_primaries=bt709:color_trc=bt709:range=pc"),
 "8-bit SDR": make("sdr.mov", "yuv420p", ["-c:v", "libx264", "-crf", "4"], "", "colorspace=bt709:color_primaries=bt709:color_trc=bt709:range=tv"),
}
rgb = tmp / "screen rgb.mkv"; run(ff, "-y", "-f", "lavfi", "-i", pic, "-vf", "format=gbrp", "-c:v", "ffv1", rgb); S["RGB screen capture"] = rgb
alpha = tmp / "alpha.mov"; run(ff, "-y", "-f", "lavfi", "-i", pic, "-vf", "format=rgba,geq=r='r(X,Y)':g='g(X,Y)':b='b(X,Y)':a='X/W*255'", "-c:v", "qtrle", alpha); S["alpha graphics"] = alpha
inter = tmp / "interlaced.mxf"; run(ff, "-y", "-f", "lavfi", "-i", "testsrc2=s=720x576:d=1:r=50", "-vf", "interlace,format=yuv422p", "-c:v", "mpeg2video", "-flags", "+ildct+ilme", "-q:v", "1", inter); S["interlaced MXF"] = inter

keys = ("color_space", "color_primaries", "color_transfer")
for name, src in S.items():
    a = v(src); pa = media.describe(a); au = [s for s in media.probe(c._run, ff, src) if s["codec_type"] == "audio"]
    print(f"\n== {name}: {a['codec_name']} {a['pix_fmt']} {a.get('color_range')} {[a.get(k) for k in keys]} {a.get('field_order')}")
    for t in ("prores", "dnxhr", "mp4", "mov", "mkv", "webm"):
        if t not in c.targets_for(src): continue
        out = tmp / f"{src.stem}-{t}"; out.mkdir(); start = time.time()
        try:
            if pa.interlaced and t == 'dnxhr':
                try: c.convert(src, t, out); check(t, False, 'should refuse')
                except c.ConversionError as e: check(t, 'interlaced' in str(e), str(e))
                continue
            dst = c.convert(src, t, out)[0]; secs = time.time() - start
            b = v(dst); pb = media.describe(b); same = md5(src) == md5(dst) if a["pix_fmt"] == b["pix_fmt"] else False
            q = float("inf") if same else psnr(src, dst, pa.interlaced)
            streams = media.probe(c._run, ff, dst)
            nau = sum(s["codec_type"] == "audio" for s in streams)
            problems = []
            floor = {'webm': 40, 'prores': 48, 'dnxhr': 47}.get(t, 44)
            if q < floor and not (pa.interlaced and t == 'webm') and not (pa.alpha and t == 'webm'): problems.append("quality")
            if pb.depth < min(pa.depth, 10): problems.append("bit depth")
            if int(pb.chroma) < int(pa.chroma) and not (pa.alpha and t == 'webm'): problems.append("chroma")
            if any(pa.tags.get(k) and b.get(k) != a.get(k) for k in keys): problems.append("color tags")
            if nau != len(au): problems.append("audio tracks")
            if pa.alpha and t == "prores" and not pb.alpha: problems.append("alpha")
            if pa.interlaced and t in ("prores", "mp4", "mov") and not pb.interlaced: problems.append("interlacing")
            tc = [v2 for s in streams for k2, v2 in s.get("tags", {}).items() if k2.lower() == "timecode"]
            if "hdr" in src.name and t in ("prores", "dnxhr", "mkv") and "01:02:03:04" not in tc: problems.append("timecode")
            extra = ""
            if "phone" in src.name: extra = "mastering " + str("Mastering display" in run(ff, "-hide_banner", "-i", dst, "-vf", "showinfo", "-frames:v", 1, "-an", "-f", "null", "-"))
            check(f"{t:7}", not problems, f"{'identical' if same else f'{q:.1f} dB'}  {b['codec_name']} {b.get('profile','')} {b['pix_fmt']} {b.get('color_range')} {[b.get(k) for k in keys]} audio {[s['codec_name'] for s in streams if s['codec_type']=='audio']} tc {tc[:1]} {secs:.1f}s {extra} {problems or ''}")
        except Exception as e: check(f"{t:7}", False, str(e)[-600:])

print("\n== sound")
w24 = tmp / "master.wav"; run(ff, "-y", "-f", "lavfi", "-i", "anoisesrc=d=1:r=96000:c=pink,aformat=channel_layouts=stereo", "-c:a", "pcm_s24le", w24)
f = c.convert(w24, "flac", tmp)[0]; back = tmp / "back"; back.mkdir(); w = c.convert(f, "wav", back)[0]
am = lambda p: run(ff, "-v", "error", "-i", p, "-f", "md5", "-c:a", "pcm_s24le", "-")
check("24-bit 96 kHz WAV -> FLAC -> WAV identical", am(w24) == am(f) == am(w))
print("\n== pictures")
png = tmp / "grade.png"; run(im, "-size", "400x300", "-depth", 16, "gradient:rgb(12%,3%,40%)-rgb(95%,80%,20%)", "-seed", 1, "-attenuate", 0.1, "+noise", "Gaussian", "-depth", 16, png)
icc = Path("/System/Library/ColorSync/Profiles/sRGB Profile.icc") if sys.platform == "darwin" else Path(os.environ["SystemRoot"]) / "System32/spool/drivers/color/sRGB Color Space Profile.icm"
custom = bytearray(icc.read_bytes()); custom[24:36] = bytes([7, 218, 0, 1, 0, 1, 0, 0, 0, 0, 0, 0]); (tmp / "custom.icc").write_bytes(custom)
run(im, png, "-profile", f"icc:{tmp / 'custom.icc'}", png)
assert "Profile-icc" in run(im, "identify", "-verbose", png), "test image has no profile"
for t in ("tiff", "jpg", "webp", "avif", "pdf"):
    d = c.convert(png, t, tmp)[0]
    if t == "pdf": check("pdf", True, f"{d.stat().st_size//1024} KB"); continue
    m = subprocess.run([im, "compare", "-metric", "PSNR", str(png), str(d), "null:"], capture_output=True, text=True).stderr
    info = run(im, "identify", "-format", "%z-bit %[channels]", d) + (" ICC kept" if "Profile-icc" in run(im, "identify", "-verbose", d) else " ICC LOST")
    val = float(re.match(r"[\d.]+|inf", m)[0]); val = float("inf") if val == 0 else val
    check(t, val > 40 and "ICC kept" in info, f"PSNR {m.strip()[:24]} {info} {d.stat().st_size//1024} KB")
print("\n== shelf copy")
storage.ensure_shelf(); k = storage.add_to_shelf(S["phone HDR HEVC"]); h = lambda p: hashlib.sha256(p.read_bytes()).hexdigest()
check("shelf copy is byte-for-byte identical", h(k) == h(S["phone HDR HEVC"]))
print("FAILED: " + ", ".join(fails) if fails else "\nALL OK"); sys.exit(bool(fails))
